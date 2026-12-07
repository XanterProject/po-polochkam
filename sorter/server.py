"""FastAPI-сервер: статика, WebSocket-протокол, фоновое сканирование, применение."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import logging
import ntpath
import os
import shutil
import sqlite3
import threading
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import VERSION, applier, db, scanner
from . import shell as shell_module
from .bases import BaseStore, validate_interval
from .errors import ErrorLog
from .planner import build_plan, plan_token
from .state import DEFAULT_SETTINGS, State, ValidationError, chunks

log = logging.getLogger(__name__)

BUSY_APPLY = "Идёт применение"
BUSY_SCAN = "Идёт сканирование, подождите"
NOT_FOUND = "Объект не найден"
PLAN_CHANGED = "План изменился — проверьте ещё раз"
NO_TOKEN = "Не указан токен плана: сначала выполните предпросмотр"
PENDING_RUN = "Сначала продолжите или отмените прерванное применение"
PENDING_RUN_BASES = "Сначала завершите или отмените незавершённое применение"
UNAVAILABLE = "Недоступно"
SRC_IN_DEST = "Источник не может находиться внутри папки назначения"
SCAN_BRAKE = ("Сканирование пропустило удаление {n} меток: слишком много файлов пропало сразу. "
              "Проверьте доступность шары.")
DEFAULT_PORT = 8765
PROGRESS_INTERVAL = 0.2  # apply_progress не чаще 5 раз в секунду


def to_unc(path: str) -> str:
    """UNC-путь для ярлыка: UNC как есть, буква диска -> через WNetGetUniversalName."""
    if path.startswith("\\\\"):
        return path
    if len(path) >= 2 and path[1] == ":":
        try:
            import win32wnet

            return win32wnet.WNetGetUniversalName(path, 1)
        except Exception:  # noqa: BLE001 — локальный диск: путь как есть
            return path
    return path


def _key(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(p))


def _inside(path: str, root: str) -> bool:
    p, r = _key(path), _key(root)
    return p == r or p.startswith(r.rstrip("\\") + "\\")


def _src_in_dest(src: str, dest: str) -> bool:
    """Источник внутри назначения (или совпадает): нормализованные пути, а подключённые
    буквы дисков — ещё и через UNC (Z:\\x и \\\\srv\\share\\x — одна папка)."""
    if _inside(src, dest):
        return True
    try:
        return _inside(to_unc(src), to_unc(dest))
    except Exception:  # noqa: BLE001 — не удалось разрешить: остаётся обычное сравнение
        return False


class Hub:
    """Состояние сервера. Основное соединение с БД используется только из потока
    event loop (обработчики коротки и синхронны, поэтому сериализованы самим loop);
    сканирование и применение работают в потоках на СВОИХ соединениях (WAL)."""

    def __init__(self, db_path: str, shell, bases: BaseStore | None = None):
        self.db_path = db_path
        self.shell = shell
        self.bases = bases
        self.conn = db.connect(db_path)
        self.state = State(self.conn)
        if bases is not None:
            self.log_dir = os.path.join(bases.root, "logs")
        else:
            self.log_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "logs")
        self.errors = ErrorLog()
        self.clients: set[WebSocket] = set()
        self.scan_running = False
        self.scanned = 0
        self.applying = False
        self.last_scan_finished: str | None = None  # ISO-время конца последнего скана (для панели «Отладка»)
        self.scan_event: asyncio.Event | None = None
        # tree.expand, скан и применение пишут в БД со своих соединений — по одному
        self.db_lock = asyncio.Lock()
        self.dirsize_jobs: dict = {}  # ws -> (Event отмены, task)
        self.expand_tasks: dict = {}  # ws -> set[task]
        self.app = None
        self.loop: asyncio.AbstractEventLoop | None = None

    # ---------- настройки и смена базы ----------

    def settings(self) -> dict:
        """Настройки текущей базы; интервал скана при хранилище баз — общий (app.json)."""
        out = self.state.get_settings()
        if self.bases is not None:
            out["scan_interval_min"] = self.bases.app_settings()["scan_interval_min"]
        return out

    def scan_interval_min(self) -> int:
        return self.settings()["scan_interval_min"]

    def switch_db(self, path: str) -> None:
        """Закрыть соединение с текущей базой и открыть другую (с миграциями).
        Потоки скана/применения/раскрытия открывают свои соединения по self.db_path.
        Если новую открыть не удалось — один раз заново открывается прежняя
        (self.db_path) и исключение пробрасывается; если не открылась и она —
        RuntimeError с понятным текстом (соединение тогда закрыто)."""
        old_path = self.db_path
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            log.exception("Не удалось закрыть базу")
        try:
            conn = db.connect(path)
        except Exception as e:
            log.exception("Не удалось открыть базу %s", path)
            try:
                back = db.connect(old_path)
            except Exception as e2:  # noqa: BLE001
                log.exception("Не удалось заново открыть прежнюю базу %s", old_path)
                raise RuntimeError(
                    f"Не удалось открыть базу {path}: {e}. Прежнюю базу {old_path} "
                    f"открыть тоже не удалось: {e2}. Перезапустите программу."
                ) from e2
            self.conn, self.state = back, State(back)
            raise
        self.conn, self.state, self.db_path = conn, State(conn), path

    def _conn_ok(self) -> bool:
        try:
            self.conn.execute("SELECT 1")
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ensure_open(self, path: str) -> None:
        """После сбоя: соединение должно быть открыто на path (иначе — открыть)."""
        if self.db_path == path and self._conn_ok():
            return
        self.db_path = path
        self.switch_db(path)

    def _bases_busy(self) -> str | None:
        if self.applying:
            return BUSY_APPLY
        if self.scan_running or any(self.expand_tasks.values()):
            return BUSY_SCAN
        if applier.pending_run(self.conn) is not None:
            return PENDING_RUN_BASES
        return None

    def _base_change(self, t: str, m: dict) -> None:
        """bases.reset / bases.switch / bases.restore. Вызывается под db_lock, когда
        ничего не идёт; синхронно — другие обработчики не видят полусменённую базу.
        Бросает ValidationError / прочие исключения; при сбое возвращается прежняя база."""
        store = self.bases
        assert store is not None
        old_id, old_path = store.current_id(), self.db_path
        if t == "bases.restore":
            file = m["file"]
            store.check_backup(file)
            # без ротации: иначе при пяти копиях удалилась бы та, на которую откатываемся
            pre = os.path.basename(store.backup_now(old_id, prune=False))
            self.conn.close()
            try:
                store.restore(file, old_path)
                self.switch_db(old_path)
            except BaseException:
                log.exception("Откат на копию %s не удался", file)
                try:  # вернуть состояние до отката
                    with contextlib.suppress(Exception):
                        self.conn.close()
                    store.restore(pre, old_path)
                finally:
                    self._ensure_open(old_path)
                raise
            store.prune_backups(old_id)
            return
        if t == "bases.reset":
            new_id = store.new_base()
        else:
            new_id = m["id"]
            store.switch(new_id)
        try:
            self.switch_db(store.db_path(new_id))
        except BaseException:
            log.exception("Не удалось открыть базу %s", new_id)
            try:
                store.switch(old_id)
                if t == "bases.reset":  # пустая база, которую не удалось открыть, не нужна
                    shutil.rmtree(os.path.dirname(store.db_path(new_id)), ignore_errors=True)
            finally:
                self._ensure_open(old_path)
            raise
        if t == "bases.reset":  # старые версии удаляются, только когда новая база открылась
            try:
                store.rotate_versions()
            except Exception:  # noqa: BLE001 — лишняя версия не повод для ошибки
                log.exception("Ротация версий базы не удалась")

    async def handle_bases(self, ws, t: str, m: dict, req) -> None:
        async def err(text: str):
            await self.send(ws, {"type": "error", "req": req, "message": text})

        store = self.bases
        if store is None:
            return await err(UNAVAILABLE)
        if t == "bases.list":
            # без db_lock: иначе список ждал бы конца скана. Чтение только на чтение и
            # синхронно в потоке loop — смена базы (тоже синхронная) не вклинится.
            return await self.send(ws, {"type": "bases", "req": req, **store.listing()})
        if t == "bases.reveal":
            try:
                await asyncio.to_thread(self.shell.reveal, store.bases_dir())
            except Exception as e:  # noqa: BLE001
                return await err(f"Не удалось выполнить действие: {e}")
            return await self.send(ws, {"type": "ack", "req": req})
        if t not in ("bases.reset", "bases.switch", "bases.restore"):
            raise KeyError(t)
        if t == "bases.switch" and not isinstance(m["id"], str):
            raise ValidationError("Версия базы не найдена")
        if t == "bases.restore":
            m["file"]  # noqa: B018 — нет поля: «Не хватает поля»
        busy = self._bases_busy()
        if busy:
            return await err(busy)
        async with self.db_lock:
            busy = self._bases_busy()
            if busy:
                return await err(busy)
            try:
                self._base_change(t, m)
            except (ValidationError, KeyError):
                raise
            except Exception as e:  # noqa: BLE001
                log.exception("Смена базы не удалась (%s)", t)
                return await err(f"Не удалось сменить базу: {e}")
        await self.send(ws, {"type": "ack", "req": req})
        await self.broadcast({"type": "reload"})
        self.request_scan()

    # ---------- рассылка ----------

    def snapshot_msg(self) -> dict:
        snap = self.state.snapshot()
        snap["settings"] = self.settings()
        snap["scan"] = {"running": self.scan_running, "scanned": self.scanned}
        snap["version"] = VERSION
        return {"type": "snapshot", **snap}

    async def send(self, ws: WebSocket, msg: dict) -> None:
        try:
            await ws.send_json(msg)
        except Exception:  # noqa: BLE001
            self.clients.discard(ws)

    async def broadcast(self, msg: dict) -> None:
        for ws in list(self.clients):
            await self.send(ws, msg)

    def broadcast_threadsafe(self, msg: dict) -> None:
        if self.loop is not None:
            asyncio.run_coroutine_threadsafe(self.broadcast(msg), self.loop)

    def request_scan(self) -> None:
        if self.scan_event is not None:
            self.scan_event.set()

    # ---------- сканирование ----------

    async def run_scan(self) -> None:
        if self.scan_running:
            return
        if self.applying:
            return
        settings = self.state.get_settings()
        sources, dest = settings["sources"], settings["destination"]
        db_path = self.db_path
        self.scan_running, self.scanned = True, 0
        await self.broadcast({"type": "scan_progress", "running": True, "scanned": 0})

        def progress(n: int) -> None:
            self.scanned = n
            self.broadcast_threadsafe({"type": "scan_progress", "running": True, "scanned": n})

        def work():
            conn = db.connect(db_path)
            try:
                return scanner.scan(conn, sources, dest, progress)
            finally:
                conn.close()

        result = None
        failure = None
        try:
            async with self.db_lock:
                result = await asyncio.to_thread(work)
        except Exception as e:  # noqa: BLE001
            log.exception("Сканирование не удалось")
            failure = f"Ошибка сканирования: {e}"
        finally:
            self.scan_running = False
            self.last_scan_finished = datetime.datetime.now().isoformat(timespec="seconds")
        await self.broadcast({"type": "scan_progress", "running": False, "scanned": self.scanned})
        if result:
            for path, reason in result.errors:
                self.errors.add("скан", reason, path)
        if failure:
            await self.broadcast({"type": "error", "message": failure})
        if result and result.skipped_removals:
            await self.broadcast({"type": "error", "message": SCAN_BRAKE.format(n=result.skipped_removals)})
        if result and (result.added or result.removed or result.relinked or result.updated):
            await self.broadcast(self.snapshot_msg())

    async def scan_loop(self) -> None:
        assert self.scan_event is not None
        while True:
            self.scan_event.clear()
            try:
                await self.run_scan()
            except Exception:  # noqa: BLE001
                log.exception("Ошибка цикла сканирования")
            try:
                minutes = self.scan_interval_min()
            except Exception:  # noqa: BLE001
                log.exception("Не удалось прочитать интервал сканирования")
                minutes = DEFAULT_SETTINGS["scan_interval_min"]
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.scan_event.wait(), timeout=minutes * 60)

    # ---------- применение ----------

    def _file_path(self, file_id) -> str:
        row = self.conn.execute("SELECT path FROM files WHERE id=?", (file_id,)).fetchone()
        if row is None:
            raise ValidationError("Файл не найден")
        return row["path"]

    def _read_link(self, path: str):
        fn = getattr(self.shell, "read_shortcut", None) or shell_module.read_shortcut
        try:
            return fn(path)
        except Exception:  # noqa: BLE001 — нечитаемый ярлык = неизвестная цель
            return None

    def _build(self, snap: dict):
        return build_plan(snap, applier.RealFs().exists, to_unc, self._read_link)

    async def _apply(self, make_run) -> None:
        """make_run(conn) -> run_id; выполняется в потоке. Блокирует мутации и сканы.
        Клиент ВСЕГДА получает apply_result: при сбое — с полем error."""
        holder: dict = {}
        last = {"t": None}

        def on_progress(done: int, total: int) -> None:
            # не чаще PROGRESS_INTERVAL; первое и последнее сообщение — всегда
            now = time.monotonic()
            if done < total and last["t"] is not None and now - last["t"] < PROGRESS_INTERVAL:
                return
            last["t"] = now
            self.broadcast_threadsafe({"type": "apply_progress", "done": done, "total": total})

        def work():
            conn = db.connect(self.db_path)
            try:
                holder["run_id"] = make_run(conn)
                return applier.execute(conn, holder["run_id"], applier.RealFs(),
                                       on_progress=on_progress, log_dir=self.log_dir)
            finally:
                conn.close()

        result, error = None, None
        try:
            async with self.db_lock:
                result = await asyncio.to_thread(work)
        except Exception as e:  # noqa: BLE001
            log.exception("Применение не удалось")
            error = f"Ошибка применения: {e}"
        finally:
            self.applying = False
        msg = {"type": "apply_result", "done": 0, "failed": [], "removed_dirs": [], "moved": 0, "moved_dirs": 0, "links": 0,
               "renamed": 0}
        if result is None and holder.get("run_id") is not None:
            try:  # что успело записаться в журнал
                result = applier._result(self.conn, holder["run_id"])
            except Exception:  # noqa: BLE001
                log.exception("Не удалось прочитать журнал")
        if result is not None:
            msg.update(done=result.done, failed=result.failed, removed_dirs=result.removed_dirs,
                       moved=result.moved, moved_dirs=result.moved_dirs, links=result.links,
                       renamed=result.renamed)
            for f in result.failed:
                self.errors.add("применение", f.get("error") or "Ошибка операции", f.get("src"))
        if error:
            msg["error"] = error
        await self.broadcast(msg)
        await self.broadcast(self.snapshot_msg())
        self.request_scan()  # диск изменился: дерево сверяется с ним сразу, а не через интервал

    # ---------- дерево и свойства ----------

    def _start_expand(self, ws, file_id, req) -> None:
        """expand идёт фоновой задачей: пока он ждёт замок (скан), клиент не блокируется."""
        tasks = self.expand_tasks.setdefault(ws, set())

        async def job():
            try:
                await self._expand(ws, file_id, req)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.exception("Ошибка раскрытия папки")
                await self.send(ws, {"type": "error", "req": req, "message": f"Внутренняя ошибка: {e}"})

        task = asyncio.ensure_future(job())
        tasks.add(task)
        task.add_done_callback(lambda t: (tasks.discard(t), None))

    def cancel_expands(self, ws) -> None:
        for t in self.expand_tasks.pop(ws, set()):
            t.cancel()

    async def _expand(self, ws, file_id, req) -> None:
        async def err(text):
            await self.send(ws, {"type": "error", "req": req, "message": text})

        if self.conn.execute("SELECT 1 FROM files WHERE id=?", (file_id,)).fetchone() is None:
            return await err("Файл не найден")

        errs: list[tuple[str, str]] = []

        def work():
            conn = db.connect(self.db_path)
            try:
                return scanner.expand(conn, file_id, errs)
            finally:
                conn.close()

        if self.db_lock.locked():
            await self.send(ws, {"type": "expand_wait", "req": req})
        async with self.db_lock:  # ждёт, если идёт скан
            if self.applying:
                return await err(BUSY_APPLY)
            try:
                ids = await asyncio.to_thread(work)
            except (ValueError, OSError) as e:
                try:
                    path = self._file_path(file_id)
                except Exception:  # noqa: BLE001
                    path = None
                self.errors.add("скан", str(e), path)
                return await err(str(e))
            finally:
                for path, reason in errs:
                    self.errors.add("скан", reason, path)
        await self.send(ws, {"type": "ack", "req": req})
        await self.broadcast(self._patch({"files": self.state.file_dicts(list(ids) + [file_id])}))

    def _start_dirsize(self, ws, req, path: str) -> None:
        """Новый запрос того же клиента отменяет прежний обход; отменённый ничего не шлёт."""
        self.cancel_dirsize(ws)
        cancel = threading.Event()

        async def job():
            try:
                res = await asyncio.to_thread(shell_module.dir_size, path, cancel.is_set)
            except Exception as e:  # noqa: BLE001
                if not isinstance(e, OSError):
                    log.exception("Ошибка подсчёта размера")
                if not cancel.is_set():
                    text = "Файл не найден" if isinstance(e, FileNotFoundError) \
                        else f"Не удалось посчитать размер: {getattr(e, 'strerror', None) or e}"
                    await self.send(ws, {"type": "error", "req": req, "message": text})
                return
            finally:
                cur = self.dirsize_jobs.get(ws)
                if cur is not None and cur[0] is cancel:
                    del self.dirsize_jobs[ws]
            if res is None or cancel.is_set():
                return
            size, files, dirs = res
            await self.send(ws, {"type": "dirsize", "req": req, "size": size, "files": files, "dirs": dirs})

        self.dirsize_jobs[ws] = (cancel, asyncio.ensure_future(job()))

    def cancel_dirsize(self, ws) -> None:
        job = self.dirsize_jobs.pop(ws, None)
        if job:
            job[0].set()

    # ---------- патчи ----------

    def _groups_by_ids(self, ids: list) -> list:
        if not ids:
            return []
        out = []
        for part in chunks(list(dict.fromkeys(ids))):
            out += self.state.group_dicts(f"WHERE id IN ({','.join('?' * len(part))})", tuple(part))
        return sorted(out, key=lambda g: g["id"])

    @staticmethod
    def _patch(upsert=None, remove=None, settings=None) -> dict:
        msg: dict = {"type": "patch", "upsert": {k: v for k, v in (upsert or {}).items() if v},
                     "remove": {k: v for k, v in (remove or {}).items() if v}}
        if settings is not None:
            msg["settings"] = settings
        return msg

    def _drop_removed_sources(self, old: list, new: list, dest: str | None) -> list:
        """Убранный источник: записи файлов, которые всё ещё лежат в нём (не применены),
        удаляются — пользователь подтвердил потерю их раскладки. Уже перенесённые в
        назначение файлы и файлы под оставшимися источниками не трогаются."""
        keep_roots = [r for r in new if isinstance(r, str)] + ([dest] if dest else [])
        removed = [r for r in old if isinstance(r, str) and not any(_key(r) == _key(n) for n in new)]
        if not removed:
            return []
        ids = []
        for row in self.conn.execute("SELECT id, path FROM files"):
            p = row["path"]
            if any(_inside(p, r) for r in removed) and not any(_inside(p, k) for k in keep_roots):
                ids.append(row["id"])
        if ids:
            with self.conn:
                self.conn.executemany("DELETE FROM files WHERE id=?", [(i,) for i in ids])
        return ids

    def mutate(self, t: str, m: dict) -> dict | None:
        """Выполняет мутацию, возвращает patch (или None). Бросает ValidationError."""
        s = self.state
        P = self._patch
        if t == "group.create":
            g = s.create_group(m["name"], m.get("parent_id"), m.get("x", 0), m.get("y", 0), m.get("color"))
            return P({"groups": [g]})
        if t == "item.rename":
            return P({"files": [s.rename_item(m["item_id"], m["name"])]})
        if t == "item.convert":
            p = s.convert_item(m["item_id"], m.get("color"))
            return P(p["upsert"])
        if t == "group.update":
            fields = {k: m[k] for k in ("name", "x", "y", "color", "collapsed", "parent_id", "w", "h") if k in m}
            return P({"groups": [s.update_group(m["id"], **fields)]})
        if t == "group.disband":
            p = s.disband_group(m["id"])
            return P(p["upsert"], p["remove"])
        if t in ("files.assign", "files.trash"):
            gid = s.trash_group_id() if t == "files.trash" else m.get("group_id")
            if t == "files.trash":
                return P({"files": s.assign_files(m["file_ids"], gid)})
            return P({"files": s.assign_files(m["file_ids"], gid, m.get("x"), m.get("y"))})
        if t == "tag.create":
            return P({"tags": [s.create_tag(m["name"])]})
        if t == "tag.update":
            return P({"tags": [s.update_tag(m["id"], m["name"])]})
        if t == "tag.delete":
            tid = m["id"]
            gids = [r[0] for r in self.conn.execute("SELECT group_id FROM group_tags WHERE tag_id=?", (tid,))]
            fids = [r[0] for r in self.conn.execute("SELECT file_id FROM file_tags WHERE tag_id=?", (tid,))]
            s.delete_tag(tid)
            return P({"groups": self._groups_by_ids(gids), "files": s.file_dicts(fids)}, {"tags": [tid]})
        if t in ("tag.attach", "tag.detach"):
            ids = list(m["ids"])
            (s.attach_tag if t == "tag.attach" else s.detach_tag)(m["tag_id"], m["target"], ids)
            if m["target"] == "group":
                return P({"groups": self._groups_by_ids(ids)})
            return P({"files": s.file_dicts(ids)})
        if t == "link.create":
            return P({"links": [s.create_link(m["target_group_id"], m["container_group_id"])]})
        if t == "link.move":
            return P({"links": [s.move_link(m["id"], m["container_group_id"])]})
        if t == "link.delete":
            s.delete_link(m["id"])
            return P(remove={"links": [m["id"]]})
        if t == "settings.set":
            fields = {k: v for k, v in m.items() if k not in ("type", "req")}
            if self.scan_running and {"sources", "destination"} & set(fields):
                # Скан уже обходит старые пути: смена сейчас вернула бы записи
                # убранного источника (они вставились бы заново как новые).
                raise ValidationError(BUSY_SCAN)
            app_fields = {}
            if self.bases is not None and "scan_interval_min" in fields:
                app_fields["scan_interval_min"] = fields.pop("scan_interval_min")
                validate_interval(app_fields["scan_interval_min"])
            cur = s.get_settings()
            srcs = fields.get("sources", cur["sources"])
            dest = fields.get("destination", cur["destination"])
            if isinstance(dest, str) and dest and isinstance(srcs, list) and any(
                isinstance(x, str) and _src_in_dest(x, dest) for x in srcs
            ):
                raise ValidationError(SRC_IN_DEST)
            # интервал (app.json) — первым; если затем не примутся поля базы, он
            # возвращается прежним: запрос не применяется наполовину
            prev_app = self.bases.app_settings() if app_fields else None
            if app_fields:
                self.bases.set_app_settings(**app_fields)
            try:
                new = s.set_settings(**fields)
            except BaseException:
                if prev_app is not None:
                    self.bases.set_app_settings(**prev_app)
                raise
            dropped = self._drop_removed_sources(cur["sources"], new["sources"], new["destination"])
            if {"sources", "destination", "scan_interval_min"} & (set(fields) | set(app_fields)):
                self.request_scan()  # смена путей — скан; смена интервала — будит цикл
            return P(remove={"files": dropped}, settings=self.settings())
        raise KeyError(t)

    # ---------- обработка сообщения ----------

    async def handle(self, ws: WebSocket, m: dict) -> None:
        t = m.get("type")
        req = m.get("req")

        async def ack():
            await self.send(ws, {"type": "ack", "req": req})

        async def err(text: str):
            await self.send(ws, {"type": "error", "req": req, "message": text})

        try:
            if t in ("scan.now",):
                if self.applying:
                    return await err(BUSY_APPLY)
                self.request_scan()
                return await ack()
            if t in ("shell.open", "shell.reveal", "shell.properties"):
                path = self._file_path(m["file_id"])
                fn = {"shell.open": self.shell.open_file, "shell.reveal": self.shell.reveal,
                      "shell.properties": self.shell.properties}[t]
                try:
                    await asyncio.to_thread(fn, path)
                except Exception as e:  # noqa: BLE001
                    return await err(f"Не удалось выполнить действие: {e}")
                return await ack()
            if t == "shell.stat":
                path = self._file_path(m["file_id"])
                try:
                    info = await asyncio.to_thread(shell_module.stat_info, path)
                except FileNotFoundError:
                    return await err("Файл не найден")
                except OSError as e:
                    return await err(f"Не удалось получить свойства: {e.strerror or e}")
                return await self.send(ws, {"type": "stat", "req": req, **info})
            if t == "shell.dirsize":
                path = self._file_path(m["file_id"])
                self._start_dirsize(ws, req, path)
                return
            if t == "debug.info":
                pend = None if self.applying else applier.pending_run(self.conn)
                return await self.send(ws, {
                    "type": "debug", "req": req, "schema_version": db.SCHEMA_VERSION, "version": VERSION,
                    "scan": {"running": self.scan_running, "scanned": self.scanned,
                             "last_finished": self.last_scan_finished},
                    "applying": self.applying, "log_dir": self.log_dir,
                    "pending_run": None if pend is None else {"run_id": pend[0], "remaining": pend[1]}})
            if t == "debug.errors":
                return await self.send(ws, {"type": "debug.errors", "req": req, "items": self.errors.items()})
            if t == "debug.reveal_log":
                try:
                    os.makedirs(self.log_dir, exist_ok=True)
                    await asyncio.to_thread(self.shell.reveal, self.log_dir)
                except Exception as e:  # noqa: BLE001
                    return await err(f"Не удалось выполнить действие: {e}")
                return await ack()
            if t == "shell.dirsize.cancel":  # окно свойств закрыли: обход папки больше не нужен
                self.cancel_dirsize(ws)
                return await ack()
            if isinstance(t, str) and t.startswith("bases."):
                return await self.handle_bases(ws, t, m, req)
            if t == "tree.expand":
                if self.applying:
                    return await err(BUSY_APPLY)
                return self._start_expand(ws, m["file_id"], req)
            if t == "app.shutdown":
                if self.applying:
                    return await err(BUSY_APPLY)
                if self.scan_running:
                    return await err(BUSY_SCAN)
                await ack()
                fn = getattr(self.app.state, "request_shutdown", None) if self.app else None
                if fn is not None:
                    fn()
                return
            if t == "shell.pick_folder":
                try:
                    path = await asyncio.to_thread(self.shell.pick_folder, m.get("initial"))
                except Exception as e:  # noqa: BLE001
                    return await err(f"Не удалось открыть выбор папки: {e}")
                return await self.send(ws, {"type": "picked", "req": req, "path": path})
            if t == "apply.preview":
                snap = self.state.snapshot()
                plan = await asyncio.to_thread(self._build, snap)
                await ack()
                return await self.send(ws, {"type": "apply_preview", "summary": plan.summary,
                                            "token": plan_token(plan)})
            if t in ("apply.run", "apply.resume") and not self.applying and self.scan_running:
                return await err(BUSY_SCAN)
            if t == "apply.run":
                if self.applying:
                    return await err(BUSY_APPLY)
                token = m.get("token")
                if not token:
                    return await err(NO_TOKEN)
                if applier.pending_run(self.conn) is not None:
                    return await err(PENDING_RUN)
                self.applying = True  # закрываем окно гонки до построения плана
                try:
                    snap = self.state.snapshot()
                    plan = await asyncio.to_thread(self._build, snap)
                except BaseException:
                    self.applying = False
                    raise
                if plan_token(plan) != token:  # подтверждали один план, сейчас получился другой
                    self.applying = False
                    return await err(PLAN_CHANGED)
                await ack()
                return await self._apply(lambda conn: applier.start_run(conn, plan))
            if t == "apply.abandon":
                if self.applying:
                    return await err(BUSY_APPLY)
                run_id = m["run_id"]
                if not applier.abandon_run(self.conn, run_id):
                    return await err("Незавершённое применение не найдено")
                await ack()
                return await self.broadcast({"type": "apply_abandoned", "run_id": run_id})
            if t == "apply.resume":
                if self.applying:
                    return await err(BUSY_APPLY)
                pend = applier.pending_run(self.conn)
                if pend is None or pend[0] != m.get("run_id"):
                    return await err("Незавершённое применение не найдено")
                self.applying = True
                await ack()
                return await self._apply(lambda conn: pend[0])

            if self.applying:
                return await err(BUSY_APPLY)
            patch = self.mutate(t, m)
            await ack()
            await self.broadcast(patch)
        except ValidationError as e:
            await err(e.message)
        except ValueError as e:  # build_plan: нет назначения
            await err(str(e))
        except KeyError as e:
            if e.args and e.args[0] == t:
                await err(f"Неизвестный тип сообщения: {t}")
            else:
                await err(f"Не хватает поля: {e.args[0] if e.args else ''}")
        except sqlite3.IntegrityError:
            await err(NOT_FOUND)
        except (TypeError, AttributeError):
            await err("Некорректное сообщение")
        except Exception as e:  # noqa: BLE001
            log.exception("Ошибка обработки %s", t)
            await err(f"Внутренняя ошибка: {e}")


def create_app(db_path: str, web_dir: str, shell=shell_module, start_scanner: bool = True,
               port: int = DEFAULT_PORT, bases: BaseStore | None = None) -> FastAPI:
    hub = Hub(db_path, shell, bases)
    # WebSocket управляет файлами: подключаться может только страница, отданная этим
    # сервером. Без проверки Origin любой открытый в браузере сайт мог бы слать команды.
    allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        hub.loop = asyncio.get_running_loop()
        hub.scan_event = asyncio.Event()
        err_handler = hub.errors.handler()
        logging.getLogger("sorter").addHandler(err_handler)
        task = asyncio.create_task(hub.scan_loop()) if start_scanner else None
        try:
            yield
        finally:
            logging.getLogger("sorter").removeHandler(err_handler)
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(lifespan=lifespan)
    app.state.hub = hub
    app.state.request_shutdown = None  # main.py ставит вызов, останавливающий uvicorn
    hub.app = app

    @app.get("/health")
    def health():
        return PlainTextResponse("sorter")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin not in allowed_origins:
            log.warning("WebSocket отклонён: Origin %r", origin)
            await ws.close(code=1008)
            return
        await ws.accept()
        hub.clients.add(ws)
        try:
            await hub.send(ws, hub.snapshot_msg())
            # во время применения запуск в журнале «running», но он не прерван
            pend = None if hub.applying else applier.pending_run(hub.conn)
            if pend:
                await hub.send(ws, {"type": "resume_available", "run_id": pend[0], "remaining": pend[1]})
            while True:
                msg = await ws.receive_json()
                if not isinstance(msg, dict):
                    continue
                await hub.handle(ws, msg)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.exception("WebSocket закрыт из-за ошибки")
        finally:
            hub.clients.discard(ws)
            hub.cancel_dirsize(ws)
            hub.cancel_expands(ws)

    if os.path.isdir(web_dir):
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app

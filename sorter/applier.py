"""Выполнение плана применения через журнал (write-ahead) с возобновлением после сбоя.

Статусы операции: pending -> started (записан и закоммичен ДО действия на диске)
-> done | failed | skipped. Операция в `started` после сбоя означает «неизвестно,
успела ли»: при возобновлении проверяется состояние диска.
"""
from __future__ import annotations

import errno
import json
import ntpath
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Protocol

from .paths import LONG_PATH_LIMIT, long_path as _long  # noqa: F401
from .planner import UNSORTED_DIR, Plan, unique_path



class FsOps(Protocol):
    def move(self, src: str, dst: str) -> None: ...
    def create_shortcut(self, lnk: str, target: str) -> None: ...
    def rmdir(self, path: str) -> bool: ...
    def ensure_dir(self, path: str) -> None: ...
    def exists(self, path: str) -> bool: ...


class RealFs:
    def move(self, src: str, dst: str) -> None:
        # os.rename на Windows не перезаписывает существующий файл.
        os.makedirs(_long(ntpath.dirname(dst)), exist_ok=True)
        os.rename(_long(src), _long(dst))

    def create_shortcut(self, lnk: str, target: str) -> None:
        from . import shell  # ленивый импорт: модуль Windows-действий

        os.makedirs(_long(ntpath.dirname(lnk)), exist_ok=True)
        shell.create_shortcut(lnk, target)

    def ensure_dir(self, path: str) -> None:
        """Создаёт папку (и родителей), если её нет; существующее не трогает."""
        os.makedirs(_long(path), exist_ok=True)

    def rmdir(self, path: str) -> bool:
        """Удаляет только пустую папку. Непустая/отсутствует -> False, без ошибки."""
        p = _long(path)
        try:
            os.rmdir(p)
            return True
        except FileNotFoundError:
            return False
        except OSError as e:
            if e.errno in (errno.ENOTEMPTY, errno.EEXIST) or getattr(e, "winerror", None) == 145:
                return False
            try:  # Windows иногда отвечает «доступ запрещён» на непустую папку
                if os.path.isdir(p) and os.listdir(p):
                    return False
            except OSError:
                pass
            raise

    def exists(self, path: str) -> bool:
        return os.path.exists(_long(path))


@dataclass
class ApplyResult:
    done: int
    failed: list[dict] = field(default_factory=list)
    removed_dirs: list[str] = field(default_factory=list)
    moved: int = 0
    moved_dirs: int = 0
    links: int = 0
    renamed: int = 0


def start_run(conn, plan: Plan) -> int:
    """Пишет весь план в журнал (все ops — pending) до какого-либо действия на диске."""
    cur = conn.execute("INSERT INTO apply_runs(started_at, status) VALUES (?, 'running')",
                       (datetime.now().isoformat(timespec="seconds"),))
    run_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO apply_ops(run_id, seq, kind, src, dst, file_id, status)"
        " VALUES (?,?,?,?,?,?,'pending')",
        [(run_id, i, op.kind, op.src, op.dst, op.file_id) for i, op in enumerate(plan.ops)])
    conn.commit()
    return run_id


def pending_run(conn) -> tuple[int, int] | None:
    """(run_id, сколько операций осталось) для незавершённого запуска."""
    r = conn.execute("SELECT id FROM apply_runs WHERE status='running' ORDER BY id DESC LIMIT 1"
                     ).fetchone()
    if r is None:
        return None
    left = conn.execute(
        "SELECT COUNT(*) FROM apply_ops WHERE run_id=? AND status IN ('pending','started')",
        (r[0],)).fetchone()[0]
    return r[0], left


def abandon_run(conn, run_id: int) -> bool:
    """Помечает незавершённый запуск брошенным: pending_run его больше не видит."""
    with conn:
        cur = conn.execute("UPDATE apply_runs SET status='abandoned' WHERE id=? AND status='running'", (run_id,))
    return cur.rowcount > 0


def _default_log_dir(conn) -> str | None:
    for r in conn.execute("PRAGMA database_list"):
        if r[1] == "main" and r[2]:
            return os.path.join(os.path.dirname(os.path.abspath(r[2])), "logs")
    return None


def execute(conn, run_id: int, fs: FsOps, on_progress: Callable[[int, int], None] | None = None,
            log_dir: str | None = None) -> ApplyResult:
    """Выполняет оставшиеся операции запуска по seq. Возобновляемо: done/failed не повторяются.

    Любое Exception в операции -> failed и продолжаем; KeyboardInterrupt/SystemExit
    пробрасываются, операция остаётся `started` (разберёмся при возобновлении).
    """
    log_dir = log_dir or _default_log_dir(conn)
    log_file = None
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        log_file = open(os.path.join(log_dir, f"apply-{run_id}.log"), "a", encoding="utf-8")

    def log(src, dst, outcome):
        if log_file:
            log_file.write(f"{src if src is not None else '<rmdir>'} -> {dst} | {outcome}\n")
            log_file.flush()

    unsorted_root = _unsorted_root(conn)
    total = conn.execute("SELECT COUNT(*) FROM apply_ops WHERE run_id=?", (run_id,)).fetchone()[0]
    processed = total - conn.execute(
        "SELECT COUNT(*) FROM apply_ops WHERE run_id=? AND status IN ('pending','started')",
        (run_id,)).fetchone()[0]
    try:
        todo = [r[0] for r in conn.execute(
            "SELECT seq FROM apply_ops"
            " WHERE run_id=? AND status IN ('pending','started') ORDER BY seq", (run_id,))]
        for seq in todo:
            # src/dst читаются заново: предыдущая операция могла переписать пути
            # оставшихся (папка легла не туда, куда планировалось, — см. _redirect_pending)
            op = conn.execute("SELECT seq, kind, src, dst, file_id, status FROM apply_ops"
                              " WHERE run_id=? AND seq=?", (run_id, seq)).fetchone()
            if op["status"] not in ("pending", "started"):
                # уже помечена failed: папка, внутри которой она действовала, не перенесена
                processed += 1
                if on_progress:
                    on_progress(processed, total)
                continue
            kind, src, dst = op["kind"], op["src"], op["dst"]
            planned_dst = dst
            was_started = op["status"] == "started"
            is_dir = False

            def finish(status, error=None, files_update=None):
                conn.execute("UPDATE apply_ops SET status=?, error=?, dst=? "
                             "WHERE run_id=? AND seq=?", (status, error, dst, run_id, seq))
                if files_update:
                    path, fid = files_update
                    _set_path_and_name(conn, fid, path)
                conn.commit()

            moved = False  # после успешного fs.move статус failed больше не пишем
            note = None
            outcome = "OK"
            try:
                if kind in ("move", "move_dir", "rename"):
                    is_dir = kind == "move_dir" or (kind == "rename" and _is_dir_row(conn, op["file_id"]))
                    if was_started and not fs.exists(src) and fs.exists(dst):
                        moved = True  # переименование успело, журнал — нет
                    else:
                        if kind == "rename":
                            # src в журнале — путь, запланированный на будущее. Если папка-предок
                            # легла не туда (unique_path при выполнении), по этому пути может
                            # лежать ЧУЖОЙ одноимённый файл. Истина — текущий путь элемента в
                            # базе (его держит _rewrite_descendants): берём его до проверок и
                            # НИКОГДА не возвращаемся к запланированному пути (нет cur на диске —
                            # «файл исчез», а не переименование того, что лежит по плану).
                            cur = _current_path(conn, op["file_id"])
                            if cur and ntpath.normcase(cur) != ntpath.normcase(src):
                                src = cur
                                dst = ntpath.join(ntpath.dirname(cur), ntpath.basename(dst))
                        if not fs.exists(src):
                            raise FileNotFoundError("файл исчез")
                        same = ntpath.normcase(src) == ntpath.normcase(dst)  # смена регистра
                        if not same and fs.exists(dst):
                            dst = unique_path(dst, fs.exists, is_dir=is_dir)
                        conn.execute("UPDATE apply_ops SET status='started', src=?, dst=? "
                                     "WHERE run_id=? AND seq=?", (src, dst, run_id, seq))
                        if is_dir and dst != planned_dst:
                            # в той же транзакции, что и started: после сбоя журнал согласован
                            _redirect_pending(conn, run_id, seq, planned_dst, dst)
                        conn.commit()
                        fs.move(src, dst)
                        moved = True
                    try:
                        # строка с путём dst устарела: наш файл теперь там
                        _delete_stale(conn, "path=? AND id IS NOT ?", (dst, op["file_id"]))
                        if is_dir:
                            _rewrite_descendants(conn, src, dst)
                        if kind == "rename":
                            _rename_rel_path(conn, op["file_id"], dst, is_dir)
                        else:
                            _detach_if_moved_out(conn, op["file_id"], dst)
                        _rebase_if_unsorted(conn, op["file_id"], dst, is_dir, unsorted_root)
                        finish("done", files_update=(dst, op["file_id"]))
                    except Exception as e:  # noqa: BLE001
                        conn.rollback()
                        note = f"перемещён, БД не обновлена: {e}"
                        finish("done", error=note)
                        outcome = f"OK ({note})"
                elif kind == "shortcut":
                    if was_started and fs.exists(dst):
                        pass  # создан до сбоя
                    else:
                        if fs.exists(dst):
                            dst = unique_path(dst, fs.exists)
                        conn.execute("UPDATE apply_ops SET status='started', dst=? "
                                     "WHERE run_id=? AND seq=?", (dst, run_id, seq))
                        conn.commit()
                        fs.ensure_dir(src)  # ярлык не должен указывать на несуществующую папку
                        fs.create_shortcut(dst, src)
                    finish("done")
                elif kind == "rmdir":
                    if fs.rmdir(dst):
                        finish("done")
                    else:
                        finish("skipped")
                        outcome = "SKIPPED"
                else:
                    raise ValueError(f"неизвестная операция: {kind}")
                log(src, dst, outcome)
            except Exception as e:  # noqa: BLE001 — по контракту любая ошибка = failed
                msg = str(e) or type(e).__name__
                conn.rollback()
                if moved:  # переименование уже случилось: failed писать нельзя
                    note = f"перемещён, БД не обновлена: {msg}"
                    finish("done", error=note)
                    log(src, dst, f"OK ({note})")
                else:
                    if is_dir:
                        # папка не переехала: по запланированному (или переписанному) пути её нет,
                        # там может быть чужая папка — операции внутри неё не выполняются
                        for s, d in _fail_pending_under(conn, run_id, seq, {planned_dst, dst}):
                            log(s, d, "ERROR: папка не перенесена")
                    finish("failed", error=msg)
                    log(src, dst, f"ERROR: {msg}")
            processed += 1
            if on_progress:
                on_progress(processed, total)
        conn.execute("UPDATE apply_runs SET status='finished' WHERE id=?", (run_id,))
        conn.commit()
    finally:
        if log_file:
            log_file.close()
    return _result(conn, run_id)


def _redirect_pending(conn, run_id: int, seq: int, old: str, new: str) -> list:
    """Папка ложится в new вместо запланированного old: оставшиеся pending-операции запуска,
    чьи src/dst равны old или лежат под ним (переносы внутрь, переименования, rmdir, ярлыки),
    переписываются на new — иначе они попали бы в чужую папку, занявшую old.
    Возвращает снимок [(seq, src, dst)] до переписывания. Без commit."""
    op, np_ = old.rstrip("\\") + "\\", new.rstrip("\\") + "\\"

    def moved(p):
        if p is None:
            return p
        if p == old.rstrip("\\"):
            return new.rstrip("\\")
        if p.startswith(op):
            return np_ + p[len(op):]
        return p

    rows = conn.execute("SELECT seq, src, dst FROM apply_ops WHERE run_id=? AND seq>?"
                        " AND status='pending'", (run_id, seq)).fetchall()
    before = []
    for r in rows:
        s, d = moved(r["src"]), moved(r["dst"])
        if (s, d) != (r["src"], r["dst"]):
            before.append((r["seq"], r["src"], r["dst"]))
            conn.execute("UPDATE apply_ops SET src=?, dst=? WHERE run_id=? AND seq=?",
                         (s, d, run_id, r["seq"]))
    return before


def _fail_pending_under(conn, run_id: int, seq: int, roots: set) -> list:
    """Помечает failed («папка не перенесена») оставшиеся pending-операции, чьи src/dst равны
    одному из roots или лежат под ним. Возвращает [(src, dst)] помеченных. Без commit."""
    keys = [r.rstrip("\\") for r in roots if r]

    def inside(p):
        return p is not None and any(p == k or p.startswith(k + "\\") for k in keys)

    rows = conn.execute("SELECT seq, src, dst FROM apply_ops WHERE run_id=? AND seq>?"
                        " AND status='pending'", (run_id, seq)).fetchall()
    hit = [r for r in rows if inside(r["src"]) or inside(r["dst"])]
    conn.executemany("UPDATE apply_ops SET status='failed', error='папка не перенесена'"
                     " WHERE run_id=? AND seq=?", [(run_id, r["seq"]) for r in hit])
    return [(r["src"], r["dst"]) for r in hit]


def _is_dir_row(conn, file_id) -> bool:
    r = conn.execute("SELECT kind FROM files WHERE id=?", (file_id,)).fetchone()
    return r is not None and r[0] == "dir"


def _current_path(conn, file_id) -> str | None:
    r = conn.execute("SELECT path FROM files WHERE id=?", (file_id,)).fetchone()
    return r[0] if r else None


def _set_path_and_name(conn, file_id, path: str) -> None:
    """После успешной операции: новый путь и имя, ext — как считает сканер, отложенное
    переименование выполнено (new_name сбрасывается). Без commit."""
    name = ntpath.basename(path)
    conn.execute("UPDATE files SET path=?, name=?, new_name=NULL,"
                 " ext=CASE WHEN kind='dir' THEN '' ELSE ? END WHERE id=?",
                 (path, name, ntpath.splitext(name)[1].lstrip(".").lower(), file_id))


def _rename_rel_path(conn, file_id, dst: str, is_dir: bool) -> None:
    """Переименование в том же каталоге: последний компонент rel_path (и префикс rel_path
    потомков папки, уже переписанных по path) — новое имя. Без commit."""
    r = conn.execute("SELECT rel_path FROM files WHERE id=?", (file_id,)).fetchone()
    if r is None or not r[0]:
        return
    old_rel = r[0].rstrip("\\")
    head = ntpath.dirname(old_rel)
    new_rel = ntpath.join(head, ntpath.basename(dst)) if head else ntpath.basename(dst)
    conn.execute("UPDATE files SET rel_path=? WHERE id=?", (new_rel, file_id))
    if is_dir:
        op_, np_ = old_rel + "\\", new_rel + "\\"
        prefix = dst.rstrip("\\") + "\\"
        conn.execute("UPDATE files SET rel_path = ? || substr(rel_path, ?)"
                     " WHERE substr(path, 1, ?) = ? AND substr(rel_path, 1, ?) = ? AND id<>?",
                     (np_, len(op_) + 1, len(prefix), prefix, len(op_), op_, file_id))


def _delete_stale(conn, cond: str, params: tuple) -> None:
    """Удаляет устаревшие строки files по условию. Живых детей удаляемых строк (они лежат
    в другом месте и сами не удаляются) сначала открепляет: иначе ON DELETE CASCADE по
    parent_id снёс бы их записи и раскладку. Без commit."""
    conn.execute(f"UPDATE files SET parent_id=NULL WHERE parent_id IN "
                 f"(SELECT id FROM files WHERE {cond}) AND id NOT IN "
                 f"(SELECT id FROM files WHERE {cond})", params + params)
    conn.execute(f"DELETE FROM files WHERE {cond}", params)


def _detach_if_moved_out(conn, file_id, dst: str) -> None:
    """Элемент перенесён вне пути своего родителя -> он больше не принадлежит дереву источника."""
    r = conn.execute("SELECT p.path FROM files f JOIN files p ON p.id=f.parent_id WHERE f.id=?",
                     (file_id,)).fetchone()
    if r is None:
        return
    pp = r[0].rstrip("\\") + "\\"
    if not ntpath.normcase(dst).startswith(ntpath.normcase(pp)):
        conn.execute("UPDATE files SET parent_id=NULL WHERE id=?", (file_id,))


def _unsorted_root(conn) -> str | None:
    """`<назначение>\\Не распределённое` из настроек (None — назначение не задано)."""
    row = conn.execute("SELECT value FROM settings WHERE key='destination'").fetchone()
    if row is None:
        return None
    try:
        dest = json.loads(row["value"])
    except ValueError:
        return None
    return ntpath.join(dest, UNSORTED_DIR) if isinstance(dest, str) and dest else None


def _rebase_if_unsorted(conn, file_id, dst: str, is_dir: bool, unsorted_root: str | None) -> None:
    """Элемент перенесён в «Не распределённое»: теперь он принадлежит этому корню дерева
    (source_root, rel_path относительно него, parent_id — запись папки-родителя, если
    известна), а потомки перенесённой папки — тоже. Иначе дерево показало бы его дважды:
    под старым источником и в «Не распределённое». Без commit."""
    if not unsorted_root or file_id is None:
        return
    root = unsorted_root.rstrip("\\")
    if not ntpath.normcase(dst).startswith(ntpath.normcase(root) + "\\"):
        return
    rel = dst[len(root) + 1:]
    parent = ntpath.dirname(dst)
    pid = None
    if ntpath.normcase(parent) != ntpath.normcase(root):
        r = conn.execute("SELECT id FROM files WHERE path=? AND id<>?", (parent, file_id)).fetchone() \
            or conn.execute("SELECT id FROM files WHERE path=? COLLATE NOCASE AND id<>?",
                            (parent, file_id)).fetchone()
        pid = r[0] if r else None
    conn.execute("UPDATE files SET source_root=?, rel_path=?, parent_id=? WHERE id=?",
                 (unsorted_root, rel, pid, file_id))
    if is_dir:
        np_ = dst.rstrip("\\") + "\\"
        conn.execute("UPDATE files SET source_root=?, rel_path=? || substr(path, ?)"
                     " WHERE substr(path, 1, ?) = ? AND id<>?",
                     (unsorted_root, rel + "\\", len(np_) + 1, len(np_), np_, file_id))


def _rewrite_descendants(conn, old: str, new: str) -> None:
    """После переноса папки: записи под old переезжают под new (parent_id/rel_path не меняются).

    Сравнение по substr (без LIKE — `%`/`_` в именах безопасны). Устаревшие строки,
    уже занимающие новые пути потомков, удаляются до обновления (как для файлов).
    Вызывается внутри транзакции операции; без commit.
    """
    op, np_ = old.rstrip("\\") + "\\", new.rstrip("\\") + "\\"
    _delete_stale(conn, "substr(path, 1, ?) = ?", (len(np_), np_))
    conn.execute("UPDATE files SET path = ? || substr(path, ?) WHERE substr(path, 1, ?) = ?",
                 (np_, len(op) + 1, len(op), op))


def _result(conn, run_id: int) -> ApplyResult:
    rows = conn.execute("SELECT kind, src, dst, status, error FROM apply_ops "
                        "WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    return ApplyResult(
        done=sum(1 for r in rows if r["status"] == "done"),
        failed=[{"src": r["src"], "dst": r["dst"], "error": r["error"]}
                for r in rows if r["status"] == "failed"],
        removed_dirs=[r["dst"] for r in rows if r["kind"] == "rmdir" and r["status"] == "done"],
        moved=sum(1 for r in rows if r["kind"] == "move" and r["status"] == "done"),
        moved_dirs=sum(1 for r in rows if r["kind"] == "move_dir" and r["status"] == "done"),
        links=sum(1 for r in rows if r["kind"] == "shortcut" and r["status"] == "done"),
        renamed=sum(1 for r in rows if r["kind"] == "rename" and r["status"] == "done"),
    )

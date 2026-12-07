"""Хранилище баз: текущая база, старые версии, бэкапы, общие настройки программы.

Раскладка (root = папка FileSorter):
    root/app.json                              {"scan_interval_min": N}
    root/bases/current.json                    {"current": "<id>"}
    root/bases/<id>/state.db                   <id> = ГГГГММДД-ЧЧММСС создания
    root/bases/<id>/backups/state-ГГГГММДД-ЧЧММСС.db
"""
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import db
from .state import DEFAULT_SETTINGS, ValidationError

KEEP_VERSIONS = 3
KEEP_STARTUP_BACKUPS = 5
DB_NAME = "state.db"
CURRENT_FILE = "current.json"
APP_FILE = "app.json"
log = logging.getLogger(__name__)

BAD_BACKUP = "Копия повреждена или создана более новой версией программы"

_ID_RE = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?$")
_BACKUP_RE = re.compile(r"^state-(\d{8}-\d{6})(?:-(\d+))?\.db$")
_STAMP = "%Y%m%d-%H%M%S"


def _stamp_iso(stamp: str) -> str | None:
    try:
        return datetime.strptime(stamp, _STAMP).isoformat()
    except ValueError:
        return None


def _ro_uri(path: str) -> str:
    return Path(os.path.abspath(path)).as_uri() + "?mode=ro"


def _connect_ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(_ro_uri(path), uri=True)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_db(src_path: str, dst_path: str, src_ro: bool = False) -> None:
    """Копия через backup API (захватывает и WAL источника)."""
    src = _connect_ro(src_path) if src_ro else sqlite3.connect(src_path)
    try:
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _write_json_atomic(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def validate_interval(v) -> None:
    """Проверка общего интервала скана (минуты, целое >= 1); ValidationError по-русски."""
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise ValidationError("Интервал сканирования должен быть целым числом минут не меньше 1")


class BaseStore:
    def __init__(self, root: str):
        self.root = root

    # ---------- пути ----------

    def bases_dir(self) -> str:
        return os.path.join(self.root, "bases")

    def _current_file(self) -> str:
        return os.path.join(self.bases_dir(), CURRENT_FILE)

    def _base_dir(self, base_id: str) -> str:
        return os.path.join(self.bases_dir(), base_id)

    def _backups_dir(self, base_id: str) -> str:
        return os.path.join(self._base_dir(base_id), "backups")

    def current_id(self) -> str:
        try:
            with open(self._current_file(), encoding="utf-8") as f:
                cid = json.load(f)["current"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise RuntimeError(f"Не удалось прочитать {self._current_file()}: {e}") from e
        if not isinstance(cid, str) or not _ID_RE.match(cid):
            raise RuntimeError(f"Неверный идентификатор базы в {self._current_file()}: {cid!r}")
        return cid

    def db_path(self, base_id: str | None = None) -> str:
        return os.path.join(self._base_dir(base_id or self.current_id()), DB_NAME)

    def _set_current(self, base_id: str) -> None:
        _write_json_atomic(self._current_file(), {"current": base_id})

    def _new_id(self) -> str:
        """Метка текущего времени; не раньше уже существующих id (монотонно —
        порядок версий не переворачивается при переводе часов)."""
        now = datetime.now().replace(microsecond=0)
        latest = None
        try:
            for name in os.listdir(self.bases_dir()):
                m = _ID_RE.match(name)
                if m:
                    t = datetime.strptime(m.group(1), _STAMP)
                    latest = t if latest is None or t > latest else latest
        except OSError:
            pass
        if latest is not None and now <= latest:
            now = latest + timedelta(seconds=1)
        stamp = now.strftime(_STAMP)
        cand, n = stamp, 2
        while os.path.exists(self._base_dir(cand)):
            cand = f"{stamp}-{n}"
            n += 1
        return cand

    def _all_ids(self) -> list[str]:
        """Папки баз (с state.db), старые первыми."""
        try:
            names = os.listdir(self.bases_dir())
        except OSError:
            return []
        out = []
        for name in names:
            m = _ID_RE.match(name)
            if m and os.path.isfile(os.path.join(self.bases_dir(), name, DB_NAME)):
                out.append(((m.group(1), int(m.group(2) or 1)), name))
        return [name for _, name in sorted(out)]

    def _version_ids(self) -> list[str]:
        """Старые версии (без текущей), новые первыми."""
        cur = self.current_id()
        return [i for i in reversed(self._all_ids()) if i != cur]

    # ---------- переезд со старой раскладки ----------

    def adopt_legacy(self) -> None:
        """Переход на раскладку bases\\. Выполняется, только пока нет current.json.

        Старый root\\state.db не перемещается и не открывается: его файлы (с -wal)
        копируются во временную папку, оттуда — backup API в новую базу, копия
        проверяется, пишется current.json, и только потом оригиналы
        переименовываются в state.db.adopted-<метка>. При сбое до записи
        current.json удаляется только созданное этим запуском, оригинал не тронут.
        """
        if os.path.exists(self._current_file()):
            return
        os.makedirs(self.bases_dir(), exist_ok=True)
        legacy = os.path.join(self.root, DB_NAME)
        if os.path.exists(legacy):
            self._set_aside_interrupted()
            self._adopt_from(legacy)
            return
        existing = self._all_ids()
        if existing:  # current.json потерян (прерванное создание) — берём новейшую базу
            self._set_current(existing[-1])
            return
        base_id = self._new_id()
        target_dir = self._base_dir(base_id)
        os.makedirs(target_dir)
        created = [os.path.join(target_dir, DB_NAME + sfx) for sfx in ("", "-wal", "-shm", "-journal")]
        try:
            db.connect(created[0]).close()
            self._set_current(base_id)
        except BaseException:
            self._remove_created(created, [target_dir])
            raise

    def _set_aside_interrupted(self) -> None:
        """Папки баз без current.json — следы прерванного переезда (оригинал ещё
        на месте). Не удаляются, а откладываются под именем, которое не
        считается базой."""
        stamp = datetime.now().strftime(_STAMP)
        for name in os.listdir(self.bases_dir()):
            if not _ID_RE.match(name) or not os.path.isdir(self._base_dir(name)):
                continue
            target, n = self._base_dir(f"{name}.interrupted-{stamp}"), 2
            while os.path.exists(target):
                target = self._base_dir(f"{name}.interrupted-{stamp}-{n}")
                n += 1
            try:
                os.replace(self._base_dir(name), target)
            except OSError as e:
                raise RuntimeError(
                    f"Не удалось отложить папку прерванного переноса {self._base_dir(name)}: {e}. "
                    "Закройте другие копии программы."
                ) from e

    @staticmethod
    def _remove_created(files: list[str], dirs: list[str]) -> None:
        """Удаляет только перечисленные файлы и пустые папки (созданные этим запуском)."""
        for f in files:
            try:
                os.remove(f)
            except FileNotFoundError:
                pass
            except OSError as e:
                log.warning("Не удалось удалить %s: %s", f, e)
        for d in dirs:
            try:
                os.rmdir(d)
            except OSError:
                pass

    def _adopt_from(self, legacy: str) -> None:
        base_id = self._new_id()
        target_dir = self._base_dir(base_id)
        staging = os.path.join(target_dir, ".adopt")
        new_db = os.path.join(target_dir, DB_NAME)
        staged_db = os.path.join(staging, DB_NAME)
        created = [new_db + sfx for sfx in ("", "-wal", "-shm", "-journal")]
        created += [staged_db + sfx for sfx in ("", "-wal", "-shm", "-journal")]
        dirs = [staging, target_dir]
        try:
            os.makedirs(staging)
            # 1. копия: сырые файлы во временную папку (оригинал не открываем), затем backup API
            shutil.copy2(legacy, staged_db)
            if os.path.exists(legacy + "-wal"):
                shutil.copy2(legacy + "-wal", staged_db + "-wal")
            src = sqlite3.connect(staged_db)
            try:
                want = self._row_counts(src)
                dst = sqlite3.connect(new_db)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            for f in sorted(glob.glob(glob.escape(legacy) + ".bak-v*")):
                dst_bak = os.path.join(target_dir, os.path.basename(f))
                created.append(dst_bak)
                shutil.copy2(f, dst_bak)
            self._remove_created([staged_db + sfx for sfx in ("", "-wal", "-shm", "-journal")], [staging])
            # 2. проверка копии
            self._verify_copy(new_db, want)
            # 3. копия становится текущей базой
            self._set_current(base_id)
        except BaseException as e:
            self._remove_created(created, dirs)
            if isinstance(e, Exception):
                raise RuntimeError(
                    f"Не удалось перенести базу {legacy} в {target_dir}: {e}. "
                    "Старая база не изменена. Закройте другие копии программы и запустите снова."
                ) from e
            raise
        # 4. оригиналы — в сторону; сбой не страшен: current.json уже указывает на копию
        stamp = datetime.now().strftime(_STAMP)
        for sfx in ("", "-wal", "-shm"):
            f = legacy + sfx
            if not os.path.exists(f):
                continue
            try:
                os.replace(f, f"{legacy}.adopted-{stamp}{sfx}")
            except OSError as e:
                log.warning("Не удалось переименовать %s после переноса: %s", f, e)

    @staticmethod
    def _row_counts(conn: sqlite3.Connection) -> tuple[int, int]:
        return (
            conn.execute("SELECT COUNT(*) FROM files").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0],
        )

    @staticmethod
    def _verify_copy(path: str, want: tuple[int, int]) -> None:
        c = _connect_ro(path)
        try:
            row = c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
            if row is None:
                raise RuntimeError("в копии нет версии схемы")
            json.loads(row[0])
            got = BaseStore._row_counts(c)
        finally:
            c.close()
        if got != want:
            raise RuntimeError(f"копия не совпадает с оригиналом (файлов/групп {got} вместо {want})")

    # ---------- бэкапы ----------

    def _backups(self, base_id: str) -> list[tuple[str, str]]:
        """[(имя, ISO-время)] бэкапов базы, новые первыми."""
        try:
            names = os.listdir(self._backups_dir(base_id))
        except OSError:
            return []
        found = []
        for name in names:
            m = _BACKUP_RE.match(name)
            if m:
                found.append(((m.group(1), int(m.group(2) or 1)), name, m.group(1)))
        found.sort(reverse=True)
        return [(name, _stamp_iso(stamp)) for _, name, stamp in found]

    def _make_backup(self, base_id: str) -> str:
        bdir = self._backups_dir(base_id)
        os.makedirs(bdir, exist_ok=True)
        stamp = datetime.now().strftime(_STAMP)
        # номер — больше всех уже бывших в эту секунду: имя, освобождённое ротацией,
        # не переиспользуется (иначе новая копия считалась бы самой старой)
        used = [int(m.group(2) or 1) for m in map(_BACKUP_RE.match, os.listdir(bdir))
                if m and m.group(1) == stamp]
        n = max(used) + 1 if used else 1
        target = os.path.join(bdir, f"state-{stamp}.db" if n == 1 else f"state-{stamp}-{n}.db")
        while os.path.exists(target):
            n += 1
            target = os.path.join(bdir, f"state-{stamp}-{n}.db")
        try:
            _copy_db(self.db_path(base_id), target)
        except BaseException:
            try:  # частичная копия бесполезна
                os.remove(target)
            except OSError:
                pass
            raise
        return target

    def _prune_backups(self, base_id: str) -> None:
        for name, _ in self._backups(base_id)[KEEP_STARTUP_BACKUPS:]:
            try:
                os.remove(os.path.join(self._backups_dir(base_id), name))
            except OSError:
                pass

    def startup_backup(self) -> str | None:
        base_id = self.current_id()
        if not os.path.exists(self.db_path(base_id)):
            return None
        prev = self._backups(base_id)
        target = self._make_backup(base_id)
        if prev:
            newest = os.path.join(self._backups_dir(base_id), prev[0][0])
            try:
                same = _sha256(newest) == _sha256(target)
            except OSError:
                same = False
            if same:
                os.remove(target)
                return None
        self._prune_backups(base_id)
        return target

    def backup_now(self, base_id: str, prune: bool = True) -> str:
        """prune=False — без ротации (копия перед откатом: иначе ротация могла бы
        удалить ту самую копию, на которую откатываемся); тогда потом prune_backups()."""
        target = self._make_backup(base_id)
        if prune:
            self._prune_backups(base_id)
        return target

    def prune_backups(self, base_id: str) -> None:
        self._prune_backups(base_id)

    def _backup_path(self, file: str) -> str:
        if not isinstance(file, str) or not _BACKUP_RE.match(file):
            raise ValidationError("Копия не найдена")
        path = os.path.join(self._backups_dir(self.current_id()), file)
        if not os.path.isfile(path):
            raise ValidationError("Копия не найдена")
        return path

    def check_backup(self, file: str) -> None:
        path = self._backup_path(file)
        try:
            c = _connect_ro(path)
            try:
                if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValidationError(BAD_BACKUP)
                row = c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
            finally:
                c.close()
            ver = json.loads(row[0]) if row else None
        except (sqlite3.Error, ValueError, TypeError) as e:
            raise ValidationError(BAD_BACKUP) from e
        if (
            not isinstance(ver, int)
            or isinstance(ver, bool)
            or ver > db.SCHEMA_VERSION
            or any(v not in db.MIGRATIONS for v in range(ver, db.SCHEMA_VERSION))
        ):
            raise ValidationError(BAD_BACKUP)

    def restore(self, file: str, dest_conn_path: str) -> None:
        """Копирует бэкап в файл текущей базы. Соединения с ней должны быть закрыты."""
        self.check_backup(file)
        _copy_db(self._backup_path(file), dest_conn_path, src_ro=True)

    # ---------- список ----------

    def _counts(self, base_id: str) -> dict:
        try:
            c = _connect_ro(self.db_path(base_id))
            try:
                groups = c.execute("SELECT COUNT(*) FROM groups WHERE kind='user'").fetchone()[0]
                placed = c.execute(
                    "SELECT COUNT(*) FROM files WHERE group_id IS NOT NULL OR (x IS NOT NULL AND y IS NOT NULL)"
                ).fetchone()[0]
                items = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            finally:
                c.close()
        except sqlite3.Error:
            groups = placed = items = None
        return {"groups": groups, "placed": placed, "items": items}

    def _entry(self, base_id: str) -> dict:
        m = _ID_RE.match(base_id)
        return {"id": base_id, "created": _stamp_iso(m.group(1)) if m else None, **self._counts(base_id)}

    def listing(self) -> dict:
        cur_id = self.current_id()
        cur = self._entry(cur_id)
        cur["backups"] = [{"file": name, "at": at} for name, at in self._backups(cur_id)]
        return {"current": cur, "versions": [self._entry(i) for i in self._version_ids()]}

    # ---------- сброс и переключение ----------

    def new_base(self) -> str:
        base_id = self._new_id()
        target_dir = self._base_dir(base_id)
        os.makedirs(target_dir)
        try:
            db.connect(os.path.join(target_dir, DB_NAME)).close()
            self._set_current(base_id)
        except BaseException:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise
        for old in self._version_ids()[KEEP_VERSIONS:]:
            shutil.rmtree(self._base_dir(old), ignore_errors=True)
        return base_id

    def switch(self, base_id: str) -> None:
        if base_id not in self._version_ids():
            raise ValidationError("Версия базы не найдена")
        self._set_current(base_id)

    # ---------- общие настройки программы ----------

    def _app_file(self) -> str:
        return os.path.join(self.root, APP_FILE)

    def app_settings(self) -> dict:
        try:
            with open(self._app_file(), encoding="utf-8") as f:
                data = json.load(f)
            v = data["scan_interval_min"]
            validate_interval(v)
            return {"scan_interval_min": v}
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            pass
        v = DEFAULT_SETTINGS["scan_interval_min"]
        try:  # первое чтение — значение из текущей базы
            c = _connect_ro(self.db_path())
            try:
                row = c.execute("SELECT value FROM settings WHERE key='scan_interval_min'").fetchone()
            finally:
                c.close()
            if row:
                stored = json.loads(row[0])
                validate_interval(stored)
                v = stored
        except (sqlite3.Error, ValueError, TypeError, RuntimeError, ValidationError):
            pass
        out = {"scan_interval_min": v}
        _write_json_atomic(self._app_file(), out)
        return out

    def set_app_settings(self, **kw) -> dict:
        for k, v in kw.items():
            if k != "scan_interval_min":
                raise ValidationError(f"Неизвестная настройка: {k}")
            validate_interval(v)
        out = {**self.app_settings(), **kw}
        _write_json_atomic(self._app_file(), out)
        return out

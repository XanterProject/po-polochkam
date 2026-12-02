"""Подключение к SQLite и схема БД."""
import json
import os
import glob
import re
import sqlite3
from datetime import datetime
from typing import Callable

SCHEMA_VERSION = 3
KEEP_BACKUPS = 3


class DbVersionError(RuntimeError):
    """База не подходит этой версии программы и не может быть обновлена."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL            -- JSON
);

CREATE TABLE IF NOT EXISTS groups (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
    name      TEXT NOT NULL,
    kind      TEXT NOT NULL DEFAULT 'user' CHECK (kind IN ('user', 'trash')),
    x         REAL NOT NULL DEFAULT 0,
    y         REAL NOT NULL DEFAULT 0,
    color     TEXT,
    collapsed INTEGER,              -- NULL = авто, 0/1
    w         REAL,                 -- NULL = по умолчанию (минимум 220)
    h         REAL                  -- NULL = авто (минимум 120)
);

CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT NOT NULL UNIQUE,
    source_root TEXT NOT NULL,
    rel_path    TEXT NOT NULL,
    name        TEXT NOT NULL,
    ext         TEXT NOT NULL DEFAULT '',
    size        INTEGER NOT NULL DEFAULT 0,
    mtime_ns    INTEGER NOT NULL DEFAULT 0,
    group_id    INTEGER REFERENCES groups(id) ON DELETE SET NULL,
    kind        TEXT NOT NULL DEFAULT 'file' CHECK (kind IN ('file', 'dir')),
    parent_id   INTEGER REFERENCES files(id) ON DELETE CASCADE,
    loaded      INTEGER NOT NULL DEFAULT 0,
    x           REAL,
    y           REAL,
    new_name    TEXT,
    converted_group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_files_group ON files(group_id);
CREATE INDEX IF NOT EXISTS idx_files_parent ON files(parent_id);

CREATE TABLE IF NOT EXISTS tags (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS group_tags (
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, tag_id)
);

CREATE TABLE IF NOT EXISTS file_tags (
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (file_id, tag_id)
);

CREATE TABLE IF NOT EXISTS links (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    target_group_id    INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    container_group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS apply_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    status     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS apply_ops (
    run_id  INTEGER NOT NULL REFERENCES apply_runs(id) ON DELETE CASCADE,
    seq     INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    src     TEXT,
    dst     TEXT,
    file_id INTEGER,
    status  TEXT NOT NULL DEFAULT 'pending',
    error   TEXT,
    PRIMARY KEY (run_id, seq)
);
"""


def _stored_version(path: str):
    """schema_version существующего файла БД или None, если файл — не БД,
    в нём нет таблицы settings или ключа. Прочие ошибки SQLite (блокировка,
    ввод-вывод) пробрасываются: это не признак старой базы."""
    c = None
    try:
        c = sqlite3.connect(path)
        row = c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
        return json.loads(row[0]) if row else None
    except sqlite3.DatabaseError as e:
        msg = str(e).lower()
        if "no such table" in msg or "not a database" in msg:
            return None
        raise
    except ValueError:
        return None
    finally:
        if c is not None:
            c.close()


def _backup_old(path: str) -> None:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = f"{path}.old-{stamp}"
    n = 2
    while os.path.exists(target):
        target = f"{path}.old-{stamp}-{n}"
        n += 1
    # сначала -wal/-shm, основной файл последним; при сбое откат
    pairs = [(path + sfx, target + sfx) for sfx in ("-wal", "-shm") if os.path.exists(path + sfx)]
    pairs.append((path, target))
    done = []
    try:
        for src, dst in pairs:
            os.replace(src, dst)
            done.append((src, dst))
    except OSError as e:
        for src, dst in reversed(done):
            try:
                os.replace(dst, src)
            except OSError:
                pass
        raise RuntimeError(
            f"Не удалось отложить старую базу {path}: {e}. Закройте другие копии программы."
        ) from e


def _migrate_2_to_3(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE files ADD COLUMN new_name TEXT")
    conn.execute("ALTER TABLE files ADD COLUMN converted_group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL")


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {2: _migrate_2_to_3}


def _make_backup(path: str, version: int) -> str:
    """Копия базы через backup API (захватывает и WAL)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = f"{path}.bak-v{version}-"
    target = prefix + stamp
    n = 2
    while os.path.exists(target):
        target = f"{prefix}{stamp}-{n}"
        n += 1
    try:
        _copy_db(path, target)
    except (sqlite3.Error, OSError) as e:
        try:  # частичная копия бесполезна и вводит в заблуждение
            os.remove(target)
        except OSError:
            pass
        raise DbVersionError(
            f"Не удалось сделать копию базы {path} перед обновлением: {e}. База не изменена."
        ) from e
    return target


def _copy_db(path: str, target: str) -> None:
    src = sqlite3.connect(path)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


_BAK_RE = re.compile(r"\.bak-v\d+-(\d{8}-\d{6})(?:-(\d+))?$")


def _prune_backups(path: str, version: int) -> None:
    """Хранит KEEP_BACKUPS самых новых копий всех версий схемы — по метке времени в имени
    (не по имени целиком: v2-… и v3-… сортировались бы по номеру версии)."""
    stamped = []
    for f in glob.glob(glob.escape(f"{path}.bak-v") + "*-*"):
        m = _BAK_RE.search(f[len(path):])
        if m:
            stamped.append(((m.group(1), int(m.group(2) or 1)), f))
    baks = [f for _, f in sorted(stamped)]
    for old in baks[:-KEEP_BACKUPS]:
        try:
            os.remove(old)
        except OSError:
            pass


def _migrate(path: str, version: int) -> None:
    if version > SCHEMA_VERSION:
        raise DbVersionError(
            f"База {path} создана более новой версией программы (схема v{version}). Обновите программу."
        )
    if any(v not in MIGRATIONS for v in range(version, SCHEMA_VERSION)):
        raise DbVersionError(
            f"База {path} слишком старая (схема v{version}) — перенести её нельзя. "
            "Переименуйте файл, чтобы начать с чистой базы."
        )
    bak = _make_backup(path, version)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        for v in range(version, SCHEMA_VERSION):
            conn.execute("BEGIN")
            try:
                MIGRATIONS[v](conn)
                conn.execute(
                    "UPDATE settings SET value=? WHERE key='schema_version'", (json.dumps(v + 1),)
                )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    except Exception as e:
        raise DbVersionError(f"Не удалось обновить базу {path}: {e}. Копия: {bak}") from e
    finally:
        conn.close()
    _prune_backups(path, version)


def connect(path: str) -> sqlite3.Connection:
    """Открывает БД (создаёт файл и схему при необходимости).

    Известные старые версии схемы мигрируются на месте (с копией
    `<имя>.bak-v<N>-ГГГГММДД-ЧЧММСС`, хранится три последних). Более новая или
    неизвестная версия — DbVersionError. Файл, который не БД или без
    schema_version, переименовывается в `<имя>.old-ГГГГММДД-ЧЧММСС`.
    Соединение разрешено использовать из разных потоков
    (check_same_thread=False); синхронизация — забота вызывающего кода.
    """
    if os.path.exists(path) and os.path.getsize(path) > 0:
        ver = _stored_version(path)
        if ver is None or not isinstance(ver, int):
            _backup_old(path)
        elif ver != SCHEMA_VERSION:
            _migrate(path, ver)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO settings(key, value) VALUES ('schema_version', ?)", (json.dumps(SCHEMA_VERSION),)
    )
    conn.commit()
    return conn

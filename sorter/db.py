"""Подключение к SQLite и схема БД."""
import json
import os
import sqlite3
from datetime import datetime

SCHEMA_VERSION = 2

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
    y           REAL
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
    """schema_version существующего файла БД или None (нет таблицы/ключа/не БД)."""
    try:
        c = sqlite3.connect(path)
        try:
            row = c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
        finally:
            c.close()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def _backup_old(path: str) -> None:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = f"{path}.old-{stamp}"
    n = 2
    while os.path.exists(target):
        target = f"{path}.old-{stamp}-{n}"
        n += 1
    os.replace(path, target)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, target + suffix)


def connect(path: str) -> sqlite3.Connection:
    """Открывает БД (создаёт файл и схему при необходимости).

    БД другой версии схемы не мигрируется: файл переименовывается в
    `<имя>.old-ГГГГММДД-ЧЧММСС`, создаётся новый.
    Соединение разрешено использовать из разных потоков
    (check_same_thread=False); синхронизация — забота вызывающего кода.
    """
    if os.path.exists(path) and os.path.getsize(path) > 0 and _stored_version(path) != SCHEMA_VERSION:
        _backup_old(path)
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

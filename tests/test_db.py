import glob
import json
import os
import sqlite3

import pytest

from sorter import db


# схема v2 = текущая SCHEMA без двух новых колонок files
def _v2_sql() -> str:
    s = db.SCHEMA
    a = s.index("    y           REAL,\n    new_name")
    b = s.index("\n);", a)
    return s[:a] + "    y           REAL" + s[b:]


def make_db(path, version=2):
    c = sqlite3.connect(path)
    c.executescript(_v2_sql())
    c.execute("INSERT INTO settings(key, value) VALUES ('schema_version', ?)", (json.dumps(version),))
    c.execute("INSERT INTO groups(id, name) VALUES (1, 'G')")
    c.execute("INSERT INTO tags(id, name) VALUES (1, 'T')")
    for i, n in ((1, "a.txt"), (2, "b.txt")):
        c.execute(
            "INSERT INTO files(id, path, source_root, rel_path, name, group_id) VALUES (?, ?, 'r', ?, ?, 1)",
            (i, f"/r/{n}", n, n),
        )
    c.execute("INSERT INTO file_tags(file_id, tag_id) VALUES (1, 1)")
    c.commit()
    c.close()


def version_of(path):
    c = sqlite3.connect(path)
    try:
        return json.loads(c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0])
    finally:
        c.close()


def cols(path):
    c = sqlite3.connect(path)
    try:
        return {r[1] for r in c.execute("PRAGMA table_info(files)")}
    finally:
        c.close()


def counts(path):
    c = sqlite3.connect(path)
    try:
        return [
            c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("groups", "tags", "files", "file_tags")
        ]
    finally:
        c.close()


@pytest.fixture
def p(tmp_path):
    return str(tmp_path / "state.db")


def test_migrates_v2_in_place(p):
    make_db(p)
    ino = os.stat(p).st_ino
    conn = db.connect(p)
    assert version_of(p) == 3
    assert counts(p) == [1, 1, 2, 1]
    rows = conn.execute("SELECT new_name, converted_group_id, group_id FROM files").fetchall()
    assert all(r["new_name"] is None and r["converted_group_id"] is None and r["group_id"] == 1 for r in rows)
    conn.close()
    assert os.stat(p).st_ino == ino  # тот же файл, не пересоздан
    assert not glob.glob(p + ".old-*")


def test_backup_before_migration(p):
    make_db(p)
    db.connect(p).close()
    baks = glob.glob(p + ".bak-v2-*")
    assert len(baks) == 1
    assert version_of(baks[0]) == 2
    assert counts(baks[0]) == [1, 1, 2, 1]
    assert "new_name" not in cols(baks[0])


def test_keeps_three_backups(p):
    make_db(p)
    old = [f"{p}.bak-v2-2020010{i}-000000" for i in range(1, 5)]
    for o in old:
        open(o, "wb").write(b"x")
    db.connect(p).close()
    left = sorted(glob.glob(p + ".bak-v2-*"))
    assert len(left) == 3
    assert old[0] not in left and old[1] not in left


def test_prunes_backups_across_versions_by_timestamp(p):
    make_db(p)
    names = {
        "v2a": f"{p}.bak-v2-20200101-000000",
        "v3a": f"{p}.bak-v3-20200102-000000",
        "v2b": f"{p}.bak-v2-20200103-000000",
        "v3b": f"{p}.bak-v3-20200104-000000",
    }
    for o in names.values():
        open(o, "wb").write(b"x")
    db.connect(p).close()
    left = set(glob.glob(p + ".bak-v*-*"))
    assert len(left) == 3
    assert names["v2b"] in left and names["v3b"] in left  # плюс новая v2 от этой миграции
    assert names["v2a"] not in left and names["v3a"] not in left


def test_backup_failure_refuses_migration(p, tmp_path, monkeypatch):
    make_db(p)
    before = open(p, "rb").read()

    def failing_copy(src, target):
        open(target, "wb").write(b"partial")
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(db, "_copy_db", failing_copy)
    with pytest.raises(db.DbVersionError) as ei:
        db.connect(p)
    msg = str(ei.value)
    assert "Не удалось сделать копию базы" in msg and "disk full" in msg and "База не изменена" in msg
    assert open(p, "rb").read() == before
    assert version_of(p) == 2
    assert sorted(os.listdir(tmp_path)) == ["state.db"]  # частичная копия удалена


@pytest.mark.parametrize("ver", [99, 1])
def test_unsupported_version_refused(p, tmp_path, ver):
    make_db(p, version=ver)
    before = open(p, "rb").read()
    with pytest.raises(db.DbVersionError) as ei:
        db.connect(p)
    assert p in str(ei.value)
    assert open(p, "rb").read() == before
    assert sorted(os.listdir(tmp_path)) == ["state.db"]


def test_not_a_db_set_aside(p):
    with open(p, "wb") as f:
        f.write(b"garbage" * 100)
    conn = db.connect(p)
    assert version_of(p) == 3
    conn.close()
    assert len(glob.glob(p + ".old-*")) == 1


def test_failed_migration_rolls_back(p, monkeypatch):
    make_db(p)

    def bad(conn):
        conn.execute("ALTER TABLE files ADD COLUMN new_name TEXT")
        raise ValueError("boom")

    monkeypatch.setitem(db.MIGRATIONS, 2, bad)
    with pytest.raises(db.DbVersionError) as ei:
        db.connect(p)
    assert "boom" in str(ei.value)
    assert version_of(p) == 2
    assert "new_name" not in cols(p)

import json
import os
import shutil
import sqlite3

import pytest

from sorter import bases as bases_mod
from sorter import db
from sorter.bases import BaseStore
from sorter.state import DEFAULT_SETTINGS, State, ValidationError


def _fill(conn, groups=1, files=0, placed=0, trash=False):
    """groups пользовательских групп, files элементов, из них placed — в первой группе."""
    st = State(conn)
    gids = [st.create_group(f"G{i}")["id"] for i in range(groups)]
    if trash:
        conn.execute("INSERT INTO groups(name, kind) VALUES ('!УДАЛЕНИЕ!', 'trash')")
    for i in range(files):
        conn.execute(
            "INSERT INTO files(path, source_root, rel_path, name, group_id) VALUES (?, 'r', ?, ?, ?)",
            (f"/r/f{i}", f"f{i}", f"f{i}", gids[0] if i < placed else None),
        )
    conn.commit()


def _open(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def _store(tmp_path):
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    return s


def _bump(store, name):
    c = db.connect(store.db_path())
    try:
        State(c).create_group(name)
    finally:
        c.close()


def test_adopt_legacy_moves_db_with_wal(tmp_path):
    legacy_src = tmp_path / "live"
    legacy_src.mkdir()
    live = str(legacy_src / "state.db")
    c = db.connect(live)
    c.execute("PRAGMA wal_autocheckpoint = 0")
    _fill(c, groups=2, files=3, placed=1)
    root = tmp_path / "FileSorter"
    root.mkdir()
    # снимок «упавшей» программы: данные ещё в WAL
    for sfx in ("", "-wal", "-shm"):
        shutil.copyfile(live + sfx, str(root / ("state.db" + sfx)))
    c.close()
    assert os.path.getsize(root / "state.db-wal") > 0
    (root / "state.db.bak-v2-20261201-101010").write_bytes(b"bak")
    (root / "state.db.old-20261101-101010").write_bytes(b"old")

    s = BaseStore(str(root))
    s.adopt_legacy()

    cid = s.current_id()
    base_dir = root / "bases" / cid
    assert s.db_path() == str(base_dir / "state.db")
    assert s.bases_dir() == str(root / "bases")
    assert not (root / "state.db").exists()
    assert not (root / "state.db-wal").exists()
    assert not (root / "state.db-shm").exists()
    assert not (root / "state.db.bak-v2-20261201-101010").exists()
    assert (base_dir / "state.db.bak-v2-20261201-101010").read_bytes() == b"bak"
    assert (root / "state.db.old-20261101-101010").exists()  # не трогаем
    assert json.loads((root / "bases" / "current.json").read_text("utf-8")) == {"current": cid}
    c = db.connect(s.db_path())
    try:
        assert c.execute("SELECT COUNT(*) FROM groups WHERE kind='user'").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 3
    finally:
        c.close()
    # повторный вызов ничего не меняет
    s2 = BaseStore(str(root))
    s2.adopt_legacy()
    assert s2.current_id() == cid


def test_adopt_legacy_rolls_back_on_failure(tmp_path, monkeypatch):
    root = tmp_path
    c = db.connect(str(root / "state.db"))
    _fill(c, groups=1)
    c.close()
    (root / "state.db.bak-v2-20261201-101010").write_bytes(b"bak")
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("busy")
        return real(src, dst)

    monkeypatch.setattr(bases_mod.os, "replace", flaky)
    with pytest.raises(RuntimeError):
        BaseStore(str(root)).adopt_legacy()
    monkeypatch.setattr(bases_mod.os, "replace", real)
    assert (root / "state.db").exists()
    assert (root / "state.db.bak-v2-20261201-101010").exists()
    assert not (root / "bases" / "current.json").exists()


def test_adopt_creates_empty_when_nothing(tmp_path):
    s = _store(tmp_path)
    assert os.path.exists(s.db_path())
    assert os.path.dirname(s.db_path()) == os.path.join(str(tmp_path), "bases", s.current_id())
    c = _open(s.db_path())
    try:
        assert c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0] == str(
            db.SCHEMA_VERSION
        )
        assert c.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 0
    finally:
        c.close()
    assert s.listing()["versions"] == []


def test_startup_backup_and_keep_five(tmp_path):
    s = _store(tmp_path)
    made = []
    for i in range(6):
        _bump(s, f"N{i}")
        b = s.startup_backup()
        assert b is not None and os.path.exists(b)
        made.append(b)
    bdir = os.path.join(os.path.dirname(s.db_path()), "backups")
    files = sorted(os.listdir(bdir))
    assert len(files) == 5
    assert os.path.basename(made[0]) not in files
    assert os.path.basename(made[-1]) in files
    assert all(f.startswith("state-") and f.endswith(".db") for f in files)
    # новейший бэкап содержит последнее изменение
    c = _open(made[-1])
    try:
        assert c.execute("SELECT COUNT(*) FROM groups WHERE name='N5'").fetchone()[0] == 1
    finally:
        c.close()
    listing = s.listing()["current"]["backups"]
    assert [b["file"] for b in listing] == [os.path.basename(p) for p in reversed(made[1:])]


def test_startup_backup_skips_unchanged(tmp_path):
    s = _store(tmp_path)
    _bump(s, "A")
    first = s.startup_backup()
    assert first is not None
    assert s.startup_backup() is None
    c = db.connect(s.db_path())  # открытие без изменений
    c.close()
    assert s.startup_backup() is None
    bdir = os.path.dirname(first)
    assert os.listdir(bdir) == [os.path.basename(first)]
    _bump(s, "B")
    assert s.startup_backup() is not None
    # backup_now — без проверки совпадения
    forced = s.backup_now(s.current_id())
    assert os.path.exists(forced)
    assert len(os.listdir(bdir)) == 3


def test_new_base_rotates_three_versions(tmp_path):
    s = _store(tmp_path)
    first = s.current_id()
    _bump(s, "A")
    s.startup_backup()
    ids = [first]
    for _ in range(4):
        ids.append(s.new_base())
    assert s.current_id() == ids[-1]
    versions = [v["id"] for v in s.listing()["versions"]]
    assert versions == [ids[3], ids[2], ids[1]]  # новые сверху
    assert not os.path.exists(os.path.join(s.bases_dir(), first))  # вместе с бэкапами
    assert len(set(ids)) == 5


def test_new_base_is_empty(tmp_path):
    s = _store(tmp_path)
    c = db.connect(s.db_path())
    st = State(c)
    _fill(c, groups=2, files=2, placed=1)
    st.set_settings(sources=["C:\\src"], destination="D:\\dst")
    c.execute("INSERT INTO tags(name) VALUES ('t')")
    c.commit()
    c.close()
    old = s.current_id()
    new = s.new_base()
    assert new != old and s.current_id() == new
    c = db.connect(s.db_path())
    try:
        assert c.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0
        cfg = State(c).get_settings()
        assert cfg["sources"] == [] and cfg["destination"] is None
    finally:
        c.close()
    assert [v["id"] for v in s.listing()["versions"]] == [old]


def test_switch_swaps(tmp_path):
    s = _store(tmp_path)
    a = s.current_id()
    _bump(s, "OnlyInA")
    b = s.new_base()
    s.switch(a)
    assert s.current_id() == a
    assert [v["id"] for v in s.listing()["versions"]] == [b]
    c = _open(s.db_path())
    try:
        assert c.execute("SELECT COUNT(*) FROM groups WHERE name='OnlyInA'").fetchone()[0] == 1
    finally:
        c.close()
    # сохраняется между экземплярами
    assert BaseStore(str(tmp_path)).current_id() == a


def test_switch_unknown_id_rejected(tmp_path):
    s = _store(tmp_path)
    a = s.current_id()
    for bad in ("nope", a, "..", "../x"):
        with pytest.raises(ValidationError):
            s.switch(bad)
    assert s.current_id() == a


def test_check_backup_rejects_newer_and_garbage(tmp_path):
    s = _store(tmp_path)
    _bump(s, "A")
    good = os.path.basename(s.startup_backup())
    s.check_backup(good)  # годная копия — без ошибок
    bdir = os.path.join(os.path.dirname(s.db_path()), "backups")
    with open(os.path.join(bdir, "state-20200101-000000.db"), "wb") as f:
        f.write(b"this is not sqlite" * 100)
    newer = os.path.join(bdir, "state-20200101-000001.db")
    c = sqlite3.connect(newer)
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT INTO settings VALUES ('schema_version', ?)", (json.dumps(db.SCHEMA_VERSION + 1),))
    c.commit()
    c.close()
    nover = os.path.join(bdir, "state-20200101-000002.db")
    c = sqlite3.connect(nover)
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c.commit()
    c.close()
    for name in ("state-20200101-000000.db", "state-20200101-000001.db", "state-20200101-000002.db"):
        with pytest.raises(ValidationError) as e:
            s.check_backup(name)
        assert e.value.message == "Копия повреждена или создана более новой версией программы"
    for bad in ("missing.db", "..\\state.db", "../state.db"):
        with pytest.raises(ValidationError):
            s.check_backup(bad)


def test_restore_copies_content(tmp_path):
    s = _store(tmp_path)
    _bump(s, "Before")
    bak = os.path.basename(s.startup_backup())
    _bump(s, "After")
    s.restore(bak, s.db_path())
    c = db.connect(s.db_path())
    try:
        names = {r[0] for r in c.execute("SELECT name FROM groups WHERE kind='user'")}
    finally:
        c.close()
    assert names == {"Before"}


def test_listing_counts(tmp_path):
    s = _store(tmp_path)
    c = db.connect(s.db_path())
    _fill(c, groups=3, files=5, placed=2, trash=True)
    c.execute("UPDATE files SET x=1, y=2 WHERE path='/r/f4'")  # в пустоте
    c.execute("UPDATE files SET x=1 WHERE path='/r/f3'")  # только x — не считается
    c.commit()
    c.close()
    s.startup_backup()
    old = s.current_id()
    s.new_base()
    out = s.listing()
    cur = out["current"]
    assert cur["id"] == s.current_id()
    assert (cur["groups"], cur["placed"], cur["items"]) == (0, 0, 0)
    assert cur["backups"] == []
    assert cur["created"].startswith(cur["id"][:4] + "-")
    (v,) = out["versions"]
    assert v["id"] == old
    assert (v["groups"], v["placed"], v["items"]) == (3, 3, 5)
    assert "backups" not in v
    s.switch(old)
    cur = s.listing()["current"]
    assert len(cur["backups"]) == 1
    b = cur["backups"][0]
    assert set(b) == {"file", "at"} and b["at"][:4].isdigit() and "T" in b["at"]


def test_current_json_atomic(tmp_path, monkeypatch):
    s = _store(tmp_path)
    before = s.current_id()
    cj = os.path.join(s.bases_dir(), "current.json")
    raw = open(cj, encoding="utf-8").read()

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(bases_mod.os, "replace", boom)
    with pytest.raises(OSError):
        s.new_base()
    monkeypatch.undo()
    assert open(cj, encoding="utf-8").read() == raw
    s2 = BaseStore(str(tmp_path))
    assert s2.current_id() == before
    assert os.path.exists(s2.db_path())
    assert [f for f in os.listdir(s.bases_dir()) if f.endswith(".tmp")] == []
    assert s2.listing()["versions"] == []


def test_app_settings_interval_global(tmp_path):
    s = _store(tmp_path)
    c = db.connect(s.db_path())
    State(c).set_settings(scan_interval_min=25)
    c.close()
    assert s.app_settings() == {"scan_interval_min": 25}  # первое чтение — из текущей базы
    assert json.loads((tmp_path / "app.json").read_text("utf-8")) == {"scan_interval_min": 25}
    s.new_base()
    assert s.app_settings()["scan_interval_min"] == 25  # смена базы не меняет интервал
    assert s.set_app_settings(scan_interval_min=3) == {"scan_interval_min": 3}
    assert BaseStore(str(tmp_path)).app_settings() == {"scan_interval_min": 3}
    for bad in ({"scan_interval_min": 0}, {"scan_interval_min": "5"}, {"scan_interval_min": True}, {"theme": "x"}):
        with pytest.raises(ValidationError):
            s.set_app_settings(**bad)
    # без app.json и без значения в базе — дефолт state.py
    other = tmp_path / "other"
    other.mkdir()
    s3 = _store(other)
    assert s3.app_settings() == {"scan_interval_min": DEFAULT_SETTINGS["scan_interval_min"]}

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
    orig = {sfx: (root / ("state.db" + sfx)).read_bytes() for sfx in ("", "-wal")}

    s = BaseStore(str(root))
    s.adopt_legacy()

    cid = s.current_id()
    base_dir = root / "bases" / cid
    assert s.db_path() == str(base_dir / "state.db")
    assert s.bases_dir() == str(root / "bases")
    assert not (root / "state.db").exists()
    assert not (root / "state.db-wal").exists()
    assert not (root / "state.db-shm").exists()
    assert (root / "state.db.bak-v2-20261201-101010").exists()  # копии-оригиналы могут остаться
    adopted = sorted(f for f in os.listdir(root) if ".adopted-" in f)
    assert len(adopted) == 3
    (stamp,) = {f.split(".adopted-")[1].replace("-wal", "").replace("-shm", "") for f in adopted}
    for sfx in ("", "-wal"):  # оригиналы не открывались и не менялись
        assert (root / f"state.db.adopted-{stamp}{sfx}").read_bytes() == orig[sfx]
    assert not os.path.exists(os.path.join(s.bases_dir(), cid, ".adopt"))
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


def _legacy(root, wal=False):
    """root/state.db с данными; wal=True — часть данных только в -wal."""
    src_dir = root / "_live"
    src_dir.mkdir()
    live = str(src_dir / "state.db")
    c = db.connect(live)
    c.execute("PRAGMA wal_autocheckpoint = 0")
    _fill(c, groups=2, files=3, placed=1)
    if wal:
        for sfx in ("", "-wal", "-shm"):
            shutil.copyfile(live + sfx, str(root / ("state.db" + sfx)))
        c.close()
    else:
        c.close()
        shutil.copyfile(live, str(root / "state.db"))
    shutil.rmtree(src_dir)
    (root / "state.db.bak-v2-20261201-101010").write_bytes(b"bak")
    return {f: (root / f).read_bytes() for f in os.listdir(root)}


def _ids(root):
    d = root / "bases"
    return sorted(n for n in os.listdir(d) if n != "current.json") if d.exists() else []


def test_adopt_copy_failure_leaves_original(tmp_path, monkeypatch):
    before = _legacy(tmp_path, wal=True)
    real = shutil.copy2
    calls = {"n": 0}

    def flaky(src, dst, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # основной файл скопирован, -wal — сбой
            raise OSError("busy")
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(bases_mod.shutil, "copy2", flaky)
    with pytest.raises(RuntimeError) as e:
        BaseStore(str(tmp_path)).adopt_legacy()
    assert "не изменена" in str(e.value)
    assert {f: (tmp_path / f).read_bytes() for f in os.listdir(tmp_path) if f != "bases"} == before
    assert not (tmp_path / "bases" / "current.json").exists()
    assert _ids(tmp_path) == []


def test_adopt_verify_failure_leaves_original(tmp_path, monkeypatch):
    before = _legacy(tmp_path, wal=True)

    def bad(path, want):
        raise RuntimeError("mismatch")

    monkeypatch.setattr(BaseStore, "_verify_copy", staticmethod(bad))
    with pytest.raises(RuntimeError):
        BaseStore(str(tmp_path)).adopt_legacy()
    assert {f: (tmp_path / f).read_bytes() for f in os.listdir(tmp_path) if f != "bases"} == before
    assert not (tmp_path / "bases" / "current.json").exists()
    assert _ids(tmp_path) == []


def test_adopt_redone_after_interrupt(tmp_path):
    _legacy(tmp_path)
    stale = tmp_path / "bases" / "20200101-000000"
    stale.mkdir(parents=True)
    (stale / "state.db").write_bytes(b"partial")
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    assert s.current_id() != "20200101-000000"
    assert s.listing()["versions"] == []
    assert (s.listing()["current"]["groups"], s.listing()["current"]["items"]) == (2, 3)
    # след прерванного переноса не удалён, а отложен
    (aside,) = [n for n in _ids(tmp_path) if ".interrupted-" in n]
    assert (tmp_path / "bases" / aside / "state.db").read_bytes() == b"partial"


def test_adopt_lost_current_json_picks_newest_base(tmp_path):
    s = _store(tmp_path)
    cid = s.current_id()
    os.remove(os.path.join(s.bases_dir(), "current.json"))
    s2 = BaseStore(str(tmp_path))
    s2.adopt_legacy()
    assert s2.current_id() == cid
    assert _ids(tmp_path) == [cid]


def test_adopt_rename_failure_still_works(tmp_path, monkeypatch):
    _legacy(tmp_path)
    real = os.replace

    def no_rename(src, dst):
        if ".adopted-" in str(dst):
            raise OSError("locked")
        return real(src, dst)

    monkeypatch.setattr(bases_mod.os, "replace", no_rename)
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    monkeypatch.undo()
    cid = s.current_id()
    assert (tmp_path / "state.db").exists()  # оригинал остался на месте
    assert (s.listing()["current"]["groups"], s.listing()["current"]["items"]) == (2, 3)
    s2 = BaseStore(str(tmp_path))
    s2.adopt_legacy()  # current.json есть — повторного переезда нет
    assert s2.current_id() == cid
    assert _ids(tmp_path) == [cid]


def test_ids_monotonic_after_clock_change(tmp_path):
    s = _store(tmp_path)
    future = os.path.join(s.bases_dir(), "29991231-235958")
    os.mkdir(future)
    assert s.new_base() == "29991231-235959"
    assert s.new_base() == "30000101-000000"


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
        s.rotate_versions()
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
    with pytest.raises((OSError, RuntimeError)):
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
    assert s.app_settings() == {"scan_interval_min": 25}  # без app.json — из текущей базы, в памяти
    assert not (tmp_path / "app.json").exists()
    s.seed_app_settings()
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


def test_backup_name_not_reused_after_prune(tmp_path):
    """Имя, освобождённое ротацией в ту же секунду, не переиспользуется:
    новая копия должна быть новейшей, а не самой старой (и сразу удалённой)."""
    store = BaseStore(str(tmp_path))
    store.adopt_legacy()
    cur = store.current_id()
    made = [os.path.basename(store.backup_now(cur)) for _ in range(7)]
    names = [b["file"] for b in store.listing()["current"]["backups"]]
    assert len(names) == 5
    assert names[0] == made[-1]  # последняя созданная — новейшая и на месте
    newest = store.backup_now(cur, prune=False)
    assert store.listing()["current"]["backups"][0]["file"] == os.path.basename(newest)
    assert len(store.listing()["current"]["backups"]) == 6
    store.prune_backups(cur)
    assert len(store.listing()["current"]["backups"]) == 5


def test_rotation_keeps_base_that_was_current_before_reset(tmp_path):
    """A (самая старая, усыновлённая) -> сброс x3 -> переключились на A -> сброс: A жива."""
    s = _store(tmp_path)
    a = s.current_id()
    for _ in range(3):
        s.new_base()
    s.rotate_versions()
    s.switch(a)
    e = s.new_base()
    s.rotate_versions()
    assert os.path.exists(s.db_path(a))
    assert s.current_id() == e
    assert a in [v["id"] for v in s.listing()["versions"]]
    assert len(s.listing()["versions"]) == 3


def test_adopted_survives_reset_switch_reset(tmp_path):
    _legacy(tmp_path)
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    adopted = s.current_id()
    for _ in range(3):
        s.new_base()
        s.rotate_versions()
    s.switch(adopted)
    s.new_base()
    s.rotate_versions()
    assert os.path.exists(s.db_path(adopted))


def test_rotation_only_in_rotate_versions(tmp_path, monkeypatch):
    """Сброс сам ничего не удаляет; неудавшийся сброс не теряет старейшую версию."""
    s = _store(tmp_path)
    first = s.current_id()
    for _ in range(4):
        s.new_base()
    assert len(s._all_ids()) == 5  # 4 версии + текущая, ротации ещё не было
    real = db.connect
    calls = {"n": 0}

    def flaky(path):
        calls["n"] += 1
        raise sqlite3.OperationalError("boom")

    monkeypatch.setattr(db, "connect", flaky)
    with pytest.raises(sqlite3.OperationalError):
        s.new_base()
    monkeypatch.setattr(db, "connect", real)
    assert os.path.exists(s.db_path(first))
    assert len(s._all_ids()) == 5
    s.rotate_versions()
    assert not os.path.exists(os.path.join(s.bases_dir(), first))


def test_backup_has_no_wal_and_prune_removes_sidecars(tmp_path):
    s = _store(tmp_path)
    cur = s.current_id()
    _bump(s, "X")
    target = s.backup_now(cur)
    bdir = os.path.dirname(target)
    assert c_mode(target) == "delete"
    assert [f for f in os.listdir(bdir) if f.endswith(("-wal", "-shm"))] == []
    # осиротевшие боковые файлы удаляются вместе с копией
    for _ in range(6):
        t = s.backup_now(cur, prune=False)
        for sfx in ("-wal", "-shm"):
            open(t + sfx, "wb").close()
    s.prune_backups(cur)
    left = os.listdir(bdir)
    dbs = [f for f in left if f.endswith(".db")]
    assert len(dbs) == 5
    for f in left:
        if f.endswith(("-wal", "-shm")):
            assert f.rsplit("-", 1)[0] in dbs


def c_mode(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        c.close()


def test_store_lock_blocks_second_holder(tmp_path):
    pytest.importorskip("msvcrt")
    with bases_mod.store_lock(str(tmp_path)):
        with pytest.raises(RuntimeError, match="уже запускается"):
            with bases_mod.store_lock(str(tmp_path), timeout=0.2, interval=0.05):
                pass
    with bases_mod.store_lock(str(tmp_path), timeout=0.2):  # после освобождения — берётся
        pass


def test_prepare_store_takes_lock(tmp_path):
    from sorter import main as main_mod
    pytest.importorskip("msvcrt")
    with bases_mod.store_lock(str(tmp_path)):
        orig = bases_mod.store_lock
        main_mod.store_lock = lambda root: orig(root, timeout=0.2, interval=0.05)
        try:
            with pytest.raises(RuntimeError, match="уже запускается"):
                main_mod.prepare_store(str(tmp_path))
        finally:
            main_mod.store_lock = orig


def test_current_without_state_db_falls_back_to_newest(tmp_path):
    s = _store(tmp_path)
    older = s.current_id()
    newer = s.new_base()
    s.new_base()
    cur = s.current_id()
    os.remove(s.db_path(cur))
    s2 = BaseStore(str(tmp_path))
    s2.adopt_legacy()
    assert s2.current_id() == newer
    assert older in s2._all_ids()


@pytest.mark.parametrize("content", [b"", b"this is not a database at all" * 10, None])
def test_unreadable_legacy_goes_to_new_empty_base(tmp_path, content):
    legacy = tmp_path / "state.db"
    if content is None:  # валидная SQLite без settings
        c = sqlite3.connect(legacy)
        c.execute("CREATE TABLE x(a)")
        c.commit()
        c.close()
        content = legacy.read_bytes()
    else:
        legacy.write_bytes(content)
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    c = db.connect(s.db_path())
    try:
        assert c.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    finally:
        c.close()
    kept = [f for f in os.listdir(tmp_path) if f.startswith("state.db.unreadable-")]
    assert len(kept) == 1 and (tmp_path / kept[0]).read_bytes() == content


def test_unreadable_legacy_rename_failure_ok(tmp_path, monkeypatch):
    legacy = tmp_path / "state.db"
    legacy.write_bytes(b"garbage garbage garbage")
    real = os.replace

    def bad(a, b, *x, **k):
        if str(a).endswith("state.db"):
            raise PermissionError("busy")
        return real(a, b, *x, **k)

    monkeypatch.setattr(os, "replace", bad)
    s = BaseStore(str(tmp_path))
    s.adopt_legacy()
    assert legacy.read_bytes() == b"garbage garbage garbage"
    assert os.path.exists(s.db_path())


def test_app_settings_read_does_not_write(tmp_path, monkeypatch):
    s = _store(tmp_path)

    def boom(*a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(bases_mod, "_write_json_atomic", boom)
    assert s.app_settings() == {"scan_interval_min": DEFAULT_SETTINGS["scan_interval_min"]}
    (tmp_path / "app.json").write_text("{broken", "utf-8")
    assert s.app_settings()["scan_interval_min"] == DEFAULT_SETTINGS["scan_interval_min"]
    assert (tmp_path / "app.json").read_text("utf-8") == "{broken"


def _fail_retired_write(monkeypatch):
    real = bases_mod._write_json_atomic

    def fake(path, data):
        if os.path.basename(path) == bases_mod.RETIRED_FILE:
            raise OSError("диск недоступен")
        return real(path, data)

    monkeypatch.setattr(bases_mod, "_write_json_atomic", fake)


def test_new_base_aborts_when_retired_mark_fails(tmp_path, monkeypatch):
    """Без метки ухода прежняя база могла бы удалиться ротацией раньше времени: сброс прерывается."""
    store = BaseStore(str(tmp_path))
    store.adopt_legacy()
    old = store.current_id()
    before = set(os.listdir(store.bases_dir()))
    _fail_retired_write(monkeypatch)
    with pytest.raises(RuntimeError):
        store.new_base()
    assert store.current_id() == old
    assert set(os.listdir(store.bases_dir())) == before


def test_switch_aborts_when_retired_mark_fails(tmp_path, monkeypatch):
    store = BaseStore(str(tmp_path))
    store.adopt_legacy()
    first = store.current_id()
    store.new_base()
    second = store.current_id()
    _fail_retired_write(monkeypatch)
    with pytest.raises(RuntimeError):
        store.switch(first)
    assert store.current_id() == second

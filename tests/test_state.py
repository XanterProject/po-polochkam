import json
import re

import pytest

from sorter import db
from sorter.state import State, ValidationError


def file_by_id(snap, fid):
    return next(f for f in snap["files"] if f["id"] == fid)


def group_by_id(snap, gid):
    return next(g for g in snap["groups"] if g["id"] == gid)


def test_trash_group_exists_once(state):
    g = [g for g in state.snapshot()["groups"] if g["kind"] == "trash"]
    assert len(g) == 1 and g[0]["name"] == "!УДАЛЕНИЕ!"


def test_trash_group_not_duplicated_on_reopen(tmp_path):
    path = str(tmp_path / "x.db")
    c = db.connect(path)
    State(c)
    c.close()
    c = db.connect(path)
    s = State(c)
    assert len([g for g in s.snapshot()["groups"] if g["kind"] == "trash"]) == 1
    c.close()


def test_group_name_validation(state):
    for bad in ["a/b", "x:", 'q"', "end.", "end ", "", "CON", "nul", "COM1", "a|b", "a?", "a*", "a<b", "a>b", "a\\b"]:
        with pytest.raises(ValidationError):
            state.create_group(bad)
    state.create_group("Документы")
    with pytest.raises(ValidationError):
        state.create_group("документы")  # дубль соседа, без учёта регистра


def test_validation_error_has_russian_message(state):
    with pytest.raises(ValidationError) as e:
        state.create_group("a/b")
    assert e.value.message and any("а" <= ch.lower() <= "я" for ch in e.value.message)


def test_same_name_allowed_under_different_parents(state):
    a = state.create_group("A")
    b = state.create_group("B")
    state.create_group("Sub", parent_id=a["id"])
    state.create_group("Sub", parent_id=b["id"])


def test_rename_validates_and_allows_same_name(state):
    a = state.create_group("A")
    state.create_group("B")
    assert state.update_group(a["id"], name="A")["name"] == "A"
    with pytest.raises(ValidationError):
        state.update_group(a["id"], name="b")
    assert state.update_group(a["id"], name="C")["name"] == "C"


def test_update_group_fields(state):
    a = state.create_group("A")
    g = state.update_group(a["id"], x=5.5, y=-2, color="#ff0000", collapsed=True)
    assert (g["x"], g["y"], g["color"], g["collapsed"]) == (5.5, -2, "#ff0000", True)
    assert state.update_group(a["id"], collapsed=None)["collapsed"] is None


def test_trash_is_protected(state):
    t = state.trash_group_id()
    for call in (lambda: state.update_group(t, name="x"), lambda: state.disband_group(t),
                 lambda: state.create_group("sub", parent_id=t)):
        with pytest.raises(ValidationError):
            call()


def test_trash_rejects_tags_and_links(state):
    t = state.trash_group_id()
    a = state.create_group("A")
    tag = state.create_tag("т")
    with pytest.raises(ValidationError):
        state.attach_tag(tag["id"], "group", [t])
    with pytest.raises(ValidationError):
        state.create_link(t, a["id"])
    with pytest.raises(ValidationError):
        state.create_link(a["id"], t)


def test_trash_name_reserved_for_siblings(state):
    with pytest.raises(ValidationError):
        state.create_group("!удаление!")


def test_disband_moves_into_parent(state, add_file):
    p = state.create_group("P"); c = state.create_group("C", parent_id=p["id"]); cc = state.create_group("CC", parent_id=c["id"])
    f = add_file("a.txt"); state.assign_files([f], c["id"])
    state.disband_group(c["id"])
    snap = state.snapshot()
    assert file_by_id(snap, f)["group_id"] == p["id"]
    assert group_by_id(snap, cc["id"])["parent_id"] == p["id"]
    assert all(g["id"] != c["id"] for g in snap["groups"])


def test_disband_top_level_unsorts(state, add_file):
    g = state.create_group("G"); f = add_file("a.txt"); state.assign_files([f], g["id"])
    state.disband_group(g["id"])
    assert file_by_id(state.snapshot(), f)["group_id"] is None


def test_disband_top_level_children_become_top_level(state):
    g = state.create_group("G"); c = state.create_group("C", parent_id=g["id"])
    state.disband_group(g["id"])
    assert group_by_id(state.snapshot(), c["id"])["parent_id"] is None


def test_disband_removes_links(state):
    a = state.create_group("A"); b = state.create_group("B"); state.create_link(a["id"], b["id"])
    state.disband_group(a["id"])
    assert state.snapshot()["links"] == []


def test_disband_removes_links_into_it(state):
    a = state.create_group("A"); b = state.create_group("B"); state.create_link(a["id"], b["id"])
    state.disband_group(b["id"])
    assert state.snapshot()["links"] == []


def test_disband_returns_patch(state, add_file):
    p = state.create_group("P"); c = state.create_group("C", parent_id=p["id"]); cc = state.create_group("CC", parent_id=c["id"])
    other = state.create_group("O")
    f = add_file("a.txt"); state.assign_files([f], c["id"])
    link = state.create_link(other["id"], c["id"])
    patch = state.disband_group(c["id"])
    assert [g["id"] for g in patch["upsert"]["groups"]] == [cc["id"]]
    assert patch["upsert"]["groups"][0]["parent_id"] == p["id"]
    assert [x["id"] for x in patch["upsert"]["files"]] == [f]
    assert patch["upsert"]["files"][0]["group_id"] == p["id"]
    assert patch["remove"] == {"groups": [c["id"]], "links": [link["id"]]}


def test_disband_name_conflict_rejected(state):
    p = state.create_group("P")
    state.create_group("X", parent_id=p["id"])
    c = state.create_group("C", parent_id=p["id"])
    state.create_group("x", parent_id=c["id"])
    with pytest.raises(ValidationError):
        state.disband_group(c["id"])
    assert any(g["id"] == c["id"] for g in state.snapshot()["groups"])


def test_group_path(state):
    a = state.create_group("Документы"); b = state.create_group("Лицензия", parent_id=a["id"])
    assert state.group_path(b["id"]) == ["Документы", "Лицензия"]


def test_update_group_parent_cycle_rejected(state):
    a = state.create_group("A"); b = state.create_group("B", parent_id=a["id"])
    with pytest.raises(ValidationError):
        state.update_group(a["id"], parent_id=b["id"])
    assert state.update_group(b["id"], parent_id=None)["parent_id"] is None


def test_assign_files(state, add_file):
    g = state.create_group("G"); f1 = add_file("a.txt"); f2 = add_file("b.txt")
    out = state.assign_files([f1, f2], g["id"])
    assert [f["id"] for f in out] == [f1, f2] and all(f["group_id"] == g["id"] for f in out)
    out = state.assign_files([f1], None)
    assert out[0]["group_id"] is None
    t = state.trash_group_id()
    assert state.assign_files([f2], t)[0]["group_id"] == t
    with pytest.raises(ValidationError):
        state.assign_files([f1], 99999)


def test_file_entity_shape(state, add_file):
    f = add_file("Report.PDF", rel="sub\\Report.PDF", size=7, mtime_ns=9)
    d = file_by_id(state.snapshot(), f)
    assert set(d) == {"id", "path", "source_root", "rel_path", "name", "ext", "size", "mtime_ns", "group_id",
                    "kind", "parent_id", "loaded", "x", "y", "new_name", "converted_group_id", "tags"}
    assert d["size"] == 7 and d["mtime_ns"] == 9 and d["tags"] == [] and d["group_id"] is None


def test_group_entity_shape(state):
    g = state.create_group("G", x=1.5, y=2.5)
    assert g == {"id": g["id"], "parent_id": None, "name": "G", "kind": "user",
                 "x": 1.5, "y": 2.5, "w": None, "h": None, "color": None, "collapsed": None, "tags": []}


def test_tags_attach_and_state_persists(tmp_path):
    path = str(tmp_path / "p.db")
    c = db.connect(path)
    s = State(c)
    g = s.create_group("G")
    c.execute("INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns) VALUES ('p','r','a','a','',1,1)")
    c.commit()
    fid = c.execute("SELECT id FROM files").fetchone()["id"]
    tag = s.create_tag("Важное")
    s.attach_tag(tag["id"], "group", [g["id"]])
    s.attach_tag(tag["id"], "file", [fid])
    s.attach_tag(tag["id"], "file", [fid])  # идемпотентно
    c.close()

    c = db.connect(path)
    snap = State(c).snapshot()
    assert snap["tags"] == [{"id": tag["id"], "name": "Важное"}]
    assert group_by_id(snap, g["id"])["tags"] == [tag["id"]]
    assert file_by_id(snap, fid)["tags"] == [tag["id"]]
    c.close()


def test_tag_detach_update_delete(state, add_file):
    g = state.create_group("G"); f = add_file("a.txt")
    t = state.create_tag("T")
    state.attach_tag(t["id"], "group", [g["id"]]); state.attach_tag(t["id"], "file", [f])
    state.detach_tag(t["id"], "file", [f])
    snap = state.snapshot()
    assert file_by_id(snap, f)["tags"] == [] and group_by_id(snap, g["id"])["tags"] == [t["id"]]
    assert state.update_tag(t["id"], "Новый") == {"id": t["id"], "name": "Новый"}
    state.delete_tag(t["id"])
    snap = state.snapshot()
    assert snap["tags"] == [] and group_by_id(snap, g["id"])["tags"] == []


def test_tag_names_unique_nocase_and_nonempty(state):
    state.create_tag("Тег")
    with pytest.raises(ValidationError):
        state.create_tag("тег")
    with pytest.raises(ValidationError):
        state.create_tag("  ")
    with pytest.raises(ValidationError):
        state.attach_tag(1, "bogus", [1])


def test_links(state):
    a = state.create_group("A"); b = state.create_group("B"); c = state.create_group("C")
    l = state.create_link(a["id"], b["id"])
    assert l == {"id": l["id"], "target_group_id": a["id"], "container_group_id": b["id"]}
    assert state.move_link(l["id"], c["id"])["container_group_id"] == c["id"]
    with pytest.raises(ValidationError):
        state.create_link(a["id"], a["id"])
    state.delete_link(l["id"])
    assert state.snapshot()["links"] == []


def test_settings_defaults(state):
    s = state.get_settings()
    assert s["scan_interval_min"] == 10 and s["theme"] == "dark" and s["sources"] == [] and s["destination"] is None
    assert s["camera"] == {"x": 0, "y": 0, "zoom": 1}


def test_settings_set_and_persist(state):
    out = state.set_settings(sources=["\\\\srv\\share"], theme="light", camera={"x": 1, "y": 2, "zoom": 0.5})
    assert out["theme"] == "light" and out["sources"] == ["\\\\srv\\share"]
    assert state.snapshot()["settings"] == state.get_settings() == out
    with pytest.raises(ValidationError):
        state.set_settings(theme="pink")
    with pytest.raises(ValidationError):
        state.set_settings(bogus=1)
    with pytest.raises(ValidationError):
        state.set_settings(scan_interval_min=0)


# ---------- финальное ревью: служебные имена верхнего уровня ----------


@pytest.mark.parametrize("name", ["Не распределённое", "не распределённое", "НЕ РАСПРЕДЕЛЁННОЕ",
                                  "!удаление!"])
def test_reserved_top_level_names(state, name):
    with pytest.raises(ValidationError, match="зарезервировано"):
        state.create_group(name)
    g = state.create_group("Обычная")
    with pytest.raises(ValidationError, match="зарезервировано"):
        state.update_group(g["id"], name=name)
    # во вложенных группах такие имена допустимы
    sub = state.create_group(name, parent_id=g["id"])
    assert sub["name"] == name
    # подгруппу с таким именем нельзя вынести наверх
    with pytest.raises(ValidationError, match="зарезервировано"):
        state.update_group(sub["id"], parent_id=None)
    # и расформирование родителя не выносит её наверх
    with pytest.raises(ValidationError, match="зарезервировано"):
        state.disband_group(g["id"])


# ---------- итерация 2: схема элементов ----------

def _add_item(conn, name, kind="file", parent_id=None, root=r"C:\src", rel=None):
    rel = rel or name
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, kind, parent_id) VALUES (?,?,?,?,?,?)",
        (root + "\\" + rel, root, rel, name, kind, parent_id),
    )
    conn.commit()
    return cur.lastrowid


def test_schema_version_mismatch_backs_up_old_db(tmp_path):
    import sqlite3
    path = tmp_path / "state.db"
    old = sqlite3.connect(str(path))
    old.execute("CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT)")
    old.execute("INSERT INTO files(path) VALUES ('old')")
    old.commit()
    old.close()
    c = db.connect(str(path))
    try:
        backups = [p for p in tmp_path.iterdir() if p.name.startswith("state.db.old-")]
        assert len(backups) == 1
        assert re.fullmatch(r"state\.db\.old-\d{8}-\d{6}", backups[0].name)
        old_conn = sqlite3.connect(str(backups[0]))
        assert old_conn.execute("SELECT path FROM files").fetchone()[0] == "old"
        old_conn.close()
        assert c.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert json.loads(c.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0]) == db.SCHEMA_VERSION
    finally:
        c.close()
    # повторное открытие не создаёт новых копий
    c = db.connect(str(path))
    c.close()
    assert len([p for p in tmp_path.iterdir() if p.name.startswith("state.db.old-")]) == 1


def test_assign_to_void_sets_xy_and_group_clears_it(state, add_file):
    a, b = add_file("a.txt"), add_file("b.txt")
    out = state.assign_files([a, b], None, x=100.0, y=50.0)
    by = {f["id"]: f for f in out}
    assert (by[a]["x"], by[a]["y"]) == (100.0, 50.0)
    assert (by[b]["x"], by[b]["y"]) == (100.0, 74.0)
    g = state.create_group("G")
    out = state.assign_files([a], g["id"])
    assert out[0]["group_id"] == g["id"] and out[0]["x"] is None and out[0]["y"] is None
    out = state.assign_files([b], None)
    assert out[0]["group_id"] is None and out[0]["x"] is None and out[0]["y"] is None


def test_group_width_min(state):
    g = state.create_group("G")
    assert g["w"] is None and g["h"] is None
    assert state.update_group(g["id"], w=220)["w"] == 220
    assert state.update_group(g["id"], w=400.5)["w"] == 400.5
    with pytest.raises(ValidationError):
        state.update_group(g["id"], w=219)
    assert state.update_group(g["id"], h=120)["h"] == 120
    with pytest.raises(ValidationError):
        state.update_group(g["id"], h=119)
    assert state.update_group(g["id"], w=None)["w"] is None


def test_dir_item_cascade_deletes_children(conn, state):
    d = _add_item(conn, "d", kind="dir")
    c1 = _add_item(conn, "c1.txt", parent_id=d, rel=r"d\c1.txt")
    other = _add_item(conn, "o.txt")
    conn.execute("DELETE FROM files WHERE id=?", (d,))
    conn.commit()
    ids = {f["id"] for f in state.file_dicts()}
    assert ids == {other}
    assert c1 not in ids


def test_children_by_parent(conn, state):
    d = _add_item(conn, "d", kind="dir")
    c1 = _add_item(conn, "c1.txt", parent_id=d, rel=r"d\c1.txt")
    top = _add_item(conn, "t.txt")
    foreign = _add_item(conn, "f.txt", root=r"C:\other")
    assert {f["id"] for f in state.children(None, r"C:\src")} == {d, top}
    assert {f["id"] for f in state.children(None, None)} == {d, top, foreign}
    assert [f["id"] for f in state.children(d, None)] == [c1]
    f = state.children(d, r"C:\src")[0]
    assert f["kind"] == "file" and f["parent_id"] == d and f["loaded"] is False
    assert f["x"] is None and f["tags"] == []
    assert state.file_dicts([d])[0]["kind"] == "dir"


def test_transient_sqlite_error_does_not_back_up(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "state.db"
    db.connect(str(path)).close()

    def locked(p):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "_stored_version", locked)
    with pytest.raises(sqlite3.OperationalError):
        db.connect(str(path))
    assert not [p for p in tmp_path.iterdir() if ".old-" in p.name]


def test_stored_version_reraises_other_errors(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "state.db"
    db.connect(str(path)).close()

    class Boom:
        def execute(self, *a):
            raise sqlite3.OperationalError("database is locked")

        def close(self):
            pass

    monkeypatch.setattr(db.sqlite3, "connect", lambda *a, **k: Boom())
    with pytest.raises(sqlite3.OperationalError):
        db._stored_version(str(path))
    (tmp_path / "junk.db").write_bytes(b"not a database at all" * 50)
    monkeypatch.undo()
    assert db._stored_version(str(tmp_path / "junk.db")) is None


def test_backup_failure_rolls_back_and_raises(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "state.db"
    c = sqlite3.connect(str(path)); c.execute("CREATE TABLE t(a)"); c.commit(); c.close()
    (tmp_path / "state.db-wal").write_bytes(b"w")
    (tmp_path / "state.db-shm").write_bytes(b"s")
    real = db.os.replace
    calls = []

    def flaky(src, dst):
        calls.append(src)
        if src.endswith("-shm"):
            raise PermissionError("занято")
        return real(src, dst)

    monkeypatch.setattr(db.os, "replace", flaky)
    with pytest.raises(RuntimeError, match="Не удалось отложить старую базу"):
        db._backup_old(str(path))
    monkeypatch.undo()
    assert (tmp_path / "state.db").exists()
    assert (tmp_path / "state.db-wal").read_bytes() == b"w"
    assert (tmp_path / "state.db-shm").read_bytes() == b"s"
    assert not [p for p in tmp_path.iterdir() if ".old-" in p.name]
    assert calls[0].endswith("-wal") and str(path) not in calls  # основной файл не тронут


def test_backup_moves_main_file_last(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "state.db"
    c = sqlite3.connect(str(path)); c.execute("CREATE TABLE t(a)"); c.commit(); c.close()
    (tmp_path / "state.db-wal").write_bytes(b"w")
    order = []
    real = db.os.replace
    monkeypatch.setattr(db.os, "replace", lambda s, d: (order.append(s), real(s, d))[1])
    db._backup_old(str(path))
    assert order[-1] == str(path) and order[0].endswith("-wal")


def test_assign_files_rejects_bad_coordinates(state, add_file):
    f = add_file("a.txt")
    for x, y in [(1, None), (None, 1), ("a", 1), (float("nan"), 1), (1, float("inf")), (True, 1)]:
        with pytest.raises(ValidationError):
            state.assign_files([f], None, x=x, y=y)


def test_group_size_rejects_nan_inf(state):
    g = state.create_group("G")
    for dim in ("w", "h"):
        for bad in (float("nan"), float("inf")):
            with pytest.raises(ValidationError):
                state.update_group(g["id"], **{dim: bad})


def test_schema_version_not_exposed(state):
    assert "schema_version" not in state.snapshot()["settings"]
    assert "schema_version" not in state.get_settings()


def test_file_dicts_with_more_ids_than_sqlite_variables(conn, state):
    """Раскрытие папки на 33 тыс. элементов: патч запрашивает их все сразу — запрос
    режется на части (лимит переменных SQLite — 32766)."""
    n = 33000
    conn.executemany("INSERT INTO files(path, source_root, rel_path, name) VALUES (?,?,?,?)",
                     [(rf"C:\s\f{i}", r"C:\s", f"f{i}", f"f{i}") for i in range(n)])
    conn.commit()
    ids = [r[0] for r in conn.execute("SELECT id FROM files ORDER BY id DESC")]
    got = state.file_dicts(ids)
    assert [f["id"] for f in got] == ids



# ---------- переименование и «Преобразовать» (итерация 3) ----------

def _mk_item(conn, name, parent_id=None, kind="file", loaded=0, group_id=None, x=None, y=None):
    root = "C:\\src"
    rel = name
    if parent_id is not None:
        rel = conn.execute("SELECT rel_path FROM files WHERE id=?", (parent_id,)).fetchone()[0] + "\\" + name
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, kind, parent_id, loaded, group_id, x, y)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (root + "\\" + rel, root, rel, name, "", 0, 1, kind, parent_id, loaded, group_id, x, y),
    )
    conn.commit()
    return cur.lastrowid


def _mk_dir(conn, name, **kw):
    kw.setdefault("loaded", 1)
    return _mk_item(conn, name, kind="dir", **kw)


def test_rename_sets_new_name(state, add_file):
    f = add_file("a.txt")
    d = state.rename_item(f, "b.txt")
    assert d["new_name"] == "b.txt" and d["name"] == "a.txt" and d["id"] == f


def test_rename_back_clears(state, add_file):
    f = add_file("a.txt")
    state.rename_item(f, "b.txt")
    assert state.rename_item(f, "a.txt")["new_name"] is None


@pytest.mark.parametrize("bad", ["", "a/b", "x.", "x ", "con.txt", "Lpt9", "a" * 256])
def test_rename_rejects(state, add_file, bad):
    f = add_file("a.txt")
    with pytest.raises(ValidationError) as e:
        state.rename_item(f, bad)
    assert any("а" <= ch.lower() <= "я" for ch in e.value.message)


@pytest.mark.parametrize("bad", ["a\x00b", "a\tb.txt", "line\nbreak", "x\x1f"])
def test_rename_rejects_control_characters(state, add_file, bad):
    f = add_file("a.txt")
    with pytest.raises(ValidationError) as e:
        state.rename_item(f, bad)
    assert "управляющ" in e.value.message


def test_rename_missing_item(state):
    with pytest.raises(ValidationError):
        state.rename_item(999, "x")


def test_convert_basic(conn, state):
    g = state.create_group("G")
    d = _mk_dir(conn, "Папка", group_id=g["id"])
    kids = [_mk_item(conn, "f1.txt", d), _mk_item(conn, "f2.txt", d), _mk_item(conn, "sub", d, kind="dir")]
    patch = state.convert_item(d, "#ff0000")
    ng = next(x for x in patch["upsert"]["groups"] if x["name"] == "Папка")
    assert ng["parent_id"] == g["id"] and ng["color"] == "#ff0000" and ng["x"] == 0 and ng["y"] == 0
    files = {f["id"]: f for f in patch["upsert"]["files"]}
    assert all(files[k]["group_id"] == ng["id"] for k in kids)
    assert files[d]["group_id"] is None and files[d]["x"] is None and files[d]["y"] is None
    assert files[d]["converted_group_id"] == ng["id"]


def test_convert_from_void_uses_xy(conn, state):
    d = _mk_dir(conn, "V", x=120.0, y=45.0)
    patch = state.convert_item(d)
    ng = next(x for x in patch["upsert"]["groups"] if x["name"] == "V")
    assert ng["parent_id"] is None and ng["x"] == 120.0 and ng["y"] == 45.0 and ng["color"] is None


def test_convert_keeps_placed_children(conn, state):
    h = state.create_group("H")
    d = _mk_dir(conn, "D", x=1.0, y=2.0)
    in_h = _mk_item(conn, "a", d, group_id=h["id"])
    in_void = _mk_item(conn, "b", d, x=5.0, y=6.0)
    free = _mk_item(conn, "c", d)
    patch = state.convert_item(d)
    ng = next(x for x in patch["upsert"]["groups"] if x["name"] == "D")
    got = {r["id"]: (r["group_id"], r["x"], r["y"]) for r in conn.execute("SELECT id, group_id, x, y FROM files")}
    assert got[in_h][0] == h["id"]
    assert got[in_void] == (None, 5.0, 6.0)
    assert got[free][0] == ng["id"]
    assert {f["id"] for f in patch["upsert"]["files"]} == {d, free}


def test_convert_copies_tags(conn, state):
    t = state.create_tag("T")
    d = _mk_dir(conn, "D", x=1.0, y=2.0)
    state.attach_tag(t["id"], "file", [d])
    patch = state.convert_item(d)
    ng = next(x for x in patch["upsert"]["groups"] if x["name"] == "D")
    assert ng["tags"] == [t["id"]]


def test_convert_name_conflict(conn, state):
    g = state.create_group("G")
    state.create_group("Папка", parent_id=g["id"])
    state.create_group("Папка (2)", parent_id=g["id"])
    d = _mk_dir(conn, "Папка", group_id=g["id"])
    patch = state.convert_item(d)
    assert patch["upsert"]["groups"][0]["name"] == "Папка (3)"


def test_convert_uses_new_name(conn, state):
    d = _mk_dir(conn, "Old", x=1.0, y=2.0)
    state.rename_item(d, "Новое")
    patch = state.convert_item(d)
    assert patch["upsert"]["groups"][0]["name"] == "Новое"


def test_convert_requires_loaded(conn, state):
    d = _mk_dir(conn, "D", loaded=0, x=1.0, y=2.0)
    with pytest.raises(ValidationError) as e:
        state.convert_item(d)
    assert e.value.message == "Сначала раскройте папку"


def test_convert_rejects_unplaced_and_trash(conn, state, add_file):
    unplaced = _mk_dir(conn, "U")
    trashed = _mk_dir(conn, "T", group_id=state.trash_group_id())
    f = add_file("a.txt")
    for item in (unplaced, trashed, f, 999):
        with pytest.raises(ValidationError):
            state.convert_item(item)
    assert state.group_dicts("WHERE kind='user'") == []


def test_create_group_with_color(state):
    g = state.create_group("C", color="#abcdef")
    assert g["color"] == "#abcdef"
    assert state.create_group("D")["color"] is None

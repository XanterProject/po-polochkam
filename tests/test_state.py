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
    assert set(d) == {"id", "path", "source_root", "rel_path", "name", "ext", "size", "mtime_ns", "group_id", "tags"}
    assert d["size"] == 7 and d["mtime_ns"] == 9 and d["tags"] == [] and d["group_id"] is None


def test_group_entity_shape(state):
    g = state.create_group("G", x=1.5, y=2.5)
    assert g == {"id": g["id"], "parent_id": None, "name": "G", "kind": "user",
                 "x": 1.5, "y": 2.5, "color": None, "collapsed": None, "tags": []}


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

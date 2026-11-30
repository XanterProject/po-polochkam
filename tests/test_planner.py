import ntpath

import pytest

from sorter.planner import Op, Plan, build_plan, unique_path

DEST = "D:\\Dest"
SRC = "\\\\srv\\share\\in"


def mk_file(id, rel, group_id=None, path=None, root=SRC):
    name = ntpath.basename(rel)
    return {
        "id": id,
        "path": path or ntpath.join(root, rel),
        "source_root": root,
        "rel_path": rel,
        "name": name,
        "ext": ntpath.splitext(name)[1],
        "size": 1,
        "mtime_ns": 1,
        "group_id": group_id,
        "tags": [],
    }


def mk_group(id, name, parent_id=None, kind="user"):
    return {"id": id, "parent_id": parent_id, "name": name, "kind": kind,
            "x": 0, "y": 0, "color": None, "collapsed": None, "tags": []}


def mk_snap(files=(), groups=(), links=(), destination=DEST):
    return {
        "settings": {"destination": destination, "sources": [SRC]},
        "groups": list(groups),
        "files": list(files),
        "tags": [],
        "links": list(links),
    }


def nothing(_p):
    return False


def test_unique_path_suffixes():
    taken = {"c:\\a\\a.pdf", "c:\\a\\a (2).pdf"}
    assert unique_path("C:\\a\\a.pdf", lambda p: ntpath.normcase(p) in taken) == "C:\\a\\a (3).pdf"
    assert unique_path("C:\\a\\b.pdf", lambda p: False) == "C:\\a\\b.pdf"
    assert unique_path("C:\\a\\noext", lambda p: p == "C:\\a\\noext") == "C:\\a\\noext (2)"
    assert unique_path("C:\\a\\g.lnk", lambda p: p == "C:\\a\\g.lnk") == "C:\\a\\g (2).lnk"


def test_no_destination_raises():
    with pytest.raises(ValueError, match="Не выбрана папка назначения"):
        build_plan(mk_snap(destination=None), nothing)


def test_group_target_path():
    snap = mk_snap(
        files=[mk_file(1, "x\\a.pdf", group_id=2)],
        groups=[mk_group(1, "Работа"), mk_group(2, "Счета", parent_id=1)],
    )
    plan = build_plan(snap, nothing)
    assert plan.ops == [Op("move", SRC + "\\x\\a.pdf", "D:\\Dest\\Работа\\Счета\\a.pdf", 1),
                        Op("rmdir", None, SRC + "\\x")]


def test_trash_keeps_rel_path():
    snap = mk_snap(files=[mk_file(1, "x\\y\\a.pdf", group_id=1)],
                   groups=[mk_group(1, "!УДАЛЕНИЕ!", kind="trash")])
    moves = [o for o in build_plan(snap, nothing).ops if o.kind == "move"]
    assert moves == [Op("move", SRC + "\\x\\y\\a.pdf", "D:\\Dest\\!УДАЛЕНИЕ!\\x\\y\\a.pdf", 1)]


def test_unsorted_keeps_rel_path():
    snap = mk_snap(files=[mk_file(1, "x\\a.pdf")])
    moves = [o for o in build_plan(snap, nothing).ops if o.kind == "move"]
    assert moves[0].dst == "D:\\Dest\\Не распределённое\\x\\a.pdf"


def test_noop_when_already_in_place():
    f = mk_file(1, "a.pdf", group_id=1, path="d:\\dest\\ГРУППА\\a.pdf")
    snap = mk_snap(files=[f], groups=[mk_group(1, "Группа")])
    plan = build_plan(snap, nothing)
    assert plan.ops == []
    assert plan.summary["moves"] == 0


def test_destination_change_moves_everything():
    f = mk_file(1, "a.pdf", group_id=1, path="D:\\Dest\\Группа\\a.pdf")
    snap = mk_snap(files=[f], groups=[mk_group(1, "Группа")], destination="E:\\New")
    plan = build_plan(snap, nothing)
    assert plan.ops[0] == Op("move", "D:\\Dest\\Группа\\a.pdf", "E:\\New\\Группа\\a.pdf", 1)


def test_conflict_with_disk_gets_suffix():
    snap = mk_snap(files=[mk_file(1, "a.pdf", group_id=1)], groups=[mk_group(1, "G")])
    on_disk = {"d:\\dest\\g\\a.pdf"}
    plan = build_plan(snap, lambda p: ntpath.normcase(p) in on_disk)
    assert plan.ops[0].dst == "D:\\Dest\\G\\a (2).pdf"


def test_conflict_between_two_planned_files():
    snap = mk_snap(files=[mk_file(1, "p\\a.pdf", group_id=1), mk_file(2, "q\\A.PDF", group_id=1)],
                   groups=[mk_group(1, "G")])
    moves = [o for o in build_plan(snap, nothing).ops if o.kind == "move"]
    assert moves[0].dst == "D:\\Dest\\G\\a.pdf"
    assert moves[1].dst == "D:\\Dest\\G\\A (2).PDF"


def test_planned_move_does_not_take_in_place_file_path():
    stay = mk_file(1, "a.pdf", group_id=1, path="D:\\Dest\\G\\a.pdf")
    mover = mk_file(2, "z\\a.pdf", group_id=1)
    snap = mk_snap(files=[mover, stay], groups=[mk_group(1, "G")])
    moves = [o for o in build_plan(snap, nothing).ops if o.kind == "move"]
    assert [m.dst for m in moves] == ["D:\\Dest\\G\\a (2).pdf"]


def test_shortcuts_after_moves_and_unc_target():
    snap = mk_snap(
        files=[mk_file(1, "a.pdf", group_id=1)],
        groups=[mk_group(1, "Орёл"), mk_group(2, "Контейнер"), mk_group(3, "Вложенная", parent_id=2)],
        links=[{"id": 1, "target_group_id": 1, "container_group_id": 3}],
    )
    plan = build_plan(snap, nothing, to_unc=lambda p: "\\\\host\\" + p[0] + "$" + p[2:])
    assert [o.kind for o in plan.ops] == ["move", "shortcut"]
    sc = plan.ops[1]
    assert sc.src == "\\\\host\\D$\\Dest\\Орёл"
    assert sc.dst == "D:\\Dest\\Контейнер\\Вложенная\\Орёл.lnk"
    assert sc.file_id is None


def test_shortcut_name_conflict_gets_suffix():
    snap = mk_snap(
        groups=[mk_group(1, "A"), mk_group(2, "B")],
        links=[{"id": 1, "target_group_id": 1, "container_group_id": 2}],
    )
    plan = build_plan(snap, lambda p: p == "D:\\Dest\\B\\A.lnk")
    assert plan.ops[0].dst == "D:\\Dest\\B\\A (2).lnk"


def _link_snap():
    return mk_snap(
        groups=[mk_group(1, "A"), mk_group(2, "B")],
        links=[{"id": 1, "target_group_id": 1, "container_group_id": 2}],
    )


def test_existing_shortcut_to_same_target_is_not_recreated():
    existing = {"D:\\Dest\\B\\A.lnk"}
    plan = build_plan(_link_snap(), lambda p: p in existing, read_link=lambda p: "D:\\Dest\\A")
    assert plan.ops == [] and plan.summary["links"] == 0


def test_existing_suffixed_shortcut_to_same_target_is_not_recreated():
    existing = {"D:\\Dest\\B\\A.lnk", "D:\\Dest\\B\\A (2).lnk"}
    targets = {"D:\\Dest\\B\\A.lnk": "D:\\Other", "D:\\Dest\\B\\A (2).lnk": "d:\\dest\\a"}
    plan = build_plan(_link_snap(), lambda p: p in existing, read_link=targets.get)
    assert plan.summary["links"] == 0


def test_existing_shortcut_to_other_target_or_unreadable_gets_new_suffix():
    existing = {"D:\\Dest\\B\\A.lnk"}
    other = build_plan(_link_snap(), lambda p: p in existing, read_link=lambda p: "D:\\Elsewhere")
    assert [o.dst for o in other.ops] == ["D:\\Dest\\B\\A (2).lnk"]
    unreadable = build_plan(_link_snap(), lambda p: p in existing)  # read_link по умолчанию: None
    assert [o.dst for o in unreadable.ops] == ["D:\\Dest\\B\\A (2).lnk"]

    def boom(p):
        raise OSError("битый ярлык")

    broken = build_plan(_link_snap(), lambda p: p in existing, read_link=boom)
    assert [o.dst for o in broken.ops] == ["D:\\Dest\\B\\A (2).lnk"]


def test_plan_token_depends_on_ordered_ops():
    from sorter.planner import Op, Plan, plan_token

    a, b = Op("rmdir", None, "x"), Op("rmdir", None, "y")
    assert plan_token(Plan(ops=[a, b])) == plan_token(Plan(ops=[a, b]))
    assert plan_token(Plan(ops=[a, b])) != plan_token(Plan(ops=[b, a]))
    assert plan_token(Plan(ops=[a])) != plan_token(Plan(ops=[a, b]))


def test_rmdirs_deepest_first_and_stop_at_root():
    snap = mk_snap(files=[
        mk_file(1, "a\\b\\c\\x.pdf", group_id=1),
        mk_file(2, "a\\b\\y.pdf", group_id=1),
        mk_file(3, "top.pdf", group_id=1),
    ], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    rm = [o.dst for o in plan.ops if o.kind == "rmdir"]
    assert rm == [SRC + "\\a\\b\\c", SRC + "\\a\\b", SRC + "\\a"]
    assert plan.ops[-3:] == [Op("rmdir", None, d) for d in rm]


def test_rmdir_skipped_when_it_is_a_target_parent():
    # назначение внутри источника: папка, куда кладут файл, не удаляется
    f = mk_file(1, "k\\a.pdf", group_id=1, path="D:\\Dest\\K\\a.pdf", root="D:\\Dest")
    g = mk_file(2, "m\\b.pdf", group_id=2, path="D:\\Dest\\M\\b.pdf", root="D:\\Dest")
    snap = mk_snap(files=[f, g], groups=[mk_group(1, "M"), mk_group(2, "K")])
    plan = build_plan(snap, nothing)
    assert [o for o in plan.ops if o.kind == "rmdir"] == []


def test_summary_counts():
    snap = mk_snap(
        files=[
            mk_file(1, "a.pdf", group_id=1),
            mk_file(2, "b.pdf", group_id=2),
            mk_file(3, "c.pdf"),
            mk_file(4, "d.pdf", group_id=2),
        ],
        groups=[mk_group(1, "G"), mk_group(2, "!УДАЛЕНИЕ!", kind="trash"), mk_group(3, "H")],
        links=[{"id": 1, "target_group_id": 1, "container_group_id": 3}],
    )
    plan = build_plan(snap, nothing)
    assert plan.summary == {"moves": 4, "to_trash": 2, "to_unsorted": 1, "links": 1, "rmdirs": 0}
    assert isinstance(plan, Plan)


def test_collision_renamed_file_is_in_place_on_reapply():
    f = mk_file(1, "a.pdf", group_id=1, path="D:\\Dest\\G\\a (2).pdf")
    snap = mk_snap(files=[f], groups=[mk_group(1, "G")])
    plan = build_plan(snap, lambda p: ntpath.normcase(p) == "d:\\dest\\g\\a.pdf")
    assert plan.ops == []


def test_collision_renamed_in_trash_and_unsorted_is_in_place():
    t = mk_file(1, "x\\a.pdf", group_id=1, path="D:\\Dest\\!УДАЛЕНИЕ!\\x\\a (3).pdf")
    u = mk_file(2, "y\\b", path="D:\\Dest\\Не распределённое\\y\\b (2)")
    snap = mk_snap(files=[t, u], groups=[mk_group(1, "!УДАЛЕНИЕ!", kind="trash")])
    assert build_plan(snap, lambda p: True).ops == []


def test_own_path_never_conflicts_with_itself():
    a = mk_file(1, "a.pdf", group_id=1, path="D:\\Dest\\G\\a.pdf")
    b = mk_file(2, "a.pdf", group_id=1, path="D:\\Dest\\G\\A (2).PDF")
    snap = mk_snap(files=[a, b], groups=[mk_group(1, "G")])
    assert build_plan(snap, lambda p: True).ops == []


def test_suffix_variant_in_other_dir_or_other_number_still_moves():
    f = mk_file(1, "a.pdf", group_id=1, path="D:\\Dest\\H\\a (2).pdf")
    g = mk_file(2, "a.pdf", group_id=1, path="D:\\Dest\\G\\a (1).pdf")
    snap = mk_snap(files=[f, g], groups=[mk_group(1, "G")])
    assert len([o for o in build_plan(snap, nothing).ops if o.kind == "move"]) == 2


def test_summary_skips_links_with_trash_or_missing_group():
    snap = mk_snap(
        groups=[mk_group(1, "G"), mk_group(2, "!УДАЛЕНИЕ!", kind="trash")],
        links=[
            {"id": 1, "target_group_id": 2, "container_group_id": 1},
            {"id": 2, "target_group_id": 1, "container_group_id": 2},
            {"id": 3, "target_group_id": 1, "container_group_id": 99},
            {"id": 4, "target_group_id": 99, "container_group_id": 1},
        ],
    )
    plan = build_plan(snap, nothing)
    assert plan.ops == []
    assert plan.summary["links"] == 0


def test_build_plan_30k_moves_is_fast():
    import time

    groups = [mk_group(i, f"G{i}") for i in range(1, 201)] + [mk_group(999, "!УДАЛЕНИЕ!", kind="trash")]
    root = "\\\\srv\\share\\src"
    files = []
    for i in range(30000):  # 3000 папок × 7 подпапок; треть файлов — в «Не распределённое»
        d = f"d{i % 3000}\\s{i % 7}"
        files.append({"id": i + 1, "path": f"{root}\\{d}\\f{i}.pdf", "source_root": root,
                      "rel_path": f"{d}\\f{i}.pdf", "name": f"f{i}.pdf",
                      "group_id": (i % 200) + 1 if i % 3 else None})
    snap = mk_snap(files=files, groups=groups, destination="\\\\srv\\share\\dest")
    t = time.perf_counter()
    plan = build_plan(snap, nothing)
    elapsed = time.perf_counter() - t
    assert plan.summary["moves"] == 30000 and plan.summary["rmdirs"] == 24000
    assert elapsed < 2.0, elapsed

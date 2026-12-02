import ntpath

import pytest

from sorter.planner import Op, Plan, build_plan, unique_path

DEST = "D:\\Dest"
SRC = "\\\\srv\\share\\in"


def mk_file(id, rel, group_id=None, path=None, root=SRC, kind="file", parent_id=None,
            loaded=False, x=None, y=None, new_name=None):
    name = ntpath.basename(rel)
    return {
        "new_name": new_name,
        "kind": kind,
        "parent_id": parent_id,
        "loaded": loaded,
        "x": x,
        "y": y,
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
    assert plan.summary == {"moves": 4, "dirs": 0, "to_trash": 2, "to_unsorted": 1, "links": 1, "rmdirs": 0, "renames": 0, "renames_skipped": 0, "skipped_dirs": 0}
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


# ---------- итерация 2: папки ----------

def mk_dir(id, rel, group_id=None, path=None, root=SRC, parent_id=None, loaded=False, x=None, y=None,
           new_name=None):
    return mk_file(id, rel, group_id=group_id, path=path, root=root, kind="dir",
                   parent_id=parent_id, loaded=loaded, x=x, y=y, new_name=new_name)


def ops_of(plan, kind):
    return [o for o in plan.ops if o.kind == kind]


def test_placed_dir_moves_whole_to_group():
    snap = mk_snap(files=[mk_dir(1, "x\\Проект", group_id=1)], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert plan.ops == [Op("move_dir", SRC + "\\x\\Проект", "D:\\Dest\\G\\Проект", 1),
                        Op("rmdir", None, SRC + "\\x")]
    assert plan.summary["dirs"] == 1 and plan.summary["moves"] == 0


def test_trash_dir_keeps_rel_path():
    snap = mk_snap(files=[mk_dir(1, "x\\y", group_id=1)],
                   groups=[mk_group(1, "!УДАЛЕНИЕ!", kind="trash")])
    plan = build_plan(snap, nothing)
    assert ops_of(plan, "move_dir") == [Op("move_dir", SRC + "\\x\\y", "D:\\Dest\\!УДАЛЕНИЕ!\\x\\y", 1)]
    assert plan.summary["to_trash"] == 1


def test_unsorted_unloaded_dir_moves_whole():
    snap = mk_snap(files=[mk_dir(1, "папка", loaded=False)])
    plan = build_plan(snap, nothing)
    assert plan.ops == [Op("move_dir", SRC + "\\папка", "D:\\Dest\\Не распределённое\\папка", 1)]
    assert plan.summary["to_unsorted"] == 1 and plan.summary["dirs"] == 1


def test_unsorted_loaded_dir_split_then_rmdir():
    d = mk_dir(1, "a", loaded=True)
    f = mk_file(2, "a\\f.pdf", parent_id=1)
    sub = mk_dir(3, "a\\sub", parent_id=1, loaded=False)
    placed = mk_file(4, "a\\g.pdf", parent_id=1, group_id=1)
    snap = mk_snap(files=[d, f, sub, placed], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert ops_of(plan, "move") == [
        Op("move", SRC + "\\a\\f.pdf", "D:\\Dest\\Не распределённое\\a\\f.pdf", 2),
        Op("move", SRC + "\\a\\g.pdf", "D:\\Dest\\G\\g.pdf", 4)]
    assert ops_of(plan, "move_dir") == [
        Op("move_dir", SRC + "\\a\\sub", "D:\\Dest\\Не распределённое\\a\\sub", 3)]
    assert all(o.file_id != 1 for o in plan.ops)  # раскрытая папка сама не переносится
    assert plan.ops[-1] == Op("rmdir", None, SRC + "\\a")


def test_unsorted_loaded_dir_with_nothing_moved_is_left_alone():
    d = mk_dir(1, "a", loaded=True, path="D:\\Dest\\Не распределённое\\a")
    f = mk_file(2, "a\\f.pdf", parent_id=1, path="D:\\Dest\\Не распределённое\\a\\f.pdf")
    assert build_plan(mk_snap(files=[d, f]), lambda p: True).ops == []


def test_children_of_placed_dir_not_planned_separately():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\f.pdf", parent_id=1)
    sub = mk_dir(3, "a\\sub", parent_id=1, loaded=True)
    deep = mk_file(4, "a\\sub\\g.pdf", parent_id=3)
    void = mk_file(5, "a\\v.pdf", parent_id=1, x=10.0, y=20.0)
    trash_d = mk_dir(6, "t", group_id=2, loaded=True)
    tchild = mk_file(7, "t\\c.pdf", parent_id=6)
    snap = mk_snap(files=[d, f, sub, deep, void, trash_d, tchild],
                   groups=[mk_group(1, "G"), mk_group(2, "!УДАЛЕНИЕ!", kind="trash")])
    plan = build_plan(snap, nothing)
    # элемент в пустоте не едет с папкой: он явно отправлен в «Не распределённое»
    assert sorted((o.kind, o.file_id) for o in plan.ops if o.kind != "rmdir") == [
        ("move", 5), ("move_dir", 1), ("move_dir", 6)]
    assert plan.ops[0] == Op("move", SRC + "\\a\\v.pdf", DEST + "\\Не распределённое\\a\\v.pdf", 5)
    assert ops_of(plan, "rmdir") == []  # всё внутри переносимых целиком папок, корень не удаляется


def test_child_of_placed_dir_found_by_path_prefix_without_parent_id():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\b\\f.pdf")  # parent_id не задан, но путь — внутри разложенной папки
    plan = build_plan(mk_snap(files=[d, f], groups=[mk_group(1, "G")]), nothing)
    assert [(o.kind, o.file_id) for o in plan.ops] == [("move_dir", 1)]


def test_child_of_placed_dir_found_by_parent_chain_with_odd_path():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\f.pdf", parent_id=1, path="\\\\srv\\share\\elsewhere\\f.pdf")
    plan = build_plan(mk_snap(files=[d, f], groups=[mk_group(1, "G")]), nothing)
    assert [(o.kind, o.file_id) for o in plan.ops] == [("move_dir", 1)]


def test_placed_item_inside_placed_dir_moves_first_then_dir():
    # Review Focus 1
    d = mk_dir(1, "a", group_id=1, loaded=True)
    sub = mk_dir(2, "a\\s", parent_id=1, loaded=True)
    f = mk_file(3, "a\\s\\f.pdf", parent_id=2, group_id=2)
    keep = mk_file(4, "a\\s\\k.pdf", parent_id=2)
    sub2 = mk_dir(5, "a\\t", parent_id=1, group_id=2)
    snap = mk_snap(files=[d, sub, f, keep, sub2], groups=[mk_group(1, "A"), mk_group(2, "B")])
    plan = build_plan(snap, nothing)
    assert plan.ops == [
        Op("move", SRC + "\\a\\s\\f.pdf", "D:\\Dest\\B\\f.pdf", 3),
        Op("move_dir", SRC + "\\a\\t", "D:\\Dest\\B\\t", 5),
        Op("move_dir", SRC + "\\a", "D:\\Dest\\A\\a", 1),
    ]  # k.pdf едет вместе с папкой; под переносимой папкой rmdir нет
    assert plan.summary["moves"] == 1 and plan.summary["dirs"] == 2


def test_nested_placed_dirs_deepest_first():
    outer = mk_dir(1, "a", group_id=1, loaded=True)
    inner = mk_dir(2, "a\\b", parent_id=1, group_id=2, loaded=True)
    leaf = mk_file(3, "a\\b\\c.pdf", parent_id=2, group_id=1)
    snap = mk_snap(files=[outer, inner, leaf], groups=[mk_group(1, "A"), mk_group(2, "B")])
    assert [o.file_id for o in build_plan(snap, nothing).ops] == [3, 2, 1]


def test_move_ops_ordered_by_depth_then_id():
    snap = mk_snap(files=[mk_file(1, "a.pdf", group_id=1), mk_dir(2, "x\\y\\d", group_id=1),
                          mk_file(3, "x\\b.pdf", group_id=1), mk_file(4, "x\\y\\c.pdf", group_id=1)],
                   groups=[mk_group(1, "G")])
    moves = [o.file_id for o in build_plan(snap, nothing).ops if o.kind in ("move", "move_dir")]
    assert moves == [2, 4, 3, 1]


def test_dir_conflict_with_disk_gets_suffix_no_merge():
    # Review Focus 2
    snap = mk_snap(files=[mk_dir(1, "Проект", group_id=1)], groups=[mk_group(1, "G")])
    on_disk = {ntpath.normcase("D:\\Dest\\G\\Проект")}
    plan = build_plan(snap, lambda p: ntpath.normcase(p) in on_disk)
    assert ops_of(plan, "move_dir")[0].dst == "D:\\Dest\\G\\Проект (2)"


def test_two_dirs_same_name_in_group_get_suffix():
    snap = mk_snap(files=[mk_dir(1, "p\\Док", group_id=1), mk_dir(2, "q\\док", group_id=1)],
                   groups=[mk_group(1, "G")])
    assert [o.dst for o in ops_of(build_plan(snap, nothing), "move_dir")] == [
        "D:\\Dest\\G\\Док", "D:\\Dest\\G\\док (2)"]


def test_dir_and_file_same_name_in_group_do_not_collide():
    snap = mk_snap(files=[mk_dir(1, "p\\отчёт", group_id=1), mk_file(2, "q\\отчёт", group_id=1)],
                   groups=[mk_group(1, "G")])
    dsts = {o.file_id: o.dst for o in build_plan(snap, nothing).ops if o.kind != "rmdir"}
    assert dsts == {2: "D:\\Dest\\G\\отчёт", 1: "D:\\Dest\\G\\отчёт (2)"}


def test_dir_does_not_land_on_path_other_moves_create():
    # два источника: файл раскрытой папки создаст a\b в «Не распределённом»,
    # нераскрытая папка a\b другого источника не должна слиться с ней
    src2 = "\\\\srv\\share\\in2"
    a = mk_dir(1, "a", loaded=True)
    b = mk_dir(2, "a\\b", parent_id=1, loaded=True)
    f = mk_file(3, "a\\b\\f.pdf", parent_id=2)
    other = mk_dir(4, "a\\b", root=src2)
    deeper = mk_dir(5, "a\\b\\c", root=src2)  # нераскрытая папка глубже: место занимает первой
    snap = mk_snap(files=[a, b, f, other, deeper])
    dsts = {o.file_id: o.dst for o in build_plan(snap, nothing).ops if o.kind != "rmdir"}
    assert dsts[3] == "D:\\Dest\\Не распределённое\\a\\b\\f.pdf"
    assert dsts[5] == "D:\\Dest\\Не распределённое\\a\\b\\c"
    assert dsts[4] == "D:\\Dest\\Не распределённое\\a\\b (2)"


def test_dir_named_like_subgroup_gets_suffix():
    snap = mk_snap(files=[mk_dir(1, "Счета", group_id=1)],
                   groups=[mk_group(1, "G"), mk_group(2, "Счета", parent_id=1)])
    assert ops_of(build_plan(snap, nothing), "move_dir")[0].dst == "D:\\Dest\\G\\Счета (2)"


def test_reapply_leaves_dirs_in_place_including_suffix_variants():
    # Review Focus 4
    d1 = mk_dir(1, "Проект", group_id=1, loaded=True, path="D:\\Dest\\G\\Проект")
    c1 = mk_file(2, "Проект\\a.pdf", parent_id=1, path="D:\\Dest\\G\\Проект\\a.pdf")
    d2 = mk_dir(3, "Проект", group_id=1, path="D:\\Dest\\G\\Проект (2)")
    t = mk_dir(4, "x\\y", group_id=2, path="D:\\Dest\\!УДАЛЕНИЕ!\\x\\y (3)")
    u = mk_dir(5, "z", path="D:\\Dest\\Не распределённое\\z (2)")
    u2 = mk_dir(6, "w", path="D:\\Dest\\Не распределённое\\w")
    snap = mk_snap(files=[d1, c1, d2, t, u, u2],
                   groups=[mk_group(1, "G"), mk_group(2, "!УДАЛЕНИЕ!", kind="trash")])
    plan = build_plan(snap, lambda p: True)
    assert plan.ops == []
    assert plan.summary["dirs"] == 0 and plan.summary["moves"] == 0


def test_in_place_placed_dir_is_not_rmdir_candidate_when_child_leaves():
    root = "D:\\Dest"
    d = mk_dir(1, "G\\Проект", group_id=1, loaded=True, path="D:\\Dest\\G\\Проект", root=root)
    c = mk_file(2, "G\\Проект\\a.pdf", parent_id=1, group_id=2,
                path="D:\\Dest\\G\\Проект\\a.pdf", root=root)
    snap = mk_snap(files=[d, c], groups=[mk_group(1, "G"), mk_group(2, "H")])
    plan = build_plan(snap, nothing)
    assert plan.ops == [Op("move", "D:\\Dest\\G\\Проект\\a.pdf", "D:\\Dest\\H\\a.pdf", 2)]


def test_void_items_are_unsorted_on_disk():
    snap = mk_snap(files=[mk_file(1, "a.pdf", x=1.0, y=2.0), mk_dir(2, "d", x=3.0, y=4.0)])
    dsts = {o.file_id: (o.kind, o.dst) for o in build_plan(snap, nothing).ops}
    assert dsts == {1: ("move", "D:\\Dest\\Не распределённое\\a.pdf"),
                    2: ("move_dir", "D:\\Dest\\Не распределённое\\d")}


def test_summary_has_dirs_and_token_covers_move_dir():
    from sorter.planner import plan_token

    snap = mk_snap(files=[mk_dir(1, "d", group_id=1), mk_file(2, "f.pdf", group_id=1)],
                   groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert plan.summary == {"moves": 1, "dirs": 1, "to_trash": 0, "to_unsorted": 0,
                            "links": 0, "rmdirs": 0, "renames": 0, "renames_skipped": 0,
                            "skipped_dirs": 0}
    other = Plan(ops=[Op("move", o.src, o.dst, o.file_id) for o in plan.ops])
    assert plan_token(plan) != plan_token(other)
    assert plan_token(plan) == plan_token(build_plan(snap, nothing))


def test_build_plan_30k_items_with_dirs_is_fast():
    import time

    groups = [mk_group(i, f"G{i}") for i in range(1, 201)] + [mk_group(999, "!УДАЛЕНИЕ!", kind="trash")]
    root = "\\\\srv\\share\\src"
    files = []

    def add(rel, kind, gid, parent, loaded):
        nid = len(files) + 1
        files.append({"id": nid, "kind": kind, "path": f"{root}\\{rel}", "source_root": root,
                      "rel_path": rel, "name": ntpath.basename(rel), "group_id": gid,
                      "parent_id": parent, "loaded": loaded, "x": None, "y": None})
        return nid

    for t in range(1000):  # 1000 раскрытых папок × (5 подпапок × 4 файла + 4 нераскрытые)
        top = add(f"d{t}", "dir", 999 if t % 50 == 0 else None, None, True)
        for s in range(5):
            sub = add(f"d{t}\\s{s}", "dir", (t % 200) + 1 if s == 0 else None, top, True)
            for k in range(4):
                add(f"d{t}\\s{s}\\f{t}_{s}_{k}.pdf", "file", (k * 7 + t) % 200 + 1 if k % 2 else None, sub, False)
        for u in range(4):
            add(f"d{t}\\u{u}", "dir", None, top, False)
    assert len(files) == 30000
    snap = mk_snap(files=files, groups=groups, destination="\\\\srv\\share\\dest")
    t0 = time.perf_counter()
    plan = build_plan(snap, nothing)
    elapsed = time.perf_counter() - t0
    assert plan.summary["dirs"] > 0 and plan.summary["moves"] > 0
    assert elapsed < 2.0, elapsed


def test_dir_containing_destination_is_never_moved_whole():
    root = "D:\\Share"
    outer = mk_dir(1, "A", group_id=1, root=root)        # назначение лежит внутри A
    unl = mk_dir(2, "A\\B", root=root, parent_id=1)       # предок назначения, не раскрыт
    snap = mk_snap(files=[outer, unl], groups=[mk_group(1, "G")],
                   destination="D:\\Share\\A\\B\\Dest")
    assert build_plan(snap, nothing).ops == []
    # такая папка не «забирает» содержимое: разложенное внутри назначения планируется как обычно
    f = mk_file(3, "A\\B\\Dest\\G\\a.pdf", group_id=2, root=root, parent_id=2,
                path="D:\\Share\\A\\B\\Dest\\G\\a.pdf")
    snap = mk_snap(files=[outer, unl, f], groups=[mk_group(1, "G"), mk_group(2, "H")],
                   destination="D:\\Share\\A\\B\\Dest")
    assert [(o.kind, o.dst) for o in build_plan(snap, nothing).ops if o.kind != "rmdir"] == [
        ("move", "D:\\Share\\A\\B\\Dest\\H\\a.pdf")]


def test_unplaced_children_of_dest_holding_placed_dir_stay_put():
    # назначение внутри разложенной папки A: A не переносится, её неразложенное
    # содержимое остаётся на месте (не разбрасывается по «Не распределённому»)
    a = mk_dir(1, "A", group_id=1, loaded=True)
    x = mk_file(2, "A\\x.txt", parent_id=1)
    sub = mk_dir(3, "A\\s", parent_id=1, loaded=False)
    y = mk_file(4, "A\\y.txt", parent_id=1, group_id=2)  # разложенное — по своим правилам
    out = SRC + "\\A\\Out"
    snap = mk_snap(files=[a, x, sub, y], groups=[mk_group(1, "G"), mk_group(2, "H")],
                   destination=out)
    plan = build_plan(snap, nothing)
    assert [(o.kind, o.file_id, o.dst) for o in plan.ops] == [("move", 4, out + "\\H\\y.txt")]
    assert plan.summary["skipped_dirs"] == 1


def test_dir_names_with_dots_have_no_extension():
    snap = mk_snap(files=[mk_dir(1, "proj.v1", group_id=1)], groups=[mk_group(1, "G")])
    plan = build_plan(snap, lambda p: ntpath.normcase(p) == ntpath.normcase("D:\\Dest\\G\\proj.v1"))
    assert ops_of(plan, "move_dir")[0].dst == "D:\\Dest\\G\\proj.v1 (2)"
    # повторное применение: «proj.v1 (2)» на месте, «proj (2).v1» — нет
    stay = mk_dir(1, "proj.v1", group_id=1, path="D:\\Dest\\G\\proj.v1 (2)")
    assert build_plan(mk_snap(files=[stay], groups=[mk_group(1, "G")]), lambda p: True).ops == []
    odd = mk_dir(1, "proj.v1", group_id=1, path="D:\\Dest\\G\\proj (2).v1")
    assert [o.dst for o in build_plan(mk_snap(files=[odd], groups=[mk_group(1, "G")]), nothing).ops] == [
        "D:\\Dest\\G\\proj.v1"]


def test_file_does_not_take_path_that_other_moves_need_as_folder():
    # файл `sub` из другого источника против `sub\a.txt` раскрытой папки
    src2 = "\\\\srv\\share\\in2"
    lone = mk_file(1, "sub", root=src2)
    d = mk_dir(2, "sub", loaded=True)
    a = mk_file(3, "sub\\a.txt", parent_id=2)
    dsts = {o.file_id: o.dst for o in build_plan(mk_snap(files=[lone, d, a]), nothing).ops
            if o.kind == "move"}
    assert dsts == {3: "D:\\Dest\\Не распределённое\\sub\\a.txt",
                    1: "D:\\Dest\\Не распределённое\\sub (2)"}


# ---------- финальное ревью итерации 2 ----------

def test_void_child_of_trashed_folder_goes_to_unsorted_not_trash():
    """keep.txt вынесен в пустоту полотна из раскрытой папки F, F — в корзину:
    keep.txt уходит в «Не распределённое» (раньше папки), а не едет с F."""
    trash = mk_group(1, "!УДАЛЕНИЕ!", kind="trash")
    f = mk_file(1, "F", group_id=1, kind="dir", loaded=True)
    keep = mk_file(2, "F\\keep.txt", parent_id=1, x=100, y=100)
    junk = mk_file(3, "F\\junk.txt", parent_id=1)
    ops = build_plan(mk_snap(files=[f, keep, junk], groups=[trash]), nothing).ops
    moves = [o for o in ops if o.kind in ("move", "move_dir")]
    assert moves == [Op("move", SRC + "\\F\\keep.txt", DEST + "\\Не распределённое\\F\\keep.txt", 2),
                     Op("move_dir", SRC + "\\F", DEST + "\\!УДАЛЕНИЕ!\\F", 1)]


def test_void_loaded_dir_inside_placed_folder_is_a_boundary():
    """Раскрытая папка V в пустоте внутри разложенной F: её неразложенное содержимое
    планируется само (в «Не распределённое»), а не едет с F — по цепочке и по пути."""
    g = mk_group(1, "G")
    f = mk_file(1, "F", group_id=1, kind="dir", loaded=True)
    v = mk_file(2, "F\\V", parent_id=1, kind="dir", loaded=True, x=5, y=5)
    c = mk_file(3, "F\\V\\c.txt", parent_id=2)
    orphan = mk_file(4, "F\\V\\o.txt", parent_id=None)  # только по пути
    moves = {o.file_id: o.dst for o in build_plan(mk_snap(files=[f, v, c, orphan], groups=[g]), nothing).ops
             if o.kind in ("move", "move_dir")}
    assert moves == {1: DEST + "\\G\\F",
                     3: DEST + "\\Не распределённое\\F\\V\\c.txt",
                     4: DEST + "\\Не распределённое\\F\\V\\o.txt"}


UNS = DEST + "\\Не распределённое"


def _moving_unsorted_x(extra):
    """«Не распределённое\\x» разложена в G; раскрытая цепочка S\\x\\y\\z — нераспределённая."""
    ux = mk_dir(1, "x", group_id=1, root=UNS)
    chain = [mk_dir(2, "x", loaded=True), mk_dir(3, "x\\y", parent_id=2, loaded=True),
             mk_dir(4, "x\\y\\z", parent_id=3, loaded=True)]
    return build_plan(mk_snap(files=[ux, *chain, *extra], groups=[mk_group(1, "G")]), nothing)


def _moves(plan):
    return [o for o in plan.ops if o.kind in ("move", "move_dir")]


def test_file_landing_inside_a_moving_dir_runs_after_that_dir():
    plan = _moving_unsorted_x([mk_file(5, "x\\y\\z\\n.txt", parent_id=4)])
    assert _moves(plan) == [Op("move_dir", UNS + "\\x", DEST + "\\G\\x", 1),
                            Op("move", SRC + "\\x\\y\\z\\n.txt", UNS + "\\x\\y\\z\\n.txt", 5)]


def test_dir_landing_inside_a_moving_dir_runs_after_that_dir():
    plan = _moving_unsorted_x([mk_dir(5, "x\\y\\z\\w", parent_id=4)])
    assert _moves(plan) == [Op("move_dir", UNS + "\\x", DEST + "\\G\\x", 1),
                            Op("move_dir", SRC + "\\x\\y\\z\\w", UNS + "\\x\\y\\z\\w", 5)]


def test_order_cycle_is_refused():
    """Элемент лежит внутри переносимой папки и должен попасть в неё же по другому пути:
    ни один порядок не верен — план отказывается, а не угадывает."""
    ux = mk_dir(1, "x", group_id=1, root=UNS, loaded=True)
    odd = mk_file(2, "x\\other\\f.txt", path=UNS + "\\x\\sub\\f.txt", root=UNS, x=1, y=1)
    with pytest.raises(ValueError, match="План"):
        build_plan(mk_snap(files=[ux, odd], groups=[mk_group(1, "G")]), nothing)


def test_item_staying_inside_a_moving_dir_is_refused():
    ux = mk_dir(1, "x", group_id=1, root=UNS, loaded=True)
    stay = mk_file(2, "x\\v.txt", root=UNS, parent_id=1, x=1, y=1)  # в пустоте: место — «Не распределённое\\x»
    with pytest.raises(ValueError, match="v.txt"):
        build_plan(mk_snap(files=[ux, stay], groups=[mk_group(1, "G")]), nothing)


# --- переименование ---

def test_rename_in_group_dest_name():
    snap = mk_snap(files=[mk_file(1, "x\\a.pdf", group_id=1, new_name="b.txt")], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert ops_of(plan, "move") == [Op("move", SRC + "\\x\\a.pdf", DEST + "\\G\\b.txt", 1)]
    # переименование делается самим переносом, но в сводке считается
    assert ops_of(plan, "rename") == [] and plan.summary["renames"] == 1


def test_rename_placed_dir_dest_name():
    snap = mk_snap(files=[mk_dir(1, "x\\Проект", group_id=1, new_name="Работа")], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert ops_of(plan, "move_dir") == [Op("move_dir", SRC + "\\x\\Проект", DEST + "\\G\\Работа", 1)]


def test_rename_in_place_becomes_move():
    f = mk_file(1, "a.pdf", group_id=1, path=DEST + "\\G\\a.pdf", new_name="b.pdf")
    plan = build_plan(mk_snap(files=[f], groups=[mk_group(1, "G")]), nothing)
    assert plan.ops == [Op("move", DEST + "\\G\\a.pdf", DEST + "\\G\\b.pdf", 1)]
    assert plan.summary["moves"] == 1


def test_rename_in_place_suffixed_item_is_renamed():
    # «a (2).pdf» считался стоящим на месте как «a.pdf»; после переименования — уже нет
    f = mk_file(1, "a (2).pdf", group_id=1, path=DEST + "\\G\\a (2).pdf", new_name="b.pdf")
    plan = build_plan(mk_snap(files=[f], groups=[mk_group(1, "G")]), nothing)
    assert plan.ops == [Op("move", DEST + "\\G\\a (2).pdf", DEST + "\\G\\b.pdf", 1)]


def test_rename_case_only_in_place_becomes_move_without_suffix():
    f = mk_file(1, "a.pdf", group_id=1, path=DEST + "\\G\\a.pdf", new_name="A.pdf")
    on_disk = {ntpath.normcase(DEST + "\\G\\a.pdf")}
    plan = build_plan(mk_snap(files=[f], groups=[mk_group(1, "G")]), lambda p: ntpath.normcase(p) in on_disk)
    assert plan.ops == [Op("move", DEST + "\\G\\a.pdf", DEST + "\\G\\A.pdf", 1)]


def test_rename_unsorted_uses_new_name():
    snap = mk_snap(files=[mk_file(1, "x\\a.pdf", new_name="b.pdf"),
                          mk_file(2, "y.txt", group_id=1, new_name="z.txt")],
                   groups=[mk_group(1, "!УДАЛЕНИЕ!", kind="trash")])
    moves = ops_of(build_plan(snap, nothing), "move")
    assert sorted((o.file_id, o.dst) for o in moves) == [
        (1, DEST + "\\Не распределённое\\x\\b.pdf"), (2, DEST + "\\!УДАЛЕНИЕ!\\z.txt")]


def test_rename_child_of_placed_dir_rename_op_after_move_dir():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    sub = mk_dir(2, "a\\s", parent_id=1, loaded=True)
    f = mk_file(3, "a\\s\\f.txt", parent_id=2, new_name="g.txt")
    snap = mk_snap(files=[d, sub, f], groups=[mk_group(1, "G")])
    plan = build_plan(snap, nothing)
    assert plan.ops == [
        Op("move_dir", SRC + "\\a", DEST + "\\G\\a", 1),
        Op("rename", DEST + "\\G\\a\\s\\f.txt", DEST + "\\G\\a\\s\\g.txt", 3),
    ]
    assert plan.summary["renames"] == 1


def test_rename_child_uses_parent_dst_with_suffix():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\f.txt", parent_id=1, new_name="g.txt")
    on_disk = {ntpath.normcase(DEST + "\\G\\a")}
    plan = build_plan(mk_snap(files=[d, f], groups=[mk_group(1, "G")]),
                      lambda p: ntpath.normcase(p) in on_disk)
    assert ops_of(plan, "rename") == [
        Op("rename", DEST + "\\G\\a (2)\\f.txt", DEST + "\\G\\a (2)\\g.txt", 2)]


def test_rename_nested_deeper_first():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    sub = mk_dir(2, "a\\s", parent_id=1, loaded=True, new_name="t")
    f = mk_file(3, "a\\s\\f.txt", parent_id=2, new_name="g.txt")
    plan = build_plan(mk_snap(files=[d, sub, f], groups=[mk_group(1, "G")]), nothing)
    # путь потомка — до переименования предка; потомок раньше
    assert ops_of(plan, "rename") == [
        Op("rename", DEST + "\\G\\a\\s\\f.txt", DEST + "\\G\\a\\s\\g.txt", 3),
        Op("rename", DEST + "\\G\\a\\s", DEST + "\\G\\a\\t", 2)]


def test_rename_expanded_unsorted_dir_renames_ancestors_in_unsorted_paths():
    d = mk_dir(1, "Проекты", loaded=True, new_name="Работа")
    sub = mk_dir(2, "Проекты\\s", parent_id=1, loaded=True, new_name="t")
    f = mk_file(3, "Проекты\\f.txt", parent_id=1)
    g = mk_file(4, "Проекты\\s\\g.txt", parent_id=2)
    plan = build_plan(mk_snap(files=[d, sub, f, g]), nothing)
    assert sorted((o.file_id, o.dst) for o in ops_of(plan, "move")) == [
        (3, DEST + "\\Не распределённое\\Работа\\f.txt"),
        (4, DEST + "\\Не распределённое\\Работа\\t\\g.txt")]
    # обе папки опустели: без переименования, их удалит rmdir
    assert ops_of(plan, "rename") == []
    assert ops_of(plan, "rmdir") == [Op("rmdir", None, SRC + "\\Проекты\\s"),
                                     Op("rmdir", None, SRC + "\\Проекты")]


def test_rename_conflict_suffix():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\f.txt", parent_id=1, new_name="g.txt")
    g = mk_file(3, "a\\g.txt", parent_id=1)  # сосед, едущий вместе с папкой
    plan = build_plan(mk_snap(files=[d, f, g], groups=[mk_group(1, "G")]), nothing)
    assert ops_of(plan, "rename") == [
        Op("rename", DEST + "\\G\\a\\f.txt", DEST + "\\G\\a\\g (2).txt", 2)]


def test_rename_conflict_suffix_on_disk():
    d = mk_dir(1, "a", group_id=1, loaded=True, path=DEST + "\\G\\a")
    f = mk_file(2, "a\\f.txt", parent_id=1, path=DEST + "\\G\\a\\f.txt", new_name="g.txt")
    on_disk = {ntpath.normcase(p) for p in (DEST + "\\G\\a", DEST + "\\G\\a\\f.txt", DEST + "\\G\\a\\g.txt")}
    plan = build_plan(mk_snap(files=[d, f], groups=[mk_group(1, "G")]),
                      lambda p: ntpath.normcase(p) in on_disk)
    assert plan.ops == [Op("rename", DEST + "\\G\\a\\f.txt", DEST + "\\G\\a\\g (2).txt", 2)]
    assert plan.summary["renames"] == 1


def test_rename_dropped_for_emptied_dir():
    d = mk_dir(1, "a", loaded=True, new_name="b")
    f = mk_file(2, "a\\f.txt", parent_id=1, group_id=1)
    plan = build_plan(mk_snap(files=[d, f], groups=[mk_group(1, "G")]), nothing)
    assert ops_of(plan, "rename") == []
    assert ops_of(plan, "rmdir") == [Op("rmdir", None, SRC + "\\a")]


def test_rename_expanded_dir_without_known_children_is_renamed():
    d = mk_dir(1, "a", loaded=True, new_name="b")
    plan = build_plan(mk_snap(files=[d]), nothing)
    assert plan.ops == [Op("rename", SRC + "\\a", SRC + "\\b", 1)]


def test_rename_expanded_dir_with_staying_subdir_renamed_and_rmdir_follows_new_path():
    d = mk_dir(1, "a", loaded=True, new_name="b")
    keep = mk_dir(2, "a\\keep", parent_id=1, loaded=True)  # раскрыта, известных детей нет: остаётся
    s = mk_dir(3, "a\\s", parent_id=1, loaded=True)
    f = mk_file(4, "a\\s\\f.txt", parent_id=3, group_id=1)
    plan = build_plan(mk_snap(files=[d, keep, s, f], groups=[mk_group(1, "G")]), nothing)
    assert plan.ops == [
        Op("move", SRC + "\\a\\s\\f.txt", DEST + "\\G\\f.txt", 4),
        Op("rename", SRC + "\\a", SRC + "\\b", 1),
        Op("rmdir", None, SRC + "\\b\\s"),  # после переименования папки — по новому пути
    ]


def test_rename_dir_with_in_place_descendant_dropped_rest_planned():
    root = DEST
    d = mk_dir(1, "G", loaded=True, new_name="H", root=root, path=DEST + "\\G")
    f = mk_file(2, "G\\f.txt", parent_id=1, group_id=1, root=root, path=DEST + "\\G\\f.txt")
    other = mk_file(3, "x\\o.txt", group_id=1, new_name="p.txt")
    plan = build_plan(mk_snap(files=[d, f, other], groups=[mk_group(1, "G")]), nothing)
    assert plan.ops == [Op("move", SRC + "\\x\\o.txt", DEST + "\\G\\p.txt", 3),
                        Op("rmdir", None, SRC + "\\x")]
    assert plan.summary["renames"] == 1  # o.txt -> p.txt переносом
    assert plan.summary["renames_skipped"] == 1  # G -> H не будет


def test_rename_in_place_conflict_back_to_own_name_is_no_op():
    # «a (2).pdf» переименован в «a.pdf», а «a.pdf» занят: unique_path вернул бы свой же путь
    f = mk_file(1, "a (2).pdf", group_id=1, path=DEST + "\\G\\a (2).pdf", new_name="a.pdf")
    on_disk = {ntpath.normcase(DEST + "\\G\\a.pdf"), ntpath.normcase(DEST + "\\G\\a (2).pdf")}
    plan = build_plan(mk_snap(files=[f], groups=[mk_group(1, "G")]),
                      lambda p: ntpath.normcase(p) in on_disk)
    assert plan.ops == []
    assert plan.summary["moves"] == 0
    assert plan.summary["renames_skipped"] == 1 and plan.summary["renames"] == 0


def test_rename_child_conflict_back_to_own_name_is_counted_skipped():
    # потомок едущей папки: «g (2).txt» -> «g.txt», а «g.txt» занят соседом — имя не изменится
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\g (2).txt", parent_id=1, new_name="g.txt")
    g = mk_file(3, "a\\g.txt", parent_id=1)
    plan = build_plan(mk_snap(files=[d, f, g], groups=[mk_group(1, "G")]), nothing)
    assert ops_of(plan, "rename") == []
    assert plan.summary["renames_skipped"] == 1


def test_renamed_dir_holding_destination_is_counted_skipped():
    root = "D:\\Share"
    outer = mk_dir(1, "A", root=root, loaded=True, new_name="Z")  # назначение внутри A
    snap = mk_snap(files=[outer], destination="D:\\Share\\A\\Dest")
    plan = build_plan(snap, nothing)
    assert plan.ops == []
    assert plan.summary["renames_skipped"] == 1


def test_renames_summary_counts_moves_and_rename_ops():
    d = mk_dir(1, "a", group_id=1, loaded=True)
    f = mk_file(2, "a\\f.txt", parent_id=1, new_name="g.txt")       # rename-операция
    m = mk_file(3, "x\\m.txt", group_id=1, new_name="n.txt")          # переименование переносом
    k = mk_dir(4, "y\\k", group_id=1, new_name="K2")                  # папка переносом
    plain = mk_file(5, "x\\p.txt", group_id=1)                        # без переименования
    plan = build_plan(mk_snap(files=[d, f, m, k, plain], groups=[mk_group(1, "G")]), nothing)
    assert plan.summary["renames"] == 3
    assert plan.summary["renames_skipped"] == 0


def test_rename_in_place_dir_conflict_back_to_own_name_is_no_op():
    d = mk_dir(1, "p (2)", group_id=1, path=DEST + "\\G\\p (2)", new_name="p")
    on_disk = {ntpath.normcase(DEST + "\\G\\p"), ntpath.normcase(DEST + "\\G\\p (2)")}
    plan = build_plan(mk_snap(files=[d], groups=[mk_group(1, "G")]),
                      lambda p: ntpath.normcase(p) in on_disk)
    assert plan.ops == []
    assert plan.summary["dirs"] == 0
    assert plan.summary["renames_skipped"] == 1


def test_rename_ops_change_plan_token():
    from sorter.planner import plan_token
    d = mk_dir(1, "a", loaded=True, new_name="b")
    d2 = mk_dir(1, "a", loaded=True, new_name="c")
    assert plan_token(build_plan(mk_snap(files=[d]), nothing)) != \
        plan_token(build_plan(mk_snap(files=[d2]), nothing))

import os
import shutil

import pytest

from sorter.scanner import UNSORTED, expand, scan

SUB = "sub"


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def files(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM files ORDER BY id")]


def item(conn, name):
    return conn.execute("SELECT * FROM files WHERE name=?", (name,)).fetchone()


def item_id(conn, name):
    return item(conn, name)["id"]


def expand_name(conn, name):
    return expand(conn, item_id(conn, name))


@pytest.fixture
def tmp_tree(tmp_path):
    src = tmp_path / "src"
    write(str(src / "a.txt"), "aaa")
    write(str(src / "sub" / "b.txt"), "bbbb")
    return {"src": str(src), "dest": str(tmp_path / "dest"), "root": str(tmp_path)}


def make_group(conn, name="G"):
    cur = conn.execute("INSERT INTO groups(name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def place(conn, fid, group_id):
    conn.execute("UPDATE files SET group_id=? WHERE id=?", (group_id, fid))
    conn.commit()


def tag(conn, fid, name="t"):
    conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (name,))
    tid = conn.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()[0]
    conn.execute("INSERT INTO file_tags VALUES (?, ?)", (fid, tid))
    conn.commit()


# ---------- ленивое дерево ----------

def test_scan_reads_only_first_level(tmp_tree, conn):
    r = scan(conn, [tmp_tree["src"]], None)
    rows = files(conn)
    assert {(f["rel_path"], f["kind"]) for f in rows} == {("a.txt", "file"), ("sub", "dir")}
    assert sorted(r.added) == sorted(f["id"] for f in rows)
    assert all(f["source_root"] == tmp_tree["src"] and f["parent_id"] is None for f in rows)
    sub = item(conn, "sub")
    assert sub["loaded"] == 0 and sub["size"] == 0 and sub["ext"] == ""
    a = item(conn, "a.txt")
    assert a["ext"] == "txt" and a["size"] == 3 and a["group_id"] is None
    assert item(conn, "b.txt") is None  # нераскрытая папка не читается


def test_expand_reads_children_and_marks_loaded(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    write(os.path.join(tmp_tree["src"], "sub", "inner", "deep.txt"))
    sid = item_id(conn, "sub")
    ids = expand(conn, sid)
    b, inner = item(conn, "b.txt"), item(conn, "inner")
    assert sorted(ids) == sorted([b["id"], inner["id"]])
    assert b["parent_id"] == sid and b["rel_path"] == r"sub\b.txt" and b["size"] == 4
    assert b["source_root"] == tmp_tree["src"] and b["path"] == os.path.join(tmp_tree["src"], "sub", "b.txt")
    assert inner["kind"] == "dir" and inner["loaded"] == 0 and inner["parent_id"] == sid
    assert item(conn, "sub")["loaded"] == 1
    assert item(conn, "deep.txt") is None  # только первый уровень
    assert not conn.in_transaction
    # повторное раскрытие ничего не дублирует
    assert sorted(expand(conn, sid)) == sorted(ids)
    assert len(files(conn)) == 4


def test_expand_vanished_folder_raises_and_deletes_nothing(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    before = files(conn)
    shutil.rmtree(os.path.join(tmp_tree["src"], "sub"))
    with pytest.raises(Exception, match="Не удалось открыть папку"):
        expand(conn, sid)
    assert files(conn) == before


def test_expand_network_error_raises_russian(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    sid = item_id(conn, "sub")
    before = files(conn)

    def fake(p):
        raise _net_error(str(p), 64)

    monkeypatch.setattr(scanner_module.os, "scandir", fake)
    with pytest.raises(Exception, match="Не удалось открыть папку"):
        expand(conn, sid)
    assert files(conn) == before


def test_expand_rejects_unknown_or_file(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    with pytest.raises(Exception, match="не найдена"):
        expand(conn, 99999)
    with pytest.raises(Exception, match="не папка"):
        expand(conn, item_id(conn, "a.txt"))


def test_expand_skips_destination(tmp_path, conn):
    src = str(tmp_path / "src")
    dest = os.path.join(src, "box", "dest")
    write(os.path.join(dest, "G", "x.txt"))
    write(os.path.join(src, "box", "y.txt"))
    State(conn).set_settings(destination=dest)
    scan(conn, [src], dest)
    expand_name(conn, "box")
    assert {f["name"] for f in files(conn)} == {"box", "y.txt"}


def test_rescan_reads_loaded_dirs_only(tmp_tree, conn):
    write(os.path.join(tmp_tree["src"], "other", "o.txt"))
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    write(os.path.join(tmp_tree["src"], "sub", "new.txt"), "n")
    write(os.path.join(tmp_tree["src"], "other", "new2.txt"), "n")
    r = scan(conn, [tmp_tree["src"]], None)
    new = item(conn, "new.txt")
    assert r.added == [new["id"]] and new["parent_id"] == item_id(conn, "sub")
    assert new["rel_path"] == r"sub\new.txt"
    assert item(conn, "new2.txt") is None and item(conn, "o.txt") is None


def test_loaded_child_dir_stays_loaded_and_is_rescanned(tmp_tree, conn):
    write(os.path.join(tmp_tree["src"], "sub", "inner", "c.txt"))
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    expand_name(conn, "inner")
    write(os.path.join(tmp_tree["src"], "sub", "inner", "d.txt"))
    os.remove(os.path.join(tmp_tree["src"], "sub", "inner", "c.txt"))
    cid = item_id(conn, "c.txt")
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [cid]
    d = item(conn, "d.txt")
    assert r.added == [d["id"]] and d["parent_id"] == item_id(conn, "inner")
    assert d["rel_path"] == r"sub\inner\d.txt"
    assert item(conn, "inner")["loaded"] == 1 and item(conn, "sub")["loaded"] == 1


def test_vanished_loaded_dir_drops_children_except_placed_existing(tmp_tree, conn):
    """Review Focus 3: раскрытую папку удалили на диске между сканами — её запись и записи
    потомков сняты, кроме разложенных, которые существуют (их не должен унести CASCADE)."""
    src, dest = tmp_tree["src"], tmp_tree["dest"]
    write(os.path.join(src, "sub", "c.txt"), "cc")
    write(os.path.join(src, "sub", "d.txt"), "ddd")
    write(os.path.join(src, "sub", "inner", "e.txt"), "eeee")
    scan(conn, [src], dest)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    expand_name(conn, "inner")
    g = make_group(conn)
    cid, did, eid = item_id(conn, "c.txt"), item_id(conn, "d.txt"), item_id(conn, "e.txt")
    # c.txt и e.txt уже перенесены в назначение (как после «Применить»), d.txt разложен, но остался в sub
    moved_c = os.path.join(dest, "G", "c.txt")
    moved_e = os.path.join(dest, "G", "e.txt")
    os.makedirs(os.path.dirname(moved_c))
    os.rename(os.path.join(src, "sub", "c.txt"), moved_c)
    os.rename(os.path.join(src, "sub", "inner", "e.txt"), moved_e)
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (moved_c, g, cid))
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (moved_e, g, eid))
    conn.commit()
    place(conn, did, g)
    tag(conn, cid)
    tag(conn, eid)
    doomed = {sid, did, item_id(conn, "b.txt"), item_id(conn, "inner")}

    shutil.rmtree(os.path.join(src, "sub"))
    r = scan(conn, [src], dest)

    assert sorted(r.removed) == sorted(doomed) and r.skipped_removals == 0
    left = {f["id"]: f for f in files(conn)}
    assert set(left) == {item_id(conn, "a.txt"), cid, eid}
    for fid, path in ((cid, moved_c), (eid, moved_e)):
        assert left[fid]["group_id"] == g and left[fid]["path"] == path
        assert left[fid]["parent_id"] is None  # ближайший уцелевший предок — корень источника
        assert conn.execute("SELECT COUNT(*) FROM file_tags WHERE file_id=?", (fid,)).fetchone()[0] == 1
    # следующий скан ничего не меняет
    r2 = scan(conn, [src], dest)
    assert (r2.added, r2.removed, r2.relinked, r2.updated) == ([], [], [], [])


def test_surviving_child_reparented_to_nearest_existing_ancestor(tmp_tree, conn):
    src, dest = tmp_tree["src"], tmp_tree["dest"]
    write(os.path.join(src, "sub", "inner", "e.txt"), "eeee")
    scan(conn, [src], dest)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    iid = item_id(conn, "inner")
    expand(conn, iid)
    eid = item_id(conn, "e.txt")
    g = make_group(conn)
    moved = os.path.join(dest, "G", "e.txt")
    os.makedirs(os.path.dirname(moved))
    os.rename(os.path.join(src, "sub", "inner", "e.txt"), moved)
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (moved, g, eid))
    conn.commit()
    shutil.rmtree(os.path.join(src, "sub", "inner"))  # sub на месте, inner пропала
    r = scan(conn, [src], dest)
    assert r.removed == [iid]
    assert item(conn, "e.txt")["parent_id"] == sid


def test_nested_vanished_loaded_dirs_removed_in_one_scan(tmp_tree, conn):
    src = tmp_tree["src"]
    write(os.path.join(src, "sub", "inner", "e.txt"))
    scan(conn, [src], None)
    expand_name(conn, "sub")
    expand_name(conn, "inner")
    shutil.rmtree(os.path.join(src, "sub"))
    scan(conn, [src], None)
    assert [f["name"] for f in files(conn)] == ["a.txt"]


def test_placed_dir_outside_roots_kept_if_exists(tmp_path, conn):
    src = str(tmp_path / "src")
    write(os.path.join(src, "a.txt"))
    old = tmp_path / "old"
    kept = str(old / "G" / "folder")
    os.makedirs(kept)
    gone = str(old / "G" / "gone_folder")
    g = make_group(conn)
    for p in (kept, gone):
        conn.execute("INSERT INTO files(path, source_root, rel_path, name, kind, group_id)"
                     " VALUES (?,?,?,?, 'dir', ?)", (p, src, os.path.basename(p), os.path.basename(p), g))
    conn.commit()
    r = scan(conn, [src], None)
    left = {f["path"] for f in files(conn)}
    assert kept in left and gone not in left
    assert len(r.removed) == 1


def test_placed_unloaded_dir_contents_not_read(tmp_path, conn):
    src, dest = str(tmp_path / "src"), str(tmp_path / "dest")
    write(os.path.join(src, "a.txt"))
    folder = os.path.join(dest, "G", "folder")
    write(os.path.join(folder, "inside.txt"))
    g = make_group(conn)
    conn.execute("INSERT INTO files(path, source_root, rel_path, name, kind, group_id)"
                 " VALUES (?,?,?,?, 'dir', ?)", (folder, src, "folder", "folder", g))
    conn.commit()
    scan(conn, [src], dest)
    assert item(conn, "inside.txt") is None and item(conn, "folder") is not None


def test_dir_rename_is_remove_and_add_not_relink(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    sid = item_id(conn, "sub")
    os.rename(os.path.join(tmp_tree["src"], "sub"), os.path.join(tmp_tree["src"], "renamed"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [sid] and r.relinked == [] and len(r.added) == 1
    assert item(conn, "renamed")["kind"] == "dir"


def test_loaded_dirs_of_removed_source_not_read(tmp_path, conn):
    s1, s2 = str(tmp_path / "s1"), str(tmp_path / "s2")
    write(os.path.join(s1, "d", "x.txt"))
    write(os.path.join(s2, "y.txt"))
    scan(conn, [s1], None)
    expand_name(conn, "d")
    write(os.path.join(s1, "d", "z.txt"))
    r = scan(conn, [s2], None)
    assert item(conn, "z.txt") is None  # источник убран — его папки не читаем
    assert r.removed == [] and item(conn, "x.txt") is not None  # записи на месте, файлы существуют


# ---------- перенесённые тесты итерации 1 ----------

def test_rescan_is_noop(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    r = scan(conn, [tmp_tree["src"]], None)
    assert (r.added, r.removed, r.relinked, r.updated) == ([], [], [], [])


def test_missing_placed_file_loses_label(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    g = make_group(conn)
    fid = item_id(conn, "a.txt")
    place(conn, fid, g)
    tag(conn, fid)
    os.remove(os.path.join(tmp_tree["src"], "a.txt"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [fid]
    assert conn.execute("SELECT 1 FROM files WHERE id=?", (fid,)).fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM file_tags").fetchone()[0] == 0


def test_relink_after_rename(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    g = make_group(conn)
    fid = item_id(conn, "a.txt")
    place(conn, fid, g)
    tag(conn, fid)
    old = os.path.join(tmp_tree["src"], "a.txt")
    new = os.path.join(tmp_tree["src"], "c.txt")
    os.rename(old, new)
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.relinked == [fid] and r.added == [] and r.removed == []
    row = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    assert row["path"] == new and row["name"] == "c.txt" and row["rel_path"] == "c.txt"
    assert row["group_id"] == g and row["parent_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM file_tags WHERE file_id=?", (fid,)).fetchone()[0] == 1


def test_relink_into_loaded_dir_updates_parent(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    fid = item_id(conn, "a.txt")
    place(conn, fid, make_group(conn))
    new = os.path.join(tmp_tree["src"], "sub", "a2.txt")
    os.rename(os.path.join(tmp_tree["src"], "a.txt"), new)
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.relinked == [fid] and r.added == [] and r.removed == []
    row = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    assert row["path"] == new and row["rel_path"] == r"sub\a2.txt" and row["parent_id"] == sid


def test_ambiguous_relink_is_remove_and_add(tmp_tree, conn):
    # два одинаковых по (size, mtime) файла пропали -> перепривязка неоднозначна
    s = tmp_tree["src"]
    p1, p2 = write(os.path.join(s, "p1.bin"), "zz"), write(os.path.join(s, "p2.bin"), "zz")
    os.utime(p1, ns=(10**18, 10**18))
    os.utime(p2, ns=(10**18, 10**18))
    scan(conn, [s], None)
    ids = [r[0] for r in conn.execute("SELECT id FROM files WHERE name LIKE 'p%'")]
    os.rename(p1, os.path.join(s, "q1.bin"))
    os.rename(p2, os.path.join(s, "q2.bin"))
    r = scan(conn, [s], None)
    assert sorted(r.removed) == sorted(ids) and len(r.added) == 2 and r.relinked == []


def test_updated_when_size_changes(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    fid = item_id(conn, "a.txt")
    write(os.path.join(tmp_tree["src"], "a.txt"), "much longer content")
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.updated == [fid]
    assert conn.execute("SELECT size FROM files WHERE id=?", (fid,)).fetchone()[0] == 19


def test_kind_change_file_to_dir(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    fid = item_id(conn, "a.txt")
    os.remove(os.path.join(tmp_tree["src"], "a.txt"))
    os.makedirs(os.path.join(tmp_tree["src"], "a.txt"))
    r = scan(conn, [tmp_tree["src"]], None)
    row = item(conn, "a.txt")
    assert r.updated == [fid] and row["kind"] == "dir" and row["size"] == 0 and row["loaded"] == 0


def test_destination_inside_source_not_ingested(tmp_tree, conn):
    dest = os.path.join(tmp_tree["src"], "dest")
    write(os.path.join(dest, "G", "x.txt"))
    scan(conn, [tmp_tree["src"]], dest)
    assert {f["name"] for f in files(conn)} == {"a.txt", "sub"}


def test_unsorted_folder_is_a_root(tmp_tree, conn):
    dest = os.path.join(tmp_tree["src"], "dest")
    y = write(os.path.join(dest, UNSORTED, "sub", "y.txt"))
    write(os.path.join(dest, "G", "x.txt"))
    scan(conn, [tmp_tree["src"]], dest)
    unsorted_root = os.path.join(dest, UNSORTED)
    usub = conn.execute("SELECT * FROM files WHERE path=?", (os.path.join(unsorted_root, "sub"),)).fetchone()
    assert usub["kind"] == "dir" and usub["parent_id"] is None
    assert usub["source_root"] == unsorted_root and usub["rel_path"] == "sub"
    expand(conn, usub["id"])
    row = item(conn, "y.txt")
    assert row["rel_path"] == r"sub\y.txt" and row["parent_id"] == usub["id"]
    assert row["source_root"] == unsorted_root and row["path"] == y
    assert conn.execute("SELECT COUNT(*) FROM files WHERE name IN ('x.txt', 'G', ?)", (UNSORTED,)).fetchone()[0] == 0


def test_unsorted_folder_outside_source(tmp_tree, conn):
    y = write(os.path.join(tmp_tree["dest"], UNSORTED, "y.txt"))
    scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    assert conn.execute("SELECT path FROM files WHERE name='y.txt'").fetchone()[0] == y


def test_unsorted_folder_deleted_removes_its_records(tmp_tree, conn):
    write(os.path.join(tmp_tree["dest"], UNSORTED, "y.txt"))
    scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    yid = item_id(conn, "y.txt")
    shutil.rmtree(os.path.join(tmp_tree["dest"], UNSORTED))
    r = scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    assert r.removed == [yid]


def test_placed_file_in_destination_kept(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    fid = item_id(conn, "a.txt")
    g = make_group(conn)
    new = os.path.join(tmp_tree["dest"], "G", "a.txt")
    os.makedirs(os.path.dirname(new))
    os.rename(os.path.join(tmp_tree["src"], "a.txt"), new)
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (new, g, fid))
    conn.commit()
    r = scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    assert r.removed == [] and r.added == [] and r.updated == []
    assert conn.execute("SELECT group_id FROM files WHERE id=?", (fid,)).fetchone()[0] == g


def test_placed_loaded_dir_in_destination_is_rescanned(tmp_tree, conn):
    src, dest = tmp_tree["src"], tmp_tree["dest"]
    scan(conn, [src], dest)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    bid = item_id(conn, "b.txt")
    g = make_group(conn)
    new = os.path.join(dest, "G", "sub")
    os.makedirs(os.path.dirname(new))
    os.rename(os.path.join(src, "sub"), new)
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (new, g, sid))
    conn.execute("UPDATE files SET path=? WHERE id=?", (os.path.join(new, "b.txt"), bid))
    conn.commit()
    write(os.path.join(new, "late.txt"))
    r = scan(conn, [src], dest)
    late = item(conn, "late.txt")
    assert r.removed == [] and r.added == [late["id"]]
    assert late["parent_id"] == sid and late["rel_path"] == r"sub\late.txt"
    assert late["path"] == os.path.join(new, "late.txt")


def test_unreadable_source_keeps_records(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    n = len(files(conn))
    shutil.move(tmp_tree["src"], tmp_tree["src"] + "_gone")
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and len(files(conn)) == n


def test_progress_every_500(tmp_tree, conn):
    for i in range(1001):
        write(os.path.join(tmp_tree["src"], f"f{i}.dat"), "")
    calls = []
    scan(conn, [tmp_tree["src"]], None, progress=calls.append)
    assert calls == [500, 1000]  # 1001 + a.txt + sub = 1003 элемента


def test_destination_equal_to_source(tmp_path, conn):
    d = str(tmp_path / "D")
    write(os.path.join(d, "G", "x.txt"))
    write(os.path.join(d, UNSORTED, "y.txt"))
    r = scan(conn, [d], d)
    rows = files(conn)
    assert [f["name"] for f in rows] == ["y.txt"] and len(r.added) == 1
    assert rows[0]["rel_path"] == "y.txt"
    assert rows[0]["source_root"] == os.path.join(d, UNSORTED)


def test_failed_write_rolls_back(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    before = files(conn)
    write(os.path.join(tmp_tree["src"], "a.txt"), "changed size")   # updated
    os.remove(os.path.join(tmp_tree["src"], "sub", "b.txt"))         # removed
    write(os.path.join(tmp_tree["src"], "new.txt"), "n")             # insert -> boom
    conn.execute("CREATE TRIGGER boom BEFORE INSERT ON files "
                 "BEGIN SELECT RAISE(ABORT, 'boom'); END")
    conn.commit()
    with pytest.raises(Exception, match="boom"):
        scan(conn, [tmp_tree["src"]], None)
    assert not conn.in_transaction
    assert files(conn) == before


def test_expand_failed_write_rolls_back(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    before = files(conn)
    conn.execute("CREATE TRIGGER boom BEFORE INSERT ON files "
                 "BEGIN SELECT RAISE(ABORT, 'boom'); END")
    conn.commit()
    with pytest.raises(Exception, match="boom"):
        expand_name(conn, "sub")
    assert not conn.in_transaction
    assert files(conn) == before


def test_deleted_subfolder_removes_records(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    bid, sid = item_id(conn, "b.txt"), item_id(conn, "sub")
    shutil.rmtree(os.path.join(tmp_tree["src"], "sub"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert sorted(r.removed) == sorted([bid, sid])


# ---------- финальное ревью итерации 1: смена назначения, сетевые сбои, тормоз массового удаления ----------

from sorter import applier, scanner as scanner_module
from sorter.planner import build_plan
from sorter.state import State


def _apply(conn, state, log_dir):
    plan = build_plan(state.snapshot(), os.path.exists)
    run_id = applier.start_run(conn, plan)
    return applier.execute(conn, run_id, applier.RealFs(), log_dir=log_dir)


def test_destination_change_keeps_applied_records_and_replans_to_new_dest(tmp_path, conn):
    src, d1, d2 = (str(tmp_path / n) for n in ("src", "d1", "d2"))
    write(os.path.join(src, "a.txt"), "a")
    write(os.path.join(src, "b.txt"), "bb")
    os.makedirs(d1)
    os.makedirs(d2)
    st = State(conn)
    st.set_settings(sources=[src], destination=d1)
    scan(conn, [src], d1)
    g = st.create_group("G")
    tg = st.create_tag("т")
    fa = next(f["id"] for f in st.file_dicts() if f["name"] == "a.txt")
    st.assign_files([fa], g["id"])
    st.attach_tag(tg["id"], "file", [fa])
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == [] and res.moved == 2
    scan(conn, [src], d1)
    before = {f["id"]: (f["path"], f["group_id"], f["tags"]) for f in st.file_dicts()}
    assert len(before) == 2

    st.set_settings(destination=d2)
    r = scan(conn, [src], d2)
    assert r.removed == [] and r.added == []
    after = {f["id"]: (f["path"], f["group_id"], f["tags"]) for f in st.file_dicts()}
    assert after == before  # раскладка и теги на месте

    plan = build_plan(st.snapshot(), os.path.exists)
    moves = {o.file_id: o.dst for o in plan.ops if o.kind == "move"}
    assert moves == {fa: os.path.join(d2, "G", "a.txt"),
                     next(i for i in before if i != fa): os.path.join(d2, UNSORTED, "b.txt")}


def test_record_outside_walked_roots_removed_only_if_absence_confirmed(tmp_path, conn):
    src = str(tmp_path / "src")
    write(os.path.join(src, "a.txt"))
    old = tmp_path / "old"
    kept = write(str(old / "G" / "kept.txt"))
    gone_parent_ok = str(old / "G" / "gone.txt")          # папка есть, файла нет
    gone_dir = str(old / "Нет" / "gone2.txt")             # папки нет, том доступен
    for p in (kept, gone_parent_ok, gone_dir):
        conn.execute("INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns)"
                     " VALUES (?,?,?,?,?,?,?)", (p, src, os.path.basename(p), os.path.basename(p), "txt", 9, 9))
    conn.commit()
    r = scan(conn, [src], None)
    left = {f["path"] for f in files(conn)}
    assert kept in left
    assert gone_parent_ok not in left and gone_dir not in left
    assert len(r.removed) == 2


def _net_error(path, winerror=53):
    return OSError(None, "Не найден сетевой путь", path, winerror)


def test_network_error_on_loaded_subfolder_keeps_records(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    n = len(files(conn))
    sub = os.path.join(tmp_tree["src"], "sub")
    real = os.scandir

    for code in (53, 67, 206, 64, 1231, 59):
        err = _net_error(sub, code)
        assert isinstance(err, FileNotFoundError) or code in (64, 1231, 59)

        def fake(p, _err=err):
            if os.path.normcase(str(p)).endswith(os.path.normcase(os.sep + "sub")):
                raise _err
            return real(p)

        monkeypatch.setattr(scanner_module.os, "scandir", fake)
        r = scan(conn, [tmp_tree["src"]], None)
        assert r.removed == [] and len(files(conn)) == n, code


def test_network_error_on_source_keeps_records(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    n = len(files(conn))

    def fake(p):
        raise _net_error(str(p), 53)

    monkeypatch.setattr(scanner_module.os, "scandir", fake)
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and len(files(conn)) == n


def test_subfolder_not_found_but_parent_unreachable_keeps_records(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    n = len(files(conn))
    real_scandir, real_isdir = os.scandir, os.path.isdir
    sub = os.path.normcase(os.path.join(tmp_tree["src"], "sub"))

    def fake_scandir(p):
        if os.path.normcase(str(p)).endswith(sub):
            raise FileNotFoundError(2, "нет", str(p))
        return real_scandir(p)

    monkeypatch.setattr(scanner_module.os, "scandir", fake_scandir)
    monkeypatch.setattr(scanner_module.os.path, "isdir",
                        lambda p: False if os.path.normcase(str(p)).endswith(os.path.normcase(tmp_tree["src"])) else real_isdir(p))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and len(files(conn)) == n


def test_unstatable_entry_keeps_record(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    n = len(files(conn))
    real_scandir = os.scandir

    class Entry:
        def __init__(self, e):
            self._e = e
            self.name, self.path = e.name, e.path

        def is_dir(self, follow_symlinks=True):
            if self.name == "sub":
                raise _net_error(self.path, 64)
            return self._e.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, follow_symlinks=True):
            return self._e.is_file(follow_symlinks=follow_symlinks)

        def stat(self, follow_symlinks=True):
            if self.name in ("a.txt", "b.txt"):
                raise _net_error(self.path, 64)
            return self._e.stat(follow_symlinks=follow_symlinks)

    class It:
        def __init__(self, p):
            self._it = real_scandir(p)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self._it.close()

        def __iter__(self):
            return (Entry(e) for e in self._it)

    monkeypatch.setattr(scanner_module.os, "scandir", It)
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and len(files(conn)) == n


def test_mass_removal_brake(tmp_tree, conn):
    for i in range(60):
        write(os.path.join(tmp_tree["src"], "big", f"f{i}.txt"), "z" * i)
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "big")
    n = len(files(conn))
    assert n == 63  # a.txt, sub, big + 60
    shutil.rmtree(os.path.join(tmp_tree["src"], "big"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and r.skipped_removals == 61  # big + 60 файлов
    assert len(files(conn)) == n


def test_small_removal_not_braked(tmp_tree, conn):
    for i in range(60):
        write(os.path.join(tmp_tree["src"], "big", f"f{i}.txt"), "z" * i)
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "big")
    for i in range(10):
        os.remove(os.path.join(tmp_tree["src"], "big", f"f{i}.txt"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert len(r.removed) == 10 and r.skipped_removals == 0


def test_long_paths_are_walked(tmp_path, conn):
    src = str(tmp_path / "src")
    deep = src
    while len(deep) < 300:
        deep = os.path.join(deep, "d" * 40)
    long_file = os.path.join(deep, "x.txt")
    os.makedirs(applier._long(deep))
    with open(applier._long(long_file), "w", encoding="utf-8") as f:
        f.write("x")
    os.makedirs(applier._long(os.path.join(deep, "inner")))
    with open(applier._long(os.path.join(deep, "inner", "y.txt")), "w", encoding="utf-8") as f:
        f.write("yy")
    scan(conn, [deep], None)  # корень источника — длинный путь
    assert {f["path"] for f in files(conn)} == {long_file, os.path.join(deep, "inner")}
    expand_name(conn, "inner")
    assert item(conn, "y.txt")["path"] == os.path.join(deep, "inner", "y.txt")
    r = scan(conn, [deep], None)
    assert r.removed == [] and r.added == []
    # длинная раскрытая папка удалена — подтверждённая пропажа
    shutil.rmtree(applier._long(os.path.join(deep, "inner")))
    r = scan(conn, [deep], None)
    assert len(r.removed) == 2


# ---------- ревью Task 2 ----------

def test_destination_set_over_existing_items_is_not_read(tmp_path, conn):
    """Назначение выбрали внутри уже раскрытой части источника: папка назначения и её
    группы не читаются, разложенная запись самой папки и её метка не теряются."""
    src = str(tmp_path / "src")
    dest = os.path.join(src, "Out")
    write(os.path.join(dest, "G", "x.txt"))
    scan(conn, [src], None)
    did = item_id(conn, "Out")
    expand(conn, did)
    gid = item_id(conn, "G")
    expand(conn, gid)
    xid = item_id(conn, "x.txt")
    lab = make_group(conn, "L")
    place(conn, did, lab)
    tag(conn, did)
    write(os.path.join(dest, "G", "y.txt"))
    r = scan(conn, [src], dest)
    assert item(conn, "y.txt") is None  # группы назначения не читаются
    out = item(conn, "Out")
    assert out is not None and out["id"] == did and out["group_id"] == lab
    assert conn.execute("SELECT COUNT(*) FROM file_tags WHERE file_id=?", (did,)).fetchone()[0] == 1
    # неразложенное внутри назначения не удаляется, пока лежит на диске (его увезёт план)
    assert r.removed == [] and item(conn, "G")["id"] == gid and item(conn, "x.txt")["id"] == xid
    r2 = scan(conn, [src], dest)
    assert (r2.added, r2.removed, r2.relinked, r2.updated) == ([], [], [], [])


def test_unplaced_records_under_destination_kept_while_on_disk(tmp_path, conn):
    src, dest = str(tmp_path / "src"), str(tmp_path / "dest")
    write(os.path.join(src, "a.txt"))
    write(os.path.join(dest, "G", "p.txt"))
    write(os.path.join(dest, "G", "u.txt"))
    g = make_group(conn)
    for name, grp in (("p.txt", g), ("u.txt", None)):
        p = os.path.join(dest, "G", name)
        conn.execute("INSERT INTO files(path, source_root, rel_path, name, ext, group_id) VALUES (?,?,?,?,?,?)",
                     (p, src, name, name, "txt", grp))
    conn.commit()
    pid, uid = item_id(conn, "p.txt"), item_id(conn, "u.txt")
    r = scan(conn, [src], dest)
    assert r.removed == [] and item(conn, "p.txt")["id"] == pid and item(conn, "u.txt")["id"] == uid
    os.remove(os.path.join(dest, "G", "u.txt"))
    r = scan(conn, [src], dest)
    assert r.removed == [uid] and item(conn, "p.txt")["id"] == pid


def test_moved_subfolder_relinks(tmp_tree, conn):
    """Раскрытую папку переименовали: те же записи (id, метки, теги, loaded) на новых путях."""
    src = tmp_tree["src"]
    write(os.path.join(src, "sub", "inner", "c.txt"), "cc")
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    iid = item_id(conn, "inner")
    expand(conn, iid)
    bid, cid = item_id(conn, "b.txt"), item_id(conn, "c.txt")
    g = make_group(conn)
    place(conn, bid, g)
    tag(conn, bid)
    place(conn, iid, g)
    shutil.move(os.path.join(src, "sub"), os.path.join(src, "moved"))
    write(os.path.join(src, "moved", "inner", "late.txt"))
    r = scan(conn, [src], None)
    assert r.removed == [] and sid in r.relinked
    moved = os.path.join(src, "moved")
    s = item(conn, "sub") or conn.execute("SELECT * FROM files WHERE id=?", (sid,)).fetchone()
    assert s["path"] == moved and s["name"] == "moved" and s["rel_path"] == "moved" and s["loaded"] == 1
    b = conn.execute("SELECT * FROM files WHERE id=?", (bid,)).fetchone()
    assert b["path"] == os.path.join(moved, "b.txt") and b["rel_path"] == r"moved\b.txt"
    assert b["group_id"] == g and b["parent_id"] == sid
    assert conn.execute("SELECT COUNT(*) FROM file_tags WHERE file_id=?", (bid,)).fetchone()[0] == 1
    i = conn.execute("SELECT * FROM files WHERE id=?", (iid,)).fetchone()
    assert i["path"] == os.path.join(moved, "inner") and i["loaded"] == 1 and i["group_id"] == g
    c = conn.execute("SELECT * FROM files WHERE id=?", (cid,)).fetchone()
    assert c["path"] == os.path.join(moved, "inner", "c.txt") and c["rel_path"] == r"moved\inner\c.txt"
    late = item(conn, "late.txt")  # перенесённый уровень прочитан в этом же скане
    assert r.added == [late["id"]] and late["parent_id"] == iid and late["rel_path"] == r"moved\inner\late.txt"
    r2 = scan(conn, [src], None)
    assert (r2.added, r2.removed, r2.relinked, r2.updated) == ([], [], [], [])


def test_renamed_dir_without_common_children_not_relinked(tmp_tree, conn):
    src = tmp_tree["src"]
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    bid = item_id(conn, "b.txt")
    shutil.rmtree(os.path.join(src, "sub"))
    write(os.path.join(src, "other", "z.txt"))
    r = scan(conn, [src], None)
    assert sorted(r.removed) == sorted([sid, bid]) and r.relinked == []
    assert item(conn, "other")["loaded"] == 0 and item(conn, "z.txt") is None


def test_renamed_dir_ambiguous_new_dirs_not_relinked(tmp_tree, conn):
    src = tmp_tree["src"]
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    shutil.move(os.path.join(src, "sub"), os.path.join(src, "moved"))
    write(os.path.join(src, "second", "b.txt"))
    r = scan(conn, [src], None)
    assert sid in r.removed and sid not in r.relinked


def test_dir_relink_prefix_ignores_like_wildcards(tmp_tree, conn):
    src = tmp_tree["src"]
    write(os.path.join(src, "a%_b", "f.txt"))
    write(os.path.join(src, "aZZb", "g.txt"))
    scan(conn, [src], None)
    expand_name(conn, "a%_b")
    expand_name(conn, "aZZb")
    g_path = item(conn, "g.txt")["path"]
    shutil.move(os.path.join(src, "a%_b"), os.path.join(src, "renamed"))
    r = scan(conn, [src], None)
    assert r.removed == []
    assert item(conn, "g.txt")["path"] == g_path
    assert item(conn, "f.txt")["path"] == os.path.join(src, "renamed", "f.txt")


def test_unplaced_found_record_adopts_level_parent(tmp_tree, conn):
    src = tmp_tree["src"]
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    bid = item_id(conn, "b.txt")
    conn.execute("UPDATE files SET parent_id=NULL WHERE id=?", (bid,))
    conn.commit()
    r = scan(conn, [src], None)
    assert r.updated == [bid] and item(conn, "b.txt")["parent_id"] == sid


def test_expand_matches_case_insensitively_and_returns_children(tmp_tree, conn):
    src = tmp_tree["src"]
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    upper = os.path.join(src, "sub", "B.TXT")
    conn.execute("INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, parent_id)"
                 " VALUES (?,?,?,?,?,?,?,NULL)", (upper, src, r"sub\B.TXT", "B.TXT", "txt", 4, 1))
    conn.commit()
    uid = item_id(conn, "B.TXT")
    ids = expand(conn, sid)
    assert ids == [uid] and len(files(conn)) == 3  # дубль не вставлен
    assert item(conn, "B.TXT")["parent_id"] == sid


# ---------- финальное ревью итерации 2 ----------

def _applied_into_group(tmp_path, conn):
    """report.docx и папка Proj применены в группу G (с тегом)."""
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    write(os.path.join(src, "report.docx"), "r")
    write(os.path.join(src, "Proj", "a.txt"), "a")
    os.makedirs(dest)
    st = State(conn)
    st.set_settings(sources=[src], destination=dest)
    scan(conn, [src], dest)
    g = st.create_group("G")
    t = st.create_tag("важно")
    ids = [item_id(conn, "report.docx"), item_id(conn, "Proj")]
    st.assign_files(ids, g["id"])
    st.attach_tag(t["id"], "file", ids)
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == [] and res.moved == 1 and res.moved_dirs == 1
    scan(conn, [src], dest)
    return src, dest, st, g, ids


def _assert_unplaced_applied_survive(tmp_path, conn, src, dest, st, ids):
    r = scan(conn, [src], dest)
    assert r.removed == []
    rows = {f["id"]: f for f in st.file_dicts()}
    assert set(ids) <= set(rows)
    assert all(rows[i]["tags"] for i in ids)  # теги на месте
    plan = build_plan(st.snapshot(), os.path.exists)
    dsts = {o.file_id: o.dst for o in plan.ops if o.kind in ("move", "move_dir")}
    assert dsts == {ids[0]: os.path.join(dest, UNSORTED, "report.docx"),
                    ids[1]: os.path.join(dest, UNSORTED, "Proj")}
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == []
    assert os.path.isfile(os.path.join(dest, UNSORTED, "report.docx"))
    assert os.path.isfile(os.path.join(dest, UNSORTED, "Proj", "a.txt"))
    r = scan(conn, [src], dest)
    assert r.removed == []
    rows = {f["id"]: f for f in st.file_dicts()}
    assert all(rows[i]["tags"] for i in ids)


def test_disbanded_group_keeps_applied_items_and_replans_them_to_unsorted(tmp_path, conn):
    src, dest, st, g, ids = _applied_into_group(tmp_path, conn)
    st.disband_group(g["id"])
    _assert_unplaced_applied_survive(tmp_path, conn, src, dest, st, ids)


def test_applied_items_dragged_back_to_panel_keep_records(tmp_path, conn):
    src, dest, st, g, ids = _applied_into_group(tmp_path, conn)
    st.assign_files(ids, None)
    _assert_unplaced_applied_survive(tmp_path, conn, src, dest, st, ids)


def test_unplaced_applied_item_removed_only_when_confirmed_gone(tmp_path, conn):
    src, dest, st, g, ids = _applied_into_group(tmp_path, conn)
    st.assign_files(ids, None)
    os.remove(os.path.join(dest, "G", "report.docx"))
    r = scan(conn, [src], dest)
    assert r.removed == [ids[0]]
    assert item(conn, "Proj")["id"] == ids[1]


def test_void_child_of_trashed_folder_ends_in_unsorted_on_disk(tmp_path, conn):
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    write(os.path.join(src, "F", "keep.txt"), "k")
    write(os.path.join(src, "F", "junk.txt"), "j")
    os.makedirs(dest)
    st = State(conn)
    st.set_settings(sources=[src], destination=dest)
    scan(conn, [src], dest)
    expand_name(conn, "F")
    st.assign_files([item_id(conn, "keep.txt")], None, 100, 100)
    st.assign_files([item_id(conn, "F")], st.trash_group_id())
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == []
    assert os.path.isfile(os.path.join(dest, UNSORTED, "F", "keep.txt"))
    assert not os.path.exists(os.path.join(dest, "!УДАЛЕНИЕ!", "F", "keep.txt"))
    assert os.path.isfile(os.path.join(dest, "!УДАЛЕНИЕ!", "F", "junk.txt"))


def test_items_landing_inside_moving_unsorted_dir_stay_in_unsorted_on_disk(tmp_path, conn):
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    uns = os.path.join(dest, UNSORTED)
    write(os.path.join(uns, "x", "old.txt"), "o")
    write(os.path.join(src, "x", "y", "z", "n.txt"), "n")
    write(os.path.join(src, "x", "y", "z", "w", "deep.txt"), "d")
    st = State(conn)
    st.set_settings(sources=[src], destination=dest)
    scan(conn, [src], dest)
    for rel in ("x", os.path.join("x", "y"), os.path.join("x", "y", "z")):
        expand(conn, conn.execute("SELECT id FROM files WHERE path=?", (os.path.join(src, rel),)).fetchone()[0])
    g = st.create_group("G")
    ux = conn.execute("SELECT id FROM files WHERE path=?", (os.path.join(uns, "x"),)).fetchone()[0]
    st.assign_files([ux], g["id"])
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == []
    assert os.path.isfile(os.path.join(dest, "G", "x", "old.txt"))
    assert os.path.isfile(os.path.join(uns, "x", "y", "z", "n.txt"))
    assert os.path.isfile(os.path.join(uns, "x", "y", "z", "w", "deep.txt"))
    assert not os.path.exists(os.path.join(dest, "G", "x", "y"))


def test_items_moved_to_unsorted_belong_to_unsorted_root_after_apply_and_scan(tmp_path, conn):
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    uns = os.path.join(dest, UNSORTED)
    write(os.path.join(src, "A", "B", "X", "deep.txt"))
    write(os.path.join(src, "A", "B", "f.txt"))
    write(os.path.join(src, "G1", "g.txt"))
    os.makedirs(dest)
    st = State(conn)
    st.set_settings(sources=[src], destination=dest)
    scan(conn, [src], dest)
    expand_name(conn, "A")
    expand_name(conn, "B")
    g = st.create_group("Grp")
    st.assign_files([item_id(conn, "G1")], g["id"])
    res = _apply(conn, st, str(tmp_path / "logs"))
    assert res.failed == []
    for when in ("after apply", "after scan"):
        for name in ("X", "f.txt"):
            r = item(conn, name)
            assert r["source_root"] == uns and r["path"].startswith(uns + os.sep), (when, name)
            assert r["rel_path"] == os.path.relpath(r["path"], uns), (when, name)
        # ни одна запись не числится под старым источником, лёжа в «Не распределённое»
        assert conn.execute("SELECT COUNT(*) FROM files WHERE source_root=? AND substr(path,1,?)=?",
                            (src, len(uns), uns)).fetchone()[0] == 0
        scan(conn, [src], dest)


def _rename_sub_setup(conn, src, names):
    for n, text in names.items():
        write(os.path.join(src, "sub", n), text)
    scan(conn, [src], None)
    sid = item_id(conn, "sub")
    expand(conn, sid)
    return sid


def test_renamed_dir_sharing_only_desktop_ini_not_relinked(tmp_tree, conn):
    src = tmp_tree["src"]
    sid = _rename_sub_setup(conn, src, {"desktop.ini": "[x]", "Thumbs.db": "t"})
    shutil.rmtree(os.path.join(src, "sub"))
    write(os.path.join(src, "other", "desktop.ini"), "[x]")
    write(os.path.join(src, "other", "Thumbs.db"), "t")
    write(os.path.join(src, "other", "z.txt"))
    r = scan(conn, [src], None)
    assert sid in r.removed and r.relinked == []


def test_renamed_dir_relinked_by_majority_of_names_without_file_match(tmp_tree, conn):
    src = tmp_tree["src"]
    sid = _rename_sub_setup(conn, src, {"c.txt": "c"})  # дети: b.txt, c.txt
    shutil.move(os.path.join(src, "sub"), os.path.join(src, "moved"))
    for n in ("b.txt", "c.txt"):  # содержимое изменилось: (имя, размер, время) не совпадает
        write(os.path.join(src, "moved", n), "changed-" * 10)
    r = scan(conn, [src], None)
    assert sid in r.relinked and r.removed == []


def test_renamed_dir_minority_names_without_file_match_not_relinked(tmp_tree, conn):
    src = tmp_tree["src"]
    sid = _rename_sub_setup(conn, src, {"c.txt": "c", "d.txt": "d"})  # b, c, d
    shutil.rmtree(os.path.join(src, "sub"))
    write(os.path.join(src, "other", "b.txt"), "different-size")
    write(os.path.join(src, "other", "q.txt"))
    r = scan(conn, [src], None)
    assert sid in r.removed and r.relinked == []


def test_dir_relink_skipped_when_known_record_under_new_path(tmp_tree, conn):
    """Под новым путём уже есть известная запись: перепривязка дала бы конфликт UNIQUE
    (и откат всего скана) — она пропускается, скан проходит."""
    src = tmp_tree["src"]
    sid = _rename_sub_setup(conn, src, {})
    shutil.move(os.path.join(src, "sub"), os.path.join(src, "moved"))
    stale = os.path.join(src, "moved", "b.txt")
    g = make_group(conn)
    conn.execute("INSERT INTO files(path, source_root, rel_path, name, ext, group_id) VALUES (?,?,?,?,?,?)",
                 (stale, src, os.path.join("moved", "b.txt"), "b.txt", "txt", g))
    conn.commit()
    r = scan(conn, [src], None)
    assert sid not in r.relinked
    assert conn.execute("SELECT COUNT(*) FROM files WHERE path=?", (stale,)).fetchone()[0] == 1


def test_relinked_dir_keeps_its_system_file_records(tmp_tree, conn):
    src = tmp_tree["src"]
    sid = _rename_sub_setup(conn, src, {"desktop.ini": "[x]"})
    ini = item_id(conn, "desktop.ini")
    shutil.move(os.path.join(src, "sub"), os.path.join(src, "moved"))
    r = scan(conn, [src], None)
    assert sid in r.relinked and r.removed == [] and r.added == []
    assert item(conn, "desktop.ini")["id"] == ini


def test_scan_collects_unreadable_dir_errors(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    expand_name(conn, "sub")
    real = scanner_module.os.scandir

    def fake(p):
        if os.path.basename(str(p).rstrip("\\/")) == "sub":
            raise PermissionError(13, "Отказано в доступе")
        return real(p)

    monkeypatch.setattr(scanner_module.os, "scandir", fake)
    r = scan(conn, [tmp_tree["src"]], None)
    assert len(r.errors) == 1
    path, reason = r.errors[0]
    assert path.endswith("sub") and "Отказано" in reason

import os

import pytest

from sorter.scanner import UNSORTED, scan

SUB = "sub"


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def files(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM files ORDER BY id")]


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


def test_scan_adds_recursively(tmp_tree, conn):
    r = scan(conn, [tmp_tree["src"]], None)
    rows = files(conn)
    assert {f["rel_path"] for f in rows} == {"a.txt", r"sub\b.txt"}
    assert sorted(r.added) == sorted(f["id"] for f in rows)
    assert all(f["source_root"] == tmp_tree["src"] for f in rows)
    b = next(f for f in rows if f["name"] == "b.txt")
    assert b["ext"] == "txt" and b["size"] == 4 and b["group_id"] is None


def test_rescan_is_noop(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    r = scan(conn, [tmp_tree["src"]], None)
    assert (r.added, r.removed, r.relinked, r.updated) == ([], [], [], [])


def test_missing_placed_file_loses_label(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    g = make_group(conn)
    fid = conn.execute("SELECT id FROM files WHERE name='a.txt'").fetchone()[0]
    conn.execute("UPDATE files SET group_id=? WHERE id=?", (g, fid))
    conn.execute("INSERT INTO tags(name) VALUES ('t')")
    conn.execute("INSERT INTO file_tags VALUES (?, 1)", (fid,))
    conn.commit()
    os.remove(os.path.join(tmp_tree["src"], "a.txt"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [fid]
    assert conn.execute("SELECT 1 FROM files WHERE id=?", (fid,)).fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM file_tags").fetchone()[0] == 0


def test_relink_after_rename(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    g = make_group(conn)
    fid = conn.execute("SELECT id FROM files WHERE name='a.txt'").fetchone()[0]
    conn.execute("UPDATE files SET group_id=? WHERE id=?", (g, fid))
    conn.execute("INSERT INTO tags(name) VALUES ('t')")
    conn.execute("INSERT INTO file_tags VALUES (?, 1)", (fid,))
    conn.commit()
    old = os.path.join(tmp_tree["src"], "a.txt")
    new = os.path.join(tmp_tree["src"], "c.txt")
    os.rename(old, new)
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.relinked == [fid] and r.added == [] and r.removed == []
    row = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    assert row["path"] == new and row["name"] == "c.txt" and row["rel_path"] == "c.txt"
    assert row["group_id"] == g
    assert conn.execute("SELECT COUNT(*) FROM file_tags WHERE file_id=?", (fid,)).fetchone()[0] == 1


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
    fid = conn.execute("SELECT id FROM files WHERE name='a.txt'").fetchone()[0]
    write(os.path.join(tmp_tree["src"], "a.txt"), "much longer content")
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.updated == [fid]
    assert conn.execute("SELECT size FROM files WHERE id=?", (fid,)).fetchone()[0] == 19


def test_destination_inside_source_not_ingested(tmp_tree, conn):
    dest = os.path.join(tmp_tree["src"], "dest")
    write(os.path.join(dest, "G", "x.txt"))
    scan(conn, [tmp_tree["src"]], dest)
    assert {f["name"] for f in files(conn)} == {"a.txt", "b.txt"}


def test_unsorted_folder_is_a_root(tmp_tree, conn):
    dest = os.path.join(tmp_tree["src"], "dest")
    y = write(os.path.join(dest, UNSORTED, "sub", "y.txt"))
    write(os.path.join(dest, "G", "x.txt"))
    scan(conn, [tmp_tree["src"]], dest)
    row = conn.execute("SELECT * FROM files WHERE name='y.txt'").fetchone()
    assert row["rel_path"] == r"sub\y.txt"
    assert row["source_root"] == os.path.join(dest, UNSORTED) and row["path"] == y
    assert conn.execute("SELECT COUNT(*) FROM files WHERE name='x.txt'").fetchone()[0] == 0


def test_unsorted_folder_outside_source(tmp_tree, conn):
    y = write(os.path.join(tmp_tree["dest"], UNSORTED, "y.txt"))
    scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    assert conn.execute("SELECT path FROM files WHERE name='y.txt'").fetchone()[0] == y


def test_placed_file_in_destination_kept(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    fid = conn.execute("SELECT id FROM files WHERE name='a.txt'").fetchone()[0]
    g = make_group(conn)
    new = os.path.join(tmp_tree["dest"], "G", "a.txt")
    os.makedirs(os.path.dirname(new))
    os.rename(os.path.join(tmp_tree["src"], "a.txt"), new)
    conn.execute("UPDATE files SET path=?, group_id=? WHERE id=?", (new, g, fid))
    conn.commit()
    r = scan(conn, [tmp_tree["src"]], tmp_tree["dest"])
    assert r.removed == [] and r.added == [] and r.updated == []
    assert conn.execute("SELECT group_id FROM files WHERE id=?", (fid,)).fetchone()[0] == g


def test_unreadable_source_keeps_records(tmp_tree, conn):
    scan(conn, [tmp_tree["src"]], None)
    n = len(files(conn))
    import shutil
    shutil.move(tmp_tree["src"], tmp_tree["src"] + "_gone")
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and len(files(conn)) == n


def test_progress_every_500(tmp_tree, conn):
    for i in range(1001):
        write(os.path.join(tmp_tree["src"], "many", f"f{i}.dat"), "")
    calls = []
    scan(conn, [tmp_tree["src"]], None, progress=calls.append)
    assert calls == [500, 1000]  # 1001 + a.txt + b.txt = 1003 файла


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


def test_deleted_subfolder_removes_records(tmp_tree, conn):
    import shutil
    scan(conn, [tmp_tree["src"]], None)
    bid = conn.execute("SELECT id FROM files WHERE name='b.txt'").fetchone()[0]
    shutil.rmtree(os.path.join(tmp_tree["src"], "sub"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [bid]


def test_moved_subfolder_relinks(tmp_tree, conn):
    import shutil
    scan(conn, [tmp_tree["src"]], None)
    bid = conn.execute("SELECT id FROM files WHERE name='b.txt'").fetchone()[0]
    shutil.move(os.path.join(tmp_tree["src"], "sub"), os.path.join(tmp_tree["src"], "moved"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.relinked == [bid] and r.removed == [] and r.added == []
    assert conn.execute("SELECT rel_path FROM files WHERE id=?", (bid,)).fetchone()[0] == r"moved\b.txt"


# ---------- финальное ревью: смена назначения, сетевые сбои, тормоз массового удаления ----------

from sorter import applier, scanner as scanner_module
from sorter.planner import build_plan
from sorter.state import State


def _apply(conn, state, log_dir):
    plan = build_plan(state.snapshot(), os.path.exists)
    run_id = applier.start_run(conn, plan)
    return applier.execute(conn, run_id, applier.RealFs(), log_dir=log_dir)


def test_destination_change_keeps_applied_records_and_replans_to_new_dest(tmp_path, conn):
    src, d1, d2 = (str(tmp_path / n) for n in ("src", "d1", "d2"))
    write(os.path.join(src, "sub", "a.txt"), "a")
    write(os.path.join(src, "sub", "b.txt"), "bb")
    os.makedirs(d1)
    os.makedirs(d2)
    st = State(conn)
    st.set_settings(sources=[src], destination=d1)
    scan(conn, [src], d1)
    g = st.create_group("G")
    tag = st.create_tag("т")
    fa = next(f["id"] for f in st.file_dicts() if f["name"] == "a.txt")
    st.assign_files([fa], g["id"])
    st.attach_tag(tag["id"], "file", [fa])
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
                     next(i for i in before if i != fa): os.path.join(d2, UNSORTED, "sub", "b.txt")}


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


def test_network_error_on_subfolder_keeps_records(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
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


def test_subfolder_not_found_but_parent_unreachable_keeps_records(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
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


def test_unstatable_file_keeps_record(tmp_tree, conn, monkeypatch):
    scan(conn, [tmp_tree["src"]], None)
    n = len(files(conn))
    real_scandir = os.scandir

    class Entry:
        def __init__(self, e):
            self._e = e
            self.name, self.path = e.name, e.path

        def is_dir(self, follow_symlinks=True):
            return self._e.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, follow_symlinks=True):
            return self._e.is_file(follow_symlinks=follow_symlinks)

        def stat(self, follow_symlinks=True):
            if self.name == "a.txt":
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
    import shutil
    for i in range(60):
        write(os.path.join(tmp_tree["src"], "big", f"f{i}.txt"), "z" * i)
    scan(conn, [tmp_tree["src"]], None)
    n = len(files(conn))
    assert n == 62
    shutil.rmtree(os.path.join(tmp_tree["src"], "big"))
    r = scan(conn, [tmp_tree["src"]], None)
    assert r.removed == [] and r.skipped_removals == 60
    assert len(files(conn)) == n


def test_small_removal_not_braked(tmp_tree, conn):
    for i in range(60):
        write(os.path.join(tmp_tree["src"], "big", f"f{i}.txt"), "z" * i)
    scan(conn, [tmp_tree["src"]], None)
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
    scan(conn, [src], None)
    assert [f["path"] for f in files(conn)] == [long_file]
    r = scan(conn, [src], None)
    assert r.removed == [] and r.added == []

import json
import ntpath
import os

import pytest

from sorter import applier
from sorter.planner import Op, Plan
from sorter.applier import RealFs, ApplyResult


class SpyFs(RealFs):
    """RealFs + перехват: shortcuts в список, хуки на move."""

    def __init__(self, on_move=None):
        self.shortcuts = []
        self.moves = []
        self.on_move = on_move

    def move(self, src, dst):
        if self.on_move:
            self.on_move(src, dst)
        self.moves.append((src, dst))
        super().move(src, dst)

    def create_shortcut(self, lnk, target):
        self.shortcuts.append((lnk, target))
        os.makedirs(os.path.dirname(lnk), exist_ok=True)
        with open(lnk, "w") as f:
            f.write(target)


def mk(path, data="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data)
    return path


def add_db_file(conn, path, root):
    name = os.path.basename(path)
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name) VALUES (?,?,?,?)",
        (path, root, os.path.relpath(path, root), name))
    conn.commit()
    return cur.lastrowid


def row(conn, fid):
    return conn.execute("SELECT path, name FROM files WHERE id=?", (fid,)).fetchone()


def ops_status(conn, run_id):
    return [r["status"] for r in conn.execute(
        "SELECT status FROM apply_ops WHERE run_id=? ORDER BY seq", (run_id,))]


def test_moves_and_updates_db(conn, tmp_path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    p = mk(str(src / "sub" / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    target = str(dst / "G" / "a.txt")
    plan = Plan(ops=[
        Op("move", p, target, fid),
        Op("shortcut", str(dst / "G"), str(dst / "H" / "G.lnk")),
        Op("rmdir", None, str(src / "sub")),
    ])
    fs = SpyFs()
    run_id = applier.start_run(conn, plan)
    assert ops_status(conn, run_id) == ["pending"] * 3
    assert applier.pending_run(conn) == (run_id, 3)
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert isinstance(res, ApplyResult)
    assert res.failed == []
    assert res.removed_dirs == [str(src / "sub")]
    assert res.done == 3
    assert not os.path.exists(p) and os.path.exists(target)
    assert not (src / "sub").exists()
    assert tuple(row(conn, fid)) == (target, "a.txt")
    assert fs.shortcuts == [(str(dst / "H" / "G.lnk"), str(dst / "G"))]
    assert applier.pending_run(conn) is None
    assert conn.execute("SELECT status FROM apply_runs WHERE id=?",
                        (run_id,)).fetchone()[0] == "finished"
    log = (tmp_path / "logs" / f"apply-{run_id}.log").read_text(encoding="utf-8")
    assert f"{p} -> {target} | OK" in log


def test_cyrillic_and_long_path(conn, tmp_path):
    base = str(tmp_path / "src")
    for i in range(3):
        base = ntpath.join(base, "Очень длинная папка номер %d " % i + "я" * 80)
    assert len(base) > 260
    name = "Отчёт финал.docx"
    p = ntpath.join(base, name)
    os.makedirs(applier._long(base), exist_ok=True)
    with open(applier._long(p), "w", encoding="utf-8") as f:
        f.write("data")
    fid = add_db_file(conn, p, str(tmp_path / "src"))
    target = ntpath.join(str(tmp_path / "dst"), "Группа " + "ж" * 100, "под" + "ш" * 100, name)
    assert len(target) > 260
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    assert os.path.exists(applier._long(target))
    assert not os.path.exists(applier._long(p))
    assert row(conn, fid)["path"] == target  # в БД путь без префикса


def test_long_prefix_forms():
    assert applier._long("C:\\short\\a.txt") == "C:\\short\\a.txt"
    long_local = "C:\\" + "a" * 250 + "\\f.txt"
    assert applier._long(long_local) == "\\\\?\\" + long_local
    long_unc = "\\\\srv\\share\\" + "b" * 250 + "\\f.txt"
    assert applier._long(long_unc) == "\\\\?\\UNC\\srv\\share\\" + "b" * 250 + "\\f.txt"
    assert applier._long("\\\\?\\C:\\x") == "\\\\?\\C:\\x"


def test_locked_file_fails_others_continue(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    paths = [mk(str(src / n)) for n in ("a.txt", "b.txt", "c.txt")]
    ids = [add_db_file(conn, p, str(src)) for p in paths]
    plan = Plan(ops=[Op("move", p, str(dst / os.path.basename(p)), i) for p, i in zip(paths, ids)])

    def locked(s, d):
        if s.endswith("b.txt"):
            raise PermissionError("Файл занят другим процессом")

    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, SpyFs(on_move=locked), log_dir=str(tmp_path / "logs"))
    assert res.done == 2
    assert len(res.failed) == 1
    f = res.failed[0]
    assert f["src"] == paths[1] and f["dst"] == str(dst / "b.txt")
    assert "занят" in f["error"]
    assert os.path.exists(paths[1])
    assert row(conn, ids[1])["path"] == paths[1]  # БД не тронута
    assert row(conn, ids[2])["path"] == str(dst / "c.txt")
    assert ops_status(conn, run_id) == ["done", "failed", "done"]
    log = (tmp_path / "logs" / f"apply-{run_id}.log").read_text(encoding="utf-8")
    assert "| ERROR" in log


def test_cross_volume_error_is_failed_no_copy(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))

    def exdev(s, d):
        import errno
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, str(dst / "a.txt"), fid)]))
    res = applier.execute(conn, run_id, SpyFs(on_move=exdev), log_dir=str(tmp_path / "logs"))
    assert res.done == 0 and len(res.failed) == 1
    assert os.path.exists(p) and not (dst / "a.txt").exists()


def test_source_vanished_between_preview_and_run(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = str(src / "gone.txt")
    os.makedirs(src)
    fid = add_db_file(conn, p, str(src))
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, str(dst / "gone.txt"), fid)]))
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert fs.moves == []
    assert res.done == 0
    assert res.failed == [{"src": p, "dst": str(dst / "gone.txt"), "error": "файл исчез"}]
    assert row(conn, fid)["path"] == p


def test_target_appeared_gets_new_suffix(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.pdf"), "new")
    fid = add_db_file(conn, p, str(src))
    target = str(dst / "a.pdf")
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    mk(target, "appeared later")  # появился после предпросмотра
    res = applier.execute(conn, run_id, SpyFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    new = str(dst / "a (2).pdf")
    assert (dst / "a.pdf").read_text() == "appeared later"  # не перезаписан
    assert (dst / "a (2).pdf").read_text() == "new"
    assert tuple(row(conn, fid)) == (new, "a (2).pdf")
    assert conn.execute("SELECT dst FROM apply_ops WHERE run_id=?", (run_id,)).fetchone()[0] == new


def test_resume_after_crash(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    paths = [mk(str(src / n)) for n in ("a.txt", "b.txt", "c.txt")]
    ids = [add_db_file(conn, p, str(src)) for p in paths]
    plan = Plan(ops=[Op("move", p, str(dst / os.path.basename(p)), i) for p, i in zip(paths, ids)])
    run_id = applier.start_run(conn, plan)

    def crash(s, d):
        if s.endswith("b.txt"):
            raise KeyboardInterrupt

    fs1 = SpyFs(on_move=crash)
    with pytest.raises(KeyboardInterrupt):
        applier.execute(conn, run_id, fs1, log_dir=str(tmp_path / "logs"))
    assert fs1.moves == [(paths[0], str(dst / "a.txt"))]
    assert applier.pending_run(conn) == (run_id, 2)

    fs2 = SpyFs()
    res = applier.execute(conn, run_id, fs2, log_dir=str(tmp_path / "logs"))
    assert [m[0] for m in fs2.moves] == paths[1:]  # первая не повторена
    assert res.done == 3 and res.failed == []
    assert ops_status(conn, run_id) == ["done"] * 3
    assert applier.pending_run(conn) is None
    for p, i in zip(paths, ids):
        assert row(conn, i)["path"] == str(dst / os.path.basename(p))


def test_resume_crash_after_rename_before_commit(conn, tmp_path):
    """Файл уже переименован, а журнал не успел: при возобновлении это done, а не «исчез»."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    target = str(dst / "a.txt")
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    conn.execute("UPDATE apply_ops SET status='started' WHERE run_id=?", (run_id,))
    conn.commit()
    os.makedirs(dst)
    os.rename(p, target)
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert fs.moves == [] and res.failed == [] and res.done == 1
    assert tuple(row(conn, fid)) == (target, "a.txt")


def test_rmdir_only_empty(conn, tmp_path):
    src = tmp_path / "src"
    mk(str(src / "hid" / ".hidden"))
    os.makedirs(src / "empty")
    plan = Plan(ops=[
        Op("rmdir", None, str(src / "hid")),
        Op("rmdir", None, str(src / "empty")),
        Op("rmdir", None, str(src / "missing")),
    ])
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert res.removed_dirs == [str(src / "empty")]
    assert (src / "hid" / ".hidden").exists()
    assert not (src / "empty").exists()


def test_progress_callback_and_default_log_dir(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, str(dst / "a.txt"), fid)]))
    calls = []
    applier.execute(conn, run_id, RealFs(), on_progress=lambda d, t: calls.append((d, t)))
    assert calls == [(1, 1)]
    assert (tmp_path / "logs" / f"apply-{run_id}.log").exists()  # рядом с test.db


def test_stale_files_row_at_dst_does_not_fail_move(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    target = str(dst / "a.txt")
    stale = conn.execute("INSERT INTO files(path, source_root, rel_path, name) VALUES (?,?,?,?)",
                         (target, str(dst), "a.txt", "a.txt")).lastrowid
    conn.commit()
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    assert os.path.exists(target)
    assert tuple(row(conn, fid)) == (target, "a.txt")
    assert conn.execute("SELECT 1 FROM files WHERE id=?", (stale,)).fetchone() is None
    assert ops_status(conn, run_id) == ["done"]


def test_other_db_error_after_move_is_done_with_note(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    target = str(dst / "a.txt")
    conn.execute("CREATE TRIGGER boom BEFORE UPDATE OF path ON files "
                 "BEGIN SELECT RAISE(ABORT, 'db broken'); END")
    conn.commit()
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    assert os.path.exists(target)
    err = conn.execute("SELECT error FROM apply_ops WHERE run_id=?", (run_id,)).fetchone()[0]
    assert err.startswith("перемещён, БД не обновлена")
    log = (tmp_path / "logs" / f"apply-{run_id}.log").read_text(encoding="utf-8")
    assert "перемещён, БД не обновлена" in log


def test_resume_started_shortcut_not_overwritten_or_duplicated(conn, tmp_path):
    dst = tmp_path / "dst"
    lnk = str(dst / "H" / "G.lnk")
    mk(lnk, "mine-from-before-crash")
    run_id = applier.start_run(conn, Plan(ops=[Op("shortcut", str(dst / "G"), lnk)]))
    conn.execute("UPDATE apply_ops SET status='started' WHERE run_id=?", (run_id,))
    conn.commit()
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert fs.shortcuts == [] and res.done == 1 and res.failed == []
    assert (dst / "H" / "G.lnk").read_text() == "mine-from-before-crash"


def test_fresh_shortcut_over_existing_gets_suffix(conn, tmp_path):
    dst = tmp_path / "dst"
    lnk = str(dst / "H" / "G.lnk")
    mk(lnk, "foreign")
    run_id = applier.start_run(conn, Plan(ops=[Op("shortcut", str(dst / "G"), lnk)]))
    fs = SpyFs()
    applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert (dst / "H" / "G.lnk").read_text() == "foreign"
    assert fs.shortcuts == [(str(dst / "H" / "G (2).lnk"), str(dst / "G"))]


@pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") == "true",
    reason="кириллица в пути ярлыка не работает через COM на локали раннера GitHub",
)
def test_shortcut_target_folder_created_before_link(conn, tmp_path):
    """Группа без файлов: папки ещё нет, ярлык на неё не должен указывать в пустоту."""
    dst = tmp_path / "dst"
    target = dst / "Пустая"
    lnk = str(dst / "H" / "Пустая.lnk")
    run_id = applier.start_run(conn, Plan(ops=[Op("shortcut", str(target), lnk)]))
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.links == 1
    assert target.is_dir() and os.listdir(target) == []
    assert fs.shortcuts == [(lnk, str(target))]


def test_shortcut_target_existing_folder_untouched(conn, tmp_path):
    dst = tmp_path / "dst"
    keep = mk(str(dst / "G" / "file.txt"), "keep")
    lnk = str(dst / "H" / "G.lnk")
    run_id = applier.start_run(conn, Plan(ops=[Op("shortcut", str(dst / "G"), lnk)]))
    res = applier.execute(conn, run_id, SpyFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and open(keep, encoding="utf-8").read() == "keep"


def add_db_dir(conn, path, root, parent_id=None):
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, kind, parent_id, loaded)"
        " VALUES (?,?,?,?,'dir',?,1)",
        (path, root, os.path.relpath(path, root), os.path.basename(path), parent_id))
    conn.commit()
    return cur.lastrowid


def add_db_child(conn, path, root, parent_id, kind="file"):
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, kind, parent_id)"
        " VALUES (?,?,?,?,?,?)",
        (path, root, os.path.relpath(path, root), os.path.basename(path), kind, parent_id))
    conn.commit()
    return cur.lastrowid


def test_move_dir_rewrites_descendant_paths(conn, tmp_path):
    """Review Focus 5: после переноса папки записи всех потомков указывают на новые пути."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "100%_proj")
    mk(d + "\\a.txt")
    mk(d + "\\sub\\b.txt")
    mk(str(src / "100x_proj_other" / "c.txt"))  # соседняя папка: LIKE '_' её бы зацепил
    did = add_db_dir(conn, d, str(src))
    aid = add_db_child(conn, d + "\\a.txt", str(src), did)
    sid = add_db_child(conn, d + "\\sub", str(src), did, "dir")
    bid = add_db_child(conn, d + "\\sub\\b.txt", str(src), sid)
    oid = add_db_dir(conn, str(src / "100x_proj_other"), str(src))
    cid = add_db_child(conn, str(src / "100x_proj_other" / "c.txt"), str(src), oid)
    target = str(dst / "G" / "100%_proj")
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, target, did)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    assert os.path.exists(target + "\\sub\\b.txt") and not os.path.exists(d)
    assert tuple(row(conn, did)) == (target, "100%_proj")
    assert row(conn, aid)["path"] == target + "\\a.txt"
    assert row(conn, sid)["path"] == target + "\\sub"
    assert row(conn, bid)["path"] == target + "\\sub\\b.txt"
    assert row(conn, cid)["path"] == str(src / "100x_proj_other" / "c.txt")
    r = conn.execute("SELECT parent_id, rel_path FROM files WHERE id=?", (bid,)).fetchone()
    assert r["parent_id"] == sid and r["rel_path"] == "100%_proj\\sub\\b.txt"
    assert ops_status(conn, run_id) == ["done"]


def test_move_dir_conflict_suffix(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "proj.v1")
    mk(d + "\\a.txt")
    mk(str(dst / "G" / "proj.v1" / "old.txt"))
    did = add_db_dir(conn, d, str(src))
    aid = add_db_child(conn, d + "\\a.txt", str(src), did)
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, str(dst / "G" / "proj.v1"), did)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    want = str(dst / "G" / "proj.v1 (2)")
    assert res.failed == [] and os.path.exists(want + "\\a.txt")
    assert os.path.exists(str(dst / "G" / "proj.v1" / "old.txt"))  # не слито
    assert not os.path.exists(str(dst / "G" / "proj.v1" / "a.txt"))
    assert tuple(row(conn, did)) == (want, "proj.v1 (2)")
    assert row(conn, aid)["path"] == want + "\\a.txt"
    assert conn.execute("SELECT dst FROM apply_ops WHERE run_id=?", (run_id,)).fetchone()[0] == want


def test_resume_after_crash_mid_dir_move(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "proj")
    mk(d + "\\a.txt")
    did = add_db_dir(conn, d, str(src))
    aid = add_db_child(conn, d + "\\a.txt", str(src), did)
    target = str(dst / "proj")
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, target, did)]))
    conn.execute("UPDATE apply_ops SET status='started' WHERE run_id=?", (run_id,))
    conn.commit()
    os.makedirs(dst)
    os.rename(d, target)
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert fs.moves == [] and res.failed == [] and res.done == 1
    assert tuple(row(conn, did)) == (target, "proj")
    assert row(conn, aid)["path"] == target + "\\a.txt"


def test_locked_file_inside_dir_fails_op_others_continue(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d1, d2 = str(src / "locked"), str(src / "free")
    mk(d1 + "\\a.txt")
    mk(d2 + "\\b.txt")
    i1, i2 = add_db_dir(conn, d1, str(src)), add_db_dir(conn, d2, str(src))
    a = add_db_child(conn, d1 + "\\a.txt", str(src), i1)
    b = add_db_child(conn, d2 + "\\b.txt", str(src), i2)

    def locked(s, d):
        if s == d1:
            raise PermissionError("Файл занят другим процессом")

    plan = Plan(ops=[Op("move_dir", d1, str(dst / "locked"), i1),
                     Op("move_dir", d2, str(dst / "free"), i2)])
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, SpyFs(on_move=locked), log_dir=str(tmp_path / "logs"))
    assert res.done == 1 and len(res.failed) == 1 and "занят" in res.failed[0]["error"]
    assert os.path.exists(d1 + "\\a.txt")
    assert row(conn, i1)["path"] == d1 and row(conn, a)["path"] == d1 + "\\a.txt"
    assert row(conn, b)["path"] == str(dst / "free" / "b.txt")
    assert ops_status(conn, run_id) == ["failed", "done"]


def test_move_dir_stale_rows_at_new_paths_do_not_abort(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "proj")
    mk(d + "\\a.txt")
    did = add_db_dir(conn, d, str(src))
    aid = add_db_child(conn, d + "\\a.txt", str(src), did)
    target = str(dst / "proj")
    s_dir = conn.execute("INSERT INTO files(path, source_root, rel_path, name, kind) "
                         "VALUES (?,?,?,?,'dir')", (target, str(dst), "proj", "proj")).lastrowid
    s_file = conn.execute("INSERT INTO files(path, source_root, rel_path, name) VALUES (?,?,?,?)",
                          (target + "\\a.txt", str(dst), "proj\\a.txt", "a.txt")).lastrowid
    conn.commit()
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, target, did)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    # цель-папка в БД устарела, но на диске её нет -> просто переезжаем
    assert res.failed == [] and res.done == 1
    assert row(conn, did)["path"] == target and row(conn, aid)["path"] == target + "\\a.txt"
    for stale in (s_dir, s_file):
        assert conn.execute("SELECT 1 FROM files WHERE id=?", (stale,)).fetchone() is None


def test_descendant_in_other_group_goes_first_dir_follows(conn, state, tmp_path):
    """Review Focus 1 на уровне исполнителя (настоящий build_plan)."""
    from sorter.planner import build_plan
    src, dest = tmp_path / "src", tmp_path / "dest"
    x = str(src / "X")
    mk(x + "\\a.txt")
    mk(x + "\\b.txt")
    mk(x + "\\sub\\c.txt")
    xid = add_db_dir(conn, x, str(src))
    aid = add_db_child(conn, x + "\\a.txt", str(src), xid)
    bid = add_db_child(conn, x + "\\b.txt", str(src), xid)
    sid = add_db_child(conn, x + "\\sub", str(src), xid, "dir")
    cid = add_db_child(conn, x + "\\sub\\c.txt", str(src), sid)
    state.set_settings(destination=str(dest))
    ga, gb = state.create_group("A")["id"], state.create_group("B")["id"]
    state.assign_files([xid], ga)
    state.assign_files([bid], gb)
    plan = build_plan(state.snapshot(), os.path.exists)
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert os.path.exists(str(dest / "B" / "b.txt"))
    assert os.path.exists(str(dest / "A" / "X" / "a.txt"))
    assert os.path.exists(str(dest / "A" / "X" / "sub" / "c.txt"))
    assert not os.path.exists(str(dest / "A" / "X" / "b.txt")) and not os.path.exists(x)
    assert row(conn, bid)["path"] == str(dest / "B" / "b.txt")
    assert row(conn, xid)["path"] == str(dest / "A" / "X")
    assert row(conn, aid)["path"] == str(dest / "A" / "X" / "a.txt")
    assert row(conn, sid)["path"] == str(dest / "A" / "X" / "sub")
    assert row(conn, cid)["path"] == str(dest / "A" / "X" / "sub" / "c.txt")
    assert conn.execute("SELECT parent_id FROM files WHERE id=?", (bid,)).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 5


def test_moved_out_file_is_detached_from_old_parent(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    x = str(src / "X")
    mk(x + "\\f.txt")
    mk(x + "\\g.txt")
    xid = add_db_dir(conn, x, str(src))
    f = add_db_child(conn, x + "\\f.txt", str(src), xid)
    g = add_db_child(conn, x + "\\g.txt", str(src), xid)
    plan = Plan(ops=[Op("move", x + "\\f.txt", str(dst / "H" / "f.txt"), f),
                     Op("move", x + "\\g.txt", x + "\\g (2).txt", g)])
    run_id = applier.start_run(conn, plan)
    applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    pid = lambda i: conn.execute("SELECT parent_id FROM files WHERE id=?", (i,)).fetchone()[0]
    assert pid(f) is None       # ушёл из X
    assert pid(g) == xid        # остался внутри X


def test_stale_dir_row_delete_does_not_cascade_to_live_records(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    x = str(src / "X")
    mk(x + "\\f.txt")
    xid = add_db_dir(conn, x, str(src))
    f = add_db_child(conn, x + "\\f.txt", str(src), xid)
    # f ранее ушёл в H, но (старая БД) всё ещё числится ребёнком X
    h = str(dst / "H" / "f.txt")
    mk(h)
    conn.execute("UPDATE files SET path=?, name='f.txt' WHERE id=?", (h, f))
    conn.commit()
    # другая папка Y переезжает на путь, где в БД устарела строка X-подобной папки
    y = str(src / "Y")
    mk(y + "\\k.txt")
    yid = add_db_dir(conn, y, str(src))
    target = str(dst / "Z")
    stale = conn.execute("INSERT INTO files(path, source_root, rel_path, name, kind) "
                         "VALUES (?,?,?,?, 'dir')", (target, str(dst), "Z", "Z")).lastrowid
    conn.execute("UPDATE files SET parent_id=? WHERE id=?", (stale, f))  # живой ребёнок устаревшей
    conn.commit()
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", y, target, yid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert conn.execute("SELECT 1 FROM files WHERE id=?", (stale,)).fetchone() is None
    live = conn.execute("SELECT path, parent_id FROM files WHERE id=?", (f,)).fetchone()
    assert live is not None and live["path"] == h and live["parent_id"] is None


def test_prefix_rewrite_respects_separator(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d, d2 = str(src / "proj"), str(src / "proj2")
    mk(d + "\\a.txt")
    mk(d2 + "\\b.txt")
    did = add_db_dir(conn, d, str(src))
    oid = add_db_dir(conn, d2, str(src))
    bid = add_db_child(conn, d2 + "\\b.txt", str(src), oid)
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, str(dst / "proj"), did)]))
    applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert row(conn, oid)["path"] == d2 and row(conn, bid)["path"] == d2 + "\\b.txt"


def test_moved_dirs_counted_separately(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    mk(str(src / "D" / "a.txt"))
    p = mk(str(src / "f.txt"))
    did = add_db_dir(conn, str(src / "D"), str(src))
    fid = add_db_file(conn, p, str(src))
    plan = Plan(ops=[Op("move_dir", str(src / "D"), str(dst / "D"), did),
                     Op("move", p, str(dst / "f.txt"), fid)])
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.moved == 1 and res.moved_dirs == 1


def test_error_after_rename_never_marks_failed(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, str(dst / "a.txt"), fid)]))
    import sorter.applier as ap
    orig = ap._detach_if_moved_out
    ap._detach_if_moved_out = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    finally:
        ap._detach_if_moved_out = orig
    assert res.failed == [] and res.done == 1
    assert ops_status(conn, run_id) == ["done"]


# ---------- финальное ревью итерации 2 ----------

def _set_dest(conn, dest):
    conn.execute("INSERT INTO settings(key, value) VALUES ('destination', ?)", (json.dumps(dest),))
    conn.commit()


def test_move_into_unsorted_rebases_record_and_descendants(conn, tmp_path):
    """Перенос в «Не распределённое»: запись (и потомки перенесённой папки) переезжают
    в корень «Не распределённое» — иначе дерево показывает их и под старым источником."""
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    uns = os.path.join(dest, "Не распределённое")
    _set_dest(conn, dest)
    f = mk(os.path.join(src, "A", "f.txt"))
    d = os.path.join(src, "A", "Dir")
    child = mk(os.path.join(d, "c.txt"))
    os.makedirs(os.path.join(uns, "A"))
    a_id = add_db_file(conn, os.path.join(uns, "A"), uns)  # уже известная папка в «Не распределённое»
    old_parent = add_db_file(conn, os.path.join(src, "A"), src)
    fid, did = add_db_file(conn, f, src), add_db_file(conn, d, src)
    cid = add_db_file(conn, child, src)
    conn.execute("UPDATE files SET parent_id=? WHERE id IN (?, ?)", (old_parent, fid, did))
    conn.execute("UPDATE files SET parent_id=? WHERE id=?", (did, cid))
    conn.commit()
    plan = Plan(ops=[Op("move", f, os.path.join(uns, "A", "f.txt"), fid),
                     Op("move_dir", d, os.path.join(uns, "B", "Dir"), did)])
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    got = {r["id"]: r for r in conn.execute("SELECT * FROM files")}
    assert (got[fid]["source_root"], got[fid]["rel_path"], got[fid]["parent_id"]) == (uns, r"A\f.txt", a_id)
    assert (got[did]["source_root"], got[did]["rel_path"], got[did]["parent_id"]) == (uns, r"B\Dir", None)
    assert (got[cid]["source_root"], got[cid]["rel_path"], got[cid]["parent_id"]) == (uns, r"B\Dir\c.txt", did)
    assert got[cid]["path"] == os.path.join(uns, "B", "Dir", "c.txt")


def test_move_into_group_keeps_source_root(conn, tmp_path):
    src, dest = str(tmp_path / "S"), str(tmp_path / "D")
    _set_dest(conn, dest)
    f = mk(os.path.join(src, "x", "f.txt"))
    fid = add_db_file(conn, f, src)
    run_id = applier.start_run(conn, Plan(ops=[Op("move", f, os.path.join(dest, "G", "f.txt"), fid)]))
    applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    r = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    assert (r["source_root"], r["rel_path"]) == (src, r"x\f.txt")


# --- переименование ---

def _db_full(conn, fid):
    return conn.execute("SELECT path, name, ext, new_name, rel_path FROM files WHERE id=?",
                        (fid,)).fetchone()


def test_apply_rename_updates_db(conn, tmp_path):
    src = tmp_path / "src"
    p = mk(str(src / "sub" / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    conn.execute("UPDATE files SET ext='txt', new_name='Б.PDF' WHERE id=?", (fid,))
    conn.commit()
    target = str(src / "sub" / "Б.PDF")
    run_id = applier.start_run(conn, Plan(ops=[Op("rename", p, target, fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1 and res.renamed == 1
    assert not os.path.exists(p) and os.path.exists(target)
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["ext"], r["new_name"]) == (target, "Б.PDF", "pdf", None)
    assert r["rel_path"] == "sub\\Б.PDF"
    assert ops_status(conn, run_id) == ["done"]


def test_apply_rename_dir_rewrites_descendants(conn, tmp_path):
    src = tmp_path / "src"
    d = str(src / "a")
    mk(d + "\\sub\\b.txt")
    did = add_db_dir(conn, d, str(src))
    conn.execute("UPDATE files SET new_name='z.v2' WHERE id=?", (did,))
    sid = add_db_child(conn, d + "\\sub", str(src), did, "dir")
    bid = add_db_child(conn, d + "\\sub\\b.txt", str(src), sid)
    target = str(src / "z.v2")
    run_id = applier.start_run(conn, Plan(ops=[Op("rename", d, target, did)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == [] and res.done == 1
    assert os.path.exists(target + "\\sub\\b.txt") and not os.path.exists(d)
    r = _db_full(conn, did)
    assert (r["path"], r["name"], r["ext"], r["new_name"]) == (target, "z.v2", "", None)
    assert row(conn, sid)["path"] == target + "\\sub"
    assert row(conn, bid)["path"] == target + "\\sub\\b.txt"
    assert _db_full(conn, bid)["rel_path"] == "z.v2\\sub\\b.txt"


def test_apply_rename_conflict_at_runtime_gets_suffix(conn, tmp_path):
    src = tmp_path / "src"
    p = mk(str(src / "a.txt"))
    mk(str(src / "b.txt"))  # появился после предпросмотра
    fid = add_db_file(conn, p, str(src))
    run_id = applier.start_run(conn, Plan(ops=[Op("rename", p, str(src / "b.txt"), fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert tuple(row(conn, fid)) == (str(src / "b (2).txt"), "b (2).txt")


def test_apply_rename_case_only(conn, tmp_path):
    src = tmp_path / "src"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    target = str(src / "A.txt")
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert os.listdir(src) == ["A.txt"]
    assert tuple(row(conn, fid)) == (target, "A.txt")


def test_resume_started_rename(conn, tmp_path):
    src = tmp_path / "src"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    conn.execute("UPDATE files SET new_name='b.txt' WHERE id=?", (fid,))
    target = str(src / "b.txt")
    run_id = applier.start_run(conn, Plan(ops=[Op("rename", p, target, fid)]))
    conn.execute("UPDATE apply_ops SET status='started' WHERE run_id=?", (run_id,))
    conn.commit()
    os.rename(p, target)  # успело на диске, журнал — нет
    fs = SpyFs()
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert fs.moves == [] and res.failed == [] and res.done == 1
    assert ops_status(conn, run_id) == ["done"]
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["new_name"]) == (target, "b.txt", None)


def test_rename_after_parent_dst_changed_at_runtime(conn, tmp_path):
    """Папка уехала не туда, куда планировалось (цель заняли после предпросмотра):
    src переименования устарел — берётся текущий путь элемента из базы."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt")
    did = add_db_dir(conn, d, str(src))
    fid = add_db_child(conn, d + "\\f.txt", str(src), did)
    conn.execute("UPDATE files SET new_name='g.txt' WHERE id=?", (fid,))
    conn.commit()
    planned = str(dst / "G" / "a")
    plan = Plan(ops=[Op("move_dir", d, planned, did),
                     Op("rename", planned + "\\f.txt", planned + "\\g.txt", fid)])
    run_id = applier.start_run(conn, plan)
    os.makedirs(planned)  # цель заняли
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    real = str(dst / "G" / "a (2)")
    assert res.failed == [] and res.done == 2
    assert os.path.exists(real + "\\g.txt")
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["new_name"]) == (real + "\\g.txt", "g.txt", None)
    ops = conn.execute("SELECT src, dst FROM apply_ops WHERE run_id=? AND seq=1", (run_id,)).fetchone()
    assert (ops["src"], ops["dst"]) == (real + "\\f.txt", real + "\\g.txt")


def test_move_clears_new_name_and_recomputes_ext(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = mk(str(src / "a.txt"))
    fid = add_db_file(conn, p, str(src))
    conn.execute("UPDATE files SET ext='txt', new_name='b.Md' WHERE id=?", (fid,))
    conn.commit()
    target = str(dst / "G" / "b.Md")
    run_id = applier.start_run(conn, Plan(ops=[Op("move", p, target, fid)]))
    applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["ext"], r["new_name"]) == (target, "b.Md", "md", None)


def test_move_dir_keeps_empty_ext_and_clears_new_name(conn, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt")
    did = add_db_dir(conn, d, str(src))
    conn.execute("UPDATE files SET new_name='x.y' WHERE id=?", (did,))
    conn.commit()
    target = str(dst / "x.y")
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, target, did)]))
    applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    r = _db_full(conn, did)
    assert (r["path"], r["name"], r["ext"], r["new_name"]) == (target, "x.y", "", None)


def test_rename_end_to_end_with_real_plan(conn, state, tmp_path):
    """Настоящий build_plan: папка разложена и переименована, её потомок и раскрытая
    нераспределённая папка переименованы; повторный план пуст."""
    from sorter.planner import build_plan
    src, dest = tmp_path / "src", tmp_path / "dest"
    x = str(src / "X")
    mk(x + "\\sub\\c.txt")
    u = str(src / "U")
    mk(u + "\\f.txt")
    os.makedirs(u + "\\keep")
    xid = add_db_dir(conn, x, str(src))
    sid = add_db_child(conn, x + "\\sub", str(src), xid, "dir")
    cid = add_db_child(conn, x + "\\sub\\c.txt", str(src), sid)
    uid = add_db_dir(conn, u, str(src))
    fid = add_db_child(conn, u + "\\f.txt", str(src), uid)
    # раскрытая папка без известных детей остаётся на месте: U не опустеет и переименуется
    kid = add_db_dir(conn, u + "\\keep", str(src), parent_id=uid)
    state.set_settings(destination=str(dest))
    ga = state.create_group("A")["id"]
    state.assign_files([xid], ga)
    state.rename_item(xid, "Y")
    state.rename_item(sid, "S")
    state.rename_item(cid, "d.txt")
    state.rename_item(uid, "V")
    state.rename_item(fid, "g.txt")
    plan = build_plan(state.snapshot(), os.path.exists)
    assert [(o.kind, o.file_id) for o in plan.ops] == [
        ("move", fid), ("move_dir", xid), ("rename", cid), ("rename", sid), ("rename", uid)]
    run_id = applier.start_run(conn, plan)
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert res.failed == []
    assert os.path.exists(str(dest / "A" / "Y" / "S" / "d.txt"))
    assert os.path.exists(str(dest / "Не распределённое" / "V" / "g.txt"))
    assert os.path.isdir(str(src / "V" / "keep")) and not os.path.exists(u)
    assert row(conn, cid)["path"] == str(dest / "A" / "Y" / "S" / "d.txt")
    assert row(conn, uid)["path"] == str(src / "V")
    assert row(conn, kid)["path"] == str(src / "V" / "keep")
    names = conn.execute("SELECT COUNT(*) FROM files WHERE new_name IS NOT NULL").fetchone()[0]
    assert names == 0
    again = build_plan(state.snapshot(), os.path.exists)
    assert [o for o in again.ops if o.kind != "rmdir"] == []


def test_rename_after_runtime_suffix_does_not_touch_foreign_file(conn, tmp_path):
    """Цель папки заняли после предпросмотра, и в чужой папке лежит файл с тем же именем:
    переименовывается наш файл в «a (2)», чужой не трогается, запись базы — на наш."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt", "MINE")
    did = add_db_dir(conn, d, str(src))
    fid = add_db_child(conn, d + "\\f.txt", str(src), did)
    conn.execute("UPDATE files SET new_name='g.txt' WHERE id=?", (fid,))
    conn.commit()
    planned = str(dst / "G" / "a")
    plan = Plan(ops=[Op("move_dir", d, planned, did),
                     Op("rename", planned + "\\f.txt", planned + "\\g.txt", fid)])
    run_id = applier.start_run(conn, plan)
    mk(planned + "\\f.txt", "FOREIGN")  # цель заняли, внутри — одноимённый чужой файл
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    real = str(dst / "G" / "a (2)")
    assert res.failed == [] and res.done == 2
    assert sorted(os.listdir(planned)) == ["f.txt"]
    with open(planned + "\\f.txt", encoding="utf-8") as f:
        assert f.read() == "FOREIGN"
    with open(real + "\\g.txt", encoding="utf-8") as f:
        assert f.read() == "MINE"
    assert not os.path.exists(real + "\\f.txt")
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["new_name"]) == (real + "\\g.txt", "g.txt", None)
    ops = conn.execute("SELECT src, dst FROM apply_ops WHERE run_id=? AND seq=1", (run_id,)).fetchone()
    assert (ops["src"], ops["dst"]) == (real + "\\f.txt", real + "\\g.txt")


def test_move_into_moving_dir_follows_runtime_suffix(conn, tmp_path):
    """Файл, который по плану кладётся внутрь переезжающей папки, попадает в её
    фактическое место (« (2)»), а не в чужую папку, занявшую цель."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt")
    x = mk(str(src / "x.txt"), "X")
    did = add_db_dir(conn, d, str(src))
    add_db_child(conn, d + "\\f.txt", str(src), did)
    xid = add_db_file(conn, x, str(src))
    planned = str(dst / "G" / "a")
    plan = Plan(ops=[Op("move_dir", d, planned, did),
                     Op("move", x, planned + "\\x.txt", xid)])
    run_id = applier.start_run(conn, plan)
    os.makedirs(planned)  # цель заняли
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    real = str(dst / "G" / "a (2)")
    assert res.failed == [] and res.done == 2
    assert os.listdir(planned) == []
    assert os.path.exists(real + "\\x.txt") and os.path.exists(real + "\\f.txt")
    assert row(conn, xid)["path"] == real + "\\x.txt"


def test_rmdir_under_runtime_suffixed_dir_targets_actual_path(conn, tmp_path):
    """rmdir внутри переехавшей с суффиксом папки удаляет нашу опустевшую подпапку,
    а не одноимённую пустую чужую."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\sub\\f.txt")
    did = add_db_dir(conn, d, str(src))
    sid = add_db_child(conn, d + "\\sub", str(src), did, "dir")
    fid = add_db_child(conn, d + "\\sub\\f.txt", str(src), sid)
    planned = str(dst / "G" / "a")
    other = str(dst / "H" / "f.txt")
    plan = Plan(ops=[Op("move_dir", d, planned, did),
                     Op("move", planned + "\\sub\\f.txt", other, fid),
                     Op("rmdir", None, planned + "\\sub", None)])
    run_id = applier.start_run(conn, plan)
    os.makedirs(planned + "\\sub")  # цель заняли; чужая пустая подпапка с тем же именем
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    real = str(dst / "G" / "a (2)")
    assert res.failed == [] and res.done == 3
    assert os.path.isdir(planned + "\\sub")  # чужая цела
    assert not os.path.exists(real + "\\sub")
    assert os.path.exists(other) and row(conn, fid)["path"] == other
    assert res.removed_dirs == [real + "\\sub"]


def test_failed_suffixed_dir_move_fails_ops_inside_it(conn, tmp_path):
    """Перенос папки с суффиксом не удался: операции внутри её (запланированного или
    переписанного) места не выполняются — там не наша папка."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt")
    x = mk(str(src / "x.txt"))
    did = add_db_dir(conn, d, str(src))
    xid = add_db_file(conn, x, str(src))
    planned = str(dst / "G" / "a")
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, planned, did),
                                               Op("move", x, planned + "\\x.txt", xid)]))
    os.makedirs(planned)

    def boom(s, t):
        if s == d:
            raise PermissionError("занято")
    fs = SpyFs(on_move=boom)
    res = applier.execute(conn, run_id, fs, log_dir=str(tmp_path / "logs"))
    assert len(res.failed) == 2
    r = conn.execute("SELECT status, error FROM apply_ops WHERE run_id=? AND seq=1", (run_id,)).fetchone()
    assert (r["status"], r["error"]) == ("failed", "папка не перенесена")
    assert os.path.exists(x) and os.listdir(planned) == []
    assert not os.path.exists(str(dst / "G" / "a (2)"))
    assert row(conn, xid)["path"] == x


def test_vanished_source_dir_never_renames_foreign_file(conn, tmp_path):
    """Папку пользователя унесли после предпросмотра, цель заняла чужая папка с одноимённым
    файлом: перенос папки — «файл исчез», переименование — failed, чужой файл цел, запись
    базы не тронута."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    d = str(src / "a")
    mk(d + "\\f.txt", "MINE")
    did = add_db_dir(conn, d, str(src))
    fid = add_db_child(conn, d + "\\f.txt", str(src), did)
    conn.execute("UPDATE files SET new_name='g.txt' WHERE id=?", (fid,))
    conn.commit()
    planned = str(dst / "G" / "a")
    run_id = applier.start_run(conn, Plan(ops=[Op("move_dir", d, planned, did),
                                               Op("rename", planned + "\\f.txt", planned + "\\g.txt", fid)]))
    os.rename(d, str(tmp_path / "elsewhere_a"))
    mk(planned + "\\f.txt", "FOREIGN")
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert len(res.failed) == 2 and res.renamed == 0
    assert os.listdir(planned) == ["f.txt"]
    with open(planned + "\\f.txt", encoding="utf-8") as f:
        assert f.read() == "FOREIGN"
    r = _db_full(conn, fid)
    assert (r["path"], r["name"], r["new_name"]) == (d + "\\f.txt", "f.txt", "g.txt")


def test_rename_with_vanished_current_path_fails_not_planned_src(conn, tmp_path):
    """1a без подстраховки 2: путь элемента в базе исчез — переименование failed, даже если
    по запланированному src что-то лежит."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    p = str(src / "a" / "f.txt")  # в базе; на диске нет
    fid = add_db_file(conn, p, str(src))
    conn.execute("UPDATE files SET new_name='g.txt' WHERE id=?", (fid,))
    conn.commit()
    planned = str(dst / "G" / "a")
    mk(planned + "\\f.txt", "FOREIGN")
    run_id = applier.start_run(conn, Plan(ops=[Op("rename", planned + "\\f.txt", planned + "\\g.txt", fid)]))
    res = applier.execute(conn, run_id, RealFs(), log_dir=str(tmp_path / "logs"))
    assert len(res.failed) == 1 and "исчез" in res.failed[0]["error"]
    assert os.listdir(planned) == ["f.txt"]
    assert row(conn, fid)["path"] == p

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

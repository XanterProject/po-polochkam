import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

# На раннере GitHub Actions системная локаль не кириллическая: COM-сохранение
# ярлыка с кириллицей в пути падает (Shell32/IWshShortcut), хотя на реальных
# машинах пользователей (русская локаль) всё работает.
_skip_cyrillic_lnk_on_ci = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") == "true",
    reason="кириллица в пути ярлыка не работает через COM на локали раннера GitHub",
)


@_skip_cyrillic_lnk_on_ci
def test_create_and_read_shortcut(tmp_path):
    from sorter import shell

    target = tmp_path / "Папка назначения"
    target.mkdir()
    lnk = str(tmp_path / "новая" / "Ярлык проекта.lnk")
    shell.create_shortcut(lnk, str(target))
    assert os.path.isfile(lnk)
    assert os.path.normcase(shell.read_shortcut(lnk)) == os.path.normcase(str(target))


@_skip_cyrillic_lnk_on_ci
def test_shortcuts_work_repeatedly_in_worker_threads(tmp_path):
    """COM инициализируется на каждый вызов, объекты освобождаются до CoUninitialize (применение идёт в рабочем потоке)."""
    from concurrent.futures import ThreadPoolExecutor

    from sorter import shell

    target = tmp_path / "Цель"
    target.mkdir()

    def work(i):
        lnk = str(tmp_path / f"л{i}.lnk")
        shell.create_shortcut(lnk, str(target))
        return os.path.normcase(shell.read_shortcut(lnk))

    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(work, range(12)))
    assert got == [os.path.normcase(str(target))] * 12


def test_create_shortcut_refuses_overwrite(tmp_path):
    from sorter import shell

    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    lnk = str(tmp_path / "x.lnk")
    shell.create_shortcut(lnk, str(a))
    with pytest.raises(FileExistsError):
        shell.create_shortcut(lnk, str(b))
    assert os.path.normcase(shell.read_shortcut(lnk)) == os.path.normcase(str(a))


@pytest.mark.parametrize("fn", ["open_file", "reveal", "properties"])
def test_missing_path_raises(tmp_path, fn):
    from sorter import shell

    with pytest.raises(FileNotFoundError):
        getattr(shell, fn)(str(tmp_path / "нет такого.txt"))


def test_reveal_command_string(tmp_path, monkeypatch):
    import subprocess

    from sorter import shell

    f = tmp_path / "папка с пробелом" / "файл 1.txt"
    f.parent.mkdir()
    f.write_text("x")
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    shell.reveal(str(f))
    assert calls[0][0] == (f'explorer /select,"{os.path.normpath(str(f))}"',)


def test_open_file_calls_startfile(tmp_path, monkeypatch):
    from sorter import shell

    f = tmp_path / "док.txt"
    f.write_text("x")
    calls = []
    monkeypatch.setattr(os, "startfile", lambda p: calls.append(p), raising=False)
    shell.open_file(str(f))
    assert calls == [os.path.normpath(str(f))]


def test_properties_passes_sw_show(tmp_path, monkeypatch):
    import win32con
    from win32com.shell import shell as win_shell

    from sorter import shell

    f = tmp_path / "док.txt"
    f.write_text("x")
    calls = []
    monkeypatch.setattr(win_shell, "ShellExecuteEx", lambda **kw: calls.append(kw))
    shell.properties(str(f))
    assert calls[0]["nShow"] == win32con.SW_SHOW
    assert calls[0]["lpVerb"] == "properties"
    assert calls[0]["lpFile"] == os.path.normpath(str(f))


@_skip_cyrillic_lnk_on_ci
def test_shortcut_unc_target_unchanged(tmp_path):
    from sorter import shell

    target = r"\\host\share\Папка"
    lnk = str(tmp_path / "unc.lnk")
    shell.create_shortcut(lnk, target)
    assert shell.read_shortcut(lnk) == target


class _DummyTk:
    def withdraw(self):
        pass

    def attributes(self, *a):
        pass

    def destroy(self):
        pass


@pytest.fixture
def fake_tk(monkeypatch):
    import tkinter
    from tkinter import filedialog

    monkeypatch.setattr(tkinter, "Tk", _DummyTk)
    return filedialog


def test_pick_folder_backslashes(fake_tk, monkeypatch):
    from sorter import shell

    monkeypatch.setattr(fake_tk, "askdirectory", lambda **kw: "C:/a/Папка")
    assert shell.pick_folder("C:/") == r"C:\a\Папка"


def test_pick_folder_cancel_returns_none(fake_tk, monkeypatch):
    from sorter import shell

    monkeypatch.setattr(fake_tk, "askdirectory", lambda **kw: "")
    assert shell.pick_folder(None) is None


def test_pick_folder_error_propagates(fake_tk, monkeypatch):
    from sorter import shell

    def boom(**kw):
        raise RuntimeError("dialog failed")

    monkeypatch.setattr(fake_tk, "askdirectory", boom)
    with pytest.raises(RuntimeError, match="dialog failed"):
        shell.pick_folder(None)


def test_stat_info_file_and_dir(tmp_path):
    from sorter import shell

    f = tmp_path / "Отчёт.TXT"
    f.write_text("abc", encoding="utf-8")
    d = tmp_path / "папка"
    d.mkdir()
    info = shell.stat_info(str(f))
    assert info["name"] == "Отчёт.TXT" and info["kind"] == "file" and info["ext"] == ".txt"
    assert info["size"] == 3 and info["path"] == str(f)
    assert info["mtime"] >= "2000" and isinstance(info["attrs"], list)
    di = shell.stat_info(str(d))
    assert di["kind"] == "dir" and di["size"] is None and di["ext"] == ""
    with pytest.raises(FileNotFoundError):
        shell.stat_info(str(tmp_path / "нет"))


def test_stat_info_attrs(tmp_path):
    import subprocess

    from sorter import shell

    f = tmp_path / "h.txt"
    f.write_text("x", encoding="utf-8")
    subprocess.run(["attrib", "+h", "+r", str(f)], check=True)
    try:
        assert {"hidden", "readonly"} <= set(shell.stat_info(str(f))["attrs"])
    finally:
        subprocess.run(["attrib", "-h", "-r", str(f)], check=True)


def test_dir_size_counts_and_cancel(tmp_path):
    from sorter import shell

    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "x.bin").write_bytes(b"12345")
    (tmp_path / "a" / "y.bin").write_bytes(b"123")
    (tmp_path / "a" / "b" / "z.bin").write_bytes(b"1")
    assert shell.dir_size(str(tmp_path)) == (9, 3, 2)
    assert shell.dir_size(str(tmp_path), lambda: True) is None
    with pytest.raises(FileNotFoundError):
        shell.dir_size(str(tmp_path / "нет"))


def test_dir_size_skips_junctions(tmp_path):
    import subprocess

    from sorter import shell

    real = tmp_path / "real"
    real.mkdir()
    (real / "f.bin").write_bytes(b"1234")
    root = tmp_path / "root"
    root.mkdir()
    (root / "own.bin").write_bytes(b"12")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "j"), str(real)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("junction не создаётся")
    assert shell.dir_size(str(root)) == (2, 1, 0)


class _EarlyShell:
    """Раннее связывание: есть только CreateShortcut (без CreateShortCut)."""
    saved = []

    def CreateShortcut(self, lnk):
        outer = self

        class SC:
            TargetPath = ""
            WorkingDirectory = ""

            def Save(self_inner):
                outer.saved.append((lnk, self_inner.TargetPath, self_inner.WorkingDirectory))

        return SC()


def test_wscript_shell_falls_back_to_dynamic_when_ensuredispatch_fails(monkeypatch):
    import win32com.client
    import win32com.client.dynamic

    from sorter import shell

    def boom(name):
        raise AttributeError("module 'win32com.gen_py' has no attribute 'CLSIDToClassMap'")

    sentinel = object()
    monkeypatch.setattr(win32com.client.gencache, "EnsureDispatch", boom)
    monkeypatch.setattr(win32com.client.dynamic, "Dispatch", lambda name: sentinel)
    assert shell._wscript_shell() is sentinel


def test_write_lnk_uses_correct_case_with_early_bound_object(monkeypatch):
    import win32com.client

    from sorter import shell

    _EarlyShell.saved = []
    monkeypatch.setattr(win32com.client.gencache, "EnsureDispatch", lambda name: _EarlyShell())
    shell._write_lnk("x.lnk", "C:/t")
    assert _EarlyShell.saved == [("x.lnk", "C:/t", "C:/t")]


def test_write_lnk_retries_once_on_dynamic_when_early_fails(monkeypatch):
    import win32com.client
    import win32com.client.dynamic

    from sorter import shell

    class Broken:
        def CreateShortcut(self, lnk):
            raise AttributeError("Property '<unknown>.TargetPath' can not be set")

    _EarlyShell.saved = []
    monkeypatch.setattr(win32com.client.gencache, "EnsureDispatch", lambda name: Broken())
    monkeypatch.setattr(win32com.client.dynamic, "Dispatch", lambda name: _EarlyShell())
    shell._write_lnk("y.lnk", "C:/u")
    assert _EarlyShell.saved == [("y.lnk", "C:/u", "C:/u")]

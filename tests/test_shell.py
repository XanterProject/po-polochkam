import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def test_create_and_read_shortcut(tmp_path):
    from sorter import shell

    target = tmp_path / "Папка назначения"
    target.mkdir()
    lnk = str(tmp_path / "новая" / "Ярлык проекта.lnk")
    shell.create_shortcut(lnk, str(target))
    assert os.path.isfile(lnk)
    assert os.path.normcase(shell.read_shortcut(lnk)) == os.path.normcase(str(target))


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

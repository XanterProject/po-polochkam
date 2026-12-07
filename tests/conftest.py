import pytest

from sorter import db
from sorter.state import State


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "test.db"))
    yield c
    c.close()


@pytest.fixture
def state(conn):
    return State(conn)


@pytest.fixture
def add_file(conn):
    def _add(name, rel=None, size=1, mtime_ns=1):
        rel = rel or name
        root = "C:\\src"
        ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
        cur = conn.execute(
            "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns)"
            " VALUES (?,?,?,?,?,?,?)",
            (root + "\\" + rel, root, rel, name, ext, size, mtime_ns),
        )
        conn.commit()
        return cur.lastrowid

    return _add


@pytest.fixture(scope="session", autouse=True)
def _reap_test_edge():
    """После прогона снимает оставшиеся headless Edge с профилем во временной папке pytest.
    Браузер пользователя не трогается: отбор по --headless и pytest-of в командной строке."""
    yield
    import subprocess
    import sys
    if sys.platform != "win32":
        return
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
          "Where-Object { $_.CommandLine -match '--headless' -and $_.CommandLine -match 'pytest-of' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


def pytest_collection_modifyitems(config, items):
    """Все браузерные тесты (tests/test_web*.py) получают маркер e2e, кроме JS-юнитов (маркер js)."""
    import os
    for item in items:
        if os.path.basename(str(item.fspath)).startswith("test_web") and item.get_closest_marker("js") is None:
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(scope="session")
def edge_browser(tmp_path_factory):
    """Общий headless Edge на весь прогон (см. test_web.EdgeBrowser); видна всем модулям test_web*.
    Профиль лежит во временной папке pytest (по pytest-of его находит _reap_test_edge)."""
    import shutil

    pytest.importorskip("websockets", minversion="11")
    from test_web import EdgeBrowser

    browser = EdgeBrowser(tmp_path_factory.mktemp("edge-cdp") / "profile")
    try:
        yield browser
    finally:
        browser.close()
        shutil.rmtree(browser.profile, ignore_errors=True)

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

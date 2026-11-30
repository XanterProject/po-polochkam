"""Веб-тесты: настоящий сервер + headless Edge, DOM-дамп страницы."""
import os
import shutil
import socket
import subprocess
import threading
import time

import pytest
import uvicorn

from sorter.server import create_app

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("webdb")
    app = create_app(str(tmp / "state.db"), WEB_DIR, start_scanner=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    th.join(timeout=10)


def dump_dom(url, tmp_path):
    profile = tmp_path / "edge-profile"
    try:
        r = subprocess.run(
            [EDGE, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
             "--virtual-time-budget=10000", "--dump-dom", url],
            capture_output=True, timeout=90,
        )
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return r.stdout.decode("utf-8", "replace")


def test_js_unit_tests(base_url, tmp_path):
    dom = dump_dom(base_url + "/tests.html", tmp_path)
    assert "ALL PASS" in dom, dom[-3000:]


def test_main_layout(base_url, tmp_path):
    dom = dump_dom(base_url + "/", tmp_path)
    for i in ("tagsbar", "toolbar", "canvas", "sidebar", "quiz-btn", "unsorted-list",
              "scan-indicator", "overlay-root", "theme-toggle"):
        assert f'id="{i}"' in dom, i
    assert 'id="fatal-error"' not in dom, dom[-3000:]
    assert 'data-theme="dark"' in dom

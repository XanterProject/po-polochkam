"""Веб-тесты: настоящий сервер + headless Edge (DOM-дамп страницы или DevTools-протокол)."""
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request

import pytest
import uvicorn

import seed_demo  # tests/ в sys.path (rootdir conftest)
from sorter.server import create_app

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(db_path):
    app = create_app(db_path, WEB_DIR, start_scanner=False)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    assert server.started
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        th.join(timeout=10)


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("webdb")
    yield from _serve(str(tmp / "state.db"))


@pytest.fixture(scope="module")
def demo_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("demodb")
    seed_demo.seed(str(tmp / "state.db"))
    yield from _serve(str(tmp / "state.db"))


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


class Cdp:
    """Минимальный клиент DevTools-протокола: evaluate + сбор ошибок консоли."""

    def __init__(self, ws_url):
        from websockets.sync.client import connect as ws_connect
        self.ws = ws_connect(ws_url, max_size=None)
        self.n = 0
        self.errors = []

    def call(self, method, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=60))
            if m.get("id") == my:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})
            if m.get("method") == "Runtime.exceptionThrown":
                self.errors.append(m["params"]["exceptionDetails"].get("text", "exception"))
            elif m.get("method") == "Runtime.consoleAPICalled" and m["params"]["type"] == "error":
                self.errors.append(" ".join(str(a.get("value", a.get("description"))) for a in m["params"]["args"]))

    def eval(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")


@pytest.fixture
def cdp_page(tmp_path):
    pytest.importorskip("websockets", minversion="11")
    port = _free_port()
    profile = tmp_path / "edge-cdp"
    proc = subprocess.Popen(
        [EDGE, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}", "--window-size=1600,900",
         f"--remote-debugging-port={port}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws_url = None
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                    pages = [p for p in json.load(r) if p.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except OSError:
                pass
            time.sleep(0.2)
        assert ws_url, "DevTools не ответил"
        cdp = Cdp(ws_url)
        cdp.call("Runtime.enable")
        yield cdp
        cdp.ws.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)


MEASURE_JS = """(async () => {
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const app = window.__app;
  if (!app || !app.store.files().length || !document.querySelector('.world .group')) return null;
  await frame(); await frame();
  const res = {
    files: app.store.files().length,
    cards: document.querySelectorAll('.card').length,
    groups: document.querySelectorAll('.world .group').length,
    zoom: app.camera.get().zoom,
    fatal: !!document.getElementById('fatal-error'),
  };
  // плотная область: две раскрытые группы по 400 файлов (x = 7000, 7700 в seed_demo)
  app.camera.set({ x: 6990, y: -10, zoom: 1 });
  await frame(); await frame();
  res.cards_dense = document.querySelectorAll('.card').length;
  let t = performance.now();
  for (let i = 0; i < 30; i++) { app.camera.panBy(-37, -23); await frame(); }
  res.pan_ms = (performance.now() - t) / 30;
  t = performance.now();
  for (let i = 0; i < 30; i++) { app.camera.zoomAt({x: 800, y: 450}, 0.93); await frame(); }
  res.zoom_ms = (performance.now() - t) / 30;
  res.cards_zoomed_out = document.querySelectorAll('.card').length;
  res.zoom_after = app.camera.get().zoom;
  return res;
})()"""


def _wait_canvas(cdp, url, expr):
    cdp.call("Page.navigate", url=url)
    res = None
    for _ in range(150):
        res = cdp.eval(expr)
        if res:
            break
        time.sleep(0.2)
    return res


def test_canvas_culling_on_demo_data(demo_url, cdp_page):
    """30 000 файлов, 200 групп: в DOM < 2000 карточек, LOD без карточек, ошибок консоли нет."""
    res = _wait_canvas(cdp_page, demo_url + "/", MEASURE_JS)
    print("canvas perf:", res, "console errors:", cdp_page.errors)
    assert res, "полотно не отрисовалось"
    assert res["files"] == 30000
    assert res["zoom"] == 1
    assert res["cards"] < 2000
    assert 100 < res["cards_dense"] < 2000
    assert res["groups"] > 0
    assert res["zoom_after"] < 0.35 and res["cards_zoomed_out"] == 0  # LOD: только рамки групп
    assert not res["fatal"]
    assert not cdp_page.errors


DBLCLICK_SETUP_JS = """(async () => {
  const app = window.__app;
  if (!app || !app.store.files().length || !document.querySelector('.world .group')) return null;
  window.__prompts = 0;
  window.prompt = () => { window.__prompts++; return null; };
  app.camera.set({ x: -100, y: -100, zoom: 1 });
  await new Promise((r) => requestAnimationFrame(() => r()));
  const r = document.getElementById('canvas').getBoundingClientRect();
  const g = app.store.childGroups(null).find((x) => !app.store.isCollapsed(x.id));
  const b = app.canvas.boxOf(g.id);
  const s = app.camera.worldToScreen({ x: b.x + 50, y: b.y + 50 }); // тело группы, не шапка
  return { group: [r.left + s.x, r.top + s.y], empty: [r.left + 20, r.top + 20] };
})()"""


def _real_dblclick(cdp, x, y):
    cdp.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    for n in (1, 2):
        cdp.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=n)
        cdp.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=n)


def test_dblclick_new_group_only_on_empty_space(demo_url, cdp_page):
    """Настоящие события мыши (с захватом указателя): над группой — без prompt, на пустом месте — prompt."""
    pts = _wait_canvas(cdp_page, demo_url + "/", DBLCLICK_SETUP_JS)
    assert pts, "полотно не отрисовалось"
    _real_dblclick(cdp_page, *pts["group"])
    assert cdp_page.eval("window.__prompts") == 0
    _real_dblclick(cdp_page, *pts["empty"])
    assert cdp_page.eval("window.__prompts") == 1
    assert not cdp_page.errors

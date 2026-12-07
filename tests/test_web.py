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


def _serve(db_path, **kw):
    port = _free_port()  # порт нужен до create_app: по нему сервер проверяет Origin
    app = create_app(db_path, WEB_DIR, start_scanner=False, port=port, **kw)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                                timeout_graceful_shutdown=2))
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


@pytest.mark.js
def test_js_unit_tests(base_url, cdp_page):
    # в реальном времени (не virtual-time): часть тестов ждёт таймеры и анимации
    cdp_page.call("Page.navigate", url=base_url + "/tests.html")
    text = ""
    for _ in range(300):
        text = cdp_page.eval("(document.getElementById('results') || {}).textContent || ''")
        if text and text != "running…":
            break
        time.sleep(0.2)
    assert text.splitlines()[-1].startswith("ALL PASS"), text[-3000:]


def test_main_layout(base_url, cdp_page):
    cdp_page.call("Page.navigate", url=base_url + "/")
    _wait(cdp_page, "document.readyState === 'complete' && !!document.getElementById('overlay-root')")
    dom = cdp_page.eval("document.documentElement.outerHTML")
    for i in ("tagsbar", "toolbar", "canvas", "sidebar", "quiz-btn", "unsorted-list",
              "scan-indicator", "overlay-root", "settings-btn"):
        assert f'id="{i}"' in dom, i
    assert 'id="fatal-error"' not in dom, dom[-3000:]
    assert 'data-theme="dark"' in dom


class Cdp:
    """Минимальный клиент DevTools-протокола: evaluate + сбор ошибок консоли.

    errors — исключения и console.error страницы; console — ВСЕ записи консоли (любой уровень, включая
    сообщения самого браузера из домена Log: блокировки загрузок, нарушения безопасности, 404).
    """

    def __init__(self, ws_url):
        from websockets.sync.client import connect as ws_connect
        self.ws = ws_connect(ws_url, max_size=None)
        self.n = 0
        self.errors = []
        self.console = []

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
            self._event(m)

    def _event(self, m):
        method = m.get("method")
        if method == "Runtime.exceptionThrown":
            d = m["params"]["exceptionDetails"]
            text = d.get("text", "exception")
            self.errors.append(text)
            self.console.append(f"exception: {text} {d.get('exception', {}).get('description', '')}")
        elif method == "Runtime.consoleAPICalled":
            text = " ".join(str(a.get("value", a.get("description"))) for a in m["params"]["args"])
            if m["params"]["type"] == "error":
                self.errors.append(text)
            self.console.append(f"console.{m['params']['type']}: {text}")
        elif method == "Log.entryAdded":
            e = m["params"]["entry"]
            self.console.append(f"log.{e.get('level')}/{e.get('source')}: {e.get('text', '')} {e.get('url', '')}")

    def drain(self, seconds=0.3):
        """Дочитывает события, пришедшие без запроса (записи консоли после действия)."""
        end = time.time() + seconds
        while time.time() < end:
            try:
                self._event(json.loads(self.ws.recv(timeout=0.05)))
            except TimeoutError:
                pass

    def file_url_entries(self):
        """Записи консоли, где упоминается file: (ошибка «…не имеет права загружать file:///…»)."""
        self.drain()
        return [c for c in self.console if "file:" in c.lower()]

    def eval(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")


class EdgeBrowser:
    """Один headless Edge на весь прогон (быстрее, чем по процессу на тест).

    Каждому тесту отдаётся новая вкладка в отдельном browser context: localStorage, cookies
    и прочее состояние между тестами не протекают. Упавший браузер запускается заново.
    """

    def __init__(self, profile):
        self.profile = profile
        self.proc = None
        self.port = None

    def _start(self):
        self.port = _free_port()
        self.proc = subprocess.Popen(
            [EDGE, "--headless=new", "--disable-gpu", f"--user-data-dir={self.profile}",
             "--window-size=1600,900", f"--remote-debugging-port={self.port}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=2) as r:
                    self.browser_ws = json.load(r)["webSocketDebuggerUrl"]
                return
            except OSError:
                time.sleep(0.2)
        raise AssertionError("DevTools не ответил")

    def ensure(self):
        if self.proc is None or self.proc.poll() is not None:
            self._start()

    def _browser_call(self, method, **params):
        from websockets.sync.client import connect as ws_connect
        with ws_connect(self.browser_ws, max_size=None, open_timeout=10) as ws:
            ws.send(json.dumps({"id": 1, "method": method, "params": params}))
            while True:
                m = json.loads(ws.recv(timeout=30))
                if m.get("id") == 1:
                    if "error" in m:
                        raise RuntimeError(m["error"])
                    return m.get("result", {})

    def new_page(self):
        """(ws_url страницы, id контекста) для свежей вкладки в новом изолированном контексте."""
        self.ensure()
        try:
            ctx = self._browser_call("Target.createBrowserContext")["browserContextId"]
        except Exception:  # noqa: BLE001 — браузер завис или умер: перезапустить один раз
            self.close()
            self.ensure()
            ctx = self._browser_call("Target.createBrowserContext")["browserContextId"]
        tid = self._browser_call("Target.createTarget", url="about:blank", browserContextId=ctx,
                                 width=1600, height=900)["targetId"]
        return f"ws://127.0.0.1:{self.port}/devtools/page/{tid}", ctx

    def dispose_context(self, ctx):
        try:
            self._browser_call("Target.disposeBrowserContext", browserContextId=ctx)
        except Exception:  # noqa: BLE001 — браузер уже не отвечает: его снимет close()
            pass

    def close(self):
        """Browser.close, затем снять дерево процессов Edge и убрать профиль."""
        if self.proc is not None:
            try:
                self._browser_call("Browser.close")
            except Exception:  # noqa: BLE001 — закрыл соединение раньше ответа / не отвечает
                pass
            # Edge порождает дочерние процессы: terminate() родителя их не закрывает,
            # поэтому дерево снимаем целиком, пока родитель жив
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


@pytest.fixture
def cdp_page(edge_browser):
    ws_url, ctx = edge_browser.new_page()
    cdp = None
    try:
        cdp = Cdp(ws_url)
        cdp.call("Runtime.enable")
        cdp.call("Log.enable")
        # анимации не нужны: JS и CSS уважают reduced-motion; тесты анимаций включают no-preference сами
        cdp.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
        yield cdp
    finally:
        if cdp is not None:
            try:
                cdp.call("Emulation.clearDeviceMetricsOverride")
            except Exception:  # noqa: BLE001
                pass
            cdp.ws.close()
        edge_browser.dispose_context(ctx)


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
    assert cdp_page.eval("document.querySelectorAll('.modal').length") == 0
    _real_dblclick(cdp_page, *pts["empty"])
    assert cdp_page.eval("document.querySelectorAll('.modal .modal-input').length") == 1
    assert not cdp_page.errors


@pytest.fixture
def dnd_url(tmp_path_factory):
    """Своя демо-БД на тест: перетаскивание меняет данные."""
    tmp = tmp_path_factory.mktemp("dnddb")
    seed_demo.seed(str(tmp / "state.db"), n_files=8000)
    yield from _serve(str(tmp / "state.db"))


DND_READY_JS = """(async () => {
  const app = window.__app;
  if (!app || !app.store.unsorted().length || !document.querySelector('.world .group')) return null;
  const q = document.querySelector('.unsorted-search');
  q.value = '0';
  q.dispatchEvent(new Event('input'));
  await new Promise((r) => requestAnimationFrame(() => r()));
  return { filtered: app.sidebar.ids().length, unsorted: app.store.unsorted().length };
})()"""

ROW_POS_JS = """(async (idx) => {
  const list = document.getElementById('unsorted-list');
  // строка 0 в дереве — узел источника, поэтому элемент idx лежит на позиции idx + 1
  const pos = idx + 1;
  list.scrollTop = Math.max(0, pos * 28 - 56);
  await new Promise((r) => requestAnimationFrame(() => r()));
  const row = document.querySelector('.vl-row[data-index="' + pos + '"]');
  const b = row.getBoundingClientRect();
  return [b.left + 40, b.top + b.height / 2];
})"""

TARGET_POS_JS = """(async () => {
  const app = window.__app;
  const g = app.store.childGroups(null).find((x) => x.collapsed === false && app.store.groupFiles(x.id).length < 50);
  const b = app.canvas.boxOf(g.id);
  app.camera.set({ x: b.x - 100, y: b.y - 100, zoom: 1 });
  await new Promise((r) => requestAnimationFrame(() => r()));
  await new Promise((r) => requestAnimationFrame(() => r()));
  const r = document.getElementById('canvas').getBoundingClientRect();
  const s = app.camera.worldToScreen({ x: b.x + 50, y: b.y + 50 });
  return { gid: g.id, before: app.store.groupFiles(g.id).length, pt: [r.left + s.x, r.top + s.y] };
})()"""


def _mouse(cdp, type_, x, y, mods=0, **kw):
    cdp.call("Input.dispatchMouseEvent", type=type_, x=x, y=y, modifiers=mods, **kw)


def _click(cdp, x, y, mods=0):
    _mouse(cdp, "mouseMoved", x, y, mods)
    _mouse(cdp, "mousePressed", x, y, mods, button="left", clickCount=1, buttons=1)
    _mouse(cdp, "mouseReleased", x, y, mods, button="left", clickCount=1)


def _drag(cdp, a, b, mods=0):
    _mouse(cdp, "mouseMoved", *a, mods)
    _mouse(cdp, "mousePressed", *a, mods, button="left", clickCount=1, buttons=1)
    for i in range(1, 9):
        x = a[0] + (b[0] - a[0]) * i / 8
        y = a[1] + (b[1] - a[1]) * i / 8
        _mouse(cdp, "mouseMoved", x, y, mods, buttons=1)
    _mouse(cdp, "mouseReleased", *b, mods, button="left", clickCount=1)


def _items_word(n):
    m10, m100 = n % 10, n % 100
    w = "элемент" if m10 == 1 and m100 != 11 else "элемента" if 2 <= m10 <= 4 and not 12 <= m100 <= 14 else "элементов"
    return f"{n} {w}"


def _wait(cdp, expr, tries=50):
    for _ in range(tries):
        v = cdp.eval(expr)
        if v:
            return v
        time.sleep(0.1)
    return v


def test_select_500_drag_to_group_and_back(dnd_url, cdp_page):
    """Поиск + Shift-диапазон = 500 файлов; перетаскивание в группу и обратно на панель (реальные события мыши)."""
    cdp_page.call("Page.navigate", url=dnd_url + "/")
    info = _wait(cdp_page, DND_READY_JS, 150)
    assert info and info["filtered"] > 600, info
    total = info["unsorted"]
    first = cdp_page.eval(f"({ROW_POS_JS})(0)")
    _click(cdp_page, *first)
    assert cdp_page.eval("window.__app.selection.size()") == 1
    last = cdp_page.eval(f"({ROW_POS_JS})(499)")
    _click(cdp_page, *last, mods=8)  # Shift
    assert cdp_page.eval("window.__app.selection.size()") == 500
    assert cdp_page.eval("document.querySelectorAll('.vl-row').length") < 60  # виртуальный список
    tgt = cdp_page.eval(TARGET_POS_JS)
    last = cdp_page.eval(f"({ROW_POS_JS})(499)")
    _drag(cdp_page, last, tgt["pt"])
    moved = _wait(cdp_page, f"window.__app.store.unsorted().length === {total - 500}")
    assert moved, "файлы не ушли из нераспределённых"
    gid = tgt["gid"]
    after = _wait(cdp_page, f"window.__app.store.groupFiles({gid}).length === {tgt['before'] + 500}")
    assert after
    names = cdp_page.eval(f"window.__app.store.groupFiles({gid}).map((f) => f.name)")
    assert len(names) == tgt["before"] + 500
    # сервер подтвердил: после эха файлы по-прежнему в группе, счётчик в шапке обновился
    time.sleep(1)
    assert cdp_page.eval(f"window.__app.store.groupFiles({gid}).length") == tgt["before"] + 500
    assert str(tgt["before"] + 500) == cdp_page.eval(
        f"document.querySelector('.group[data-id=\"{gid}\"] > .group-header .group-count').textContent")
    assert _items_word(total - 500) in cdp_page.eval("document.querySelector('.unsorted-counter').textContent")
    # обратно: тянем выделенную карточку с полотна на панель
    pos = _wait(cdp_page, """(() => {
      const s = window.__app.selection;
      const c = [...document.querySelectorAll('.card-file.selected')][0];
      if (!c) return null;
      const r = c.getBoundingClientRect();
      return [r.left + 20, r.top + r.height / 2];
    })()""")
    assert pos, "выделенных карточек на полотне нет"
    side = cdp_page.eval("(() => { const r = document.getElementById('sidebar').getBoundingClientRect(); return [r.left + 100, r.top + 300]; })()")
    _drag(cdp_page, pos, side)
    assert _wait(cdp_page, f"window.__app.store.unsorted().length === {total}"), "файлы не вернулись на панель"
    assert cdp_page.eval(f"window.__app.store.groupFiles({gid}).length") == tgt["before"]
    # Esc снимает выделение
    cdp_page.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", windowsVirtualKeyCode=27)
    cdp_page.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", windowsVirtualKeyCode=27)
    assert cdp_page.eval("window.__app.selection.size()") == 0
    assert not cdp_page.errors, cdp_page.errors


def test_rubber_band_selects_visible_cards(dnd_url, cdp_page):
    cdp_page.call("Page.navigate", url=dnd_url + "/")
    assert _wait(cdp_page, DND_READY_JS, 150)
    tgt = cdp_page.eval(TARGET_POS_JS)
    x, y = tgt["pt"]
    _drag(cdp_page, (x - 90, y - 20), (x + 150, y + 150), mods=8)  # старт на пустом месте левее группы
    n = cdp_page.eval("window.__app.selection.size()")
    assert n > 0
    assert cdp_page.eval("document.querySelectorAll('.card-file.selected').length") == n
    assert cdp_page.eval("document.querySelectorAll('.rubber-band').length") == 0
    # обычное перетаскивание по пустому месту по-прежнему двигает камеру, а не выделяет
    cdp_page.eval("window.__app.selection.clear()")
    cam = cdp_page.eval("window.__app.camera.get().x")
    r = cdp_page.eval("(() => { const b = document.getElementById('canvas').getBoundingClientRect(); return [b.left, b.top]; })()")
    _drag(cdp_page, (r[0] + 15, r[1] + 15), (r[0] + 95, r[1] + 15))
    assert cdp_page.eval("window.__app.camera.get().x") != cam
    assert cdp_page.eval("window.__app.selection.size()") == 0
    assert not cdp_page.errors, cdp_page.errors

"""Полотно, итерация 2: ресайз группы, перенос группы в группу и наружу, элементы в пустоте, клик по пустому,
фон в клетку (headless Edge, реальные события мыши). Один сервер на модуль, тест ждёт условий, а не времени.
"""
import json
import os

import pytest

from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _click, _drag, _mouse, _serve, _wait, cdp_page  # noqa: F401

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

ZOOM = 0.7
CAM = (-50, -50)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("canvas2db")
    src = tmp / "источник"
    for i in range(1, 8):
        p = src / f"f{i}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    (src / "Папка").mkdir()
    conn = db.connect(str(tmp / "state.db"))
    st = State(conn)
    st.set_settings(sources=[str(src)])
    st.update_group(st.trash_group_id(), x=3000, y=3000)  # корзина подальше от сцены
    ids = {
        "А": st.create_group("А", None, 0, 0)["id"],
        "Б": st.create_group("Б", None, 0, 500)["id"],
        "В": st.create_group("В", None, 1000, 0)["id"],
        "Дубль": st.create_group("Дубль", None, 1000, 500)["id"],
    }
    ids["В/Дубль"] = st.create_group("Дубль", ids["В"], 0, 0)["id"]
    for gid in ids.values():
        st.update_group(gid, collapsed=False)
    scanner.scan(conn, [str(src)], None)
    fids = {f["name"]: f["id"] for f in st.file_dicts()}
    st.assign_files([fids[f"f{i}.txt"] for i in range(1, 6)], ids["А"])
    conn.close()
    gen = _serve(str(tmp / "state.db"))
    yield next(gen), ids, fids
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    url, ids, fids = env
    cdp_page.call("Page.navigate", url=url + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.files().length === 8 && !!document.querySelector('.world .group')", 150)
    cdp_page.eval(f"""(async () => {{
      window.__app.camera.set({{ x: {CAM[0]}, y: {CAM[1]}, zoom: {ZOOM} }});
      await new Promise((r) => requestAnimationFrame(() => r()));
      await new Promise((r) => requestAnimationFrame(() => r()));
    }})()""")
    cdp_page.ids, cdp_page.fids = ids, fids
    return cdp_page


def scr(cdp, wx, wy):
    """Мировая точка -> клиентские координаты окна."""
    return cdp.eval(f"""(() => {{
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = window.__app.camera.worldToScreen({{ x: {wx}, y: {wy} }});
      return [r.left + s.x, r.top + s.y];
    }})()""")


def box(cdp, gid, kind="group"):
    return cdp.eval(f"(() => {{ const b = window.__app.canvas.boxOf({gid}, {json.dumps(kind)}); return b && {{ x: b.x, y: b.y, w: b.w, h: b.h }}; }})()")


def card_pt(cdp, fid):
    frames(cdp)  # после оптимистичного переноса раскладка обновляется в следующем кадре
    return cdp.eval(f"""(() => {{
      const n = document.querySelector('.card-file[data-id="{fid}"]');
      if (!n) return null;
      const b = n.getBoundingClientRect();
      return [b.left + 30, b.top + b.height / 2];
    }})()""")


def frames(cdp):
    cdp.eval("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())))")


def test_group_resize_width_and_height(page):
    cdp, a = page, page.ids["А"]
    b = box(cdp, a)
    assert b["w"] == 632
    # правый край: +150 экранных px -> +214 мировых, 4 колонки
    start = scr(cdp, b["x"] + b["w"] - 5, b["y"] + 60)
    _drag(cdp, start, (start[0] + 150, start[1]))
    want_w = round(632 + 150 / ZOOM)
    assert _wait(cdp, f"window.__app.store.group({a}).w === {want_w}", 100), cdp.eval(f"window.__app.store.group({a})")
    frames(cdp)
    assert box(cdp, a)["w"] == want_w
    ys = cdp.eval(f"window.__app.store.groupFiles({a}).map((f) => window.__app.canvas.boxOf(f.id, 'file').y)")
    assert len(set(ys[:4])) == 1 and ys[4] > ys[0], ys  # 4 в ряд, пятый ниже
    # нижний край: +140 экранных px -> высота задана, не меньше содержимого
    b = box(cdp, a)
    start = scr(cdp, b["x"] + 100, b["y"] + b["h"] - 5)
    _drag(cdp, start, (start[0], start[1] + 140))
    want_h = round(b["h"] + 140 / ZOOM)
    assert _wait(cdp, f"window.__app.store.group({a}).h === {want_h}", 100), cdp.eval(f"window.__app.store.group({a})")
    frames(cdp)
    assert box(cdp, a)["h"] == want_h
    # угол: меньше минимума не бывает
    b = box(cdp, a)
    start = scr(cdp, b["x"] + b["w"] - 6, b["y"] + b["h"] - 6)
    _drag(cdp, start, (start[0] - 470, start[1] - 200))
    assert _wait(cdp, f"window.__app.store.group({a}).w === 220 && window.__app.store.group({a}).h === 120", 100)
    frames(cdp)
    b = box(cdp, a)
    assert b["w"] == 220 and b["h"] > 120  # высота — по содержимому (5 файлов в одну колонку)
    assert not cdp.errors, cdp.errors


def test_file_to_void_and_back(page):
    cdp, a, fids = page, page.ids["А"], page.fids
    f1, f2, f3 = fids["f1.txt"], fids["f2.txt"], fids["f3.txt"]
    void = scr(cdp, 100, 850)
    _drag(cdp, card_pt(cdp, f1), void)
    assert _wait(cdp, f"(() => {{ const f = window.__app.store.file({f1}); return f.group_id === null && f.x !== null; }})()", 100)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")  # эхо сервера
    f = cdp.eval(f"window.__app.store.file({f1})")
    assert f["group_id"] is None and abs(f["y"] - 850) < 60 and abs(f["x"] - 100) < 60, f
    assert _wait(cdp, f"!!document.querySelector('.card-file.void[data-id=\"{f1}\"]')")
    assert cdp.eval(f"window.__app.store.isPlaced({f1})") is True  # в пустоте — разложен, в панели его нет
    # из пустоты — в группу
    _drag(cdp, card_pt(cdp, f1), scr(cdp, box(cdp, a)["x"] + 60, box(cdp, a)["y"] + 15))
    assert _wait(cdp, f"(() => {{ const f = window.__app.store.file({f1}); return f.group_id === {a} && f.x === null; }})()", 100)
    # пачкой в пустоту: Ctrl+клик по второй, тянем — столбиком через 24
    _click(cdp, *card_pt(cdp, f2))
    _click(cdp, *card_pt(cdp, f3), mods=2)
    assert cdp.eval("window.__app.selection.size()") == 2
    _drag(cdp, card_pt(cdp, f3), scr(cdp, 300, 850))
    assert _wait(cdp, f"window.__app.store.voidItems().length === 2", 100)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    ys = sorted(cdp.eval("window.__app.store.voidItems().map((f) => f.y)"))
    assert ys[1] - ys[0] == 24, ys
    # клик по пустому месту снимает выделение
    _click(cdp, *scr(cdp, 900, 900))
    assert _wait(cdp, "window.__app.selection.size() === 0")
    # рамка выделяет карточки в пустоте
    p0, p1 = scr(cdp, 180, 790), scr(cdp, 560, 930)
    _drag(cdp, p0, p1, mods=8)
    assert sorted(cdp.eval("window.__app.selection.ids()")) == sorted([f2, f3])
    # из пустоты — обратно в панель
    side = cdp.eval("(() => { const r = document.getElementById('sidebar').getBoundingClientRect(); return [r.left + 100, r.top + 300]; })()")
    _drag(cdp, card_pt(cdp, f2), side)
    assert _wait(cdp, f"window.__app.store.voidItems().length === 0", 100)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    for fid in (f2, f3):
        f = cdp.eval(f"window.__app.store.file({fid})")
        assert f["group_id"] is None and f["x"] is None and f["y"] is None, f
    assert cdp.eval(f"window.__app.store.isPlaced({f2})") is False
    assert not cdp.errors, cdp.errors


def test_folder_card_in_void(page):
    cdp = page
    d = page.fids["Папка"]
    row = cdp.eval("""(() => {
      const r = [...document.querySelectorAll('.vl-row')].find((x) => x.querySelector('.row-name').textContent === 'Папка');
      const b = r.querySelector('.row-name').getBoundingClientRect();
      return [b.left + b.width / 2, b.top + b.height / 2];
    })()""")
    _drag(cdp, row, scr(cdp, 100, 850))
    assert _wait(cdp, f"!!document.querySelector('.card-file.card-dir.void[data-id=\"{d}\"]')", 100)
    n = cdp.eval(f"""(() => {{ const n = document.querySelector('.card-file[data-id="{d}"]');
      return [n.querySelector('.card-icon').textContent, n.querySelector('.card-icon').hidden, n.querySelector('.ext-badge').hidden]; }})()""")
    assert n == ["📁", False, True]
    # обратно в панель, чтобы не мешать другим тестам
    side = cdp.eval("(() => { const r = document.getElementById('sidebar').getBoundingClientRect(); return [r.left + 100, r.top + 300]; })()")
    _drag(cdp, card_pt(cdp, d), side)
    assert _wait(cdp, f"window.__app.store.file({d}).x === null", 100)
    assert not cdp.errors, cdp.errors


def _drag_hold(cdp, a, b):
    """Как _drag, но без отпускания: можно проверить подсветку цели."""
    _mouse(cdp, "mouseMoved", *a)
    _mouse(cdp, "mousePressed", *a, button="left", clickCount=1, buttons=1)
    for i in range(1, 9):
        _mouse(cdp, "mouseMoved", a[0] + (b[0] - a[0]) * i / 8, a[1] + (b[1] - a[1]) * i / 8, buttons=1)


def test_group_reparent_in_and_out_with_error_rollback(page):
    cdp, ids = page, page.ids
    bb, vb = box(cdp, ids["Б"]), box(cdp, ids["В"])
    head = scr(cdp, bb["x"] + 40, bb["y"] + 15)
    tgt = scr(cdp, vb["x"] + vb["w"] - 60, vb["y"] + vb["h"] - 8)  # тело «В» под подгруппой
    _drag_hold(cdp, head, tgt)
    assert cdp.eval(f"!!document.querySelector('.group.drop-target[data-id=\"{ids['В']}\"]')"), "цель не подсвечена"
    _mouse(cdp, "mouseReleased", *tgt, button="left", clickCount=1)
    assert _wait(cdp, f"window.__app.store.group({ids['Б']}).parent_id === {ids['В']}", 100)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    assert cdp.eval(f"window.__app.store.group({ids['Б']}).parent_id") == ids["В"]
    assert not cdp.eval("document.querySelector('.group.drop-target')")
    frames(cdp)
    # вложенную — наружу, на пустое место
    sb = box(cdp, ids["Б"])
    head = scr(cdp, sb["x"] + 40, sb["y"] + 15)
    out = scr(cdp, 700, 800)
    _drag(cdp, head, out)
    assert _wait(cdp, f"window.__app.store.group({ids['Б']}).parent_id === null", 100)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    g = cdp.eval(f"window.__app.store.group({ids['Б']})")
    assert g["parent_id"] is None and abs(g["x"] - 660) < 80 and abs(g["y"] - 785) < 80, g
    # ошибка (такое имя уже есть в «В») -> тост и откат
    db_ = box(cdp, ids["Дубль"])
    vb = box(cdp, ids["В"])
    _drag(cdp, scr(cdp, db_["x"] + 40, db_["y"] + 15), scr(cdp, vb["x"] + vb["w"] - 60, vb["y"] + vb["h"] - 8))
    assert _wait(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent.includes('уже существует'))", 100)
    assert _wait(cdp, f"window.__app.store.group({ids['Дубль']}).parent_id === null", 50)
    frames(cdp)
    assert box(cdp, ids["Дубль"])["x"] == 1000  # вернулась на место
    # в саму себя (свою подгруппу) — без подсветки
    vb = box(cdp, ids["В"])
    sub = box(cdp, ids["В/Дубль"])
    a = scr(cdp, vb["x"] + 40, vb["y"] + 15)
    _drag_hold(cdp, a, (a[0] + 5, a[1] + 60))
    assert not cdp.eval("document.querySelector('.group.drop-target')")
    _mouse(cdp, "mouseReleased", a[0] + 5, a[1] + 60, button="left", clickCount=1)
    assert sub  # подгруппа на месте
    assert not cdp.errors, cdp.errors


def test_grid_background_follows_camera(page):
    cdp = page
    g = cdp.eval("""(() => { const el = document.getElementById('canvas');
      return [el.classList.contains('grid'), el.style.backgroundSize, getComputedStyle(el).backgroundImage]; })()""")
    assert g[0] is True and "16.8px 16.8px" in g[1] and "linear-gradient" in g[2], g
    cdp.eval("window.__app.camera.set({ x: 0, y: 0, zoom: 2 })")
    frames(cdp)
    assert "48px 48px" in cdp.eval("document.getElementById('canvas').style.backgroundSize")
    assert not cdp.errors, cdp.errors


def test_drop_onto_collapsed_group_expands_it(page):
    cdp, ids = page, page.ids
    a = ids["А"]
    cdp.eval(f"window.__app.conn.send('group.update', {{ id: {a}, collapsed: true }})")
    assert _wait(cdp, f"window.__app.store.isCollapsed({a}) === true", 50)
    frames(cdp)
    # группа на свёрнутую группу
    bb, ab = box(cdp, ids["Б"]), box(cdp, a)
    assert ab["h"] == 34
    _drag(cdp, scr(cdp, bb["x"] + 40, bb["y"] + 15), scr(cdp, ab["x"] + 100, ab["y"] + 15))
    assert _wait(cdp, f"window.__app.store.group({ids['Б']}).parent_id === {a}", 100)
    assert _wait(cdp, f"window.__app.store.isCollapsed({a}) === false", 50)
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    assert cdp.eval(f"window.__app.store.group({a}).collapsed") is False  # сервер подтвердил
    frames(cdp)
    assert box(cdp, ids["Б"]) is not None  # вложенная группа видна
    # файл из панели на свёрнутую группу
    cdp.eval(f"window.__app.conn.send('group.update', {{ id: {a}, collapsed: true }})")
    assert _wait(cdp, f"window.__app.store.isCollapsed({a}) === true", 50)
    frames(cdp)
    f6 = page.fids["f6.txt"]
    row = cdp.eval("""(() => {
      const r = [...document.querySelectorAll('.vl-row')].find((x) => x.querySelector('.row-name').textContent === 'f6.txt');
      const b = r.querySelector('.row-name').getBoundingClientRect();
      return [b.left + b.width / 2, b.top + b.height / 2];
    })()""")
    ab = box(cdp, a)
    _drag(cdp, row, scr(cdp, ab["x"] + 100, ab["y"] + 15))
    assert _wait(cdp, f"window.__app.store.file({f6}).group_id === {a}", 100)
    assert _wait(cdp, f"window.__app.store.isCollapsed({a}) === false", 50)
    frames(cdp)
    assert box(cdp, f6, "file") is not None
    assert not cdp.errors, cdp.errors


TRANSITION_JS = """((sel) => { const e = document.querySelector(sel); const s = getComputedStyle(e);
  const props = s.transitionProperty.split(', '), durs = s.transitionDuration.split(', ');
  const m = {}; props.forEach((p, i) => { m[p] = durs[i % durs.length]; }); return m; })"""


def test_neighbours_move_with_the_collapse_animation(page):
    cdp, ids = page, page.ids
    # длительности переходов зависят от prefers-reduced-motion, а headless Edge берёт его из настроек
    # анимации Windows: без эмуляции тест зависит от машины
    cdp.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference"}])
    frames(cdp)
    cdp.eval("new Promise((r) => setTimeout(r, 100))")  # .fresh снимается на следующих кадрах
    frames(cdp)
    g = cdp.eval(f"{TRANSITION_JS}('.group[data-id=\"{ids['А']}\"]')")
    c = cdp.eval(f"{TRANSITION_JS}('.card-file')")
    assert g["height"] != "0s" and g["top"] == g["height"] and g["left"] == g["height"], g
    assert c["top"] == g["height"] and c["left"] == g["height"], c


def test_no_position_transition_while_dragging_group(page):
    cdp, ids = page, page.ids
    # как выше: без эмуляции при reduced-motion переходов нет вовсе и тест проходил бы впустую
    cdp.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference"}])
    frames(cdp)
    cdp.eval("new Promise((r) => setTimeout(r, 100))")
    bb = box(cdp, ids["Б"])
    head = scr(cdp, bb["x"] + 40, bb["y"] + 15)
    _drag_hold(cdp, head, (head[0] + 60, head[1] + 40))
    try:
        g = cdp.eval(f"{TRANSITION_JS}('.group[data-id=\"{ids['Б']}\"]')")
        assert g.get("top", "0s") == "0s" and g.get("left", "0s") == "0s" and g.get("height", "0s") == "0s", g
    finally:
        _mouse(cdp, "mouseReleased", head[0] + 60, head[1] + 40, button="left", clickCount=1)
    _wait(cdp, "!document.querySelector('.world.moving')", 50)
    assert not cdp.errors, cdp.errors

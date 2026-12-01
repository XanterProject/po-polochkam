"""Дерево в панели: раскрытие, перенос папки и файла из раскрытой папки в группу, reveal (headless Edge, реальная мышь).

Источник — настоящая папка во временном каталоге: tree.expand читает её с диска.
"""
import json
import os

import pytest

from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _click, _drag, _serve, _wait, cdp_page  # noqa: F401

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("treedb")
    src = tmp / "источник"
    for rel in ("Альфа/a1.pdf", "Альфа/a2.pdf", "Альфа/Глубокая/deep.pdf", "Бета/b1.txt", "root.txt"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    (src / "Пустая").mkdir()
    conn = db.connect(str(tmp / "state.db"))
    st = State(conn)
    st.set_settings(sources=[str(src)])
    gid = st.create_group("Цель", None, 0, 0)["id"]
    scanner.scan(conn, [str(src)], None)
    conn.close()
    gen = _serve(str(tmp / "state.db"))
    yield next(gen), str(src), gid
    try:
        next(gen)
    except StopIteration:
        pass


def _names(cdp):
    return cdp.eval("""[...document.querySelectorAll('.vl-row')]
      .sort((a, b) => a.dataset.index - b.dataset.index).map((r) => r.querySelector('.row-name').textContent)""")


def _row_pt(cdp, name, part=".row-name"):
    return cdp.eval(f"""(() => {{
      const r = [...document.querySelectorAll('.vl-row')].find((x) => x.querySelector('.row-name').textContent === {json.dumps(name, ensure_ascii=False)});
      if (!r) return null;
      const b = r.querySelector({json.dumps(part)}).getBoundingClientRect();
      return [b.left + b.width / 2, b.top + b.height / 2];
    }})()""")


def _fid(cdp, name):
    return cdp.eval(f"window.__app.store.files().find((f) => f.name === {json.dumps(name, ensure_ascii=False)}).id")


def _group_pt(cdp, gid):
    return cdp.eval(f"""(async () => {{
      const app = window.__app;
      const b = app.canvas.boxOf({gid});
      app.camera.set({{ x: b.x - 100, y: b.y - 100, zoom: 1 }});
      await new Promise((r) => requestAnimationFrame(() => r()));
      await new Promise((r) => requestAnimationFrame(() => r()));
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = app.camera.worldToScreen({{ x: b.x + 50, y: b.y + 50 }});
      return [r.left + s.x, r.top + s.y];
    }})()""")


def test_tree_expand_drag_folder_and_file_reveal(env, cdp_page):
    cdp = cdp_page
    url, src, gid = env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.files().length === 4 && !!document.querySelector('.vl-row')", 150)
    # источник, затем папки (по алфавиту), затем файлы; нераскрытые папки не читались
    assert _names(cdp) == [src, "Альфа", "Бета", "Пустая", "root.txt"]
    assert cdp.eval("document.querySelector('.unsorted-counter').textContent") == "4 элемента"
    assert cdp.eval("document.querySelector('.unsorted-hint').textContent") == "Ищет только в открытых папках"

    # ---- раскрыть «Альфа» стрелкой ----
    _click(cdp, *_row_pt(cdp, "Альфа", ".row-arrow"))
    assert _wait(cdp, "document.querySelectorAll('.vl-row').length === 8", 100), _names(cdp)
    assert _names(cdp) == [src, "Альфа", "Глубокая", "a1.pdf", "a2.pdf", "Бета", "Пустая", "root.txt"]
    assert cdp.eval("document.querySelector('.unsorted-counter').textContent") == "7 элементов"
    # стрелка не выделяет строку
    assert cdp.eval("window.__app.selection.size()") == 0
    # раскрытая папка сворачивается локально, повторное раскрытие — без запроса к серверу
    _click(cdp, *_row_pt(cdp, "Альфа", ".row-arrow"))
    assert _wait(cdp, "document.querySelectorAll('.vl-row').length === 5")
    _click(cdp, *_row_pt(cdp, "Альфа", ".row-arrow"))
    assert _wait(cdp, "document.querySelectorAll('.vl-row').length === 8")
    # пустая папка: после чтения «(пусто)»
    _click(cdp, *_row_pt(cdp, "Пустая", ".row-arrow"))
    assert _wait(cdp, "[...document.querySelectorAll('.row-name')].some((n) => n.textContent === '(пусто)')", 100)

    # ---- перетащить папку «Бета» в группу ----
    beta, a1 = _fid(cdp, "Бета"), _fid(cdp, "a1.pdf")
    _drag(cdp, _row_pt(cdp, "Бета"), _group_pt(cdp, gid))
    assert _wait(cdp, f"window.__app.store.file({beta}).group_id === {gid}", 100), "папка не в группе"
    assert _wait(cdp, "![...document.querySelectorAll('.row-name')].some((n) => n.textContent === 'Бета')"), "строка папки осталась"
    # сервер подтвердил и остался в группе
    cdp.eval("new Promise((r) => setTimeout(r, 500))")
    assert cdp.eval(f"window.__app.store.file({beta}).group_id") == gid

    # ---- перетащить файл из раскрытой папки ----
    _drag(cdp, _row_pt(cdp, "a1.pdf"), _group_pt(cdp, gid))
    assert _wait(cdp, f"window.__app.store.file({a1}).group_id === {gid}", 100), "файл не в группе"
    assert _wait(cdp, "![...document.querySelectorAll('.row-name')].some((n) => n.textContent === 'a1.pdf')")
    assert "a2.pdf" in _names(cdp) and "Альфа" in _names(cdp)

    # ---- reveal: путь раскрывается, строка прокручивается и подсвечивается ----
    _click(cdp, *_row_pt(cdp, "Глубокая", ".row-arrow"))
    assert _wait(cdp, "!!window.__app.store.files().find((f) => f.name === 'deep.pdf')", 100)
    deep = _fid(cdp, "deep.pdf")
    _click(cdp, *_row_pt(cdp, "Альфа", ".row-arrow"))  # свернуть «Альфа»
    assert _wait(cdp, "![...document.querySelectorAll('.row-name')].some((n) => n.textContent === 'Глубокая')")
    assert cdp.eval(f"window.__app.sidebar.reveal({deep})") is True
    assert _wait(cdp, "!!document.querySelector('.vl-row.reveal')", 20)
    assert cdp.eval("document.querySelector('.vl-row.reveal .row-name').textContent") == "deep.pdf"
    assert _wait(cdp, "!document.querySelector('.vl-row.reveal')", 60), "подсветка не снялась"
    assert not cdp.errors, cdp.errors

"""Итерация 3 в headless Edge на демо-шаре (make_fake_share): отображаемые имена и «✎», «Переименовать» и F2,
«Преобразовать в группу» (меню и автопреобразование при переносе), скрытие преобразованной папки в дереве.

Источник — настоящая папка во временном каталоге; диск до «Применить» не меняется.
"""
import json
import os

import pytest

from make_fake_share import make
from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _drag, _serve, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_help import _card_pt
from test_web_menus import ITEMS_JS, NO_MENU, NO_MODAL, _click_el, _key, _menu, _modal, _right_click, _type
from test_web_tree import _group_pt, _row_pt

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

WAIT = 100


@pytest.fixture
def env(tmp_path):
    info = make(str(tmp_path / "fs"))
    conn = db.connect(str(tmp_path / "state.db"))
    st = State(conn)
    st.set_settings(sources=[info["src"]])
    gid = st.create_group("Цель", None, 0, 0)["id"]
    scanner.scan(conn, [info["src"]], None)
    conn.close()
    gen = _serve(str(tmp_path / "state.db"))
    info["url"] = next(gen)
    info["gid"] = gid
    yield info
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    cdp_page.call("Page.navigate", url=env["url"] + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.loaded() && !!document.querySelector('.vl-row[data-id]')", 150)
    cdp_page.env = env
    return cdp_page


def _w(cdp, expr, what=""):
    assert _wait(cdp, expr, WAIT), f"не дождались: {what or expr}"


def _fid(cdp, name):
    return cdp.eval(f"window.__app.store.files().find((f) => f.name === {json.dumps(name, ensure_ascii=False)}).id")


def _assign(cdp, fid, gid):
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{fid}], group_id: {gid} }})")
    _w(cdp, f"window.__app.store.file({fid}).group_id === {gid}", "элемент в группе")
    _w(cdp, f"!!window.__app.canvas.boxOf({fid}, 'file')", "карточка в раскладке")


def _f2(cdp):
    for t in ("keyDown", "keyUp"):
        cdp.call("Input.dispatchKeyEvent", type=t, key="F2", code="F2", windowsVirtualKeyCode=113)


def _tree_names(cdp):
    return cdp.eval("[...document.querySelectorAll('.vl-row .row-name')].map((n) => n.textContent)")


def _card(cdp, fid, sel):
    return f"document.querySelector('.card-file[data-id=\"{fid}\"] {sel}')"


def test_rename_via_menu_shows_new_name_and_mark_and_f2(page):
    cdp, gid = page, page.env["gid"]
    fid = _fid(cdp, "conflict.pdf")
    _assign(cdp, fid, gid)
    _right_click(cdp, *_card_pt(cdp, fid))
    _menu(cdp)
    items = cdp.eval(ITEMS_JS)
    assert items == ["Открыть файл1", "Открыть путь2", "Свойства3", "Сбросить в нераспределённое4", "Удалить5",
                     "Переименовать6", "Копировать путь7"]
    _key(cdp, "6")
    _modal(cdp, ".modal-input")
    # предвыделено имя без расширения: ввод заменяет только его
    sel = "(() => { const i = document.querySelector('.modal-input'); return [i.value, i.selectionStart, i.selectionEnd]; })()"
    _wait(cdp, f"JSON.stringify({sel}) === '[\"conflict.pdf\",0,8]'", 20)
    assert cdp.eval(sel) == ["conflict.pdf", 0, 8]
    _type(cdp, "договор")
    _key(cdp, "Enter")
    _w(cdp, NO_MODAL, "окно закрыто")
    _w(cdp, f"window.__app.store.file({fid}).new_name === 'договор.pdf'", "новое имя в store")
    _w(cdp, f"{_card(cdp, fid, '.card-name')}.textContent === 'договор.pdf'", "новое имя на карточке")
    assert cdp.eval(f"{_card(cdp, fid, '.rename-mark')}.hidden") is False
    assert cdp.eval(f"{_card(cdp, fid, '.rename-mark')}.textContent") == "✎"
    assert cdp.eval(f"{_card(cdp, fid, '.rename-mark')}.title") == "conflict.pdf"
    # на диске ничего не поменялось
    assert os.path.exists(os.path.join(page.env["src"], "conflict.pdf"))
    assert not os.path.exists(os.path.join(page.env["src"], "договор.pdf"))

    # F2 при одном выделенном элементе открывает поле с текущим (новым) именем
    cdp.eval(f"window.__app.selection.set([{fid}])")
    _f2(cdp)
    _modal(cdp, ".modal-input")
    assert cdp.eval("document.querySelector('.modal-input').value") == "договор.pdf"
    _key(cdp, "Escape")
    _w(cdp, NO_MODAL, "окно закрыто")
    # при двух выделенных F2 ничего не открывает
    cdp.eval(f"window.__app.selection.set([{fid}, {_fid(cdp, 'Фото')}])")
    _f2(cdp)
    cdp.eval("new Promise((r) => setTimeout(r, 300))")
    assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0

    # переименование папки в дереве: выделено всё имя
    cdp.eval("window.__app.selection.clear()")
    _right_click(cdp, *_row_pt(cdp, "Фото"))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Показать в дереве1", "Свойства2", "Сбросить в нераспределённое3",
                                  "Удалить (в !УДАЛЕНИЕ!)4", "Переименовать5", "Копировать путь6"]
    _key(cdp, "5")
    _modal(cdp, ".modal-input")
    assert cdp.eval("(() => { const i = document.querySelector('.modal-input'); return [i.selectionStart, i.selectionEnd]; })()") == [0, 4]
    _type(cdp, "Снимки")
    _key(cdp, "Enter")
    _w(cdp, "[...document.querySelectorAll('.vl-row .row-name')].some((n) => n.textContent === 'Снимки')", "новое имя в дереве")
    # недопустимое имя — тост с текстом сервера, имя не меняется
    _right_click(cdp, *_row_pt(cdp, "Снимки"))
    _menu(cdp)
    _key(cdp, "5")
    _modal(cdp, ".modal-input")
    _type(cdp, "a:b")
    _key(cdp, "Enter")
    _w(cdp, "!!document.querySelector('.toast')", "тост об ошибке")
    assert cdp.eval(f"window.__app.store.file({_fid(cdp, 'Фото')}).new_name") == "Снимки"
    assert not cdp.errors, cdp.errors


def test_convert_folder_in_group_hides_it_from_tree(page):
    cdp, gid = page, page.env["gid"]
    folder = _fid(cdp, "Отчёты")
    assert cdp.eval(f"window.__app.store.file({folder}).loaded") is False  # не раскрыта — клиент сначала прочитает
    # у папки в дереве пункта нет
    _right_click(cdp, *_row_pt(cdp, "Отчёты"))
    _menu(cdp)
    assert "Преобразовать в группу" not in "".join(cdp.eval(ITEMS_JS))
    _key(cdp, "Escape")
    _w(cdp, NO_MENU)

    _assign(cdp, folder, gid)
    _right_click(cdp, *_card_pt(cdp, folder))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Свойства1", "Сбросить в нераспределённое2", "Удалить (в !УДАЛЕНИЕ!)3",
                                  "Переименовать4", "Преобразовать в группу5", "Копировать путь6"]
    _key(cdp, "5")
    _w(cdp, f"window.__app.store.groups().some((g) => g.name === 'Отчёты' && g.parent_id === {gid})", "подгруппа «Отчёты»")
    sub = cdp.eval(f"window.__app.store.groups().find((g) => g.name === 'Отчёты' && g.parent_id === {gid}).id")
    _w(cdp, f"window.__app.store.file({folder}).converted_group_id === {sub}", "папка помечена")
    q1 = _fid(cdp, "Q1")
    assert cdp.eval(f"window.__app.store.file({q1}).group_id") == sub  # содержимое — в новой группе
    assert cdp.eval(f"window.__app.store.file({folder}).group_id") is None
    _w(cdp, "![...document.querySelectorAll('.vl-row .row-name')].some((n) => n.textContent === 'Отчёты')", "папки нет в дереве")
    _w(cdp, f"!!document.querySelector('.world .group[data-id=\"{sub}\"]')", "подгруппа на полотне")

    # папка в !УДАЛЕНИЕ! — пункта нет
    trash = cdp.eval("window.__app.store.groups().find((g) => g.kind === 'trash').id")
    junk = _fid(cdp, "Мусор")
    _assign(cdp, junk, trash)
    _right_click(cdp, *_card_pt(cdp, junk))
    _menu(cdp)
    assert "Преобразовать в группу" not in "".join(cdp.eval(ITEMS_JS))
    _key(cdp, "Escape")
    # и при множественном выделении
    other = _fid(cdp, "Фото")
    _assign(cdp, other, gid)
    cdp.eval(f"window.__app.selection.set([{other}, {_fid(cdp, 'Q1')}])")
    _right_click(cdp, *_card_pt(cdp, other))
    _menu(cdp)
    assert "Преобразовать в группу" not in "".join(cdp.eval(ITEMS_JS))
    _key(cdp, "Escape")
    assert not cdp.errors, cdp.errors


def test_auto_convert_on_drag_from_tree(page):
    cdp, gid = page, page.env["gid"]
    cdp.eval("window.__sorterTest = { autoConvert: true }")
    folder = _fid(cdp, "Договоры")
    _drag(cdp, _row_pt(cdp, "Договоры"), _group_pt(cdp, gid))
    _w(cdp, f"window.__app.store.groups().some((g) => g.name === 'Договоры' && g.parent_id === {gid})", "подгруппа «Договоры»")
    sub = cdp.eval(f"window.__app.store.groups().find((g) => g.name === 'Договоры' && g.parent_id === {gid}).id")
    _w(cdp, f"window.__app.store.file({folder}).converted_group_id === {sub}", "папка преобразована")
    assert cdp.eval(f"window.__app.store.file({_fid(cdp, '2024')}).group_id") == sub
    _w(cdp, "![...document.querySelectorAll('.vl-row .row-name')].some((n) => n.textContent === 'Договоры')", "папки нет в дереве")

    # в пустоту — группа верхнего уровня в точке броска
    other = _fid(cdp, "Прочее")
    pt = cdp.eval(f"""(async () => {{
      const app = window.__app;
      const b = app.canvas.boxOf({gid});
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = app.camera.worldToScreen({{ x: b.x + b.w + 200, y: b.y + 20 }});
      const p = {{ x: s.x, y: s.y }};
      return app.canvas.groupAt(p) === null && s.x < r.width - 50 ? [r.left + s.x, r.top + s.y] : null;
    }})()""")
    assert pt, "нет пустого места справа от группы"
    _drag(cdp, _row_pt(cdp, "Прочее"), pt)
    _w(cdp, "window.__app.store.groups().some((g) => g.name === 'Прочее' && g.parent_id === null)", "группа «Прочее»")
    _w(cdp, f"window.__app.store.file({other}).converted_group_id !== null", "папка преобразована")

    # папку, уже лежащую в пустоте, лишь передвинули в пустоте — не преобразуется (необратимо)
    cdp.eval("window.__sorterTest = { autoConvert: false }")
    moved = _fid(cdp, "Мусор")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{moved}], group_id: null, x: 900, y: 40 }})")
    _w(cdp, f"window.__app.store.file({moved}).x === 900", "папка в пустоте")
    _w(cdp, f"!!window.__app.canvas.boxOf({moved}, 'file')", "карточка в пустоте")
    cdp.eval("window.__sorterTest = { autoConvert: true }")
    a = _card_pt(cdp, moved)
    b = (a[0] + 60, a[1] + 120)
    assert cdp.eval(f"(() => {{ const r = document.getElementById('canvas').getBoundingClientRect(); "
                    f"return window.__app.canvas.groupAt({{ x: {b[0]} - r.left, y: {b[1]} - r.top }}) === null; }})()")
    _drag(cdp, a, b)
    _w(cdp, f"window.__app.store.file({moved}).y !== 40", "папка передвинута")
    cdp.eval("new Promise((r) => setTimeout(r, 500))")
    assert cdp.eval(f"window.__app.store.file({moved}).converted_group_id") is None
    assert cdp.eval("window.__app.store.groups().some((g) => g.name === 'Мусор')") is False
    assert cdp.eval(f"window.__app.store.file({moved}).x") is not None

    # без флага — обычный перенос
    cdp.eval("window.__sorterTest = { autoConvert: false }")
    photo = _fid(cdp, "Фото")
    _drag(cdp, _row_pt(cdp, "Фото"), _group_pt(cdp, gid))
    # точка броска может попасть в подгруппу «Договоры» — важно лишь, что папка легла в группу
    _w(cdp, f"window.__app.store.file({photo}).group_id !== null", "папка в группе")
    cdp.eval("new Promise((r) => setTimeout(r, 500))")
    assert cdp.eval("window.__app.store.groups().some((g) => g.name === 'Фото')") is False
    assert cdp.eval(f"window.__app.store.file({photo}).converted_group_id") is None
    assert not cdp.errors, cdp.errors

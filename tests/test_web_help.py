"""Свойства в браузере, справка, панель «Отладка» и выключение (в настройках), меню папки, расформирование пустой группы.

Источник — настоящая папка во временном каталоге (shell.stat/dirsize читают диск); shell подменён.
Реальные события мыши и клавиш в headless Edge, ожидания по условиям.
"""
import json
import os
import re
import time

import pytest

from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _mouse, _serve, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_menus import (
    ITEMS_JS, NO_MENU, NO_MODAL, FakeShell, _click_el, _header, _key, _menu, _mk, _modal,
    _right_click, _view, _w, _zone,
)
from test_web_tree import _fid, _row_pt

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

NB = "(s) => s.replace(/\\s/g, ' ')"
DATE_RE = re.compile(r"^\d\d\.\d\d\.\d{4} \d\d:\d\d$")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("helpdb")
    src = tmp / "источник"
    (src / "Папка").mkdir(parents=True)
    (src / "Папка" / "inner.txt").write_text("abc")
    (src / "a.txt").write_bytes(b"x" * 1536)
    conn = db.connect(str(tmp / "state.db"))
    st = State(conn)
    st.set_settings(sources=[str(src)])
    gid = st.create_group("Цель", None, 0, 0)["id"]
    scanner.scan(conn, [str(src)], None)
    conn.close()
    shell = FakeShell()
    gen = _serve(str(tmp / "state.db"), shell=shell)
    yield next(gen), str(src), gid, shell
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    url, src, gid, shell = env
    cdp_page.call("Page.navigate", url=url + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.files().length === 2 && !!document.querySelector('.vl-row')", 150)
    cdp_page.shell, cdp_page.src, cdp_page.gid, cdp_page.zone = shell, src, gid, 0
    return cdp_page


def _text(cdp, sel):
    return cdp.eval(f"(({NB})(document.querySelector({json.dumps(sel)}).textContent))")


def _row(cdp, name):
    pt = _row_pt(cdp, name)
    assert pt, f"нет строки {name}"
    return pt


def _esc_modal(cdp):
    _key(cdp, "Escape")
    _w(cdp, NO_MODAL, "окно закрыто")


def _card_pt(cdp, fid):
    return cdp.eval(f"""(async () => {{
      const app = window.__app;
      const b = app.canvas.boxOf({fid}, 'file');
      app.camera.set({{ x: b.x - 200, y: b.y - 150, zoom: 1 }});
      for (let i = 0; i < 3; i++) await new Promise((r) => requestAnimationFrame(() => r()));
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = app.camera.worldToScreen({{ x: b.x + b.w / 2, y: b.y + b.h / 2 }});
      return [r.left + s.x, r.top + s.y];
    }})()""")


def _dblclick(cdp, x, y):
    _mouse(cdp, "mouseMoved", x, y)
    for n in (1, 2):
        _mouse(cdp, "mousePressed", x, y, button="left", clickCount=n, buttons=1)
        _mouse(cdp, "mouseReleased", x, y, button="left", clickCount=n)


def test_file_properties_in_browser(page):
    cdp, shell = page, page.shell
    path = os.path.join(page.src, "a.txt")
    _right_click(cdp, *_row(cdp, "a.txt"))
    _menu(cdp)
    _key(cdp, "3")  # «Свойства»
    _w(cdp, NO_MENU)
    _modal(cdp, ".modal.props")
    assert cdp.eval("document.querySelector('.props-name').textContent") == "a.txt"
    assert cdp.eval("document.querySelector('.props-path').textContent") == path
    assert cdp.eval("document.querySelector('.props-type').textContent") == ".txt"
    assert _text(cdp, ".props-size") == "1,5 КБ"
    for cls in ("ctime", "mtime", "atime"):
        assert DATE_RE.match(cdp.eval(f"document.querySelector('.props-{cls}').textContent")), cls
    assert not cdp.eval("document.querySelector('.props-dirsize')")
    # путь — обычный выделяемый текст
    assert cdp.eval("getComputedStyle(document.querySelector('.props-path')).userSelect") == "text"
    base = len(shell.calls)
    _click_el(cdp, ".modal.props .props-open")
    _click_el(cdp, ".modal.props .props-reveal")
    _click_el(cdp, ".modal.props .props-win")
    for _ in range(100):
        if len(shell.calls) >= base + 3:
            break
        time.sleep(0.1)
    assert shell.calls[base:] == [("open", path), ("reveal", path), ("properties", path)], shell.calls
    _esc_modal(cdp)
    assert not cdp.errors, cdp.errors


def test_folder_menu_and_dirsize_and_dblclick_in_group(page):
    cdp, shell = page, page.shell
    folder = _fid(cdp, "Папка")
    gid = page.gid
    # меню папки в дереве: без «Сбросить» и «Показать в дереве», первым «Открыть путь»
    _right_click(cdp, *_row(cdp, "Папка"))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == [
        "Открыть путь1", "Свойства2", "Переименовать3", "Копировать путь4", "Удалить5"]
    assert cdp.eval("[...document.querySelectorAll('.ctx-menu .ctx-item')].map((b) => b.classList.contains('danger'))") == [
        False, False, False, False, True]
    assert cdp.eval("document.querySelectorAll('.ctx-menu .ctx-sep').length") == 1
    base = len(shell.calls)
    _key(cdp, "1")  # «Открыть путь» у папки — shell.reveal
    _w(cdp, NO_MENU)
    for _ in range(50):
        if len(shell.calls) > base:
            break
        cdp.eval("new Promise((r) => setTimeout(r, 100))")
    assert shell.calls[base:] == [("reveal", os.path.join(page.src, "Папка"))], shell.calls
    _right_click(cdp, *_row(cdp, "Папка"))
    _menu(cdp)
    _key(cdp, "2")
    _modal(cdp, ".modal.props")
    assert cdp.eval("document.querySelector('.props-type').textContent") == "Папка"
    assert cdp.eval("document.querySelector('.props-size').textContent") == "—"
    _click_el(cdp, ".modal.props .props-dirsize")
    _w(cdp, f"(({NB})(document.querySelector('.props-size').textContent)) === '1 файл, 0 папок, 3 Б'", "размер папки посчитан")
    assert cdp.eval("document.querySelector('.props-spinner').hidden")
    _esc_modal(cdp)

    # в группе (поле): двойной клик по карточке открывает свойства
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{folder}], group_id: {gid} }})")
    _w(cdp, f"window.__app.store.file({folder}).group_id === {gid}", "папка в группе")
    _w(cdp, f"!!window.__app.canvas.boxOf({folder}, 'file')", "карточка папки в раскладке")
    _dblclick(cdp, *_card_pt(cdp, folder))
    _modal(cdp, ".modal.props")
    assert cdp.eval("document.querySelector('.props-name').textContent") == "Папка"
    _esc_modal(cdp)
    _right_click(cdp, *_card_pt(cdp, folder))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == [
        "Открыть путь1", "Свойства2", "Переименовать3", "Преобразовать в группу4", "Сбросить в нераспределённое5",
        "Копировать путь6", "Удалить7"]
    _key(cdp, "5")  # сбросить в нераспределённое
    _w(cdp, f"window.__app.store.file({folder}).group_id === null", "папка сброшена")
    assert not cdp.errors, cdp.errors


def test_help_sections_without_debug(page):
    cdp = page
    _click_el(cdp, "#help-btn", dx=5, dy=5)
    _modal(cdp, ".modal.help")
    assert cdp.eval("[...document.querySelectorAll('.help-h')].map((h) => h.textContent)") == [
        "Полотно", "Панель и дерево", "Выделение", "Перетаскивание", "Меню и клавиши", "Теги", "Опрос", "Применить"]
    body = cdp.eval("document.querySelector('.help-body').textContent")
    assert "опустевшая папка удаляется" in body and "нераскрытая папка" in body and "Esc" in body
    assert cdp.eval("document.querySelector('.help-note').textContent") == "Отладка и выключение — в Настройках"
    assert not cdp.eval("!!document.querySelector('.help-debug, .help-debug-btn, .help-shutdown')")
    _esc_modal(cdp)
    assert not cdp.errors, cdp.errors


def test_settings_debug_panel(page):
    cdp = page
    _click_el(cdp, "#settings-btn", dx=5, dy=5)
    _modal(cdp, ".modal.settings")
    assert cdp.eval("document.querySelector('.help-debug').hidden")
    _click_el(cdp, ".help-debug-btn")
    _w(cdp, "!document.querySelector('.help-debug').hidden", "панель отладки открыта")
    _w(cdp, f"(({NB})(document.querySelector('.help-debug-grid').textContent)).includes('Версия схемы БД{db.SCHEMA_VERSION}')", "версия схемы")
    grid = cdp.eval("[...document.querySelectorAll('.help-debug-grid > div')].map((d) => d.textContent)")
    rows = dict(zip(grid[::2], grid[1::2]))
    assert rows["Соединение"] == "установлено"
    assert rows["Скан"].startswith("не идёт")
    assert rows["Применение"] == "не идёт" and rows["Прерванный запуск"] == "нет"
    assert rows["Нераспределённых видимых"] == str(cdp.eval("window.__app.store.unsortedVisible().length"))
    assert rows["Элементов в базе"] == str(cdp.eval("window.__app.store.files().length"))
    _esc_modal(cdp)
    assert not cdp.errors, cdp.errors


def test_shutdown_confirm_screen_and_no_reconnect(page):
    cdp = page
    cdp.eval("""(() => {
      window.__wsCount = 0;
      const W = WebSocket;
      window.WebSocket = class extends W { constructor(...a) { super(...a); window.__wsCount++; } };
    })()""")
    _click_el(cdp, "#settings-btn", dx=5, dy=5)
    _modal(cdp, ".modal.settings")
    # «Выключить программу» — прямо в разделе «Сервис», без раскрытия «Отладки»
    assert cdp.eval("document.querySelector('.help-debug').hidden && !document.querySelector('.help-debug').contains(document.querySelector('.help-shutdown'))")
    _click_el(cdp, ".help-shutdown")
    _modal(cdp, ".modal.danger")
    # опасное окно: фокус на «Отмена», Enter не выключает
    assert cdp.eval("document.activeElement.classList.contains('modal-cancel')")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.modal.danger').length === 0", "подтверждение закрыто")
    assert not cdp.eval("!!document.getElementById('shutdown-screen')")
    _click_el(cdp, ".help-shutdown")
    _modal(cdp, ".modal.danger")
    _click_el(cdp, ".modal.danger .modal-ok")
    _w(cdp, "!!document.getElementById('shutdown-screen')", "экран выключения")
    assert cdp.eval("document.getElementById('shutdown-screen').textContent") == "Программа выключена. Можно закрыть вкладку."
    assert not cdp.eval("!!document.getElementById('fatal-error')")
    _w(cdp, NO_MODAL, "настройки закрыты")
    time.sleep(2.6)  # дольше первой задержки переподключения (1 с)
    assert cdp.eval("window.__wsCount") == 0
    assert cdp.eval("window.__app.conn.isReady()") is False
    assert not cdp.eval("!!document.getElementById('fatal-error')")


def test_empty_group_disbands_without_confirmation(page):
    cdp = page
    x0, y0 = _zone(cdp)
    g = _mk(cdp, [("Пустая-г", None, x0, y0)])
    gid = g["Пустая-г"]
    _view(cdp, x0 - 60, y0 - 60)
    _right_click(cdp, *_header(cdp, gid))
    _menu(cdp)
    _key(cdp, "5")
    _w(cdp, f"!window.__app.store.group({gid})", "группа расформирована без вопросов")
    assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0
    # группа с файлом по-прежнему спрашивает
    g = _mk(cdp, [("Полная-г", None, x0, y0)])
    gid = g["Полная-г"]
    fid = _fid(cdp, "a.txt")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{fid}], group_id: {gid} }})")
    _w(cdp, f"window.__app.store.file({fid}).group_id === {gid}")
    _view(cdp, x0 - 60, y0 - 60)
    _right_click(cdp, *_header(cdp, gid))
    _menu(cdp)
    _key(cdp, "5")
    _modal(cdp, ".modal-ok.danger")
    _esc_modal(cdp)
    assert cdp.eval(f"!!window.__app.store.group({gid})")
    assert not cdp.errors, cdp.errors

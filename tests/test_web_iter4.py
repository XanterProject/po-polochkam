"""Итерация 4, задача 5, в headless Edge: размер шрифта, ошибки в «Отладке», интервал в настройках,
ошибка переименования под полем, справка без строки про настройки, подпись корня «Не распределённое».

Источник — настоящая папка во временном каталоге; диск до «Применить» не меняется.
"""
import json
import os
import threading
import time

import pytest
import uvicorn

from make_fake_share import make
from sorter import db, scanner
from sorter.server import create_app
from sorter.state import State
from test_web import EDGE, WEB_DIR, _free_port, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_menus import NO_MODAL, _click_el, _key, _modal, _type

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

WAIT = 100
UNSORTED = "Не распределённое"


def _serve(db_path, start_scanner):
    port = _free_port()
    app = create_app(db_path, WEB_DIR, start_scanner=start_scanner, port=port)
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


def _prepare(tmp_path, with_unsorted_root=False):
    info = make(str(tmp_path / "fs"))
    conn = db.connect(str(tmp_path / "state.db"))
    st = State(conn)
    st.set_settings(sources=[info["src"]], destination=info["out"])
    st.create_group("Цель", None, 0, 0)
    scanner.scan(conn, [info["src"]], None)
    if with_unsorted_root:
        root = os.path.join(info["out"], UNSORTED)
        conn.execute(
            "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns) VALUES (?,?,?,?,?,?,?)",
            (os.path.join(root, "x.txt"), root, "x.txt", "x.txt", "txt", 1, 1))
        conn.commit()
        info["unsorted_root"] = root
    conn.close()
    return info


@pytest.fixture
def env(tmp_path):
    info = _prepare(tmp_path, with_unsorted_root=True)
    gen = _serve(str(tmp_path / "state.db"), False)
    info["url"] = next(gen)
    yield info
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    cdp_page.call("Page.navigate", url=env["url"] + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.loaded() && !!document.querySelector('.vl-row')", 150)
    cdp_page.env = env
    return cdp_page


def _w(cdp, expr, what=""):
    assert _wait(cdp, expr, WAIT), f"не дождались: {what or expr}"


def _fid(cdp, name):
    return cdp.eval(f"window.__app.store.files().find((f) => f.name === {json.dumps(name, ensure_ascii=False)}).id")


def _open_settings(cdp):
    _click_el(cdp, "#settings-btn", dx=5, dy=5)
    _modal(cdp, ".modal.settings")


def _close_modal(cdp):
    _key(cdp, "Escape")
    _w(cdp, NO_MODAL, "окно закрыто")


def test_font_scale_changes_tree_not_cards(page):
    cdp = page
    gid = cdp.eval("window.__app.store.groups().find((g) => g.name === 'Цель').id")
    fid = _fid(cdp, "conflict.pdf")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{fid}], group_id: {gid} }})")
    _w(cdp, f"!!document.querySelector('.card-file[data-id=\"{fid}\"]')", "карточка на полотне")
    row = "parseFloat(getComputedStyle(document.querySelector('.vl-row')).fontSize)"
    card = f"parseFloat(getComputedStyle(document.querySelector('.card-file[data-id=\"{fid}\"]')).fontSize)"
    tb = "parseFloat(getComputedStyle(document.querySelector('.tb-label')).fontSize)"
    r0, c0, t0 = cdp.eval(row), cdp.eval(card), cdp.eval(tb)
    _open_settings(cdp)
    assert cdp.eval("document.querySelector('.settings-font-select').value") == "100"
    cdp.eval("(() => { const s = document.querySelector('.settings-font-select'); s.value = '130'; "
             "s.dispatchEvent(new Event('change', { bubbles: true })); })()")
    _w(cdp, f"{row} > {r0} * 1.25", "шрифт дерева вырос")
    assert cdp.eval(tb) > t0 * 1.25
    assert cdp.eval(card) == c0
    assert cdp.eval("JSON.parse(localStorage.getItem('sorter.prefs')).fontScale") == 130
    cdp.eval("(() => { const s = document.querySelector('.settings-font-select'); s.value = '100'; "
             "s.dispatchEvent(new Event('change', { bubbles: true })); })()")
    _w(cdp, f"{row} === {r0}", "шрифт вернулся")
    _close_modal(cdp)
    assert not cdp.errors, cdp.errors


def test_interval_in_settings_not_in_toolbar(page):
    cdp = page
    assert cdp.eval("!!document.querySelector('#scan-indicator .scan-interval-input')") is False
    assert cdp.eval("!!document.querySelector('#scan-indicator .scan-now')") is True
    _open_settings(cdp)
    assert cdp.eval("document.querySelectorAll('.scan-interval-input').length") == 1
    assert cdp.eval("document.querySelector('.scan-interval-input').value") == str(
        cdp.eval("window.__app.store.settings().scan_interval_min"))
    cdp.eval("(() => { const i = document.querySelector('.scan-interval-input'); i.focus(); i.select(); })()")
    _type(cdp, "500")
    _key(cdp, "Tab")
    _w(cdp, "window.__app.store.settings().scan_interval_min === 120", "интервал зажат до 120")
    assert cdp.eval("document.querySelector('.scan-interval-input').value") == "120"
    cdp.eval("(() => { const i = document.querySelector('.scan-interval-input'); i.focus(); i.select(); })()")
    _type(cdp, "7")
    _key(cdp, "Tab")
    _w(cdp, "window.__app.store.settings().scan_interval_min === 7", "интервал 7")
    _close_modal(cdp)
    assert not cdp.errors, cdp.errors


def test_help_without_service_note(page):
    cdp = page
    _click_el(cdp, "#help-btn", dx=5, dy=5)
    _modal(cdp, ".modal.help")
    assert cdp.eval("!!document.querySelector('.help-note')") is False
    assert "Отладка и выключение" not in cdp.eval("document.querySelector('.modal.help').textContent")
    _close_modal(cdp)


def test_unsorted_root_label(page):
    cdp = page
    labels = cdp.eval("[...document.querySelectorAll('.vl-root .row-name')].map((n) => n.textContent)")
    assert f"{UNSORTED} (в назначении)" in labels
    assert page.env["src"] in labels
    assert cdp.eval("[...document.querySelectorAll('.vl-root')].map((n) => n.title)").count(page.env["unsorted_root"]) == 1
    assert not cdp.errors, cdp.errors


def test_rename_error_inline_then_success(page):
    cdp = page
    fid = _fid(cdp, "conflict.pdf")
    cdp.eval(f"window.__app.selection.set([{fid}])")
    for t in ("keyDown", "keyUp"):
        cdp.call("Input.dispatchKeyEvent", type=t, key="F2", code="F2", windowsVirtualKeyCode=113)
    _modal(cdp, ".modal-input")
    _type(cdp, "con")
    _key(cdp, "Enter")
    _w(cdp, "(() => { const e = document.querySelector('.modal-backdrop.open .modal-error'); return !!e && !e.hidden && e.textContent.length > 0; })()",
       "ошибка под полем")
    assert cdp.eval("document.querySelectorAll('.modal-backdrop.open').length") == 1
    assert cdp.eval("document.querySelector('.modal-input').value") == "con.pdf"
    assert cdp.eval("window.__app.store.file(" + str(fid) + ").new_name") in (None, "")
    cdp.eval("document.querySelector('.modal-input').select()")
    _type(cdp, "good.pdf")
    _key(cdp, "Enter")
    _w(cdp, NO_MODAL, "окно закрылось")
    _w(cdp, f"window.__app.store.file({fid}).new_name === 'good.pdf'", "имя применено")
    assert not cdp.errors, cdp.errors


def test_debug_errors_list(page):
    cdp = page
    _open_settings(cdp)
    cdp.eval("window.dispatchEvent(new ErrorEvent('error', { message: 'страничная поломка' }))")
    cdp.eval("document.querySelector('.help-debug-btn').click()")
    _w(cdp, "!!document.querySelector('.debug-errors-list') && "
            "[...document.querySelectorAll('.debug-err-msg')].some((n) => n.textContent === 'страничная поломка')",
       "ошибка страницы в списке")
    assert cdp.eval("!!document.querySelector('.debug-open-log')") is True
    _close_modal(cdp)


# ---- ошибка скана в «Отладке» (сервер со сканером; скан возвращает нечитаемую папку) ----

@pytest.fixture
def env_scan(tmp_path, monkeypatch):
    info = _prepare(tmp_path)
    real_scan = scanner.scan

    def fake_scan(conn, sources, dest, progress=lambda n: None):
        r = real_scan(conn, sources, dest, progress)
        r.errors.append((os.path.join(info["src"], "нечитаемая"), "Отказано в доступе"))
        return r

    monkeypatch.setattr(scanner, "scan", fake_scan)
    gen = _serve(str(tmp_path / "state.db"), True)
    info["url"] = next(gen)
    yield info
    try:
        next(gen)
    except StopIteration:
        pass


def test_debug_errors_show_scan_error(env_scan, cdp_page):
    cdp = cdp_page
    cdp.call("Page.navigate", url=env_scan["url"] + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.loaded()", 150)
    _open_settings(cdp)
    cdp.eval("document.querySelector('.help-debug-btn').click()")
    _w(cdp, "[...document.querySelectorAll('.debug-err')].some((n) => n.textContent.includes('Отказано в доступе') "
            "&& n.textContent.includes('нечитаемая') && n.textContent.includes('скан'))", "ошибка скана в списке")
    _close_modal(cdp)
    assert not cdp.errors, cdp.errors

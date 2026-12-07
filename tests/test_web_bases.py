"""«Базы»: раздел в настройках, вопрос после «Применить», перезагрузка при смене базы — headless Edge,
настоящий сервер с BaseStore и НАСТОЯЩИЙ диск во временном каталоге."""
import contextlib
import json
import os
import shutil
import threading
import time

import pytest
import uvicorn

from make_fake_share import make
from sorter import main as main_module
from sorter.server import create_app
from test_web import EDGE, WEB_DIR, _click, _free_port, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_apply import PickShell, _expand, _file_ids, _gid, _press as _press_at, _send, _settle, _setup_sources, _tree
from test_web_menus import _click_el, _modal

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")


def _press(cdp, selector):
    """Окно настроек прокручивается: кнопку сначала показываем."""
    cdp.eval(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (e) e.scrollIntoView({{ block: 'center' }}); }})()")
    _press_at(cdp, selector)


@contextlib.contextmanager
def run_server(root, shell):
    store = main_module.prepare_store(root)
    port = _free_port()
    app = create_app(store.db_path(), WEB_DIR, shell=shell, start_scanner=True, port=port, bases=store)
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
        th.join(timeout=15)
        app.state.hub.conn.close()


def _w(cdp, expr, what="", tries=200):
    assert _wait(cdp, expr, tries), f"не дождались: {what or expr}"


def _open(cdp, url):
    cdp.call("Page.navigate", url=url + "/")
    _w(cdp, "!!window.__app && window.__app.store.loaded() && !!document.querySelector('.tb-apply')", "страница загружена")


def _groups(cdp):
    return cdp.eval("window.__app.store.groups().map((g) => g.name).filter((n) => !n.startsWith('!')).sort()")


def _settings(cdp):
    _click_el(cdp, "#settings-btn", dx=5, dy=5)
    _modal(cdp, ".settings")
    _w(cdp, "!!document.querySelector('.bases-reset')", "раздел «Базы» наполнен")


def _confirm_ok(cdp):  # noqa: D103
    _w(cdp, "document.querySelectorAll('.modal-backdrop.open .modal-ok').length >= 1", "подтверждение")
    _click_el(cdp, ".modal-backdrop.open .modal-ok", last=True)  # поверх окна настроек — последнее


def _reloaded(cdp, mark):
    _w(cdp, f"window.__app && window.{mark} === undefined && window.__app.store.loaded()", "страница перезагружена")


@pytest.fixture
def env(tmp_path):
    info = make(str(tmp_path / "fs"))
    info["root"] = str(tmp_path / "FileSorter")
    return info


@pytest.fixture
def page(env, cdp_page):
    shell = PickShell()
    with run_server(env["root"], shell) as url:
        _open(cdp_page, url)
        cdp_page.shell = shell
        cdp_page.url = url
        yield cdp_page


def test_section_reset_switch_restore(page, env):
    cdp = page
    _send(cdp, "group.create", parent_id=None, name="Старая", x=0, y=0)
    assert _wait(cdp, "window.__app.store.groups().length >= 1", 100), cdp.eval("[JSON.stringify(window.__app.store.groups()), String(window.__app.store.loaded())]")
    _settings(cdp)
    titles = cdp.eval("[...document.querySelectorAll('.settings-section h3')].map((h) => h.textContent)")
    assert titles.index("Базы") == titles.index("Сервис") - 1, titles
    assert cdp.eval("!!document.querySelector('.bases-reveal')")
    assert cdp.eval("document.querySelector('.bases-current .bases-line').textContent").startswith("● Текущая — создана ")
    assert "1 группа" in cdp.eval("document.querySelector('.bases-current .bases-line').textContent")
    # окно не выходит за пределы
    assert cdp.eval("(() => { const r = document.querySelector('.modal.settings').getBoundingClientRect();"
                    " return r.bottom <= innerHeight && r.right <= innerWidth; })()")

    # ---- сброс: подтверждение, перезагрузка, пустое полотно ----
    cdp.eval("window.__mark = 1")
    _press(cdp, ".bases-reset")
    _w(cdp, "(document.querySelector('.modal-backdrop.open .modal-text') || {}).textContent"
            "?.startsWith('Сбросить разметку (базу)? Копия')", "вопрос про сброс")
    _confirm_ok(cdp)
    _reloaded(cdp, "__mark")
    assert _groups(cdp) == []
    assert cdp.eval("document.querySelector('.tb-dest-path').textContent") == "не выбрано"
    assert cdp.eval("document.querySelector('.tb-apply').disabled") is True
    assert not cdp.errors, cdp.errors

    # ---- переключение на прежнюю версию ----
    _settings(cdp)
    assert cdp.eval("document.querySelectorAll('.bases-switch').length") == 1
    cdp.eval("window.__mark = 1")
    _press(cdp, ".bases-switch")
    _reloaded(cdp, "__mark")
    assert _groups(cdp) == ["Старая"]

    # ---- откат на копию: первый откат (на копию при запуске, пустую) сохраняет текущее состояние копией,
    # второй возвращает его — «Старая» снова на месте ----
    for expect in ([], ["Старая"]):
        _settings(cdp)
        _w(cdp, "document.querySelectorAll('.bases-restore').length >= 1", "есть копии")
        cdp.eval("window.__mark = 1")
        _press(cdp, ".bases-restore")
        _w(cdp, "(document.querySelector('.modal-backdrop.open .modal-text') || {}).textContent?.startsWith('Откатить текущую базу на копию от ')", "вопрос про откат")
        _confirm_ok(cdp)
        _reloaded(cdp, "__mark")
        assert _groups(cdp) == expect
    assert not cdp.errors, cdp.errors


def test_reveal_button_no_errors(page):
    cdp = page
    _settings(cdp)
    _press(cdp, ".bases-reveal")
    cdp.eval("new Promise((r) => setTimeout(r, 300))")
    assert not cdp.errors, cdp.errors


def _apply_all(cdp, env, lock=None):
    shell = cdp.shell
    _setup_sources(cdp, shell, env["src"], env["out"])
    for rel in ("Договоры", "Договоры/2024"):
        _expand(cdp, rel)
    ids = _file_ids(cdp)
    _send(cdp, "group.create", parent_id=None, name="Группа", x=0, y=0)
    gid = _gid(cdp, "Группа")
    _send(cdp, "files.assign", file_ids=[ids["Договоры/2024/договор №1.pdf"]], group_id=gid)
    _settle(cdp)
    _press(cdp, ".tb-apply")
    _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "подтверждение")
    _press(cdp, ".modal-backdrop.open .modal-ok")
    _w(cdp, "!!document.querySelector('.apply-report')", "отчёт")


def test_question_after_clean_apply_stay_then_reset(page, env):
    cdp = page
    _apply_all(cdp, env)
    assert cdp.eval("document.querySelector('.report-failed')") is None
    _press(cdp, ".apply-report .modal-ok")
    _w(cdp, "document.querySelector('.modal-backdrop.open .modal-text') && "
            "document.querySelector('.modal-backdrop.open .modal-text').textContent === "
            "'Готово. Сбросить разметку (базу)? Копия будет сохранена.'", "вопрос после применения")
    assert cdp.eval("[...document.querySelectorAll('.modal-backdrop.open button')].map((b) => b.textContent)") == ["Остаться", "Сбросить"]
    _press(cdp, ".modal-backdrop.open .modal-cancel")
    _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "вопрос закрыт")
    assert _groups(cdp) == ["Группа"]  # база осталась

    # «Применить» после сброса блокировано (назначение не выбрано) и без ошибок
    _send(cdp, "bases.reset")
    _w(cdp, "window.__app.store.loaded() && window.__app.store.groups().every((g) => g.name.startsWith('!'))", "база сброшена")
    _w(cdp, "document.querySelector('.tb-dest-path').textContent === 'не выбрано'", "назначение не выбрано")
    assert cdp.eval("document.querySelector('.tb-apply').disabled") is True
    assert not cdp.errors, cdp.errors


def test_question_reset_button(page, env):
    cdp = page
    _apply_all(cdp, env)
    _press(cdp, ".apply-report .modal-ok")
    _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal-ok')", "вопрос")
    cdp.eval("window.__mark = 1")
    _press(cdp, ".modal-backdrop.open .modal-ok")
    _reloaded(cdp, "__mark")
    assert _groups(cdp) == []
    assert not cdp.errors, cdp.errors


def test_no_question_after_apply_with_errors(page, env):
    cdp = page
    locked = os.path.join(env["src"], "Договоры", "2024", "договор №1.pdf")
    with open(locked, "rb"):  # занят — операция завершится ошибкой
        _apply_all(cdp, env)
    assert cdp.eval("!!document.querySelector('.report-failed')")
    _press(cdp, ".apply-report .modal-ok")
    _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")
    cdp.eval("new Promise((r) => setTimeout(r, 500))")
    assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0
    assert not cdp.errors, cdp.errors

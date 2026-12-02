"""Контекстные меню, модальные окна, ярлыки: сквозные проверки в headless Edge (реальные события мыши и клавиш).

Shell подменён — настоящие окна Windows не открываются. Один сервер на модуль; каждый тест создаёт свои группы
в своей «зоне» далеко в отрицательных координатах (seed_demo лежит в положительных) и ждёт условий, а не времени.
"""
import json
import os

import pytest

import seed_demo
from test_web import (  # noqa: F401  (cdp_page — фикстура)
    EDGE, ROW_POS_JS, _click, _drag, _mouse, _serve, _wait, cdp_page,
)

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

WAIT = 100  # попыток по 0.1 с


class FakeShell:
    def __init__(self):
        self.calls = []

    def open_file(self, path):
        self.calls.append(("open", path))

    def reveal(self, path):
        self.calls.append(("reveal", path))

    def properties(self, path):
        self.calls.append(("properties", path))

    def pick_folder(self, initial=None):
        return None


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ctxdb")
    seed_demo.seed(str(tmp / "state.db"), n_files=600, n_groups=60)
    shell = FakeShell()
    gen = _serve(str(tmp / "state.db"), shell=shell)
    yield next(gen), shell
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    url, shell = env
    cdp_page.call("Page.navigate", url=url + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.unsorted().length > 50 && !!document.querySelector('.world .group')", 150)
    cdp_page.shell = shell
    cdp_page.zone = 0
    return cdp_page


# ---------- ожидания и действия ----------
def _w(cdp, expr, what=""):
    assert _wait(cdp, expr, WAIT), f"не дождались: {what or expr}"


def _key(cdp, k):
    code = "Digit" + k if k.isdigit() else k
    vk = {"Escape": 27, "Enter": 13}.get(k, ord(k) if k.isdigit() else 0)
    text = k if len(k) == 1 else ("\r" if k == "Enter" else "")
    cdp.call("Input.dispatchKeyEvent", type="keyDown", key=k, code=code, windowsVirtualKeyCode=vk, text=text)
    cdp.call("Input.dispatchKeyEvent", type="keyUp", key=k, code=code, windowsVirtualKeyCode=vk)


def _right_click(cdp, x, y):
    _mouse(cdp, "mouseMoved", x, y)
    _mouse(cdp, "mousePressed", x, y, button="right", clickCount=1, buttons=2)
    _mouse(cdp, "mouseReleased", x, y, button="right", clickCount=1)


def _type(cdp, text):
    cdp.call("Input.insertText", text=text)


ITEMS_JS = "[...document.querySelectorAll('.ctx-menu .ctx-item')].map((b) => b.textContent)"
DISABLED_JS = "[...document.querySelectorAll('.ctx-item')].map((b) => b.classList.contains('disabled'))"
NO_MENU = "document.querySelectorAll('.ctx-menu').length === 0"
NO_MODAL = "document.querySelectorAll('.modal-backdrop').length === 0"  # закрывающееся окно уже убрано из DOM
LAST_MODAL_TEXT = "[...document.querySelectorAll('.modal-text')].pop().textContent"
OPEN_MODAL = ".modal-backdrop.open"


def _menu(cdp):
    _w(cdp, "document.querySelectorAll('.ctx-menu').length === 1", "меню открыто")


def _modal(cdp, inner=""):
    _w(cdp, f"document.querySelectorAll('{OPEN_MODAL} {inner}').length >= 1", f"окно {inner}")


def _barrier(cdp):
    """Ответ на запрос приходит после всех патчей, отправленных раньше, — эхо сервера учтено."""
    cdp.eval("window.__app.conn.send('shell.pick_folder')")
    cdp.eval("window.__app.conn.send('shell.pick_folder')")


def _settle(cdp):
    """Камера не анимируется, CSS-переходы (сдвиг карточек и групп) закончились, отрисованы два кадра."""
    _w(cdp, "!window.__app.camera.isAnimating()", "камера остановилась")
    cdp.eval("Promise.all(document.getAnimations().map((a) => a.finished.catch(() => {})))")
    cdp.eval("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _view(cdp, x, y):
    cdp.eval(f"window.__app.camera.set({{ x: {x}, y: {y}, zoom: 1 }})")
    _settle(cdp)


def _zone(cdp):
    """Своя свободная зона полотна у каждого теста: (x0, y0) мира."""
    cdp.zone += 1
    return (-30000 - 4000 * cdp.zone, -5000)


def _mk(cdp, specs):
    """specs: [(name, parent_name|None, x, y)] -> {name: id}. Ждёт появления групп в store."""
    cdp.eval("""(async (specs) => {
      const app = window.__app;
      for (const [name, parent, x, y] of specs) {
        const p = parent ? app.store.groups().find((g) => g.name === parent) : null;
        await app.conn.send('group.create', { parent_id: p ? p.id : null, name, x, y });
        for (let i = 0; i < 100 && !app.store.groups().some((g) => g.name === name); i++) await new Promise((r) => setTimeout(r, 50));
      }
    })(""" + json.dumps(specs, ensure_ascii=False) + ")")
    return {n: cdp.eval(f"window.__app.store.groups().find((g) => g.name === {json.dumps(n, ensure_ascii=False)}).id") for n, *_ in specs}


def _header(cdp, gid):
    return cdp.eval(f"""(() => {{
      const b = window.__app.canvas.boxOf({gid});
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = window.__app.camera.worldToScreen({{ x: b.x + b.w / 2, y: b.y + 15 }});
      return [r.left + s.x, r.top + s.y];
    }})()""")


def _row(cdp, idx=0):
    return cdp.eval(f"({ROW_POS_JS})({idx})")


def _link_pt(cdp):
    _w(cdp, "!!document.querySelector('.card-link')", "карточка ярлыка")
    return cdp.eval("(() => { const r = document.querySelector('.card-link').getBoundingClientRect(); return [r.left + 30, r.top + 10]; })()")


def _click_el(cdp, selector, last=False, dx=10, dy=8):
    """Клик по элементу, когда он перестал двигаться (анимация окна/меню закончилась)."""
    pt = cdp.eval("""(async (sel, last, dx, dy) => {
      const get = () => { const a = [...document.querySelectorAll(sel)]; const e = last ? a[a.length - 1] : a[0]; return e && e.getBoundingClientRect(); };
      let prev = null, same = 0;
      for (let i = 0; i < 200 && same < 3; i++) {
        await new Promise((r) => requestAnimationFrame(r));
        const r = get();
        if (!r) continue;
        same = prev && prev.left === r.left && prev.top === r.top && prev.width === r.width ? same + 1 : 0;
        prev = r;
      }
      return prev && [prev.left + dx, prev.top + dy];
    })(""" + json.dumps(selector) + f", {json.dumps(last)}, {dx}, {dy})")
    assert pt, f"нет элемента {selector}"
    _click(cdp, *pt)


def _calls(shell, n, cdp):
    import time
    for _ in range(WAIT):
        if len(shell.calls) >= n:
            break
        time.sleep(0.1)
    return shell.calls


# ---------- тесты ----------
def test_file_menu_sidebar_digits_and_clicks(page):
    cdp, shell = page, page.shell
    base = len(shell.calls)
    # фикстура ждёт store и полотно, но не отрисовку дерева: под нагрузкой строк ещё может не быть
    _w(cdp, "!!document.querySelector('.vl-row[data-index=\"1\"][data-id]')", "строки дерева")
    fid = int(cdp.eval("document.querySelector('.vl-row[data-index=\"1\"]').dataset.id"))
    for digit in "123":
        _right_click(cdp, *_row(cdp))
        _menu(cdp)
        assert cdp.eval(ITEMS_JS) == [
            "Открыть файл1", "Открыть путь2", "Свойства3", "Переименовать4", "Копировать путь5", "Удалить6"]
        _key(cdp, digit)
        _w(cdp, NO_MENU)
    # «Свойства» теперь окно в браузере (файлы демо-данных на диске не существуют — вместо окна тост);
    # Windows-диалог открывается кнопкой внутри окна (test_web_help)
    # ждём именно этот тост: первый попавшийся .toast может быть другим (порядок недетерминирован)
    _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Файл не найден')",
       "тост: свойства недоступны")
    assert not cdp.eval("document.querySelector('.modal.props')")
    assert [c[0] for c in _calls(shell, base + 2, cdp)[base:]] == ["open", "reveal"]
    path = cdp.eval(f"window.__app.store.file({fid}).path")
    assert all(c[1] == path for c in shell.calls[base:])
    assert cdp.eval("window.__app.selection.ids()") == [fid]  # правый клик выделил файл
    # по клику мышью
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _click_el(cdp, ".ctx-item", dx=20)
    assert [c[0] for c in _calls(shell, base + 3, cdp)][-1] == "open"
    # Esc и клик снаружи закрывают
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "Escape")
    _w(cdp, NO_MENU)
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _click(cdp, 700, 15)
    _w(cdp, NO_MENU)
    # правый клик по самому меню не открывает системное меню и не закрывает наше
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    cdp.eval("window.__ctxmenu_prevented = null; document.querySelector('.ctx-menu').addEventListener('contextmenu', (e) => { window.__ctxmenu_prevented = e.defaultPrevented; });")
    _right_click(cdp, *cdp.eval("(() => { const r = document.querySelector('.ctx-menu').getBoundingClientRect(); return [r.left + 20, r.top + 8]; })()"))
    _w(cdp, "window.__ctxmenu_prevented === true", "contextmenu на меню подавлен")
    _key(cdp, "Escape")
    # копировать путь
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "5")
    _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Скопировано')", "тост «Скопировано»")
    assert not cdp.errors, cdp.errors


def test_trash_unassign_and_multiselect(page):
    cdp = page
    trash = cdp.eval("window.__app.store.groups().find((g) => g.kind === 'trash').id")
    fid = int(cdp.eval("document.querySelector('.vl-row[data-id]').dataset.id"))
    n0 = cdp.eval("window.__app.store.unsorted().length")
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "6")
    _w(cdp, f"window.__app.store.file({fid}).group_id === {trash}", "файл в !УДАЛЕНИЕ!")
    _barrier(cdp)
    assert cdp.eval(f"window.__app.store.file({fid}).group_id") == trash  # эхо сервера не откатило
    assert cdp.eval("window.__app.store.unsorted().length") == n0 - 1
    # сброс обратно: тот же файл выделяем и сбрасываем через меню группы-источника невозможно, используем мультивыбор
    cdp.eval("window.__app.selection.set(window.__app.store.unsorted().slice(0, 3).map((f) => f.id))")
    _right_click(cdp, *_row(cdp, 1))  # строка входит в выделение -> выделение сохраняется
    _menu(cdp)
    assert cdp.eval("window.__app.selection.size()") == 3
    assert cdp.eval(DISABLED_JS) == [True, True, True, True, False, False]
    calls = len(cdp.shell.calls)
    _key(cdp, "1")  # неактивный пункт цифрой не запускается
    assert cdp.eval("document.querySelectorAll('.ctx-menu').length") == 1
    assert len(cdp.shell.calls) == calls
    _key(cdp, "6")
    _w(cdp, f"window.__app.store.unsorted().length === {n0 - 4}", "3 файла удалены")
    _barrier(cdp)
    assert cdp.eval("window.__app.store.unsorted().length") == n0 - 4
    assert not cdp.errors, cdp.errors


def test_canvas_file_unassign(page):
    cdp = page
    x0, y0 = _zone(cdp)
    g = _mk(cdp, [("Приёмная", None, x0, y0)])["Приёмная"]
    cid = cdp.eval("window.__app.store.unsorted()[5].id")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{cid}], group_id: {g} }})")
    _w(cdp, f"window.__app.store.file({cid}).group_id === {g}")
    _view(cdp, x0 - 60, y0 - 60)
    cdp.eval("window.__app.selection.clear()")
    _w(cdp, f"!!document.querySelector('.card-file[data-id=\"{cid}\"]')", "карточка файла")
    r = cdp.eval(f"(() => {{ const r = document.querySelector('.card-file[data-id=\"{cid}\"]').getBoundingClientRect(); return [r.left + 20, r.top + 10]; }})()")
    _right_click(cdp, *r)
    _menu(cdp)
    assert cdp.eval("window.__app.selection.ids()") == [cid]
    _key(cdp, "5")
    _w(cdp, f"window.__app.store.file({cid}).group_id === null", "файл сброшен")
    assert not cdp.errors, cdp.errors


def test_group_menu_subgroup_rename_color_collapse(page):
    cdp = page
    x0, y0 = _zone(cdp)
    prog = _mk(cdp, [("Программы", None, x0, y0)])["Программы"]
    _view(cdp, x0 - 60, y0 - 60)
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Новая подгруппа1", "Переименовать2", "Цвет3", "Создать ярлык4", "Расформировать…5", "Свернуть6"]
    _key(cdp, "1")
    _modal(cdp, ".modal-input")
    _type(cdp, "Офис")
    _key(cdp, "Enter")
    _w(cdp, f"window.__app.store.childGroups({prog}).some((g) => g.name === 'Офис')", "подгруппа создана")
    _w(cdp, NO_MODAL)
    # переименование: ошибка сервера -> тост; затем корректное имя
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "2")
    _modal(cdp, ".modal-input")
    assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-input').value") == "Программы"
    _w(cdp, "(() => { const i = document.querySelector('.modal-backdrop.open .modal-input'); return i.selectionStart === 0 && i.selectionEnd === i.value.length; })()", "текст выделен")
    _type(cdp, "a/b")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.toast:not(.info)').length > 0", "тост с ошибкой сервера")
    cdp.eval("document.querySelectorAll('.toast').forEach((t) => t.remove())")
    _w(cdp, NO_MODAL)
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "2")
    _modal(cdp, ".modal-input")
    _type(cdp, "Программы 2")
    _key(cdp, "Enter")
    _w(cdp, f"window.__app.store.group({prog}).name === 'Программы 2'", "переименована")
    _w(cdp, NO_MODAL)
    # цвет: последний из 8, затем «без цвета»
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "3")
    _modal(cdp, ".swatch")
    _click_el(cdp, ".modal-backdrop.open .swatch", last=True, dx=5, dy=5)
    _w(cdp, f"window.__app.store.group({prog}).color === '#d6639a'", "цвет")
    _w(cdp, NO_MODAL)
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "3")
    _modal(cdp, ".swatch-none")
    _click_el(cdp, ".modal-backdrop.open .swatch-none", dx=20)
    _w(cdp, f"window.__app.store.group({prog}).color === null", "без цвета")
    # свернуть/развернуть
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "6")
    _w(cdp, f"window.__app.store.isCollapsed({prog}) === true")
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS)[5] == "Развернуть6"
    _key(cdp, "6")
    _w(cdp, f"window.__app.store.isCollapsed({prog}) === false")
    assert not cdp.errors, cdp.errors


def test_link_via_picker_drag_goto_delete(page):
    cdp = page
    x0, y0 = _zone(cdp)
    g = _mk(cdp, [("Документы", None, x0, y0), ("Софт", None, x0 + 700, y0), ("Лицензия", None, x0, y0 + 260)])
    _view(cdp, x0 - 60, y0 - 60)
    # Esc в выборе группы — ярлык не создаётся
    _right_click(cdp, *_header(cdp, g["Лицензия"]))
    _menu(cdp)
    _key(cdp, "4")
    _modal(cdp, ".group-item")  # окно с выбором группы открыто
    paths = cdp.eval("[...document.querySelectorAll('.modal-backdrop.open .group-item')].map((b) => b.textContent)")
    assert "Лицензия" not in paths and "!УДАЛЕНИЕ!" not in paths
    assert "Документы" in paths and "Софт" in paths
    assert cdp.eval(LAST_MODAL_TEXT) == "Куда положить ярлык „Лицензия“?"
    _key(cdp, "Escape")
    _w(cdp, NO_MODAL)
    _barrier(cdp)
    assert cdp.eval("window.__app.store.links().length") == 0
    # выбор: фильтр + Enter
    _right_click(cdp, *_header(cdp, g["Лицензия"]))
    _menu(cdp)
    _key(cdp, "4")
    _modal(cdp, ".modal-input")
    _type(cdp, "докум")
    _w(cdp, "document.querySelectorAll('.modal-backdrop.open .group-item').length === 1", "фильтр")
    _key(cdp, "Enter")
    _w(cdp, f"window.__app.store.links().some((l) => l.target_group_id === {g['Лицензия']} && l.container_group_id === {g['Документы']})", "ярлык создан")
    _w(cdp, "!!document.querySelector('.card-link.highlight')", "ярлык подсвечен")
    link_id = cdp.eval("window.__app.store.links()[0].id")
    assert cdp.eval("document.querySelector('.card-link .card-name').textContent") == "Лицензия"
    # перетаскиваем в «Софт»
    _settle(cdp)
    _view(cdp, x0 - 60, y0 - 60)
    _drag(cdp, _link_pt(cdp), _header(cdp, g["Софт"]))
    _w(cdp, f"window.__app.store.links().some((l) => l.id === {link_id} && l.container_group_id === {g['Софт']})", "ярлык перенесён")
    _barrier(cdp)
    assert cdp.eval(f"window.__app.store.links().find((l) => l.id === {link_id}).container_group_id") == g["Софт"]
    # меню ярлыка: 1 — к оригиналу, 2 — удалить
    _view(cdp, x0 - 60, y0 - 60)  # _view ждёт и конца сдвига карточки ярлыка
    _right_click(cdp, *_link_pt(cdp))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Перейти к оригиналу1", "Удалить ярлык2"]
    cdp.eval("window.__app.camera.set({ x: 5000, y: 5000, zoom: 1 })")
    _key(cdp, "1")
    _w(cdp, "window.__app.camera.get().x < 0", "камера у оригинала")
    _settle(cdp)
    _view(cdp, x0 - 60, y0 - 60)
    _right_click(cdp, *_link_pt(cdp))
    _menu(cdp)
    _key(cdp, "2")
    _w(cdp, "window.__app.store.links().length === 0", "ярлык удалён")
    assert not cdp.errors, cdp.errors


def test_disband_texts_and_default_cancel(page):
    cdp = page
    x0, y0 = _zone(cdp)
    g = _mk(cdp, [("Корень-д", None, x0, y0), ("Офис-д", "Корень-д", 0, 0)])
    fid = int(cdp.eval("window.__app.store.unsorted()[3].id"))
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{fid}], group_id: {g['Офис-д']} }})")
    _w(cdp, f"window.__app.store.file({fid}).group_id === {g['Офис-д']}")
    _view(cdp, x0 - 60, y0 - 60)
    sub = g["Офис-д"]
    # вложенная группа: «в родительскую»; Enter по умолчанию = «Отмена»
    _right_click(cdp, *_header(cdp, sub))
    _menu(cdp)
    _key(cdp, "5")
    _modal(cdp, ".modal-ok.danger")
    assert cdp.eval(LAST_MODAL_TEXT) == "Расформировать группу „Офис-д“? Файлы перейдут в родительскую группу"
    assert cdp.eval("document.activeElement.classList.contains('modal-cancel')")
    _key(cdp, "Enter")
    _w(cdp, NO_MODAL)
    _barrier(cdp)
    assert cdp.eval(f"!!window.__app.store.group({sub})")
    # подтверждение кликом по красной кнопке
    _right_click(cdp, *_header(cdp, sub))
    _menu(cdp)
    _key(cdp, "5")
    _modal(cdp, ".modal-ok.danger")
    _click_el(cdp, ".modal-backdrop.open .modal-ok")
    _w(cdp, f"!window.__app.store.group({sub})", "подгруппа расформирована")
    assert cdp.eval(f"window.__app.store.file({fid}).group_id") == g["Корень-д"]
    # верхний уровень: «в нераспределённые»
    _right_click(cdp, *_header(cdp, g["Корень-д"]))
    _menu(cdp)
    _key(cdp, "5")
    _modal(cdp, ".modal-ok.danger")
    assert cdp.eval(LAST_MODAL_TEXT) == "Расформировать группу „Корень-д“? Файлы перейдут в нераспределённые"
    _click_el(cdp, ".modal-backdrop.open .modal-ok")
    _w(cdp, f"!window.__app.store.group({g['Корень-д']})", "группа расформирована")
    _w(cdp, f"window.__app.store.file({fid}).group_id === null", "файл нераспределён")
    assert not cdp.errors, cdp.errors


def test_trash_group_menu(page):
    cdp = page
    trash = cdp.eval("window.__app.store.groups().find((g) => g.kind === 'trash').id")
    cdp.eval(f"window.__app.canvas.focusGroup({trash})")
    _settle(cdp)
    _right_click(cdp, *_header(cdp, trash))
    _menu(cdp)
    assert cdp.eval(DISABLED_JS) == [True] * 5 + [False]
    _key(cdp, "Escape")
    _w(cdp, NO_MENU)
    assert not cdp.errors, cdp.errors

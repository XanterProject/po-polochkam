"""Контекстные меню, модальные окна, ярлыки: сквозная проверка в headless Edge (реальные события мыши и клавиш).

Shell подменён — настоящие окна Windows не открываются.
"""
import time

import pytest

import seed_demo
from test_web import (  # noqa: F401  (cdp_page — фикстура)
    ROW_POS_JS, _click, _drag, _mouse, _serve, _wait, cdp_page, EDGE,
)

pytestmark = pytest.mark.skipif(not __import__("os").path.exists(EDGE), reason="Edge не найден")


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


@pytest.fixture
def ctx_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("ctxdb")
    seed_demo.seed(str(tmp / "state.db"), n_files=600, n_groups=60)
    shell = FakeShell()
    gen = _serve(str(tmp / "state.db"), shell=shell)
    yield next(gen), shell
    try:
        next(gen)
    except StopIteration:
        pass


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


ITEMS_JS = "[...document.querySelectorAll('.ctx-menu .ctx-item')].map((b) => b.textContent)"
DISABLED_JS = "[...document.querySelectorAll('.ctx-item')].map((b) => b.classList.contains('disabled'))"
NO_MENU = "document.querySelectorAll('.ctx-menu').length === 0"
LAST_MODAL_TEXT = "[...document.querySelectorAll('.modal-text')].pop().textContent"


def _menu(cdp):
    assert _wait(cdp, "document.querySelectorAll('.ctx-menu').length === 1"), "меню не открылось"


def _modal_input(cdp):
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open .modal-input').length === 1"), "окно ввода не открылось"


def _row(cdp, idx=0):
    return cdp.eval(f"({ROW_POS_JS})({idx})")


def _header(cdp, gid):
    return cdp.eval(f"""(() => {{
      const b = window.__app.canvas.boxOf({gid});
      const r = document.getElementById('canvas').getBoundingClientRect();
      const s = window.__app.camera.worldToScreen({{ x: b.x + b.w / 2, y: b.y + 15 }});
      return [r.left + s.x, r.top + s.y];
    }})()""")


def _home(cdp):
    cdp.eval("window.__app.camera.set({ x: 0, y: 0, zoom: 1 })")
    time.sleep(0.4)


def _link_pt(cdp):
    return cdp.eval("(() => { const r = document.querySelector('.card-link').getBoundingClientRect(); return [r.left + 30, r.top + 10]; })()")


def _calls(shell, n):
    for _ in range(50):
        if len(shell.calls) >= n:
            break
        time.sleep(0.1)
    return shell.calls


def test_context_menus_end_to_end(ctx_env, cdp_page):
    url, shell = ctx_env
    cdp = cdp_page
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.unsorted().length > 100 && !!document.querySelector('.world .group')", 150)
    ids = cdp.eval("""(async () => {
      const app = window.__app;
      app.camera.set({ x: 0, y: 0, zoom: 1 });
      await app.conn.send('group.create', { parent_id: null, name: 'Программы', x: 60, y: 60 });
      await app.conn.send('group.create', { parent_id: null, name: 'Документы', x: 760, y: 60 });
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      await sleep(400);
      const f = (n) => app.store.groups().find((g) => g.name === n).id;
      await app.conn.send('group.create', { parent_id: f('Документы'), name: 'Лицензия', x: 0, y: 0 });
      await new Promise((r) => setTimeout(r, 400));
      return { prog: f('Программы'), docs: f('Документы'), lic: f('Лицензия') };
    })()""")
    prog, docs, lic = ids["prog"], ids["docs"], ids["lic"]
    assert _wait(cdp, f"!!document.querySelector('.group[data-id=\"{prog}\"]')")

    # ---- файл в панели: цифры 1-3 -> shell ----
    fid = int(cdp.eval("document.querySelector('.vl-row').dataset.id"))
    for digit in "123":
        _right_click(cdp, *_row(cdp))
        _menu(cdp)
        assert cdp.eval(ITEMS_JS) == [
            "Открыть файл1", "Открыть путь2", "Свойства3", "Сбросить в нераспределённое4", "Удалить5", "Копировать путь6"]
        _key(cdp, digit)
        assert _wait(cdp, NO_MENU)
    assert [c[0] for c in _calls(shell, 3)] == ["open", "reveal", "properties"]
    path = cdp.eval(f"window.__app.store.file({fid}).path")
    assert all(c[1] == path for c in shell.calls)
    assert cdp.eval("window.__app.selection.ids()") == [fid]  # правый клик выделил файл
    # по клику мышью
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    pt = cdp.eval("(() => { const r = document.querySelectorAll('.ctx-item')[0].getBoundingClientRect(); return [r.left + 20, r.top + 8]; })()")
    _click(cdp, *pt)
    assert [c[0] for c in _calls(shell, 4)][-1] == "open"
    # Esc и клик снаружи закрывают
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "Escape")
    assert cdp.eval(NO_MENU)
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _click(cdp, 400, 500)
    assert cdp.eval(NO_MENU)

    # ---- копировать путь ----
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "6")
    assert _wait(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Скопировано')")

    # ---- удалить (5): в !УДАЛЕНИЕ! ----
    trash = cdp.eval("window.__app.store.groups().find((g) => g.kind === 'trash').id")
    n_unsorted = cdp.eval("window.__app.store.unsorted().length")
    _right_click(cdp, *_row(cdp))
    _menu(cdp)
    _key(cdp, "5")
    assert _wait(cdp, f"window.__app.store.file({fid}).group_id === {trash}")
    time.sleep(0.6)  # эхо сервера не откатывает
    assert cdp.eval(f"window.__app.store.file({fid}).group_id") == trash
    assert cdp.eval("window.__app.store.unsorted().length") == n_unsorted - 1

    # ---- мультивыбор: 1-3 неактивны, цифрой не запускаются; 4 сбрасывает все ----
    cdp.eval("window.__app.selection.set(window.__app.store.unsorted().slice(0, 3).map((f) => f.id))")
    _right_click(cdp, *_row(cdp, 1))  # строка входит в выделение -> выделение сохраняется
    _menu(cdp)
    assert cdp.eval("window.__app.selection.size()") == 3
    assert cdp.eval(DISABLED_JS) == [True, True, True, False, False, False]
    _key(cdp, "1")
    assert cdp.eval("document.querySelectorAll('.ctx-menu').length") == 1
    assert len(shell.calls) == 4
    _key(cdp, "5")  # удалить все три
    assert _wait(cdp, f"window.__app.store.files().filter((f) => f.group_id === {trash}).length === 4")

    # ---- файл на полотне: «Сбросить в нераспределённое» (4) ----
    cid = cdp.eval("window.__app.store.unsorted()[5].id")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{cid}], group_id: {prog} }})")
    assert _wait(cdp, f"window.__app.store.file({cid}).group_id === {prog}")
    cdp.eval("window.__app.selection.clear()")
    _home(cdp)
    card = _wait(cdp, f"""(() => {{
      const c = document.querySelector('.card-file[data-id="{cid}"]');
      if (!c) return null; const r = c.getBoundingClientRect(); return [r.left + 20, r.top + 10];
    }})()""")
    assert card, "карточка файла не на экране"
    _right_click(cdp, *card)
    _menu(cdp)
    assert cdp.eval("window.__app.selection.ids()") == [cid]
    _key(cdp, "4")
    assert _wait(cdp, f"window.__app.store.file({cid}).group_id === null")
    _home(cdp)

    # ---- группа: меню, подгруппа (1) ----
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Новая подгруппа1", "Переименовать2", "Цвет3", "Создать ярлык4", "Расформировать…5", "Свернуть6"]
    _key(cdp, "1")
    _modal_input(cdp)
    cdp.call("Input.insertText", text="Офис")
    _key(cdp, "Enter")
    assert _wait(cdp, f"window.__app.store.childGroups({prog}).some((g) => g.name === 'Офис')")
    # переименование (2): ошибка сервера -> уведомление; затем корректное имя
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "2")
    _modal_input(cdp)
    assert cdp.eval("document.querySelector('.modal-input').value") == "Программы"
    cdp.call("Input.insertText", text="a/b")
    _key(cdp, "Enter")
    assert _wait(cdp, "document.querySelectorAll('.toast:not(.info)').length > 0")
    cdp.eval("document.querySelectorAll('.toast').forEach((t) => t.remove())")
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "2")
    _modal_input(cdp)
    cdp.call("Input.insertText", text="Программы 2")
    _key(cdp, "Enter")
    assert _wait(cdp, f"window.__app.store.group({prog}).name === 'Программы 2'")
    # цвет (3): последний из 8, затем «без цвета»
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "3")
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open .swatch').length === 8")
    _click(cdp, *cdp.eval("(() => { const r = [...document.querySelectorAll('.swatch')].pop().getBoundingClientRect(); return [r.left + 5, r.top + 5]; })()"))
    assert _wait(cdp, f"window.__app.store.group({prog}).color === '#d6639a'")
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "3")
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open .swatch-none').length === 1")
    _click(cdp, *cdp.eval("(() => { const r = document.querySelector('.modal-backdrop.open .swatch-none').getBoundingClientRect(); return [r.left + 20, r.top + 8]; })()"))
    assert _wait(cdp, f"window.__app.store.group({prog}).color === null")
    # свернуть/развернуть (6)
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    _key(cdp, "6")
    assert _wait(cdp, f"window.__app.store.isCollapsed({prog}) === true")
    time.sleep(0.4)
    _right_click(cdp, *_header(cdp, prog))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS)[5] == "Развернуть6"
    _key(cdp, "6")
    assert _wait(cdp, f"window.__app.store.isCollapsed({prog}) === false")
    time.sleep(0.5)

    # ---- ярлык: для вложенной «Лицензия» (4) создаётся в родителе «Документы»; переносим в «Программы» ----
    _right_click(cdp, *_header(cdp, lic))
    _menu(cdp)
    _key(cdp, "4")
    assert _wait(cdp, f"window.__app.store.links().some((l) => l.target_group_id === {lic} && l.container_group_id === {docs})")
    assert _wait(cdp, "!!document.querySelector('.card-link.highlight')")
    link_id = cdp.eval("window.__app.store.links()[0].id")
    assert cdp.eval("document.querySelector('.card-link .card-name').textContent") == "Лицензия"
    time.sleep(1.2)
    _home(cdp)
    dst = _header(cdp, prog)
    # шапка «Программы» (глубже лежит подгруппа «Офис»: на неё перенос дал бы другой контейнер)
    _drag(cdp, _link_pt(cdp), dst)
    assert _wait(cdp, f"window.__app.store.links().some((l) => l.id === {link_id} && l.container_group_id === {prog})")
    time.sleep(0.6)  # эхо сервера не откатывает
    assert cdp.eval(f"window.__app.store.links().find((l) => l.id === {link_id}).container_group_id") == prog

    # ---- меню ярлыка: 1 — к оригиналу, 2 — удалить ----
    _home(cdp)
    _right_click(cdp, *_link_pt(cdp))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Перейти к оригиналу1", "Удалить ярлык2"]
    cdp.eval("window.__app.camera.set({ x: 5000, y: 5000, zoom: 1 })")
    _key(cdp, "1")
    time.sleep(1.2)
    assert cdp.eval("window.__app.camera.get().x") < 2000
    _home(cdp)
    _right_click(cdp, *_link_pt(cdp))
    _menu(cdp)
    _key(cdp, "2")
    assert _wait(cdp, "window.__app.store.links().length === 0")

    # ---- расформировать (5) ----
    sub = cdp.eval(f"window.__app.store.childGroups({prog}).find((g) => g.name === 'Офис').id")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: [{fid}], group_id: {sub} }})")
    assert _wait(cdp, f"window.__app.store.file({fid}).group_id === {sub}")
    _home(cdp)
    sub_pt = f"""(() => {{ const n = document.querySelector('.group[data-id="{sub}"] > .group-header').getBoundingClientRect(); return [n.left + 60, n.top + 10]; }})()"""
    _right_click(cdp, *cdp.eval(sub_pt))
    _menu(cdp)
    _key(cdp, "5")
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open').length === 1")
    assert cdp.eval(LAST_MODAL_TEXT) == "Расформировать группу „Офис“? Файлы перейдут в родительскую группу"
    assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-ok').classList.contains('danger')")
    _key(cdp, "Escape")  # отмена ничего не меняет
    time.sleep(0.5)
    assert cdp.eval(f"!!window.__app.store.group({sub})")
    _right_click(cdp, *cdp.eval(sub_pt))
    _menu(cdp)
    _key(cdp, "5")
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open').length === 1")
    _key(cdp, "Enter")
    assert _wait(cdp, f"!window.__app.store.group({sub})")
    assert cdp.eval(f"window.__app.store.file({fid}).group_id") == prog
    # верхний уровень -> «в нераспределённые»
    _right_click(cdp, *_header(cdp, docs))
    _menu(cdp)
    _key(cdp, "5")
    assert _wait(cdp, "document.querySelectorAll('.modal-backdrop.open').length === 1")
    assert cdp.eval(LAST_MODAL_TEXT) == "Расформировать группу „Документы“? Файлы перейдут в нераспределённые"
    _key(cdp, "Enter")
    assert _wait(cdp, f"!window.__app.store.group({docs})")

    # ---- trash-группа: активен только пункт 6 ----
    cdp.eval(f"window.__app.canvas.focusGroup({trash})")
    time.sleep(1.0)
    _right_click(cdp, *_header(cdp, trash))
    _menu(cdp)
    assert cdp.eval(DISABLED_JS) == [True] * 5 + [False]
    _key(cdp, "Escape")
    assert not cdp.errors, cdp.errors

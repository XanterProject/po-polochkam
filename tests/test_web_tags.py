"""Строка тегов: сквозные проверки в headless Edge (реальные события мыши).

Один сервер на модуль; каждый тест работает в своей зоне полотна (счётчик на уровне модуля) и ждёт условий.
"""
import itertools
import json
import os

import pytest

import seed_demo
from test_web import EDGE, _click, _drag, _mouse, _serve, _wait, cdp_page  # noqa: F401
from test_web_menus import (  # noqa: F401
    FakeShell, _barrier, _header, _key, _menu, _mk, _modal, _right_click, _settle, _type, _view, _w,
    NO_MODAL, ITEMS_JS,
)

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

_zones = itertools.count(1)  # на уровне модуля: тесты делят один сервер


def _zone():
    return (-30000 - 4000 * next(_zones), -5000)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("tagsdb")
    seed_demo.seed(str(tmp / "state.db"), n_files=600, n_groups=60)
    gen = _serve(str(tmp / "state.db"), shell=FakeShell())
    yield next(gen)
    try:
        next(gen)
    except StopIteration:
        pass


@pytest.fixture
def page(env, cdp_page):
    cdp_page.call("Page.navigate", url=env + "/")
    assert _wait(cdp_page, "!!window.__app && window.__app.store.unsorted().length > 50 && !!document.querySelector('.world .group')", 150)
    return cdp_page


def _mk_tags(cdp, names):
    return cdp.eval("""(async (names) => {
      const app = window.__app;
      for (const n of names) await app.conn.send('tag.create', { name: n });
      for (let i = 0; i < 100 && !names.every((n) => app.store.tags().some((t) => t.name === n)); i++) await new Promise((r) => setTimeout(r, 50));
      return names.map((n) => app.store.tags().find((t) => t.name === n).id);
    })(""" + json.dumps(names, ensure_ascii=False) + ")")


def _center(cdp, selector):
    return cdp.eval(f"""(() => {{
      const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    }})()""")


def _chip(cdp, tag_id):
    return _center(cdp, f'#tagsbar .tags-row .tag[data-tag="{tag_id}"]')


def _card(cdp, fid):
    return cdp.eval(f"""(() => {{
      const r = document.querySelector('.card-file[data-id="{fid}"]').getBoundingClientRect();
      return [r.left + 20, r.top + 10];
    }})()""")


def test_overflow_more_button_and_expand(page):
    cdp = page
    _mk_tags(cdp, [f"Тег-{i:02d}" for i in range(40)])
    _w(cdp, "!!document.querySelector('.tags-more') && !document.querySelector('.tags-more').hidden", "кнопка «ещё»")
    txt = cdp.eval("document.querySelector('.tags-more').textContent")
    assert txt.startswith("▾ ещё "), txt
    n = int(txt.split()[-1])
    assert 0 < n < cdp.eval("window.__app.store.tags().length")
    h0 = cdp.eval("document.querySelector('.tags-clip').getBoundingClientRect().height")
    assert cdp.eval("document.getElementById('header').getBoundingClientRect().top") == 0
    _click(cdp, *_center(cdp, ".tags-more"))
    _w(cdp, "document.querySelector('.tags-more').textContent === '▴ свернуть'", "развёрнуто")
    _w(cdp, f"document.querySelector('.tags-clip').getBoundingClientRect().height > {h0 + 20}", "высота выросла")
    # все теги подсвечены как неиспользуемые
    assert cdp.eval("document.querySelectorAll('.tags-row .tag--unused').length") == \
        cdp.eval("document.querySelectorAll('.tags-row .tag').length")
    _click(cdp, *_center(cdp, ".tags-more"))
    _w(cdp, "document.querySelector('.tags-more').textContent.startsWith('▾ ещё ')", "свёрнуто")
    assert not cdp.errors, cdp.errors


def test_add_rename_delete_via_ui(page):
    cdp = page
    _click(cdp, *_center(cdp, ".tags-add"))
    _modal(cdp, ".modal-input")
    assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-text').textContent") == "Новый тег"
    _type(cdp, "Ёж-ui")
    _key(cdp, "Enter")
    _w(cdp, "window.__app.store.tags().some((t) => t.name === 'Ёж-ui')", "тег создан")
    _w(cdp, NO_MODAL)
    tid = cdp.eval("window.__app.store.tags().find((t) => t.name === 'Ёж-ui').id")
    # дубликат -> тост ошибки сервера
    _click(cdp, *_center(cdp, ".tags-add"))
    _modal(cdp, ".modal-input")
    _type(cdp, "ёж-UI")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.toast:not(.info)').length > 0", "тост дубликата")
    cdp.eval("document.querySelectorAll('.toast').forEach((t) => t.remove())")
    _w(cdp, NO_MODAL)
    # меню тега: 1 — изменить
    _w(cdp, f"!!document.querySelector('.tags-row .tag[data-tag=\"{tid}\"]')")
    _right_click(cdp, *_chip(cdp, tid))
    _menu(cdp)
    assert cdp.eval(ITEMS_JS) == ["Изменить1", "Удалить2"]
    _key(cdp, "1")
    _modal(cdp, ".modal-input")
    assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-input').value") == "Ёж-ui"
    # prompt выделяет текст отложенно (setTimeout 0): без ожидания insertText под нагрузкой дописывается в конец
    _w(cdp, "(() => { const i = document.querySelector('.modal-backdrop.open .modal-input'); return i.selectionStart === 0 && i.selectionEnd === i.value.length; })()", "текст выделен")
    _type(cdp, "Ёж-ui-2")
    _key(cdp, "Enter")
    _w(cdp, f"window.__app.store.tag({tid}).name === 'Ёж-ui-2'", "переименован")
    _w(cdp, NO_MODAL)
    # 2 — удалить: сначала отмена (Enter = «Отмена»), затем подтверждение
    _w(cdp, f"document.querySelector('.tags-row .tag[data-tag=\"{tid}\"]').textContent === 'Ёж-ui-2'")
    _right_click(cdp, *_chip(cdp, tid))
    _menu(cdp)
    _key(cdp, "2")
    _modal(cdp, ".modal-ok.danger")
    assert cdp.eval("[...document.querySelectorAll('.modal-text')].pop().textContent") == \
        "Удалить тег „Ёж-ui-2“? Он будет снят со всех папок и файлов."
    _key(cdp, "Enter")
    _w(cdp, NO_MODAL)
    _barrier(cdp)
    assert cdp.eval(f"!!window.__app.store.tag({tid})")
    _right_click(cdp, *_chip(cdp, tid))
    _menu(cdp)
    _key(cdp, "2")
    _modal(cdp, ".modal-ok.danger")
    cdp.eval("document.querySelector('.modal-backdrop.open .modal-ok').click()")
    _w(cdp, f"!window.__app.store.tag({tid})", "тег удалён")
    assert not cdp.errors, cdp.errors


def test_attach_to_group_unused_highlight_and_detach_by_x(page):
    cdp = page
    x0, y0 = _zone()
    g = _mk(cdp, [("Тег-группа", None, x0, y0)])["Тег-группа"]
    tid = _mk_tags(cdp, ["Аа-группа"])[0]
    _view(cdp, x0 - 60, y0 - 60)
    _w(cdp, f"document.querySelector('.tags-row .tag[data-tag=\"{tid}\"]').classList.contains('tag--unused')", "подсвечен")
    _drag(cdp, _chip(cdp, tid), _header(cdp, g))
    _w(cdp, f"window.__app.store.group({g}).tags.includes({tid})", "тег назначен группе")
    _w(cdp, f"!document.querySelector('.tags-row .tag[data-tag=\"{tid}\"]').classList.contains('tag--unused')", "подсветка снята")
    _w(cdp, f"!!document.querySelector('.group[data-id=\"{g}\"] .tags-slot .tag[data-tag=\"{tid}\"]')", "чип в шапке")
    # × появляется по наведению
    _mouse(cdp, "mouseMoved", *_center(cdp, f'.group[data-id="{g}"] .tags-slot .tag-name'))
    _w(cdp, f"document.querySelector('.group[data-id=\"{g}\"] .tag-x').getBoundingClientRect().width > 0", "× виден")
    collapsed = cdp.eval(f"window.__app.store.isCollapsed({g})")
    _click(cdp, *_center(cdp, f'.group[data-id="{g}"] .tag-x'))
    _w(cdp, f"window.__app.store.group({g}).tags.length === 0", "тег снят крестиком")
    _w(cdp, f"document.querySelector('.tags-row .tag[data-tag=\"{tid}\"]').classList.contains('tag--unused')", "подсветка вернулась")
    assert cdp.eval(f"window.__app.store.isCollapsed({g})") == collapsed  # клик по × не сворачивает группу
    assert not cdp.errors, cdp.errors


def test_drag_tag_onto_selection_and_trash_rejects(page):
    cdp = page
    x0, y0 = _zone()
    g = _mk(cdp, [("Файлы-теги", None, x0, y0)])["Файлы-теги"]
    tid = _mk_tags(cdp, ["Аа-файлы"])[0]
    fids = cdp.eval("window.__app.store.unsorted().slice(10, 13).map((f) => f.id)")
    cdp.eval(f"window.__app.conn.send('files.assign', {{ file_ids: {json.dumps(fids)}, group_id: {g} }})")
    _w(cdp, f"{json.dumps(fids)}.every((i) => window.__app.store.file(i).group_id === {g})")
    _view(cdp, x0 - 60, y0 - 60)
    for i in fids:
        _w(cdp, f"!!document.querySelector('.card-file[data-id=\"{i}\"]')", "карточка")
    cdp.eval(f"window.__app.selection.set({json.dumps(fids[:2])})")
    _drag(cdp, _chip(cdp, tid), _card(cdp, fids[0]))
    _w(cdp, f"{json.dumps(fids[:2])}.every((i) => window.__app.store.file(i).tags.includes({tid}))", "тег у выделенных")
    _barrier(cdp)
    assert cdp.eval(f"window.__app.store.file({fids[2]}).tags.includes({tid})") is False
    assert cdp.eval(f"window.__app.store.group({g}).tags.length") == 0  # группе тег не назначался
    _w(cdp, f"!!document.querySelector('.card-file[data-id=\"{fids[0]}\"] .tags-slot .tag')", "чип на карточке")
    # карточка вне выделения — только она
    _drag(cdp, _chip(cdp, tid), _card(cdp, fids[2]))
    _w(cdp, f"window.__app.store.file({fids[2]}).tags.includes({tid})", "третий файл")
    # корзина не принимает теги
    trash = cdp.eval("window.__app.store.groups().find((g) => g.kind === 'trash').id")
    cdp.eval(f"window.__app.canvas.focusGroup({trash})")
    _settle(cdp)
    _drag(cdp, _chip(cdp, tid), _header(cdp, trash))
    _barrier(cdp)
    assert cdp.eval(f"window.__app.store.group({trash}).tags") == []
    assert not cdp.errors, cdp.errors

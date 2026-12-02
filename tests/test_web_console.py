"""Консоль браузера чистая на основных действиях: ни одной записи с «file:» (ошибка Edge «…не имеет права загружать
file:///…»), ни одной ошибки; перенос файла/ссылки из-за страницы не уводит её на file:///.

Источник — настоящая папка во временном каталоге, shell подменён; headless Edge, реальные события мыши и клавиш.
Записи консоли собираются из Runtime (console.*, исключения) и Log (сообщения самого браузера).
"""
import json
import os

import pytest

from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _click, _drag, _mouse, _serve, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_menus import FakeShell, _key, _right_click
from test_web_tree import _fid, _group_pt, _row_pt

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("consoledb")
    src = tmp / "источник"
    for rel in ("Альфа/a1.pdf", "Альфа/a2.pdf", "Бета/b1.txt", "root.txt", "в группе.txt"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    conn = db.connect(str(tmp / "state.db"))
    st = State(conn)
    st.set_settings(sources=[str(src)])
    gid = st.create_group("Цель", None, 0, 0)["id"]
    st.update_group(gid, collapsed=False)
    scanner.scan(conn, [str(src)], None)
    st.assign_files([f["id"] for f in st.file_dicts() if f["name"] == "в группе.txt"], gid)
    conn.close()
    shell = FakeShell()
    gen = _serve(str(tmp / "state.db"), shell=shell)
    yield next(gen), str(src), gid, shell
    try:
        next(gen)
    except StopIteration:
        pass


def _card_pt(cdp, fid):
    cdp.eval("new Promise((r) => setTimeout(r, 400))")  # полёт карточки после предыдущего броска закончился
    return cdp.eval(f"""(() => {{
      const n = document.querySelector('.card[data-id="{fid}"]');
      if (!n) return null;
      const b = n.getBoundingClientRect();
      return [b.left + b.width / 2, b.top + b.height / 2];
    }})()""")


def _check(cdp, step):
    bad = cdp.file_url_entries()
    assert not bad, f"{step}: в консоли есть file: — {bad}"


def _external_drop(cdp, data, x=500, y=400):
    for t in ("dragEnter", "dragOver", "drop"):
        cdp.call("Input.dispatchDragEvent", type=t, x=x, y=y, data=data)


def test_no_file_url_in_console_on_main_actions(env, cdp_page):
    cdp = cdp_page
    url, src, gid, shell = env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.files().length === 4 && !!document.querySelector('.vl-row')", 150)
    cdp.drain(0.5)
    _check(cdp, "загрузка")

    # наведение на строки дерева и раскрытие папки
    for name in ("Альфа", "root.txt"):
        _mouse(cdp, "mouseMoved", *_row_pt(cdp, name))
    _click(cdp, *_row_pt(cdp, "Альфа", ".row-arrow"))
    assert _wait(cdp, "!!window.__app.store.files().find((f) => f.name === 'a1.pdf')", 100)
    _check(cdp, "раскрытие")

    # перетаскивание из панели: файл из раскрытой папки и папку целиком
    a1, beta, placed = _fid(cdp, "a1.pdf"), _fid(cdp, "Бета"), _fid(cdp, "в группе.txt")
    _drag(cdp, _row_pt(cdp, "a1.pdf"), _group_pt(cdp, gid))
    assert _wait(cdp, f"window.__app.store.file({a1}).group_id === {gid}", 100)
    assert _wait(cdp, "![...document.querySelectorAll('.row-name')].some((n) => n.textContent === 'a1.pdf')")
    cdp.eval("new Promise((r) => setTimeout(r, 400))")
    _drag(cdp, _row_pt(cdp, "Бета"), _group_pt(cdp, gid))
    assert _wait(cdp, f"window.__app.store.file({beta}).group_id === {gid}", 100), cdp.eval(f"JSON.stringify([window.__app.store.file({beta}), window.__app.selection.ids()])")
    _check(cdp, "перетаскивание из панели")

    # перетаскивание по полотну: в пустоту, обратно в группу, на панель; наведение на карточку
    _group_pt(cdp, gid)
    assert _wait(cdp, f"!!document.querySelector('.card[data-id=\"{placed}\"]')", 50)
    _mouse(cdp, "mouseMoved", *_card_pt(cdp, placed))
    _drag(cdp, _card_pt(cdp, placed), (300, 760))
    assert _wait(cdp, f"window.__app.store.file({placed}).group_id === null && window.__app.store.file({placed}).x !== null", 100)
    g = _group_pt(cdp, gid)  # камера та же, что при броске в пустоту: карточка на экране
    _drag(cdp, _card_pt(cdp, placed), g)
    assert _wait(cdp, f"window.__app.store.file({placed}).group_id === {gid}", 100)
    _drag(cdp, _card_pt(cdp, placed), _row_pt(cdp, "root.txt"))
    assert _wait(cdp, f"window.__app.store.file({placed}).group_id === null && window.__app.store.file({placed}).x === null", 100)
    _check(cdp, "перетаскивание по полотну")

    # контекстное меню, «Копировать путь», «Свойства» (выделить путь и потянуть его)
    _right_click(cdp, *_row_pt(cdp, "root.txt"))
    assert _wait(cdp, "!!document.querySelector('.ctx-menu, .menu')", 50)
    _key(cdp, "7")
    assert _wait(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Скопировано')", 50)
    _right_click(cdp, *_row_pt(cdp, "root.txt"))
    _key(cdp, "3")
    assert _wait(cdp, "!!document.querySelector('.props-path')", 50)
    p = cdp.eval("""(() => {
      const n = document.querySelector('.props-path');
      const r = document.createRange(); r.selectNodeContents(n);
      getSelection().removeAllRanges(); getSelection().addRange(r);
      const b = n.getBoundingClientRect();
      return [b.left + 20, b.top + b.height / 2];
    })()""")
    _drag(cdp, p, (700, 450))
    # нативный dragstart выделенного пути отменяется (в headless сам перенос не стартует — проверяем событием)
    assert cdp.eval("""(() => {
      const e = new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() });
      document.querySelector('.props-path').dispatchEvent(e);
      return e.defaultPrevented;
    })()""") is True
    _key(cdp, "Escape")
    assert _wait(cdp, "!document.querySelector('.props-path')", 50)
    _right_click(cdp, *_card_pt(cdp, a1) or _group_pt(cdp, gid))
    _key(cdp, "Escape")
    _check(cdp, "меню, копирование, свойства")

    # справка и опрос (наведение на путь в опросе)
    cdp.eval("document.getElementById('help-btn').click()")
    assert _wait(cdp, "!!document.querySelector('.modal-backdrop.open')", 50)
    _key(cdp, "Escape")
    assert _wait(cdp, "!document.querySelector('.modal-backdrop.open')", 50)
    cdp.eval("document.getElementById('quiz-btn').click()")
    assert _wait(cdp, "!!document.querySelector('.quiz-path')", 50)
    q = cdp.eval("(() => { const b = document.querySelector('.quiz-path').getBoundingClientRect(); return [b.left + 10, b.top + b.height / 2]; })()")
    _mouse(cdp, "mouseMoved", *q)
    _key(cdp, "Escape")
    assert _wait(cdp, "!document.querySelector('.quiz-path')", 50)
    _check(cdp, "справка и опрос")

    # перенос из Проводника: файл и ссылка file:/// — страница не принимает их и никуда не переходит
    cdp.eval("""(() => {
      window.__dragLog = [];
      for (const t of ['dragenter', 'dragover', 'drop'])
        window.addEventListener(t, (e) => window.__dragLog.push(t + ':' + e.defaultPrevented));
    })()""")
    root_txt = os.path.join(src, "root.txt")
    mask = 1 | 2 | 16  # copy | link | move
    _external_drop(cdp, {"items": [], "files": [root_txt], "dragOperationsMask": mask})
    file_uri = "file:///" + root_txt.replace(os.sep, "/")
    _external_drop(cdp, {"items": [{"mimeType": "text/uri-list", "data": file_uri},
                                   {"mimeType": "text/plain", "data": root_txt}], "dragOperationsMask": mask})
    cdp.drain(1.0)
    log = cdp.eval("window.__dragLog")
    assert log and all(x.endswith(":true") for x in log), log  # dragenter/dragover отменены страницей
    assert cdp.eval("location.href") == url + "/"
    assert cdp.eval("[...document.querySelectorAll('.toast')].some((t) => t.textContent.startsWith('Файлы из Проводника сюда не перетаскиваются'))")
    assert cdp.eval("!!window.__app && window.__app.store.loaded()") is True
    _check(cdp, "перенос из Проводника")

    # и вообще никаких ошибок в консоли (включая 404 на favicon)
    errors = [c for c in cdp.console if c.split(":")[0] in ("log.error/network", "log.error/security", "log.error/other",
                                                            "console.error") or c.startswith(("exception", "log.error"))]
    assert not errors, errors
    assert not cdp.errors, cdp.errors

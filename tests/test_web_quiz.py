"""Режим опроса: сквозная проверка в headless Edge на маленькой своей БД (6 нераспределённых файлов, FakeShell)."""
import json
import os

import pytest

from sorter import db, scanner
from sorter.state import State
from test_web import EDGE, _click, _mouse, _serve, _wait, cdp_page  # noqa: F401
from test_web_menus import LAST_MODAL_TEXT, FakeShell, _key, _type, _w

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

SOURCE = r"\\demo-server\share\Входящие"
LONG_DIR = "\\".join(["Очень длинная вложенная папка номер %d" % i for i in range(1, 8)])
NAMES = ["A1 Длинный путь.pdf", "A2 Счёт.pdf", "A3 Дубль.pdf", "A4 Новый тег.pdf", "A5 Пятый.pdf", "A6 Шестой.pdf"]


def _seed(path):
    conn = db.connect(path)
    st = State(conn)
    buh = st.create_group("Бухгалтерия", None, 0, 0)["id"]
    d1 = st.create_group("Дубль-1", None, 800, 0)["id"]
    d2 = st.create_group("Дубль-2", None, 1600, 0)["id"]
    t_sch = st.create_tag("Счета")["id"]
    t_dbl = st.create_tag("Дубль")["id"]
    st.create_tag("Пустой")  # существующий тег без папок
    st.attach_tag(t_sch, "group", [buh])
    st.attach_tag(t_dbl, "group", [d1, d2])
    rows = []
    for i, name in enumerate(NAMES):
        rel = (LONG_DIR + "\\" + name) if i == 0 else ("Папка\\" + name)
        rows.append((SOURCE + "\\" + rel, SOURCE, rel, name, "pdf", 100 + i, 1_700_000_000_000_000_000 + i, None))
    with conn:
        conn.executemany(
            "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, group_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows)
    conn.close()
    return {"buh": buh, "d1": d1, "d2": d2, "t_sch": t_sch, "t_dbl": t_dbl}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("quizdb")
    ids = _seed(str(tmp / "state.db"))
    shell = FakeShell()
    gen = _serve(str(tmp / "state.db"), shell=shell)
    yield next(gen), shell, ids
    try:
        next(gen)
    except StopIteration:
        pass


def _arrow(cdp, k):
    vk = {"ArrowDown": 40, "ArrowUp": 38}[k]
    cdp.call("Input.dispatchKeyEvent", type="rawKeyDown", key=k, code=k, windowsVirtualKeyCode=vk)
    cdp.call("Input.dispatchKeyEvent", type="keyUp", key=k, code=k, windowsVirtualKeyCode=vk)


def _q(cdp, js):
    return cdp.eval(f"(() => {{ const q = document.querySelector('.quiz'); return {js}; }})()")


def _rects(cdp):
    return cdp.eval("""(() => {
      const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; };
      return { panel: r('.quiz-panel'), body: r('.quiz-body'), path: r('.quiz-path'), name: r('.quiz-name'), input: r('.quiz-input') };
    })()""")


def _name(cdp):
    return _q(cdp, "q && q.querySelector('.quiz-name').textContent")


def _counter(cdp):
    return _q(cdp, "q && q.querySelector('.quiz-counter').textContent")


def _center(cdp, selector):
    return cdp.eval(f"""(() => {{
      const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    }})()""")


def _open(cdp):
    _click(cdp, *_center(cdp, "#quiz-btn"))
    _w(cdp, "!!document.querySelector('.quiz.open')", "опрос открыт")


def _group_of(cdp, name):
    return cdp.eval(f"window.__app.store.files().find((f) => f.name === {json.dumps(name, ensure_ascii=False)}).group_id")


def test_quiz_flow(env, cdp_page):
    cdp = cdp_page
    url, shell, ids = env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.unsorted().length === 6 && !!document.querySelector('.world')", 150)
    world_hidden = "document.querySelector('.world').style.display === 'none'"

    # ---- открытие: полотно на паузе, 1 / 6, первый файл по алфавиту ----
    assert cdp.eval(world_hidden) is False
    _open(cdp)
    assert cdp.eval(world_hidden) is True
    assert _counter(cdp) == "1 / 6"
    assert _name(cdp) == NAMES[0]
    assert cdp.eval("document.activeElement.className") == "quiz-input"
    assert cdp.eval("document.getElementById('quiz-btn').closest('#sidebar') !== null")

    # ---- длинный путь: обрезка середины, подсказка без сдвига вёрстки ----
    full = SOURCE + "\\" + LONG_DIR + "\\" + NAMES[0]
    shown = _q(cdp, "q.querySelector('.quiz-path').textContent")
    assert "…" in shown and shown != full and shown.startswith(SOURCE[:10]) and shown.endswith(".pdf"), shown
    before = _rects(cdp)
    assert _q(cdp, "getComputedStyle(q.querySelector('.quiz-path')).whiteSpace") == "nowrap"
    _mouse(cdp, "mouseMoved", *_center(cdp, ".quiz-path"))
    _w(cdp, "document.querySelector('.quiz-tip.show') !== null", "подсказка показана")
    assert cdp.eval("document.querySelector('.quiz-tip').textContent") == full
    assert cdp.eval("getComputedStyle(document.querySelector('.quiz-tip')).position") == "fixed"
    assert _rects(cdp) == before  # вёрстка не сдвинулась
    _mouse(cdp, "mouseMoved", 5, 5)
    _w(cdp, "document.querySelector('.quiz-tip.show') === null", "подсказка скрыта")
    assert _rects(cdp) == before

    # ---- «Открыть»: оболочка; «Свойства» — окно в браузере (путь выдуманный: shell.stat не прочтёт — тост об ошибке) ----
    shell.calls.clear()
    _click(cdp, *_center(cdp, ".quiz-open"))
    for _ in range(100):
        if shell.calls:
            break
        cdp.eval("new Promise((r) => setTimeout(r, 50))")
    _click(cdp, *_center(cdp, ".quiz-props"))
    _w(cdp, "!!document.querySelector('.toast')", "ошибка свойств показана тостом")
    assert shell.calls == [("open", full)], shell.calls  # Windows-диалог больше не вызывается
    assert cdp.eval("!!document.querySelector('.quiz.open')")

    # ---- «Пропустить» ----
    _click(cdp, *_center(cdp, ".quiz-skip"))
    _w(cdp, f"document.querySelector('.quiz-name').textContent === {json.dumps(NAMES[1], ensure_ascii=False)}", "второй файл")
    assert _counter(cdp) == "2 / 6"
    assert _group_of(cdp, NAMES[0]) is None  # пропущенный остался нераспределённым

    # ---- single: тег с одной папкой — файл уходит сразу, следующий показан ----
    _type(cdp, "сч")
    _w(cdp, "document.querySelectorAll('.quiz-sugg-item').length === 1", "автодополнение")
    assert cdp.eval("document.querySelector('.quiz-sugg-item').textContent") == "Счета"
    _arrow(cdp, "ArrowDown")
    _key(cdp, "Enter")  # подсказка подставляется и подтверждается
    _w(cdp, f"document.querySelector('.quiz-name').textContent === {json.dumps(NAMES[2], ensure_ascii=False)}", "третий файл")
    assert _counter(cdp) == "3 / 6"
    assert cdp.eval("document.querySelectorAll('.quiz-list').length") == 0  # список не показывался
    _w(cdp, f"window.__app.store.file({cdp.eval('window.__app.store.files().find((f) => f.name === ' + json.dumps(NAMES[1], ensure_ascii=False) + ').id')}).group_id === {ids['buh']}", "A2 в Бухгалтерии")
    assert cdp.eval("document.querySelector('.quiz-input').value") == ""

    # ---- choose: два варианта; Esc сначала закрывает список ----
    _type(cdp, "дубль")  # точное совпадение (без регистра) — подсказка не нужна
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.quiz-group').length === 2", "список из двух папок")
    assert cdp.eval("[...document.querySelectorAll('.quiz-group')].map((b) => b.textContent)") == ["Дубль-1", "Дубль-2"]
    _key(cdp, "Escape")
    _w(cdp, "document.querySelectorAll('.quiz-list').length === 0", "список закрыт")
    assert cdp.eval("!!document.querySelector('.quiz.open')")  # опрос остался открыт
    assert _name(cdp) == NAMES[2]
    _key(cdp, "Enter")  # поле ещё содержит «Дубль»
    _w(cdp, "document.querySelectorAll('.quiz-group').length === 2")
    _arrow(cdp, "ArrowDown")
    _key(cdp, "Enter")
    _w(cdp, f"document.querySelector('.quiz-name').textContent === {json.dumps(NAMES[3], ensure_ascii=False)}", "четвёртый файл")
    _w(cdp, f"window.__app.store.files().find((f) => f.name === {json.dumps(NAMES[2], ensure_ascii=False)}).group_id === {ids['d2']}", "A3 во второй папке")

    # ---- новый тег: tag.create, список всех папок, tag.attach к выбранной ----
    ntags = cdp.eval("window.__app.store.tags().length")
    _type(cdp, "Новый-тег")
    _click(cdp, *_center(cdp, ".quiz-confirm"))
    _w(cdp, "document.querySelectorAll('.quiz-group').length === 3", "все три папки")
    assert cdp.eval("window.__app.store.tags().length") == ntags + 1
    _click(cdp, *_center(cdp, f'.quiz-group[data-id="{ids["d1"]}"]'))
    _w(cdp, f"document.querySelector('.quiz-name').textContent === {json.dumps(NAMES[4], ensure_ascii=False)}", "пятый файл")
    tid = cdp.eval("window.__app.store.tags().find((t) => t.name === 'Новый-тег').id")
    _w(cdp, f"window.__app.store.group({ids['d1']}).tags.includes({tid})", "тег назначен выбранной группе")
    assert cdp.eval(f"window.__app.store.group({ids['d2']}).tags.includes({tid})") is False
    _w(cdp, f"window.__app.store.files().find((f) => f.name === {json.dumps(NAMES[3], ensure_ascii=False)}).group_id === {ids['d1']}")
    assert _counter(cdp) == "5 / 6"

    # ---- существующий неиспользуемый тег: все папки, привязка к выбранной, следующий файл идёт сам ----
    _type(cdp, "пустой")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.quiz-group').length === 3", "все три папки для пустого тега")
    _click(cdp, *_center(cdp, f'.quiz-group[data-id="{ids["d2"]}"]'))
    _w(cdp, f"document.querySelector('.quiz-name').textContent === {json.dumps(NAMES[5], ensure_ascii=False)}", "шестой файл")
    pid = cdp.eval("window.__app.store.tags().find((t) => t.name === 'Пустой').id")
    _w(cdp, f"window.__app.store.group({ids['d2']}).tags.includes({pid})", "пустой тег привязан к выбранной папке")
    _type(cdp, "Пустой")
    _key(cdp, "Enter")  # теперь у тега одна папка — single
    _w(cdp, "document.querySelector('.quiz-done-text') && getComputedStyle(document.querySelector('.quiz-done')).display !== 'none'", "экран «Готово»")
    assert cdp.eval("document.querySelector('.quiz-done-text').textContent") == "Готово — файлы закончились"
    _w(cdp, f"window.__app.store.files().find((f) => f.name === {json.dumps(NAMES[5], ensure_ascii=False)}).group_id === {ids['d2']}", "A6 в папке d2")
    _click(cdp, *_center(cdp, ".quiz-done-close"))
    _w(cdp, "document.querySelectorAll('.quiz').length === 0", "слой убран")
    assert cdp.eval(world_hidden) is False  # полотно возобновлено

    # ---- повторное открытие: сначала, только нераспределённый A1 ----
    _open(cdp)
    assert _counter(cdp) == "1 / 1"
    assert _name(cdp) == NAMES[0]
    # Esc закрывает опрос
    _key(cdp, "Escape")
    _w(cdp, "document.querySelectorAll('.quiz').length === 0", "закрыт по Esc")
    assert cdp.eval(world_hidden) is False
    assert not cdp.errors, cdp.errors


# ---------- опрос по дереву ----------
@pytest.fixture(scope="module")
def tree_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("quiztree")
    src = tmp / "источник"
    for rel in ("Альфа/a1.pdf", "Альфа/Глубокая/deep.pdf", "Бета/b1.txt", "root.txt"):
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


def test_quiz_over_tree_folder_assign_and_reveal(tree_env, cdp_page):
    cdp = cdp_page
    url, src, gid = tree_env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.files().length === 4 && !!document.querySelector('.vl-row')", 150)
    # раскрываем «Альфа» в дереве: её дети тоже попадают в очередь
    cdp.eval("""(async () => {
      const a = window.__app; const f = a.store.files().find((x) => x.name === 'Альфа');
      await a.sidebar.expand(f.id);
    })()""")
    _w(cdp, "window.__app.store.unsortedVisible().length === 6", "шесть видимых элементов")
    _open(cdp)
    assert _counter(cdp) == "1 / 6"
    # по алфавиту, папки вместе с файлами
    assert _name(cdp) == "📁 Альфа"
    # путь папки показан (при нехватке места середина обрезается)
    assert _q(cdp, "q.querySelector('.quiz-path').textContent").endswith("Альфа")
    names = [_name(cdp)]
    for _ in range(5):
        _click(cdp, *_center(cdp, ".quiz-skip"))
        names.append(_name(cdp))
    assert names[:4] == ["📁 Альфа", "📁 Бета", "📁 Глубокая", "📁 Пустая"], names
    assert set(names[4:]) == {"a1.pdf", "root.txt"}, names
    _click(cdp, *_center(cdp, ".quiz-skip"))
    _w(cdp, "document.querySelector('.quiz-body').classList.contains('is-done')", "экран «Готово»")
    _click(cdp, *_center(cdp, ".quiz-done-close"))
    _w(cdp, "document.querySelectorAll('.quiz').length === 0", "закрыт")

    # ---- папка уходит в группу целиком (тег -> одна папка) ----
    aid = cdp.eval("window.__app.store.files().find((f) => f.name === 'Альфа').id")
    cdp.eval(f"window.__app.conn.send('tag.create', {{ name: 'Цели' }}).then((r) => r)")
    _w(cdp, "window.__app.store.tags().some((t) => t.name === 'Цели')", "тег создан")
    tid = cdp.eval("window.__app.store.tags().find((t) => t.name === 'Цели').id")
    cdp.eval(f"window.__app.conn.send('tag.attach', {{ tag_id: {tid}, target: 'group', ids: [{gid}] }})")
    _w(cdp, f"window.__app.store.group({gid}).tags.includes({tid})", "тег на группе")
    _open(cdp)
    assert _name(cdp) == "📁 Альфа"
    _type(cdp, "Цели")
    _key(cdp, "Enter")
    _w(cdp, f"window.__app.store.file({aid}).group_id === {gid}", "папка перенесена в группу")
    # дети раскрытой «Альфа» из очереди исчезли (предок размещён); следующий — «Бета»
    _w(cdp, "document.querySelector('.quiz-name').textContent === '📁 Бета'", "следующий — Бета")
    assert _counter(cdp) == "2 / 6"

    # ---- «Показать в папках»: закрывает опрос, раскрывает и подсвечивает ----
    for _ in range(8):  # дети размещённой «Альфа» пропускаются молча
        if _name(cdp) == "root.txt":
            break
        _click(cdp, *_center(cdp, ".quiz-skip"))
    assert _name(cdp) == "root.txt"
    _click(cdp, *_center(cdp, ".quiz-reveal"))
    _w(cdp, "document.querySelectorAll('.quiz').length === 0", "опрос закрыт")
    assert cdp.eval("document.querySelector('.world').style.display === 'none'") is False
    _w(cdp, "!!document.querySelector('.vl-row.reveal')", "строка подсвечена")
    assert cdp.eval("document.querySelector('.vl-row.reveal .row-name').textContent") == "root.txt"
    assert not cdp.errors, cdp.errors


def test_quiz_reveal_expands_collapsed_sidebar_and_folder_chain(tree_env, cdp_page):
    cdp = cdp_page
    url, src, gid = tree_env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.files().length >= 4 && !!document.querySelector('.vl-row')", 150)
    # свернуть панель; открыть опрос (кнопка опроса в панели — пользуемся API) и показать «Бета»
    cdp.eval("document.getElementById('sidebar').classList.add('collapsed')")
    cdp.eval("window.__app.quiz.open()")
    _w(cdp, "!!document.querySelector('.quiz.open')", "опрос открыт")
    for _ in range(8):
        if _name(cdp) == "📁 Бета":
            break
        _click(cdp, *_center(cdp, ".quiz-skip"))
    assert _name(cdp) == "📁 Бета"
    # «Свойства» открывают окно в браузере; Esc закрывает его, а не опрос
    _click(cdp, *_center(cdp, ".quiz-props"))
    _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.props')", "окно свойств открыто")
    assert cdp.eval("document.querySelector('.props-type').textContent") == "Папка"
    _key(cdp, "Escape")
    _w(cdp, "!document.querySelector('.modal-backdrop')", "окно свойств закрыто")
    assert cdp.eval("!!document.querySelector('.quiz.open')") and _name(cdp) == "📁 Бета"
    _click(cdp, *_center(cdp, ".quiz-reveal"))
    _w(cdp, "!document.getElementById('sidebar').classList.contains('collapsed')", "панель раскрыта")
    _w(cdp, "document.querySelector('.vl-row.reveal .row-name') && document.querySelector('.vl-row.reveal .row-name').textContent === 'Бета'", "Бета подсвечена")
    assert not cdp.errors, cdp.errors


# ---------- цепочки тегов и «Разобрать папку» ----------
@pytest.fixture(scope="module")
def chain_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("quizchain")
    src = tmp / "источник"
    for rel in ("1.txt", "2.txt", "3.txt", "Б-папка/к1.txt", "Б-папка/к2.txt", "Я.txt"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    (src / "Пустая").mkdir()
    conn = db.connect(str(tmp / "state.db"))
    st = State(conn)
    st.set_settings(sources=[str(src)])
    lic = st.create_group("Лицензии", None, 0, 0)["id"]
    edius = st.create_group("Эдиус", lic, 0, 0)["id"]
    soft = st.create_group("Софт", None, 800, 0)["id"]
    premiere = st.create_group("Премьер", lic, 0, 0)["id"]  # без тега
    t_lic = st.create_tag("Лицензии")["id"]
    t_ed = st.create_tag("Эдиус")["id"]
    st.attach_tag(t_lic, "group", [lic])
    st.attach_tag(t_ed, "group", [edius, soft])  # у «Эдиус» тега «Лицензии» нет
    scanner.scan(conn, [str(src)], None)
    conn.close()
    gen = _serve(str(tmp / "state.db"))
    yield next(gen), {"lic": lic, "edius": edius, "soft": soft, "premiere": premiere}
    try:
        next(gen)
    except StopIteration:
        pass


def _gid(cdp, name):
    return cdp.eval(f"window.__app.store.files().find((f) => f.name === {json.dumps(name, ensure_ascii=False)}).group_id")


def _name_is(cdp, name, what=""):
    _w(cdp, f"document.querySelector('.quiz-name') && document.querySelector('.quiz-name').textContent === {json.dumps(name, ensure_ascii=False)}", what or name)


def test_quiz_tag_chains_and_folder_breakdown(chain_env, cdp_page):
    cdp = cdp_page
    url, ids = chain_env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.unsortedVisible().length === 6 && !!document.querySelector('.vl-row')", 150)
    _open(cdp)
    _name_is(cdp, "1.txt")
    # кнопка «Разобрать папку» только у папок
    assert _q(cdp, "q.querySelector('.quiz-breakdown').hidden") is True

    # ---- одни запятые — пустой ввод; «Тег, » — это «Тег» (без мусорного тега с запятой) ----
    ntags = cdp.eval("window.__app.store.tags().length")
    _type(cdp, ",")
    _key(cdp, "Enter")
    cdp.eval("new Promise((r) => setTimeout(r, 300))")
    assert cdp.eval("window.__app.store.tags().length") == ntags
    assert cdp.eval("document.querySelectorAll('.quiz-list').length") == 0
    cdp.eval("document.querySelector('.quiz-input').value = ''")
    _type(cdp, "Новый, ")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.quiz-group').length > 0", "список всех групп для нового тега")
    names = cdp.eval("window.__app.store.tags().map((t) => t.name)")
    assert "Новый" in names and not any("," in n for n in names), names
    _key(cdp, "Escape")
    _w(cdp, "document.querySelectorAll('.quiz-list').length === 0", "список закрыт")
    cdp.eval("document.querySelector('.quiz-input').value = ''")
    _name_is(cdp, "1.txt")

    # ---- «Лицензии, Эдиус»: сразу в подгруппу (тег «Эдиус» есть ещё у «Софт») ----
    _type(cdp, "Лицензии, эд")
    _w(cdp, "document.querySelectorAll('.quiz-sugg-item').length === 1", "подсказка по последнему сегменту")
    assert cdp.eval("document.querySelector('.quiz-sugg-item').textContent") == "Эдиус"
    _arrow(cdp, "ArrowDown")
    _key(cdp, "Enter")
    _name_is(cdp, "2.txt", "второй файл")
    assert cdp.eval("document.querySelectorAll('.quiz-list').length") == 0
    _w(cdp, f"window.__app.store.files().find((f) => f.name === '1.txt').group_id === {ids['edius']}", "1.txt в Лицензии / Эдиус")

    # ---- нет подгруппы: подтверждение, создание группы с новым тегом ----
    _type(cdp, "лицензии, Вегас")
    _key(cdp, "Enter")
    _w(cdp, "!!document.querySelector('.modal-backdrop.open')", "окно подтверждения")
    assert cdp.eval(LAST_MODAL_TEXT) == "Создать подгруппу „Вегас“ в „Лицензии“ (с тегом Вегас)?"
    _click(cdp, *_center(cdp, ".modal-backdrop.open .modal-ok"))
    _name_is(cdp, "3.txt", "третий файл")
    vegas = cdp.eval(f"(window.__app.store.groups().find((g) => g.name === 'Вегас' && g.parent_id === {ids['lic']}) || {{}}).id")
    assert vegas
    tv = cdp.eval("(window.__app.store.tags().find((t) => t.name === 'Вегас') || {}).id")
    assert tv
    _w(cdp, f"window.__app.store.group({vegas}).tags.includes({tv})", "у новой группы тег")
    _w(cdp, f"window.__app.store.files().find((f) => f.name === '2.txt').group_id === {vegas}", "2.txt в Вегас")

    # ---- у родителя есть «Премьер» без тега: используется она, тег добавлен ----
    _type(cdp, "Лицензии, Премьер")
    _key(cdp, "Enter")
    _w(cdp, "!!document.querySelector('.modal-backdrop.open')", "окно подтверждения")
    _click(cdp, *_center(cdp, ".modal-backdrop.open .modal-ok"))
    _name_is(cdp, "📁 Б-папка", "папка")
    tp = cdp.eval("(window.__app.store.tags().find((t) => t.name === 'Премьер') || {}).id")
    assert tp
    _w(cdp, f"window.__app.store.group({ids['premiere']}).tags.includes({tp})", "тег добавлен существующей группе")
    _w(cdp, f"window.__app.store.files().find((f) => f.name === '3.txt').group_id === {ids['premiere']}", "3.txt в Премьер")
    assert cdp.eval("window.__app.store.groups().filter((g) => g.name === 'Премьер').length") == 1

    # ---- «Разобрать папку»: дети идут следующими, папка не возвращается ----
    assert _q(cdp, "q.querySelector('.quiz-breakdown').hidden") is False
    assert "Alt+R" in _q(cdp, "q.querySelector('.quiz-breakdown').textContent")
    _click(cdp, *_center(cdp, ".quiz-breakdown"))
    _name_is(cdp, "к1.txt", "первый ребёнок")
    _click(cdp, *_center(cdp, ".quiz-skip"))
    _name_is(cdp, "к2.txt", "второй ребёнок")
    _click(cdp, *_center(cdp, ".quiz-skip"))
    _name_is(cdp, "📁 Пустая", "пустая папка")
    # клавиша Alt+R; пустая папка — тост и переход дальше
    cdp.call("Input.dispatchKeyEvent", type="rawKeyDown", key="r", code="KeyR", windowsVirtualKeyCode=82, modifiers=1)
    cdp.call("Input.dispatchKeyEvent", type="keyUp", key="r", code="KeyR", windowsVirtualKeyCode=82, modifiers=1)
    _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent.includes('Папка пуста'))", "тост «Папка пуста»")
    _name_is(cdp, "Я.txt", "следующий элемент")
    assert cdp.eval("document.querySelector('.quiz-input').value") == ""
    _click(cdp, *_center(cdp, ".quiz-skip"))
    _w(cdp, "document.querySelector('.quiz-body').classList.contains('is-done')", "экран «Готово» — папки не вернулись")
    assert _gid(cdp, "Б-папка") is None and _gid(cdp, "Пустая") is None
    assert not cdp.errors, cdp.errors


@pytest.fixture
def fresh_env(tmp_path):
    _seed(str(tmp_path / "state.db"))
    gen = _serve(str(tmp_path / "state.db"), shell=FakeShell())
    yield next(gen)
    try:
        next(gen)
    except StopIteration:
        pass


def test_quiz_suggestions_not_clipped_by_scrolling_body(fresh_env, cdp_page):
    cdp = cdp_page
    url = fresh_env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.unsorted().length === 6 && !!document.querySelector('.world')", 150)
    _open(cdp)
    _type(cdp, "сч")
    _w(cdp, "document.querySelectorAll('.quiz-sugg-item').length >= 1", "автодополнение")
    r = cdp.eval("""(() => {
      const items = [...document.querySelectorAll('.quiz-sugg-item')];
      const last = items[items.length - 1];
      const b = last.getBoundingClientRect();
      const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
      const sg = document.querySelector('.quiz-sugg');
      return { inView: b.top >= 0 && b.bottom <= innerHeight && b.left >= 0 && b.right <= innerWidth,
        hitSelf: hit === last, noScroll: sg.scrollHeight <= sg.clientHeight };
    })()""")
    assert r["inView"] and r["hitSelf"] and r["noScroll"], r
    # низкое окно: тело опроса прокручивается; список fixed следует за полем при изменении размера и прокрутке
    follow = """(() => { const i = document.querySelector('.quiz-input').getBoundingClientRect();
      const s = document.querySelector('.quiz-sugg').getBoundingClientRect();
      return (Math.abs(s.top - (i.bottom + 4)) < 2 || Math.abs(s.bottom - (i.top - 4)) < 2) && Math.abs(s.left - i.left) < 2; })()"""
    cdp.call("Emulation.setDeviceMetricsOverride", width=1000, height=300, deviceScaleFactor=1, mobile=False)
    _w(cdp, "innerHeight === 300", "низкое окно")
    _w(cdp, follow, "список следует за полем после изменения размера")
    cdp.eval("document.querySelector('.quiz-body').scrollTop = 40")
    assert cdp.eval("document.querySelector('.quiz-body').scrollTop") > 0, "тело не прокручивается"
    _w(cdp, follow, "список следует за полем после прокрутки")
    # и не обрезан прокручиваемым телом: элемент списка виден и принимает клики
    assert cdp.eval("""(() => { const it = document.querySelector('.quiz-sugg-item'); const b = it.getBoundingClientRect();
      return b.top >= 0 && b.bottom <= innerHeight && document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2) === it; })()"""),         "список обрезан"
    assert not cdp.errors, cdp.errors


def test_quiz_chain_new_top_level_centered_and_parent_choice_heading(fresh_env, cdp_page):
    cdp = cdp_page
    url = fresh_env
    cdp.call("Page.navigate", url=url + "/")
    assert _wait(cdp, "!!window.__app && window.__app.store.unsorted().length === 6 && !!document.querySelector('.world')", 150)
    cdp.eval("window.__app.camera.set({ x: 5000, y: 3000, zoom: 1 })")
    _open(cdp)
    # ---- два родителя с тегом «Дубль»: список с заголовком ----
    _type(cdp, "Дубль, Вложенная")
    _key(cdp, "Enter")
    _w(cdp, "document.querySelectorAll('.quiz-group').length === 2", "выбор родителя")
    assert cdp.eval("document.querySelector('.quiz-list-head').textContent") == "Где создать „Вложенная“?"
    _key(cdp, "Escape")
    _w(cdp, "!document.querySelector('.quiz-list') && !document.querySelector('.quiz-list-head')", "список и заголовок закрыты")
    cdp.eval("document.querySelector('.quiz-input').value = ''")
    # ---- цепочка из новых тегов: группа верхнего уровня — в центре видимого полотна ----
    _type(cdp, "Космос, Ракеты")
    _key(cdp, "Enter")
    _w(cdp, "!!document.querySelector('.modal-backdrop.open')", "окно подтверждения")
    _click(cdp, *_center(cdp, ".modal-backdrop.open .modal-ok"))
    _w(cdp, "!!window.__app.store.groups().find((g) => g.name === 'Ракеты')", "цепочка создана")
    got = cdp.eval("""(() => { const g = window.__app.store.groups().find((g) => g.name === 'Космос');
      const c = window.__app.camera.screenToWorld({ x: document.getElementById('canvas').clientWidth / 2,
                                                    y: document.getElementById('canvas').clientHeight / 2 });
      return { pid: g.parent_id, x: g.x, y: g.y, cx: c.x, cy: c.y }; })()""")
    assert got["pid"] is None
    assert abs(got["x"] - got["cx"]) < 2 and abs(got["y"] - got["cy"]) < 2, got
    assert got["x"] > 4000, got
    assert not cdp.errors, cdp.errors

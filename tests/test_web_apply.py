"""Источники, назначение, «Применить»: сквозная проверка в headless Edge, настоящий сервер и НАСТОЯЩИЙ диск
во временном каталоге (tmp_path). FakeShell подменяет только выбор папки и возвращает пути из tmp_path —
папки пользователя не затрагиваются.
"""
import contextlib
import json
import ntpath
import os
import threading
import time

import pytest
import uvicorn

from make_fake_share import SRC_FILES, make
from sorter import shell as real_shell
from sorter.server import create_app
from test_web import EDGE, WEB_DIR, _click, _drag, _free_port, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_menus import FakeShell, _key, _type
from test_web_tree import _group_pt, _row_pt

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

TRASH = "!УДАЛЕНИЕ!"
UNSORTED = "Не распределённое"
# сканер читает только первый уровень источника (итерация 2): папки и файлы верхнего уровня
TOP_LEVEL = len({rel.split("/")[0] for rel, _ in SRC_FILES})


class PickShell(FakeShell):
    """pick_folder возвращает следующий путь из очереди (None — «отмена»)."""

    def __init__(self):
        super().__init__()
        self.queue = []
        self.initials = []

    def pick_folder(self, initial=None):
        self.initials.append(initial)
        return self.queue.pop(0) if self.queue else None


@contextlib.contextmanager
def run_server(db_path, shell, scanner=True):
    port = _free_port()  # порт нужен до create_app: по нему сервер проверяет Origin
    app = create_app(db_path, WEB_DIR, shell=shell, start_scanner=scanner, port=port)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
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


def _center(cdp, selector):
    return cdp.eval(f"""(() => {{
      const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    }})()""")


def _press(cdp, selector):
    _click(cdp, *_center(cdp, selector))


def _send(cdp, type_, **payload):
    return cdp.eval(f"window.__app.conn.send({json.dumps(type_)}, {json.dumps(payload)}).then(() => true)")


def _open(cdp, url):
    cdp.call("Page.navigate", url=url + "/")
    _w(cdp, "!!window.__app && window.__app.store.loaded() && !!document.querySelector('.tb-apply')", "страница загружена")


def _gid(cdp, name):
    return cdp.eval(f"window.__app.store.groups().find((g) => g.name === {json.dumps(name, ensure_ascii=False)}).id")


def _file_ids(cdp):
    """{относительный путь через '/': id}"""
    rows = cdp.eval("window.__app.store.files().map((f) => [f.rel_path, f.id])")
    return {r[0].replace(chr(92), "/"): r[1] for r in rows}


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _tree(root):
    out = []
    for d, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/"))
    return sorted(out)


def _settle(cdp):
    """Ждёт, пока фоновые сканы (их запускает каждая смена настроек) перестанут идти: 0,7 с подряд без скана."""
    calm = 0
    for _ in range(300):
        calm = calm + 1 if cdp.eval("!window.__app.store.scan().running") else 0
        if calm >= 7:
            return
        time.sleep(0.1)
    raise AssertionError("скан не завершился")


def _setup_sources(cdp, shell, src, out):
    shell.queue.append(src)
    _press(cdp, ".tb-add-source")
    _w(cdp, f"JSON.stringify(window.__app.store.settings().sources) === {json.dumps(json.dumps([src]))}", "источник добавлен")
    _w(cdp, f"window.__app.store.unsorted().length === {TOP_LEVEL} && !window.__app.store.scan().running", "скан закончен")
    shell.queue.append(out)
    _press(cdp, ".tb-pick-dest")
    _w(cdp, f"window.__app.store.settings().destination === {json.dumps(out)}", "назначение выбрано")
    _settle(cdp)
    _w(cdp, "!document.querySelector('.tb-apply').disabled", "«Применить» доступна")


@pytest.fixture
def share(tmp_path):
    info = make(str(tmp_path / "fs"))
    info["db"] = str(tmp_path / "state.db")
    return info


def _hook_overlay(cdp):
    cdp.eval("""(() => {
      window.__sawOverlay = false;
      new MutationObserver(() => { if (document.querySelector('.apply-overlay')) window.__sawOverlay = true; })
        .observe(document.body, { childList: true, subtree: true });
    })()""")


def _expand(cdp, rel):
    """Раскрыть папку дерева (tree.expand, как стрелка в панели) и дождаться её детей в клиенте."""
    fid = _file_ids(cdp)[rel]
    _send(cdp, "tree.expand", file_id=fid)
    _w(cdp, f"window.__app.store.file({fid}).loaded === true", f"раскрыта «{rel}»")
    return fid


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _placed_state(cdp):
    """[путь, имя группы] всех разложенных элементов, по порядку."""
    return cdp.eval("JSON.stringify(window.__app.store.files().filter((f) => f.group_id !== null)"
                    ".map((f) => [f.path, window.__app.store.group(f.group_id).name]).sort())")


def test_apply_end_to_end(share, cdp_page):
    """Дерево: папка целиком в группу; папка с вынутым файлом (файл первым, папка следом) — и конфликт имени папки
    в назначении (« (2)», без слияния); нераскрытая нераспределённая папка — целиком в «Не распределённое»;
    файл в пустоте — нераспределённый; ярлык. Всё проверяется НА ДИСКЕ во временном каталоге."""
    cdp = cdp_page
    src, out = share["src"], share["out"]
    # в назначении уже есть папка «Архив\Договоры»: перенос одноимённой папки получит « (2)»
    _write(os.path.join(out, "Архив", "Договоры", "старое.txt"), "old-archive")
    shell = PickShell()
    with run_server(share["db"], shell) as url:
        _open(cdp, url)
        # до выбора назначения «Применить» недоступна
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is True
        assert cdp.eval("document.querySelector('.tb-dest-path').textContent") == "не выбрано"

        # ---- источники и назначение через интерфейс ----
        shell.queue.append(None)  # отмена выбора ничего не меняет
        _press(cdp, ".tb-add-source")
        _w(cdp, "!document.querySelector('.tb-add-source').disabled", "выбор отменён")
        assert cdp.eval("window.__app.store.settings().sources.length") == 0
        _setup_sources(cdp, shell, src, out)
        assert cdp.eval("[...document.querySelectorAll('.src-chip .chip-path')].map((e) => e.textContent)") == [src]
        assert cdp.eval("document.querySelector('.tb-dest-path').textContent") == out
        # ленивый скан: виден только первый уровень, содержимое папок не читалось
        assert sorted(_file_ids(cdp)) == sorted(["Договоры", "Отчёты", "Фото", "Прочее", "Мусор", "conflict.pdf"])

        # источник внутри назначения: ошибка сервера показывается уведомлением, список не меняется
        shell.queue.append(os.path.join(out, "внутри"))
        _press(cdp, ".tb-add-source")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Источник не может находиться внутри папки назначения')", "тост об ошибке")
        assert cdp.eval("window.__app.store.settings().sources.length") == 1
        # повтор того же источника — уведомление, без запроса
        shell.queue.append(src)
        _press(cdp, ".tb-add-source")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Эта папка уже добавлена в источники')", "тост о дубле")

        # ---- индикатор скана и интервал ----
        _w(cdp, "document.querySelector('.scan-status').textContent.startsWith('Обновлено в ')", "время последнего скана")
        assert cdp.eval("document.querySelector('.scan-interval-input').value") == "10"
        cdp.eval("window.__app.store.setScan({ running: true, scanned: 12500 })")
        assert cdp.eval("document.querySelector('.scan-status').textContent.replace(/\\s/g, ' ')") == "Сканирование… 12 500"
        assert cdp.eval("document.querySelector('.tb-apply').disabled && document.querySelector('.scan-now').disabled") is True
        cdp.eval("window.__app.store.setScan({ running: false, scanned: 10 })")
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False
        cdp.eval("(() => { const i = document.querySelector('.scan-interval-input'); i.focus(); i.select(); })()")
        _type(cdp, "500")
        _key(cdp, "Enter")
        _w(cdp, "window.__app.store.settings().scan_interval_min === 120", "интервал зажат до 120")
        assert cdp.eval("document.querySelector('.scan-interval-input').value") == "120"
        cdp.eval("(() => { const i = document.querySelector('.scan-interval-input'); i.focus(); i.select(); })()")
        _type(cdp, "0")
        _key(cdp, "Enter")
        _w(cdp, "window.__app.store.settings().scan_interval_min === 1", "интервал зажат до 1")
        cdp.eval("document.activeElement.blur()")
        _settle(cdp)

        # ---- группы ----
        for name, x in (("Документы", 0), ("Отчёты", 600), ("Медиа", 1200), ("Архив", 1800)):
            _send(cdp, "group.create", parent_id=None, name=name, x=x, y=0)
        _send(cdp, "group.create", parent_id=_gid(cdp, "Документы"), name="Договоры", x=0, y=0)
        docs, contracts, reports, media, archive = (
            _gid(cdp, n) for n in ("Документы", "Договоры", "Отчёты", "Медиа", "Архив"))

        # ---- раскрыть папки: «Договоры» — стрелкой в панели, остальные — tree.expand ----
        _click(cdp, *_row_pt(cdp, "Договоры", ".row-arrow"))
        _w(cdp, "window.__app.store.files().some((f) => f.name === '2024')", "«Договоры» раскрыта стрелкой")
        _expand(cdp, "Договоры/2024")
        _expand(cdp, "Отчёты")
        _expand(cdp, "Отчёты/Q1")
        ids = _file_ids(cdp)
        assert "Фото/Лето" not in ids and "Прочее/нераспр.txt" not in ids  # нераскрытые не читались

        # ---- раскладка ----
        # папка «Фото» (нераскрытая) целиком в «Медиа» — настоящей мышью из панели
        _drag(cdp, _row_pt(cdp, "Фото"), _group_pt(cdp, media))
        _w(cdp, f"window.__app.store.file({ids['Фото']}).group_id === {media}", "«Фото» в «Медиа»")
        # из папки «Договоры» вынут один файл в подгруппу, сама папка — в «Архив» (там уже есть «Договоры»)
        _send(cdp, "files.assign", file_ids=[ids["Договоры/2024/договор №1.pdf"]], group_id=contracts)
        _send(cdp, "files.assign", file_ids=[ids["Договоры"]], group_id=archive)
        # из раскрытой «Отчёты/Q1» вынут отчёт; «Q1/дубль.txt» остаётся нераспределённым
        _send(cdp, "files.assign", file_ids=[ids["Отчёты/Q1/отчёт.docx"]], group_id=reports)
        # нераскрытая «Мусор» — в корзину целиком
        _send(cdp, "files.trash", file_ids=[ids["Мусор"]])
        # файл в пустоте полотна — остаётся нераспределённым
        _send(cdp, "files.assign", file_ids=[ids["conflict.pdf"]], group_id=None, x=-600, y=900)
        _send(cdp, "link.create", target_group_id=reports, container_group_id=docs)
        _w(cdp, f"window.__app.store.links().length === 1 && window.__app.store.file({ids['conflict.pdf']}).x === -600",
           "раскладка применена на клиенте")
        assert cdp.eval(f"window.__app.store.file({ids['conflict.pdf']}).group_id") is None
        _settle(cdp)
        before = _tree(src)
        assert len(before) == 10

        # ---- «Применить»: Enter на подтверждении = отмена (опасное действие, фокус на «Отмена») ----
        _press(cdp, ".tb-apply")
        _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "окно подтверждения")
        text = cdp.eval("document.querySelector('.modal-backdrop.open .modal-text').textContent")
        # файлы: договор №1, отчёт, Q1/дубль (нераспр.), conflict (пустота); папки: Договоры, Фото, Мусор, Прочее
        assert text == (
            f"Будет перемещено 4 файла и 4 папки, из них 1 в {TRASH}, 3 в „{UNSORTED}“; ярлыков 1; "
            "будет удалено пустых папок 2.\nУВЕРЕНЫ? Данное действие не обратимо."), text
        assert cdp.eval("document.activeElement.className") == "modal-cancel"
        assert cdp.eval("document.querySelector('.modal-ok').textContent") == "Применить"
        cdp.eval("document.activeElement.blur()")
        _key(cdp, "Enter")  # Enter при фокусе не на кнопке опасное действие не подтверждает
        cdp.eval("new Promise((r) => setTimeout(r, 300))")
        assert cdp.eval("!!document.querySelector('.modal-backdrop.open .modal.danger')") is True
        assert _tree(src) == before and not cdp.eval("!!document.querySelector('.apply-overlay')")
        cdp.eval("document.querySelector('.modal-cancel').focus()")
        _key(cdp, "Enter")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "окно закрыто по Enter")
        assert _tree(src) == before, "диск не должен меняться"
        assert sorted(os.listdir(out)) == ["Архив", "Документы"]
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False

        # ---- повторно: подтверждаем ----
        _hook_overlay(cdp)
        _press(cdp, ".tb-apply")
        _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "окно подтверждения (2)")
        _press(cdp, ".modal-backdrop.open .modal-ok")
        _w(cdp, "!!document.querySelector('.apply-report')", "отчёт")
        assert cdp.eval("window.__sawOverlay") is True, "блокирующий индикатор не показывался"
        report = cdp.eval("document.querySelector('.apply-report').innerText")
        logs = os.path.join(os.path.dirname(share["db"]), "logs")
        log_text = "".join(_read(os.path.join(logs, f)) for f in sorted(os.listdir(logs))) if os.path.isdir(logs) else ""
        assert cdp.eval("document.querySelector('.report-done').textContent") == (
            "Перемещено файлов: 4, папок: 4, ярлыков: 1, удалено папок: 2"), report + "\n" + log_text
        assert cdp.eval("!!document.querySelector('.report-table')") is False  # ошибок нет
        _press(cdp, ".apply-report .modal-ok")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")

        # ---- диск ----
        assert _tree(out) == sorted([
            "Документы/conflict.pdf",                    # лежал заранее, не тронут
            "Документы/Договоры/договор №1.pdf",         # вынутый файл ушёл первым
            "Документы/Отчёты.lnk",
            "Архив/Договоры/старое.txt",                 # существующая папка не слита
            "Архив/Договоры (2)/2024/дубль.txt",         # папка следом, с остальным, « (2)»
            "Медиа/Фото/Лето/фото 1.jpg",                # нераскрытая папка целиком
            "Отчёты/отчёт.docx",
            f"{TRASH}/Мусор/старое.tmp", f"{TRASH}/Мусор/подпапка/хлам.tmp",
            f"{UNSORTED}/Прочее/нераспр.txt", f"{UNSORTED}/Прочее/вложенная/глубоко.txt",  # нераскрытая — целиком
            f"{UNSORTED}/Отчёты/Q1/дубль.txt",           # остаток раскрытой папки — по одному
            f"{UNSORTED}/conflict.pdf",                  # файл из пустоты
        ]), log_text
        j = lambda *p: os.path.join(out, *p)  # noqa: E731
        assert _read(j("Документы", "Договоры", "договор №1.pdf")) == "dogovor"
        assert _read(j("Архив", "Договоры", "старое.txt")) == "old-archive"
        assert sorted(os.listdir(j("Архив", "Договоры"))) == ["старое.txt"]
        assert _read(j("Архив", "Договоры (2)", "2024", "дубль.txt")) == "dup-dogovory"
        assert _read(j("Медиа", "Фото", "Лето", "фото 1.jpg")) == "foto1"
        assert _read(j("Отчёты", "отчёт.docx")) == "otchet"
        assert _read(j(UNSORTED, "Отчёты", "Q1", "дубль.txt")) == "dup-otchety"
        assert _read(j(UNSORTED, "Прочее", "вложенная", "глубоко.txt")) == "unsorted-deep"
        assert _read(j(UNSORTED, "conflict.pdf")) == "from-source"
        assert _read(j("Документы", "conflict.pdf")) == "already-at-destination"
        assert _read(j(TRASH, "Мусор", "подпапка", "хлам.tmp")) == "trash2"
        lnk = j("Документы", "Отчёты.lnk")
        assert ntpath.normcase(ntpath.normpath(real_shell.read_shortcut(lnk))) == ntpath.normcase(ntpath.normpath(j("Отчёты")))
        # опустевшие «Отчёты\Q1» и «Отчёты» удалены, корень источника на месте и пуст
        assert os.path.isdir(src) and os.listdir(src) == []

        # клиент обновился снимком: пути разложенных элементов (и потомков папок) теперь в назначении
        placed = "window.__app.store.files().filter((f) => f.group_id !== null)"
        _w(cdp, f"{placed}.length > 0 && {placed}.every((f) => f.path.startsWith({json.dumps(out)}))", "пути в назначении")
        assert cdp.eval(f"window.__app.store.file({ids['Договоры']}).path") == j("Архив", "Договоры (2)")
        assert cdp.eval(f"window.__app.store.file({ids['Договоры/2024/дубль.txt']}).path") == j("Архив", "Договоры (2)", "2024", "дубль.txt")

        # ---- повторное «Применить»: всё на месте — применять нечего, диск не меняется ----
        _settle(cdp)
        after = _tree(out)
        _press(cdp, ".tb-apply")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent.startsWith('Применять нечего'))", "нечего применять")
        assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0
        assert _tree(out) == after
        assert not cdp.errors, cdp.errors
        assert not cdp.file_url_entries(), cdp.file_url_entries()
        state_before = _placed_state(cdp)

    # ---- закрыли и открыли программу на той же БД: раскладка на месте, пути в назначении ----
    with run_server(share["db"], PickShell()) as url2:
        _open(cdp, url2)
        _settle(cdp)
        names = cdp.eval("window.__app.store.groups().map((g) => g.name).sort()")
        assert names == sorted(["Документы", "Договоры", "Отчёты", "Медиа", "Архив", TRASH]), names
        state_after = _placed_state(cdp)
        assert state_after == state_before
        by_path = dict(json.loads(state_after))
        assert by_path[j("Медиа", "Фото")] == "Медиа"
        assert by_path[j("Архив", "Договоры (2)")] == "Архив"
        assert by_path[j("Документы", "Договоры", "договор №1.pdf")] == "Договоры"
        assert by_path[j("Отчёты", "отчёт.docx")] == "Отчёты"
        assert by_path[j(TRASH, "Мусор")] == TRASH
        assert cdp.eval("window.__app.store.links().length") == 1
        assert cdp.eval("window.__app.store.settings().destination") == out
        assert cdp.eval("[...document.querySelectorAll('.src-chip .chip-path')].map((e) => e.textContent)") == [src]
        assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0  # прерванного применения нет
        # и после перезапуска применять нечего; ярлык не дублируется
        _press(cdp, ".tb-apply")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent.startsWith('Применять нечего'))", "нечего применять (2)")
        assert _tree(out) == after
        assert sorted(f for f in os.listdir(j("Документы")) if f.endswith(".lnk")) == ["Отчёты.lnk"]
        assert not cdp.errors, cdp.errors
        assert not cdp.file_url_entries(), cdp.file_url_entries()


def test_apply_report_shows_failures(share, cdp_page):
    """Файл в раскрытой папке занят другим процессом: операция failed с причиной, остальные выполняются,
    отчёт показывает таблицу; занятый файл и его папки остаются в источнике."""
    cdp = cdp_page
    src, out = share["src"], share["out"]
    shell = PickShell()
    with run_server(share["db"], shell) as url:
        _open(cdp, url)
        _setup_sources(cdp, shell, src, out)
        for rel in ("Договоры", "Договоры/2024", "Отчёты", "Отчёты/Q1"):
            _expand(cdp, rel)
        ids = _file_ids(cdp)
        _send(cdp, "group.create", parent_id=None, name="Группа", x=0, y=0)
        gid = _gid(cdp, "Группа")
        _send(cdp, "files.assign", file_ids=[ids["Договоры/2024/договор №1.pdf"], ids["Отчёты/Q1/отчёт.docx"]], group_id=gid)
        _settle(cdp)
        locked = os.path.join(src, "Договоры", "2024", "договор №1.pdf")
        with open(locked, "rb"):  # Python открывает без FILE_SHARE_DELETE — переименование невозможно
            _press(cdp, ".tb-apply")
            _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "подтверждение")
            _press(cdp, ".modal-backdrop.open .modal-ok")
            _w(cdp, "!!document.querySelector('.apply-report')", "отчёт")
        # файлы: отчёт, Q1/дубль, 2024/дубль (нераспр.), conflict; папки целиком: Фото, Прочее, Мусор
        assert cdp.eval("document.querySelector('.report-done').textContent").startswith(
            "Перемещено файлов: 4, папок: 3, ярлыков: 0"), cdp.eval("document.querySelector('.apply-report').innerText")
        assert cdp.eval("document.querySelector('.report-failed').textContent") == "Не выполнено: 1"
        assert cdp.eval("[...document.querySelectorAll('.report-table th')].map((t) => t.textContent)") == ["Откуда", "Куда", "Причина"]
        row = cdp.eval("[...document.querySelectorAll('.report-table tbody tr')].map((r) => [...r.children].map((c) => c.textContent))")
        assert len(row) == 1 and row[0][0] == locked and row[0][1] == os.path.join(out, "Группа", "договор №1.pdf") and row[0][2], row
        assert cdp.eval("getComputedStyle(document.querySelector('.report-table')).overflowY") == "auto"
        _press(cdp, ".apply-report .modal-ok")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")
        assert _tree(src) == ["Договоры/2024/договор №1.pdf"]  # занятый файл и его папки остались
        assert os.path.exists(os.path.join(out, "Группа", "отчёт.docx"))  # остальное выполнено
        assert os.path.exists(os.path.join(out, UNSORTED, "Прочее", "вложенная", "глубоко.txt"))
        assert not cdp.errors, cdp.errors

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

from make_fake_share import make
from sorter import applier, db, shell as real_shell
from sorter.planner import Op, Plan
from sorter.server import create_app
from test_web import EDGE, WEB_DIR, _click, _free_port, _wait, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_menus import FakeShell, _key, _type

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

TRASH = "!УДАЛЕНИЕ!"
UNSORTED = "Не распределённое"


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
    app = create_app(db_path, WEB_DIR, shell=shell, start_scanner=scanner)
    port = _free_port()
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
    _w(cdp, "window.__app.store.unsorted().length === 10 && !window.__app.store.scan().running", "скан закончен")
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


def test_apply_end_to_end(share, cdp_page):
    cdp = cdp_page
    src, out = share["src"], share["out"]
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

        # источник внутри назначения: ошибка сервера показывается уведомлением, список не меняется
        shell.queue.append(os.path.join(out, "внутри"))
        _press(cdp, ".tb-add-source")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Источник не может находиться внутри папки назначения')", "тост об ошибке")
        assert cdp.eval("window.__app.store.settings().sources.length") == 1
        # повтор того же источника — уведомление, без запроса
        shell.queue.append(src)
        _press(cdp, ".tb-add-source")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'Эта папка уже добавлена в источники')", "тост о дубле")

        # ---- индикатор скана ----
        _w(cdp, "document.querySelector('.scan-status').textContent.startsWith('Обновлено в ')", "время последнего скана")
        assert cdp.eval("document.querySelector('.scan-interval-input').value") == "10"
        cdp.eval("window.__app.store.setScan({ running: true, scanned: 12500 })")
        assert cdp.eval("document.querySelector('.scan-status').textContent.replace(/\\s/g, ' ')") == "Сканирование… 12 500"
        assert cdp.eval("document.querySelector('.tb-apply').disabled && document.querySelector('.scan-now').disabled") is True
        cdp.eval("window.__app.store.setScan({ running: false, scanned: 10 })")
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False
        # интервал: 500 -> 120 (зажим), мусор откатывается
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

        # ---- раскладка: группы, файлы, корзина, ярлык ----
        for name, parent in (("Документы", None), ("Отчёты", None), ("Фото", None)):
            _send(cdp, "group.create", parent_id=parent, name=name, x=0 if name == "Документы" else 900, y=0)
        _send(cdp, "group.create", parent_id=_gid(cdp, "Документы"), name="Договоры", x=0, y=0)
        ids = _file_ids(cdp)
        assert len(ids) == 10
        docs, contracts, reports, photos = (_gid(cdp, n) for n in ("Документы", "Договоры", "Отчёты", "Фото"))
        _send(cdp, "files.assign", file_ids=[ids["Договоры/2024/договор №1.pdf"]], group_id=contracts)
        _send(cdp, "files.assign", file_ids=[ids["Договоры/2024/дубль.txt"], ids["Отчёты/Q1/дубль.txt"], ids["conflict.pdf"]], group_id=docs)
        _send(cdp, "files.assign", file_ids=[ids["Отчёты/Q1/отчёт.docx"]], group_id=reports)
        _send(cdp, "files.assign", file_ids=[ids["Фото/Лето/фото 1.jpg"]], group_id=photos)
        _send(cdp, "files.trash", file_ids=[ids["Мусор/старое.tmp"], ids["Мусор/подпапка/хлам.tmp"]])
        _send(cdp, "link.create", target_group_id=reports, container_group_id=docs)
        _w(cdp, "window.__app.store.links().length === 1 && window.__app.store.unsorted().length === 2", "раскладка применена на клиенте")
        _settle(cdp)
        before = _tree(src)
        assert len(before) == 10

        # ---- «Применить»: Enter на подтверждении = отмена (опасное действие, фокус на «Отмена») ----
        _press(cdp, ".tb-apply")
        _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "окно подтверждения")
        text = cdp.eval("document.querySelector('.modal-backdrop.open .modal-text').textContent")
        assert text == (
            f"Будет перемещено 10 файлов, из них 2 в {TRASH}, 2 в „{UNSORTED}“; ярлыков 1; "
            "будет удалено пустых папок 10.\nУВЕРЕНЫ? Данное действие не обратимо."), text
        assert cdp.eval("document.activeElement.className") == "modal-cancel"
        assert cdp.eval("document.querySelector('.modal-ok').textContent") == "Применить"
        _key(cdp, "Enter")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "окно закрыто по Enter")
        assert _tree(src) == before, "диск не должен меняться"
        assert sorted(os.listdir(out)) == ["Документы"]  # только заранее лежавший conflict.pdf
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False  # снова доступна
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False

        # ---- повторно: подтверждаем ----
        _hook_overlay(cdp)
        _press(cdp, ".tb-apply")
        _w(cdp, "!!document.querySelector('.modal-backdrop.open .modal.danger')", "окно подтверждения (2)")
        _press(cdp, ".modal-backdrop.open .modal-ok")
        _w(cdp, "!!document.querySelector('.apply-report')", "отчёт")
        assert cdp.eval("window.__sawOverlay") is True, "блокирующий индикатор не показывался"
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False
        report = cdp.eval("document.querySelector('.apply-report').innerText")
        logs = os.path.join(os.path.dirname(share["db"]), "logs")
        log_text = "".join(_read(os.path.join(logs, f)) for f in sorted(os.listdir(logs))) if os.path.isdir(logs) else ""
        assert cdp.eval("document.querySelector('.report-done').textContent") == "Выполнено: 21", report + "\n" + log_text
        assert cdp.eval("document.querySelector('.report-dirs').textContent") == "Удалено пустых папок: 10"
        assert cdp.eval("!!document.querySelector('.report-table')") is False  # ошибок нет
        _press(cdp, ".apply-report .modal-ok")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")

        # ---- диск ----
        assert _tree(out) == sorted([
            "Документы/Договоры/договор №1.pdf",
            "Документы/дубль.txt", "Документы/дубль (2).txt",
            "Документы/conflict.pdf", "Документы/conflict (2).pdf",
            "Документы/Отчёты.lnk",
            "Отчёты/отчёт.docx",
            "Фото/фото 1.jpg",
            f"{TRASH}/Мусор/старое.tmp", f"{TRASH}/Мусор/подпапка/хлам.tmp",
            f"{UNSORTED}/Прочее/нераспр.txt", f"{UNSORTED}/Прочее/вложенная/глубоко.txt",
        ])
        j = lambda *p: os.path.join(out, *p)  # noqa: E731
        assert _read(j("Документы", "Договоры", "договор №1.pdf")) == "dogovor"
        assert {_read(j("Документы", "дубль.txt")), _read(j("Документы", "дубль (2).txt"))} == {"dup-dogovory", "dup-otchety"}
        assert _read(j("Документы", "conflict.pdf")) == "already-at-destination"  # не перезаписан
        assert _read(j("Документы", "conflict (2).pdf")) == "from-source"
        assert _read(j("Отчёты", "отчёт.docx")) == "otchet"
        assert _read(j(TRASH, "Мусор", "подпапка", "хлам.tmp")) == "trash2"
        assert _read(j(UNSORTED, "Прочее", "вложенная", "глубоко.txt")) == "unsorted-deep"
        lnk = j("Документы", "Отчёты.lnk")
        assert ntpath.normcase(ntpath.normpath(real_shell.read_shortcut(lnk))) == ntpath.normcase(ntpath.normpath(j("Отчёты")))
        # пустые исходные папки удалены, корень источника на месте
        assert os.path.isdir(src) and os.listdir(src) == []

        # клиент обновился снимком: пути файлов теперь в назначении
        _w(cdp, f"window.__app.store.files().every((f) => f.path.startsWith({json.dumps(out)}))", "пути в назначении")
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False
        assert not cdp.errors, cdp.errors

    # ---- закрыли и открыли программу: раскладка на месте ----
    with run_server(share["db"], PickShell()) as url2:
        _open(cdp, url2)
        _w(cdp, "window.__app.store.files().length === 10", "файлы на месте")
        _w(cdp, "!window.__app.store.scan().running", "скан закончен")
        names = cdp.eval("window.__app.store.groups().map((g) => g.name).sort()")
        assert names == sorted(["Документы", "Договоры", "Отчёты", "Фото", TRASH]), names
        by_name = cdp.eval("Object.fromEntries(window.__app.store.files().map((f) => [f.name, window.__app.store.group(f.group_id) ? window.__app.store.group(f.group_id).name : null]))")
        assert by_name["договор №1.pdf"] == "Договоры"
        assert by_name["отчёт.docx"] == "Отчёты"
        assert by_name["фото 1.jpg"] == "Фото"
        assert by_name["старое.tmp"] == TRASH and by_name["хлам.tmp"] == TRASH
        assert by_name["нераспр.txt"] is None and by_name["глубоко.txt"] is None
        assert cdp.eval("window.__app.store.links().length") == 1
        assert cdp.eval("window.__app.store.unsorted().length") == 2
        assert cdp.eval("window.__app.store.files().every((f) => f.path.startsWith(" + json.dumps(out) + "))") is True
        assert cdp.eval("window.__app.store.settings().destination") == out
        assert cdp.eval("[...document.querySelectorAll('.src-chip .chip-path')].map((e) => e.textContent)") == [src]
        assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0  # прерванного применения нет
        _settle(cdp)
        # без ярлыка применять больше нечего (ярлык планировщик создал бы заново с суффиксом): уведомление, диалога нет
        _send(cdp, "link.delete", id=cdp.eval("window.__app.store.links()[0].id"))
        _w(cdp, "window.__app.store.links().length === 0", "ярлык удалён")
        _press(cdp, ".tb-apply")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent.startsWith('Применять нечего'))", "нечего применять")
        assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0
        assert not cdp.errors, cdp.errors


def test_apply_report_shows_failures(share, cdp_page):
    """Файл занят другим процессом: операция failed с причиной, остальные выполняются, отчёт показывает таблицу."""
    cdp = cdp_page
    src, out = share["src"], share["out"]
    shell = PickShell()
    with run_server(share["db"], shell) as url:
        _open(cdp, url)
        _setup_sources(cdp, shell, src, out)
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
        assert cdp.eval("document.querySelector('.report-done').textContent").startswith("Выполнено: ")
        assert cdp.eval("document.querySelector('.report-failed').textContent") == "Не выполнено: 1"
        assert cdp.eval("[...document.querySelectorAll('.report-table th')].map((t) => t.textContent)") == ["Откуда", "Куда", "Причина"]
        row = cdp.eval("[...document.querySelectorAll('.report-table tbody tr')].map((r) => [...r.children].map((c) => c.textContent))")
        assert len(row) == 1 and row[0][0] == locked and row[0][1].startswith(out) and row[0][2], row
        assert cdp.eval("getComputedStyle(document.querySelector('.report-table')).overflowY") == "auto"
        _press(cdp, ".apply-report .modal-ok")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")
        assert os.path.exists(locked)  # занятый файл остался на месте
        assert os.path.exists(os.path.join(out, "Группа", "отчёт.docx"))  # остальное выполнено
        assert not cdp.errors, cdp.errors


def test_resume_prompt_after_crash(tmp_path, cdp_page):
    cdp = cdp_page
    d1, d2 = tmp_path / "пустая1", tmp_path / "пустая2"
    d1.mkdir()
    d2.mkdir()
    db_path = str(tmp_path / "state.db")
    conn = db.connect(db_path)
    applier.start_run(conn, Plan(ops=[Op("rmdir", None, str(d1)), Op("rmdir", None, str(d2))], summary={}))
    conn.close()  # «сбой»: журнал записан, ничего не выполнено
    with run_server(db_path, PickShell(), scanner=False) as url:
        _open(cdp, url)
        _w(cdp, "!!document.querySelector('.modal-backdrop.open')", "вопрос о возобновлении")
        assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-text').textContent") == (
            "Предыдущее применение прервано, осталось 2 операции. Продолжить?")
        _press(cdp, ".modal-backdrop.open .modal-cancel")  # отказ: ничего не происходит
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "окно закрыто")
        assert d1.exists() and d2.exists()
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False
        # при следующем открытии предложат снова
        _open(cdp, url)
        _w(cdp, "!!document.querySelector('.modal-backdrop.open')", "вопрос предложен снова")
        _hook_overlay(cdp)
        _press(cdp, ".modal-backdrop.open .modal-ok")
        _w(cdp, "!!document.querySelector('.apply-report')", "отчёт о возобновлении")
        assert cdp.eval("document.querySelector('.report-done').textContent") == "Выполнено: 2"
        assert not d1.exists() and not d2.exists()
        _press(cdp, ".apply-report .modal-ok")
        assert not cdp.errors, cdp.errors

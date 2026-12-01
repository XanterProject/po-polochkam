"""Безопасность необратимого шага: токен плана, сбой применения, прерванный запуск (E2E, headless Edge, реальный диск в tmp_path)."""
import os

import pytest

from sorter import applier, db
from sorter.planner import Op, Plan
from test_web import EDGE, _click, cdp_page  # noqa: F401  (cdp_page — фикстура)
from test_web_apply import PickShell, _hook_overlay, _open, _press, _send, _setup_sources, _settle, _tree, _w, run_server, share  # noqa: F401

pytestmark = pytest.mark.skipif(not os.path.exists(EDGE), reason="Edge не найден")

MODAL = ".modal-backdrop.open"


def _confirm_text(cdp):
    return cdp.eval(f"[...document.querySelectorAll('{MODAL} .modal-text')].pop().textContent")


def test_plan_change_between_preview_and_run(share, cdp_page):
    """Пока окно подтверждения открыто, состояние изменилось: запуск отклонён, диск не тронут, подтверждение показано заново."""
    cdp = cdp_page
    src, out = share["src"], share["out"]
    shell = PickShell()
    with run_server(share["db"], shell) as url:
        _open(cdp, url)
        _setup_sources(cdp, shell, src, out)
        before = _tree(src)
        _press(cdp, ".tb-apply")
        _w(cdp, f"!!document.querySelector('{MODAL} .modal.danger')", "первое подтверждение")
        assert "из них 0 в !УДАЛЕНИЕ!" in _confirm_text(cdp)
        # «другая вкладка» отправляет в корзину один файл
        fid = cdp.eval("window.__app.store.files()[0].id")
        _send(cdp, "files.trash", file_ids=[fid])
        _press(cdp, f"{MODAL} .modal-ok")
        _w(cdp, "[...document.querySelectorAll('.toast')].some((t) => t.textContent === 'План изменился — проверьте ещё раз')", "сообщение об изменении плана")
        # предпросмотр повторён автоматически: новое подтверждение с новыми числами
        _w(cdp, f"!!document.querySelector('{MODAL} .modal.danger') && [...document.querySelectorAll('{MODAL} .modal-text')].pop().textContent.includes('из них 1 в !УДАЛЕНИЕ!')", "новое подтверждение")
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False
        assert _tree(src) == before and sorted(os.listdir(out)) == ["Документы"]  # диск не тронут
        _press(cdp, f"{MODAL} .modal-cancel")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "закрыто")
        assert _tree(src) == before
        assert not cdp.errors, cdp.errors


def test_apply_failure_ends_overlay_and_shows_error(share, cdp_page, monkeypatch):
    cdp = cdp_page
    src, out = share["src"], share["out"]
    shell = PickShell()

    def boom(*a, **k):
        raise RuntimeError("сбой диска")

    with run_server(share["db"], shell) as url:
        _open(cdp, url)
        _setup_sources(cdp, shell, src, out)
        before = _tree(src)
        monkeypatch.setattr(applier, "execute", boom)
        _hook_overlay(cdp)
        _press(cdp, ".tb-apply")
        _w(cdp, f"!!document.querySelector('{MODAL} .modal.danger')", "подтверждение")
        _press(cdp, f"{MODAL} .modal-ok")
        _w(cdp, "!!document.querySelector('.apply-report .report-error')", "отчёт с ошибкой")
        assert cdp.eval("window.__sawOverlay") is True
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False  # индикатор снят
        assert cdp.eval("document.querySelector('.report-error').textContent") == "Ошибка применения: сбой диска"
        _press(cdp, ".apply-report .modal-ok")
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "отчёт закрыт")
        assert _tree(src) == before
        _settle(cdp)
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is False  # сервер не завис в «применяется»
        assert not cdp.errors, cdp.errors


def _pending_db(tmp_path):
    d1, d2 = tmp_path / "пустая1", tmp_path / "пустая2"
    d1.mkdir()
    d2.mkdir()
    db_path = str(tmp_path / "state.db")
    conn = db.connect(db_path)
    applier.start_run(conn, Plan(ops=[Op("rmdir", None, str(d1)), Op("rmdir", None, str(d2))], summary={}))
    conn.close()  # «сбой»: журнал записан, ничего не выполнено
    return db_path, d1, d2


def _pending(db_path):
    conn = db.connect(db_path)
    try:
        return applier.pending_run(conn)
    finally:
        conn.close()


RESUME = "Предыдущее применение прервано, осталось 2 операции. Продолжить?"
ABANDON = "Прерванное применение будет отменено. Уже перенесённые файлы останутся на новых местах."


def test_resume_prompt_after_crash(tmp_path, cdp_page):
    cdp = cdp_page
    db_path, d1, d2 = _pending_db(tmp_path)
    with run_server(db_path, PickShell(), scanner=False) as url:
        _open(cdp, url)
        _w(cdp, f"!!document.querySelector('{MODAL}')", "вопрос о возобновлении")
        assert _confirm_text(cdp) == RESUME
        _press(cdp, f"{MODAL} .modal-cancel")
        # отказ -> второе (опасное) подтверждение
        _w(cdp, f"!!document.querySelector('{MODAL} .modal.danger')", "подтверждение отмены")
        assert _confirm_text(cdp) == ABANDON
        _press(cdp, f"{MODAL} .modal-cancel")  # «Назад»: ничего не происходит
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "окно закрыто")
        assert d1.exists() and d2.exists() and _pending(db_path) is not None
        assert cdp.eval("!!document.querySelector('.apply-overlay')") is False
        # «Применить» заблокирована с подсказкой, пока прерванный запуск не продолжен и не отменён
        assert cdp.eval("document.querySelector('.tb-apply').disabled") is True
        assert cdp.eval("document.querySelector('.tb-apply').title") == "Сначала продолжите или отмените прерванное применение"
        # при следующем открытии предложат снова
        _open(cdp, url)
        _w(cdp, f"!!document.querySelector('{MODAL}')", "вопрос предложен снова")
        _hook_overlay(cdp)
        _press(cdp, f"{MODAL} .modal-ok")
        _w(cdp, "!!document.querySelector('.apply-report')", "отчёт о возобновлении")
        assert cdp.eval("window.__sawOverlay") is True
        assert cdp.eval("document.querySelector('.report-done').textContent") == "Перемещено файлов: 0, папок: 0, ярлыков: 0, удалено папок: 2"
        assert not d1.exists() and not d2.exists() and _pending(db_path) is None
        _press(cdp, ".apply-report .modal-ok")
        assert not cdp.errors, cdp.errors


def test_abandon_pending_run(tmp_path, cdp_page):
    cdp = cdp_page
    db_path, d1, d2 = _pending_db(tmp_path)
    with run_server(db_path, PickShell(), scanner=False) as url:
        _open(cdp, url)
        _w(cdp, f"!!document.querySelector('{MODAL}')", "вопрос о возобновлении")
        _press(cdp, f"{MODAL} .modal-cancel")
        _w(cdp, f"!!document.querySelector('{MODAL} .modal.danger')", "подтверждение отмены")
        assert cdp.eval("document.querySelector('.modal-backdrop.open .modal-cancel').textContent") == "Назад"
        _press(cdp, f"{MODAL} .modal-ok")  # «Отменить применение»
        _w(cdp, "document.querySelectorAll('.modal-backdrop').length === 0", "окно закрыто")
        _w(cdp, "document.querySelector('.tb-apply').title === ''", "блокировка снята")
        assert _pending(db_path) is None
        assert d1.exists() and d2.exists()  # диск не тронут
        # старый запуск больше не всплывает
        _open(cdp, url)
        cdp.eval("new Promise((r) => setTimeout(r, 500))")
        assert cdp.eval("document.querySelectorAll('.modal-backdrop').length") == 0
        assert not cdp.errors, cdp.errors

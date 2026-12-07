"""Точка входа: один экземпляр сервера на 127.0.0.1:8765, открывает браузер."""
import logging
import logging.handlers
import os
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from . import db
from .bases import BaseStore, store_lock
from .server import create_app

HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}/"


def data_root() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "FileSorter")
    os.makedirs(folder, exist_ok=True)
    return folder


def prepare_store(root: str) -> BaseStore:
    """Хранилище баз перед стартом сервера: переезд со старой раскладки, открытие
    текущей базы (миграции схемы), общие настройки программы, бэкап при запуске."""
    store = BaseStore(root)
    with store_lock(root):  # два одновременных первых запуска
        store.adopt_legacy()
        db.connect(store.db_path()).close()
        store.seed_app_settings()  # первый запуск: интервал берётся из текущей базы
        store.startup_backup()
    return store


def web_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


def running_instance() -> bool:
    """True, если на порту уже отвечает наш сервер (GET /health == «sorter»)."""
    try:
        with urllib.request.urlopen(f"{URL}health", timeout=1.5) as r:
            return r.read().decode("utf-8", "replace").strip() == "sorter"
    except Exception:  # noqa: BLE001 — порт свободен или занят чужим
        return False


READY_TIMEOUT = 20.0


def log_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "FileSorter", "logs")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "server.log")


def setup_logging() -> str:
    """Лог в файл (pythonw не имеет stdout/stderr); необработанные исключения тоже сюда."""
    path = log_path()
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if not getattr(h, "_sorter", False)]
    handler._sorter = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    def hook(exc_type, exc, tb):
        logging.getLogger("sorter").critical("Необработанное исключение", exc_info=(exc_type, exc, tb))

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    return path


def wait_ready(probe=running_instance, timeout: float = READY_TIMEOUT, clock=time.monotonic,
               sleep=time.sleep, cancelled=lambda: False, interval: float = 0.2) -> bool:
    """Ждёт, пока probe() вернёт True; False — по таймауту или если cancelled()."""
    deadline = clock() + timeout
    while True:
        if cancelled():
            return False
        if probe():
            return True
        if clock() >= deadline:
            return False
        sleep(interval)


def _message_box(text: str, title: str) -> None:
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR


def show_error(reason: str, path: str, box=None) -> None:
    (box or _message_box)(f"Сортировщик не запустился: {reason}. Подробности: {path}", "Сортировщик")


class _LastError(logging.Handler):
    """Запоминает последнее ERROR-сообщение (причина падения uvicorn)."""
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.last = ""

    def emit(self, record: logging.LogRecord) -> None:
        self.last = record.getMessage()


def main() -> int:
    if running_instance():
        webbrowser.open(URL)
        return 0
    path = setup_logging()
    log = logging.getLogger("sorter")
    failure: list[str] = []  # причина; окно показывает главный поток после server.run()
    stop = threading.Event()
    last = _LastError()
    logging.getLogger("uvicorn.error").addHandler(last)
    code = None
    try:
        store = prepare_store(data_root())
        app = create_app(store.db_path(), web_dir(), port=PORT, bases=store)
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_config=None,
                                               log_level="warning"))
        app.state.request_shutdown = lambda: setattr(server, "should_exit", True)

        def watcher() -> None:
            if wait_ready(cancelled=stop.is_set):
                webbrowser.open(URL)
            elif not stop.is_set():
                log.error("/health не ответил за %s с", READY_TIMEOUT)
                failure.append(f"сервер не ответил за {int(READY_TIMEOUT)} с")
                server.should_exit = True

        threading.Thread(target=watcher, daemon=True).start()
        server.run()
        if not server.started and not failure:
            failure.append(last.last or "сервер не стартовал")
    except SystemExit as e:
        code = e.code
        failure.append(last.last or f"Сервер не запустился (код {code})")
    except KeyboardInterrupt:
        return 0
    except BaseException as e:  # noqa: BLE001 — любая ошибка старта
        log.exception("Ошибка запуска сервера")
        failure.append(f"{type(e).__name__}: {e}")
    finally:
        stop.set()
        logging.getLogger("uvicorn.error").removeHandler(last)
    if not failure:
        return 0
    log.error("Запуск не удался: %s", failure[0])
    if running_instance():  # порт занял другой экземпляр, пока мы стартовали
        webbrowser.open(URL)
        return 0
    show_error(failure[0], path)
    return 1


if __name__ == "__main__":
    sys.exit(main())

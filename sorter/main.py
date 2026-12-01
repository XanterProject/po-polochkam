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

from .server import create_app

HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}/"


def db_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "FileSorter")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "state.db")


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


def main() -> int:
    path = setup_logging()
    if running_instance():
        webbrowser.open(URL)
        return 0
    state = {"failed": False}
    stop = threading.Event()
    try:
        app = create_app(db_path(), web_dir(), port=PORT)
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_config=None,
                                               log_level="warning"))
        app.state.request_shutdown = lambda: setattr(server, "should_exit", True)

        def watcher() -> None:
            if wait_ready(cancelled=stop.is_set):
                webbrowser.open(URL)
            elif not stop.is_set():
                state["failed"] = True
                logging.getLogger("sorter").error("/health не ответил за %s с", READY_TIMEOUT)
                server.should_exit = True
                show_error(f"сервер не ответил за {int(READY_TIMEOUT)} с", path)

        threading.Thread(target=watcher, daemon=True).start()
        server.run()
        stop.set()
        if not server.started and not state["failed"]:
            # uvicorn при ошибке привязки порта пишет в лог и выходит без исключения
            logging.getLogger("sorter").error("Сервер не стартовал (порт %s занят?)", PORT)
            show_error(f"не удалось занять порт {PORT} (возможно, он занят другой программой)", path)
            return 1
    except BaseException as e:  # noqa: BLE001 — любая ошибка старта
        stop.set()
        if isinstance(e, KeyboardInterrupt):
            return 0
        logging.getLogger("sorter").exception("Ошибка запуска сервера")
        reason = (f"не удалось занять порт {PORT}: {e}" if isinstance(e, OSError)
                  else f"{type(e).__name__}: {e}" if not isinstance(e, SystemExit)
                  else f"не удалось занять порт {PORT} (возможно, он занят другой программой)")
        show_error(reason, path)
        return 1
    return 1 if state["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

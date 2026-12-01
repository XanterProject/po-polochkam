"""Точка входа: один экземпляр сервера на 127.0.0.1:8765, открывает браузер."""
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


def _open_when_ready() -> None:
    for _ in range(100):
        if running_instance():
            webbrowser.open(URL)
            return
        time.sleep(0.2)


def main() -> int:
    if running_instance():
        webbrowser.open(URL)
        return 0
    app = create_app(db_path(), web_dir(), port=PORT)
    threading.Thread(target=_open_when_ready, daemon=True).start()
    try:
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
        app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
        server.run()
    except SystemExit:
        raise
    except OSError as e:
        print(f"Не удалось запустить сервер на порту {PORT}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

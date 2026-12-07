"""Кольцевой буфер ошибок для панели «Отладка»."""
from __future__ import annotations

import collections
import datetime
import logging
import threading


class ErrorLog:
    def __init__(self, maxlen: int = 200):
        self._items: collections.deque = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, source: str, message: str, path: str | None = None) -> None:
        item = {"at": datetime.datetime.now().isoformat(timespec="seconds"),
                "source": source, "message": message, "path": path}
        with self._lock:
            for old in self._items:  # повтор: не плодим дубли, а поднимаем наверх
                if (old["source"], old["message"], old["path"]) == (source, message, path):
                    self._items.remove(old)
                    break
            self._items.append(item)

    def items(self) -> list[dict]:
        with self._lock:
            return list(reversed(self._items))

    def handler(self) -> logging.Handler:
        return _Handler(self)


class _Handler(logging.Handler):
    def __init__(self, errors: ErrorLog):
        super().__init__(level=logging.ERROR)
        self._errors = errors

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                e = record.exc_info[1]
                msg += f": {type(e).__name__}: {e}"
            self._errors.add("сервер", msg)
        except Exception:  # noqa: BLE001 — логирование не должно ронять вызывающего
            self.handleError(record)

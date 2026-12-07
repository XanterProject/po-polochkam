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
            self._errors.add("сервер", record.getMessage())
        except Exception:  # noqa: BLE001 — логирование не должно ронять вызывающего
            self.handleError(record)

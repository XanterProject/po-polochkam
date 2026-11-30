"""Обход источников, сверка с БД, перепривязка переименованных файлов."""
import logging
import ntpath
import os
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger(__name__)

UNSORTED = "Не распределённое"
PROGRESS_STEP = 500


@dataclass
class ScanResult:
    added: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    relinked: list[int] = field(default_factory=list)
    updated: list[int] = field(default_factory=list)


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _is_under(path_key: str, dir_key: str) -> bool:
    return path_key == dir_key or path_key.startswith(dir_key.rstrip("\\/") + os.sep)


class _Walker:
    def __init__(self, progress: Callable[[int], None]):
        self.progress = progress
        self.count = 0
        self.failed_dirs: list[str] = []  # ключи папок, которые не удалось прочитать

    def walk(self, root: str, skip_dir: Callable[[str], bool] = lambda p: False):
        """Генерирует (path, size, mtime_ns) всех файлов под root."""
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError as e:
                gone = isinstance(e, (FileNotFoundError, NotADirectoryError))
                if gone and d != root:
                    # папку удалили/переименовали — обычная сверка (пропажа/перепривязка)
                    log.info("Папка исчезла %s", d)
                    continue
                # недоступна (права, сеть) или пропал весь корень (возможно,
                # не примонтирована шара) — записи под ней не трогаем
                log.warning("Не удалось прочитать папку %s: %s", d, e)
                self.failed_dirs.append(_key(d))
                continue
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not skip_dir(e.path):
                            stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError as err:
                    log.warning("Не удалось получить сведения %s: %s", e.path, err)
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                self.count += 1
                if self.count % PROGRESS_STEP == 0:
                    self.progress(self.count)
                yield e.path, st.st_size, st.st_mtime_ns


def _split(path: str):
    name = ntpath.basename(path)
    return name, ntpath.splitext(name)[1].lstrip(".").lower()


def scan(conn, sources: list[str], destination: str | None,
         progress: Callable[[int], None] = lambda n: None) -> ScanResult:
    w = _Walker(progress)
    dest_key = _key(destination) if destination else None
    unsorted_root = ntpath.join(destination, UNSORTED) if destination else None
    unsorted_key = _key(unsorted_root) if unsorted_root else None

    found = {}       # key -> (path, size, mtime_ns): все встреченные файлы
    candidates = {}  # key -> (path, root, size, mtime_ns): файлы из корней поиска новых

    def skip_dest(p):
        return dest_key is not None and _key(p) == dest_key

    for src in sources:
        if skip_dest(src):
            continue  # источник совпадает с назначением: только через «Не распределённое»
        for path, size, mtime in w.walk(src, skip_dest):
            k = _key(path)
            found.setdefault(k, (path, size, mtime))
            candidates.setdefault(k, (path, src, size, mtime))

    if destination:
        # назначение обходим целиком (проверка существования); файлы в
        # «Не распределённое» — ещё и корень для новых файлов
        for path, size, mtime in w.walk(destination):
            k = _key(path)
            found.setdefault(k, (path, size, mtime))
            if _is_under(k, unsorted_key):
                candidates.setdefault(k, (path, unsorted_root, size, mtime))

    result = ScanResult()
    with conn:  # одна транзакция: при ошибке откат, БД не меняется
        known = {_key(r["path"]): r for r in conn.execute("SELECT * FROM files")}

        missing = []
        for k, row in known.items():
            if k in found:
                _, size, mtime = found[k]
                if row["size"] != size or row["mtime_ns"] != mtime:
                    conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?",
                                 (size, mtime, row["id"]))
                    result.updated.append(row["id"])
            elif not any(_is_under(k, fd) for fd in w.failed_dirs):
                # папка не читалась (сеть недоступна) — запись не трогаем
                missing.append(row)

        new = {k: v for k, v in candidates.items() if k not in known}

        by_sig_new, by_sig_missing = {}, {}
        for k, v in new.items():
            by_sig_new.setdefault((v[2], v[3]), []).append(v)
        for row in missing:
            by_sig_missing.setdefault((row["size"], row["mtime_ns"]), []).append(row)

        relinked_ids, used_new = set(), set()
        for sig, rows in by_sig_missing.items():
            cand = by_sig_new.get(sig, [])
            if len(rows) == 1 and len(cand) == 1:
                path, root, _, _ = cand[0]
                name, ext = _split(path)
                conn.execute(
                    "UPDATE files SET path=?, source_root=?, rel_path=?, name=?, ext=? WHERE id=?",
                    (path, root, ntpath.relpath(path, root), name, ext, rows[0]["id"]))
                result.relinked.append(rows[0]["id"])
                relinked_ids.add(rows[0]["id"])
                used_new.add(_key(path))

        for row in missing:
            if row["id"] not in relinked_ids:
                conn.execute("DELETE FROM files WHERE id=?", (row["id"],))  # file_tags — CASCADE
                result.removed.append(row["id"])

        for k, (path, root, size, mtime) in new.items():
            if k in used_new:
                continue
            name, ext = _split(path)
            cur = conn.execute(
                "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns)"
                " VALUES (?,?,?,?,?,?,?)",
                (path, root, ntpath.relpath(path, root), name, ext, size, mtime))
            result.added.append(cur.lastrowid)

        return result

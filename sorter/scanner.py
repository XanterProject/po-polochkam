"""Обход источников, сверка с БД, перепривязка переименованных файлов.

Безопасность данных: запись о файле удаляется (вместе с группой и тегами) только
если его отсутствие ПОДТВЕРЖДЕНО — папка, где он лежал, прочитана в этом скане
(или, для путей вне обходимых корней, доступна), а не просто «не встретился».
"""
import logging
import ntpath
import os
from dataclasses import dataclass, field
from typing import Callable

from .applier import _long

log = logging.getLogger(__name__)

UNSORTED = "Не распределённое"
PROGRESS_STEP = 500

# Сетевые ошибки Windows, которые Python превращает в FileNotFoundError и т.п.:
# 53 сетевой путь не найден, 67 имя сети не найдено, 206 слишком длинное имя,
# 64 сетевое имя больше недоступно, 1231 сеть недоступна, 59 непредвиденная ошибка сети.
NETWORK_WINERRORS = frozenset({53, 67, 206, 64, 1231, 59})

# Тормоз массового удаления: больше 20 % известных записей И больше 50 за один скан.
BRAKE_SHARE = 0.2
BRAKE_MIN = 50


@dataclass
class ScanResult:
    added: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    relinked: list[int] = field(default_factory=list)
    updated: list[int] = field(default_factory=list)
    skipped_removals: int = 0  # сработал тормоз: столько записей НЕ удалено


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _is_under(path_key: str, dir_key: str) -> bool:
    return path_key == dir_key or path_key.startswith(dir_key.rstrip("\\/") + os.sep)


def _isdir(path: str) -> bool:
    try:
        return os.path.isdir(_long(path))
    except OSError:
        return False


def _is_network(e: OSError) -> bool:
    return getattr(e, "winerror", None) in NETWORK_WINERRORS


class _Walker:
    def __init__(self, progress: Callable[[int], None]):
        self.progress = progress
        self.count = 0
        self.failed: list[str] = []  # ключи папок/файлов, которые не удалось прочитать

    def _gone(self, e: OSError, d: str, root: str) -> bool:
        """Папка действительно исчезла (удалили/переименовали), а не сеть/длинный путь."""
        if d == root or not isinstance(e, (FileNotFoundError, NotADirectoryError)) or _is_network(e):
            return False
        return _isdir(ntpath.dirname(d)) and _isdir(root)

    def walk(self, root: str, skip_dir: Callable[[str], bool] = lambda p: False):
        """Генерирует (path, size, mtime_ns) всех файлов под root."""
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(_long(d)) as it:
                    entries = list(it)
            except OSError as e:
                if self._gone(e, d, root):
                    # папку удалили/переименовали — обычная сверка (пропажа/перепривязка)
                    log.info("Папка исчезла %s", d)
                    continue
                # недоступна (права, сеть, длинный путь) или пропал весь корень
                # (возможно, не примонтирована шара) — записи под ней не трогаем
                log.warning("Не удалось прочитать папку %s: %s", d, e)
                self.failed.append(_key(d))
                continue
            for e in entries:
                path = ntpath.join(d, e.name)  # без префикса \\?\ — пути в БД обычные
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not skip_dir(path):
                            stack.append(path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError as err:
                    log.warning("Не удалось получить сведения %s: %s", path, err)
                    self.failed.append(_key(path))  # не знаем, что это: запись не трогаем
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                self.count += 1
                if self.count % PROGRESS_STEP == 0:
                    self.progress(self.count)
                yield path, st.st_size, st.st_mtime_ns


def _split(path: str):
    name = ntpath.basename(path)
    return name, ntpath.splitext(name)[1].lstrip(".").lower()


def _anchor(path: str) -> str:
    drive = ntpath.splitdrive(path)[0]
    return drive + "\\" if drive else ""


class _OutsideChecker:
    """Проверка записей вне обходимых корней (например, файлы, уже перенесённые в
    прежнее назначение). Папку читаем один раз; «нет файла» подтверждается, только
    если папка прочитана или её точно нет на доступном томе."""

    def __init__(self):
        self.dirs: dict[str, set[str] | None] = {}

    def _listing(self, parent: str) -> set[str] | None:
        """Ключи имён в папке; пустое множество — папки нет на доступном томе;
        None — состояние неизвестно (сеть, права)."""
        k = _key(parent)
        if k in self.dirs:
            return self.dirs[k]
        try:
            names = {os.path.normcase(n) for n in os.listdir(_long(parent))}
        except (FileNotFoundError, NotADirectoryError) as e:
            anchor = _anchor(parent)
            if _is_network(e) or not anchor or not _isdir(anchor):
                names = None
            else:
                names = set()  # том доступен, а папки нет — её удалили
        except OSError:
            names = None
        self.dirs[k] = names
        return names

    def status(self, path: str) -> str:
        """'exists' | 'gone' | 'unknown'."""
        listing = self._listing(ntpath.dirname(path))
        if listing is None:
            return "unknown"
        return "exists" if os.path.normcase(ntpath.basename(path)) in listing else "gone"


def scan(conn, sources: list[str], destination: str | None,
         progress: Callable[[int], None] = lambda n: None) -> ScanResult:
    w = _Walker(progress)
    dest_key = _key(destination) if destination else None
    unsorted_root = ntpath.join(destination, UNSORTED) if destination else None
    unsorted_key = _key(unsorted_root) if unsorted_root else None

    found = {}       # key -> (path, size, mtime_ns): все встреченные файлы
    candidates = {}  # key -> (path, root, size, mtime_ns): файлы из корней поиска новых
    walked = []      # ключи корней, обойденных в этом скане

    def skip_dest(p):
        # поддерево назначения внутри источника пропускаем: его обходит отдельный проход ниже
        return dest_key is not None and _key(p) == dest_key

    for src in sources:
        if skip_dest(src):
            continue  # источник совпадает с назначением: только через «Не распределённое»
        walked.append(_key(src))
        for path, size, mtime in w.walk(src, skip_dest):
            k = _key(path)
            found.setdefault(k, (path, size, mtime))
            candidates.setdefault(k, (path, src, size, mtime))

    if destination:
        # назначение обходим целиком (проверка существования); файлы в
        # «Не распределённое» — ещё и корень для новых файлов
        walked.append(dest_key)
        for path, size, mtime in w.walk(destination):
            k = _key(path)
            found.setdefault(k, (path, size, mtime))
            if _is_under(k, unsorted_key):
                candidates.setdefault(k, (path, unsorted_root, size, mtime))

    def covered(k: str) -> bool:
        """Путь лежит в поддереве, которое реально обойдено в этом скане."""
        if any(_is_under(k, fd) for fd in w.failed):
            return False
        return any(_is_under(k, r) for r in walked)

    outside = _OutsideChecker()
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
            elif covered(k):
                missing.append(row)  # папка прочитана, файла в ней нет
            elif any(_is_under(k, fd) for fd in w.failed):
                continue  # папка не читалась (сеть недоступна) — запись не трогаем
            elif outside.status(row["path"]) == "gone":
                missing.append(row)  # вне обходимых корней, отсутствие подтверждено
            # иначе файл на месте (например, в прежнем назначении) или состояние
            # неизвестно — запись сохраняется, планировщик перенесёт файл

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

        to_remove = [row for row in missing if row["id"] not in relinked_ids]
        if len(to_remove) > BRAKE_MIN and len(to_remove) > BRAKE_SHARE * len(known):
            log.warning("Сканирование пропустило удаление %d записей из %d: слишком много "
                        "файлов пропало сразу", len(to_remove), len(known))
            result.skipped_removals = len(to_remove)
        else:
            for row in to_remove:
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

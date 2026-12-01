"""Ленивое чтение дерева источников, сверка с БД, перепривязка переименованных файлов.

Читаются только «уровни»: первый уровень каждого источника (и папки
`Назначение\\Не распределённое`) и первый уровень каждой раскрытой папки
(`loaded=1`). Содержимое нераскрытых папок не читается.

Безопасность данных: запись об элементе удаляется (вместе с группой и тегами) только
если его отсутствие ПОДТВЕРЖДЕНО — уровень, где он лежал, прочитан в этом скане
(или подтверждено, что папка уровня исчезла), а для путей вне прочитанных уровней —
папка доступна и элемента в ней нет. Запись папки удаляется только вместе с
подтверждённой пропажей; уцелевшие потомки (например, уже перенесённые в назначение)
перед этим переподвешиваются к ближайшему уцелевшему предку — иначе их унёс бы
ON DELETE CASCADE.
"""
import json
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


def _split(path: str):
    name = ntpath.basename(path)
    return name, ntpath.splitext(name)[1].lstrip(".").lower()


def _anchor(path: str) -> str:
    drive = ntpath.splitdrive(path)[0]
    return drive + "\\" if drive else ""


@dataclass
class _Entry:
    path: str
    kind: str        # 'file' | 'dir'
    size: int
    mtime_ns: int


def _list_level(d: str, skip: Callable[[str], bool], failed: list[str],
                tick: Callable[[], None]) -> list[_Entry]:
    """Первый уровень папки d. OSError при чтении самой папки пробрасывается.
    Элементы, о которых не удалось узнать, — в failed (их записи не трогаем)."""
    with os.scandir(_long(d)) as it:
        raw = list(it)
    out = []
    for e in raw:
        path = ntpath.join(d, e.name)  # без префикса \\?\ — пути в БД обычные
        if skip(path):
            continue
        try:
            if e.is_dir(follow_symlinks=False):
                out.append(_Entry(path, "dir", 0, 0))
                tick()
                continue
            st = e.stat(follow_symlinks=False)
        except OSError as err:
            log.warning("Не удалось получить сведения %s: %s", path, err)
            failed.append(_key(path))  # не знаем, что это: запись не трогаем
            continue
        if not e.is_file(follow_symlinks=False):
            continue  # ссылки и прочее не берём
        out.append(_Entry(path, "file", st.st_size, st.st_mtime_ns))
        tick()
    return out


class _OutsideChecker:
    """Проверка записей вне прочитанных уровней (например, элементы, уже перенесённые
    в назначение). Папку читаем один раз; «нет элемента» подтверждается, только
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


@dataclass
class _Level:
    path: str
    source_root: str
    rel_prefix: str          # '' для корня, иначе rel_path папки
    parent_id: int | None    # id папки-элемента; None — корень
    hard_root: bool = False  # корень источника: никогда не «исчез» (возможно, шара не подключена)
    guard: str | None = None # папка, доступность которой подтверждает пропажу


def _rel(level: _Level, name: str) -> str:
    return ntpath.join(level.rel_prefix, name) if level.rel_prefix else name


def _destination_setting(conn) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key='destination'").fetchone()
    if row is None:
        return None
    try:
        v = json.loads(row["value"])
    except ValueError:
        return None
    return v if isinstance(v, str) else None


def _skip_for(dest_key: str | None) -> Callable[[str], bool]:
    # назначение внутри источника не берём: его первый уровень (кроме «Не распределённое»)
    # — группы программы, а не элементы
    return lambda p: dest_key is not None and _key(p) == dest_key


def scan(conn, sources: list[str], destination: str | None,
         progress: Callable[[int], None] = lambda n: None) -> ScanResult:
    dest_key = _key(destination) if destination else None
    skip = _skip_for(dest_key)
    count = 0

    def tick():
        nonlocal count
        count += 1
        if count % PROGRESS_STEP == 0:
            progress(count)

    # ---- какие уровни читать ----
    levels: list[_Level] = []
    for src in sources:
        if skip(src):
            continue  # источник совпадает с назначением: только через «Не распределённое»
        levels.append(_Level(src, src, "", None, hard_root=True))
    if destination:
        unsorted_root = ntpath.join(destination, UNSORTED)
        levels.append(_Level(unsorted_root, unsorted_root, "", None, guard=destination))
    root_keys = {_key(lv.path) for lv in levels}
    roots_by_key = {_key(lv.path): lv.path for lv in levels}

    def guard_for(path: str, source_root: str) -> str:
        """Корень, доступность которого нужна, чтобы считать пропажу подтверждённой."""
        k = _key(path)
        for rk, rp in roots_by_key.items():
            if _is_under(k, rk):
                return rp
        if dest_key and _is_under(k, dest_key):
            return destination
        return _anchor(path) or source_root

    for row in conn.execute(
            "SELECT id, path, source_root, rel_path FROM files WHERE kind='dir' AND loaded=1"):
        if _key(row["source_root"]) not in root_keys:
            continue  # источник убран из настроек — его папки не читаем
        if _key(row["path"]) == dest_key:
            continue
        levels.append(_Level(row["path"], row["source_root"], row["rel_path"], row["id"],
                             guard=guard_for(row["path"], row["source_root"])))

    # мельче — раньше: пропажа родительского уровня подтверждает пропажу вложенного
    levels.sort(key=lambda lv: len(_key(lv.path)))

    found: dict[str, tuple[_Entry, _Level]] = {}
    read_ok: set[str] = set()   # уровни, прочитанные полностью
    gone: set[str] = set()      # уровни, чьё исчезновение подтверждено
    failed: list[str] = []      # ключи, под которыми записи не трогаем
    seen_levels: set[str] = set()

    for lv in levels:
        lk = _key(lv.path)
        if lk in seen_levels:
            continue
        seen_levels.add(lk)
        if any(_is_under(lk, g) for g in gone):
            gone.add(lk)  # родитель исчез — вложенная папка тоже
            continue
        try:
            entries = _list_level(lv.path, skip, failed, tick)
        except OSError as e:
            if _level_gone(e, lv, gone):
                log.info("Папка исчезла %s", lv.path)
                gone.add(lk)
            else:
                # недоступна (права, сеть, длинный путь) или пропал корень источника
                # (возможно, не примонтирована шара) — записи под ней не трогаем
                log.warning("Не удалось прочитать папку %s: %s", lv.path, e)
                failed.append(lk)
            continue
        read_ok.add(lk)
        for en in entries:
            found.setdefault(_key(en.path), (en, lv))

    def is_failed(k: str) -> bool:
        return any(_is_under(k, fd) for fd in failed)

    def covered(k: str) -> bool:
        """Уровень, где лежит путь, прочитан в этом скане (или подтверждено, что он исчез)."""
        parent = _key(ntpath.dirname(k))
        return parent in read_ok or parent in gone

    outside = _OutsideChecker()
    result = ScanResult()
    with conn:  # одна транзакция: при ошибке откат, БД не меняется
        rows = conn.execute("SELECT * FROM files").fetchall()
        known = {_key(r["path"]): r for r in rows}
        parent_of = {r["id"]: r["parent_id"] for r in rows}

        missing = []
        undir_ids = set()  # бывшие папки, ставшие файлами: их уцелевших детей переподвешиваем
        for k, row in known.items():
            if k in found:
                en, _ = found[k]
                if row["kind"] != en.kind:
                    conn.execute("UPDATE files SET kind=?, size=?, mtime_ns=?, loaded=0 WHERE id=?",
                                 (en.kind, en.size, en.mtime_ns, row["id"]))
                    result.updated.append(row["id"])
                    if row["kind"] == "dir":
                        undir_ids.add(row["id"])
                elif en.kind == "file" and (row["size"] != en.size or row["mtime_ns"] != en.mtime_ns):
                    conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?",
                                 (en.size, en.mtime_ns, row["id"]))
                    result.updated.append(row["id"])
            elif is_failed(k):
                continue  # уровень не читался (сеть, права) — запись не трогаем
            elif k in read_ok:
                continue  # папку только что прочитали — она существует
            elif covered(k):
                missing.append(row)  # уровень прочитан, элемента в нём нет
            elif outside.status(row["path"]) == "gone":
                missing.append(row)  # вне прочитанных уровней, отсутствие подтверждено
            # иначе элемент на месте (например, в прежнем назначении) или состояние
            # неизвестно — запись сохраняется

        new = {k: v for k, v in found.items() if k not in known}

        # перепривязка — только для файлов
        by_sig_new, by_sig_missing = {}, {}
        for k, (en, lv) in new.items():
            if en.kind == "file":
                by_sig_new.setdefault((en.size, en.mtime_ns), []).append((en, lv))
        for row in missing:
            if row["kind"] == "file":
                by_sig_missing.setdefault((row["size"], row["mtime_ns"]), []).append(row)

        relinked_ids, used_new = set(), set()
        for sig, mrows in by_sig_missing.items():
            cand = by_sig_new.get(sig, [])
            if len(mrows) == 1 and len(cand) == 1:
                en, lv = cand[0]
                name, ext = _split(en.path)
                fid = mrows[0]["id"]
                conn.execute(
                    "UPDATE files SET path=?, source_root=?, rel_path=?, name=?, ext=?, parent_id=?"
                    " WHERE id=?",
                    (en.path, lv.source_root, _rel(lv, name), name, ext, lv.parent_id, fid))
                parent_of[fid] = lv.parent_id
                result.relinked.append(fid)
                relinked_ids.add(fid)
                used_new.add(_key(en.path))

        to_remove = [row for row in missing if row["id"] not in relinked_ids]
        if len(to_remove) > BRAKE_MIN and len(to_remove) > BRAKE_SHARE * len(known):
            log.warning("Сканирование пропустило удаление %d записей из %d: слишком много "
                        "элементов пропало сразу", len(to_remove), len(known))
            result.skipped_removals = len(to_remove)
            remove_ids = set()
        else:
            remove_ids = {row["id"] for row in to_remove}

        # уцелевшие дети удаляемых папок — к ближайшему уцелевшему предку (иначе CASCADE)
        detach = remove_ids | undir_ids
        if detach:
            for fid, pid in list(parent_of.items()):
                if fid in remove_ids or pid not in detach:
                    continue
                anc, hops = pid, 0
                while anc is not None and anc in detach and hops <= len(parent_of):
                    anc, hops = parent_of.get(anc), hops + 1
                if anc in detach:
                    anc = None
                conn.execute("UPDATE files SET parent_id=? WHERE id=?", (anc, fid))
                parent_of[fid] = anc

        for row in to_remove:
            if row["id"] in remove_ids:
                conn.execute("DELETE FROM files WHERE id=?", (row["id"],))  # file_tags — CASCADE
                result.removed.append(row["id"])

        for k, (en, lv) in new.items():
            if k in used_new:
                continue
            result.added.append(_insert(conn, en, lv))

        return result


def _insert(conn, en: _Entry, lv: _Level) -> int:
    name, ext = _split(en.path)
    if en.kind == "dir":
        ext = ""
    cur = conn.execute(
        "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, kind, parent_id)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (en.path, lv.source_root, _rel(lv, name), name, ext, en.size, en.mtime_ns, en.kind, lv.parent_id))
    return cur.lastrowid


def _level_gone(e: OSError, lv: _Level, gone: set[str]) -> bool:
    """Папка уровня действительно исчезла (удалили/переименовали), а не сеть/длинный путь."""
    if lv.hard_root or not isinstance(e, (FileNotFoundError, NotADirectoryError)) or _is_network(e):
        return False
    if lv.guard is None or not _isdir(lv.guard):
        return False
    parent = ntpath.dirname(lv.path)
    return _isdir(parent) or _key(parent) in gone


def expand(conn, item_id: int) -> list[int]:
    """Читает первый уровень папки-элемента, ставит loaded=1.

    Возвращает id всех детей, найденных в папке (новых и уже известных).
    Ничего не удаляет: пропавших детей и саму папку, если её нет, решает следующий скан.
    """
    row = conn.execute("SELECT * FROM files WHERE id=?", (item_id,)).fetchone()
    if row is None:
        raise ValueError("Папка не найдена")
    if row["kind"] != "dir":
        raise ValueError("Это не папка")
    dest = _destination_setting(conn)
    skip = _skip_for(_key(dest) if dest else None)
    failed: list[str] = []
    try:
        entries = _list_level(row["path"], skip, failed, lambda: None)
    except OSError as e:
        reason = e.strerror or str(e)
        raise OSError(f"Не удалось открыть папку: {reason}") from e
    lv = _Level(row["path"], row["source_root"], row["rel_path"], row["id"])
    ids = []
    with conn:
        for en in entries:
            known = conn.execute("SELECT * FROM files WHERE path=?", (en.path,)).fetchone()
            if known is None:
                for r in conn.execute("SELECT * FROM files WHERE parent_id=?", (item_id,)):
                    if _key(r["path"]) == _key(en.path):  # тот же путь в другом регистре
                        known = r
                        break
            if known is None:
                ids.append(_insert(conn, en, lv))
                continue
            if known["kind"] != en.kind:
                if known["kind"] == "dir":
                    # уцелевших детей бывшей папки — к её родителю, иначе их унесёт будущий CASCADE
                    conn.execute("UPDATE files SET parent_id=? WHERE parent_id=?",
                                 (known["parent_id"], known["id"]))
                conn.execute("UPDATE files SET kind=?, size=?, mtime_ns=?, loaded=0 WHERE id=?",
                             (en.kind, en.size, en.mtime_ns, known["id"]))
            elif en.kind == "file" and (known["size"] != en.size or known["mtime_ns"] != en.mtime_ns):
                conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?",
                             (en.size, en.mtime_ns, known["id"]))
            ids.append(known["id"])
        conn.execute("UPDATE files SET loaded=1 WHERE id=?", (item_id,))
    return ids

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

from .paths import long_path as _long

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
    errors: list[tuple[str, str]] = field(default_factory=list)  # (путь, причина): не удалось прочитать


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
    attrs: int = 0   # атрибуты Windows (для файлов): скрытый/системный


# Служебные файлы, которые Проводник/Office кладут почти в любую папку: по ним одна
# папка не узнаётся в другой.
_SYSTEM_NAMES = frozenset({"desktop.ini", "thumbs.db", ".ds_store"})
_HIDDEN_OR_SYSTEM = 0x2 | 0x4  # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM


def _system_name(name: str) -> bool:
    n = name.lower()
    return n in _SYSTEM_NAMES or n.startswith("~$")


def _list_level(d: str, skip: Callable[[str], bool], failed: list[str],
                tick: Callable[[], None],
                errors: list[tuple[str, str]] | None = None) -> list[_Entry]:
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
            if errors is not None:
                errors.append((path, err.strerror or str(err)))
            continue
        if not e.is_file(follow_symlinks=False):
            continue  # ссылки и прочее не берём
        out.append(_Entry(path, "file", st.st_size, st.st_mtime_ns,
                          getattr(st, "st_file_attributes", 0) or 0))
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




def _placed(r) -> bool:
    return r["group_id"] is not None or (r["x"] is not None and r["y"] is not None)


def _anchored(r, by_id: dict, dest_key: str | None) -> bool:
    """Запись под назначением принадлежит пользователю: она разложена, или разложен её
    предок-папка, лежащий внутри назначения (не само назначение) — например, папка,
    которую «Применить» перенесло в группу вместе с содержимым."""
    if _placed(r):
        return True
    seen = set()
    pid = r["parent_id"]
    while pid is not None and pid not in seen:
        seen.add(pid)
        a = by_id.get(pid)
        if a is None:
            return False
        ak = _key(a["path"])
        if _placed(a) and dest_key is not None and _is_under(ak, dest_key) and ak != dest_key:
            return True
        pid = a["parent_id"]
    return False


def _replace_prefix(conn, old: str, new: str, old_rel: str, new_rel: str) -> None:
    """Пути (и rel_path) всех записей под old переписываются на new. Сравнение по substr —
    без LIKE, поэтому % и _ в именах не мешают."""
    op, np_ = old + "\\", new + "\\"
    conn.execute("UPDATE files SET path = ? || substr(path, ?) WHERE substr(path, 1, ?) = ?",
                 (np_, len(op) + 1, len(op), op))
    orl, nrl = old_rel + "\\", new_rel + "\\"
    conn.execute("UPDATE files SET rel_path = ? || substr(rel_path, ?)"
                 " WHERE substr(path, 1, ?) = ? AND substr(rel_path, 1, ?) = ?",
                 (nrl, len(orl) + 1, len(np_), np_, len(orl), orl))


def scan(conn, sources: list[str], destination: str | None,
         progress: Callable[[int], None] = lambda n: None) -> ScanResult:
    dest_key = _key(destination) if destination else None
    unsorted_root = ntpath.join(destination, UNSORTED) if destination else None
    unsorted_key = _key(unsorted_root) if unsorted_root else None
    skip = _skip_for(dest_key)
    count = 0

    def tick():
        nonlocal count
        count += 1
        if count % PROGRESS_STEP == 0:
            progress(count)

    def in_dest_zone(k: str) -> bool:
        """Под назначением, но не в «Не распределённое» — там группы программы."""
        return (dest_key is not None and _is_under(k, dest_key)
                and not (unsorted_key is not None and _is_under(k, unsorted_key)))

    # ---- какие уровни читать ----
    levels: list[_Level] = []
    for src in sources:
        if skip(src):
            continue  # источник совпадает с назначением: только через «Не распределённое»
        levels.append(_Level(src, src, "", None, hard_root=True))
    if destination:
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

    snap = {r["id"]: r for r in conn.execute(
        "SELECT id, path, source_root, rel_path, parent_id, group_id, x, y, kind, loaded, size, mtime_ns"
        " FROM files")}
    known_keys = {_key(r["path"]) for r in snap.values()}
    for r in snap.values():
        if r["kind"] != "dir" or not r["loaded"]:
            continue
        k = _key(r["path"])
        if _key(r["source_root"]) not in root_keys:
            continue  # источник убран из настроек — его папки не читаем
        if in_dest_zone(k) and (k == dest_key or not _anchored(r, snap, dest_key)):
            continue  # назначение и его группы не читаем — кроме разложенных папок, перенесённых туда
        levels.append(_Level(r["path"], r["source_root"], r["rel_path"], r["id"],
                             guard=guard_for(r["path"], r["source_root"])))

    # мельче — раньше: пропажа родительского уровня подтверждает пропажу вложенного
    levels.sort(key=lambda lv: len(_key(lv.path)))

    found: dict[str, tuple[_Entry, _Level]] = {}
    read_ok: dict[str, _Level] = {}  # уровни, прочитанные полностью
    gone: set[str] = set()           # уровни, чьё исчезновение подтверждено
    failed: list[str] = []           # ключи, под которыми записи не трогаем
    errors: list[tuple[str, str]] = []  # (путь, причина) для панели «Отладка»
    level_by_key: dict[str, _Level] = {}

    def read_level(lv: _Level, entries: list[_Entry] | None = None) -> None:
        lk = _key(lv.path)
        if any(_is_under(lk, g) for g in gone):
            gone.add(lk)  # родитель исчез — вложенная папка тоже
            return
        if entries is None:
            try:
                entries = _list_level(lv.path, skip, failed, tick, errors)
            except OSError as e:
                if _level_gone(e, lv, gone):
                    log.info("Папка исчезла %s", lv.path)
                    gone.add(lk)
                else:
                    # недоступна (права, сеть, длинный путь) или пропал корень источника
                    # (возможно, не примонтирована шара) — записи под ней не трогаем
                    log.warning("Не удалось прочитать папку %s: %s", lv.path, e)
                    failed.append(lk)
                    errors.append((lv.path, e.strerror or str(e)))
                return
        read_ok[lk] = lv
        for en in entries:
            found.setdefault(_key(en.path), (en, lv))

    for lv in levels:
        lk = _key(lv.path)
        if lk in level_by_key:
            continue
        level_by_key[lk] = lv
        read_level(lv)

    # ---- переименованная раскрытая папка: та же папка под новым именем ----
    dir_relinks = []  # (id, old_path, new_path, old_rel, new_rel)
    gone_by_parent: dict[str, list[_Level]] = {}
    for lk in sorted(gone, key=len):
        lv = level_by_key.get(lk)
        if lv is None or lv.parent_id is None:
            continue
        pk = _key(ntpath.dirname(lv.path))
        if pk in read_ok:
            gone_by_parent.setdefault(pk, []).append(lv)
    for pk, gone_lvs in gone_by_parent.items():
        new_dirs = [en for k, (en, plv) in found.items()
                    if en.kind == "dir" and k not in known_keys and _key(plv.path) == pk]
        if len(new_dirs) != 1:
            continue
        nd = new_dirs[0]
        nd_key = _key(nd.path)
        if any(_is_under(k, nd_key) for k in known_keys):
            continue  # под новым путём уже есть записи: перепривязка столкнулась бы с ними
        try:
            nd_entries = _list_level(nd.path, skip, [], lambda: None)
        except OSError:
            continue
        meaningful = [e for e in nd_entries if not _system_name(ntpath.basename(e.path))
                      and not (e.attrs & _HIDDEN_OR_SYSTEM)]
        nd_names = {os.path.normcase(ntpath.basename(e.path)) for e in meaningful}
        nd_files = {(os.path.normcase(ntpath.basename(e.path)), e.size, e.mtime_ns)
                    for e in meaningful if e.kind == "file"}
        matches = []
        for lv in gone_lvs:
            lk = _key(lv.path)
            kids = [r for r in snap.values() if _key(ntpath.dirname(r["path"])) == lk
                    and not _system_name(ntpath.basename(r["path"]))]
            child_names = {os.path.normcase(ntpath.basename(r["path"])) for r in kids}
            file_match = any(r["kind"] == "file" and (os.path.normcase(ntpath.basename(r["path"])),
                                                      r["size"], r["mtime_ns"]) in nd_files for r in kids)
            # та же папка: совпал хотя бы один файл целиком (имя, размер, время)
            # или на месте больше половины известных имён
            if file_match or (child_names and 2 * len(child_names & nd_names) > len(child_names)):
                matches.append(lv)
        if len(matches) != 1:
            continue  # неоднозначно — как обычная пропажа
        lv = matches[0]
        old, old_key = lv.path, _key(lv.path)
        new_rel = _rel(read_ok[pk], ntpath.basename(nd.path))
        dir_relinks.append((lv.parent_id, old, nd.path, lv.rel_prefix, new_rel))
        # уровни под старым путём переносим на новый и читаем в этом же скане
        moved = sorted((x for x in level_by_key.values()
                        if x.parent_id is not None and _is_under(_key(x.path), old_key)),
                       key=lambda x: len(_key(x.path)))
        for x in moved:
            gone.discard(_key(x.path))
        for x in moved:
            suffix = x.path[len(old):]
            nlv = _Level(nd.path + suffix, x.source_root, new_rel + x.rel_prefix[len(lv.rel_prefix):],
                         x.parent_id, guard=guard_for(nd.path + suffix, x.source_root))
            read_level(nlv, nd_entries if x is lv else None)

    def is_failed(k: str) -> bool:
        return any(_is_under(k, fd) for fd in failed)

    def covered(k: str) -> bool:
        """Уровень, где лежит путь, прочитан в этом скане (или подтверждено, что он исчез)."""
        parent = _key(ntpath.dirname(k))
        return parent in read_ok or parent in gone

    outside = _OutsideChecker()
    result = ScanResult(errors=errors)
    with conn:  # одна транзакция: при ошибке откат, БД не меняется
        for fid, old, new, old_rel, new_rel in dir_relinks:
            name = ntpath.basename(new)
            conn.execute("UPDATE files SET path=?, name=?, rel_path=? WHERE id=?", (new, name, new_rel, fid))
            _replace_prefix(conn, old, new, old_rel, new_rel)
            result.relinked.append(fid)

        rows = conn.execute("SELECT * FROM files").fetchall()
        known = {_key(r["path"]): r for r in rows}
        parent_of = {r["id"]: r["parent_id"] for r in rows}

        # Записи под назначением, которые пользователь «снял» (расформировал группу, вернул
        # в панель), не удаляются: файл остаётся на диске, а план отправит его в
        # «Не распределённое». Удаление — только при подтверждённой пропаже (через missing,
        # под тормозом массового удаления).
        missing = []   # кандидаты на удаление (и перепривязку)
        undir_ids = set()  # бывшие папки, ставшие файлами: их уцелевших детей переподвешиваем
        for k, row in known.items():
            if k in found:
                en, lv = found[k]
                changed = False
                if row["kind"] != en.kind:
                    conn.execute("UPDATE files SET kind=?, size=?, mtime_ns=?, loaded=0 WHERE id=?",
                                 (en.kind, en.size, en.mtime_ns, row["id"]))
                    changed = True
                    if row["kind"] == "dir":
                        undir_ids.add(row["id"])
                elif en.kind == "file" and (row["size"] != en.size or row["mtime_ns"] != en.mtime_ns):
                    conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?",
                                 (en.size, en.mtime_ns, row["id"]))
                    changed = True
                if not _placed(row):
                    # неразложенный элемент — там, где его видно в дереве
                    if _key(row["source_root"]) != _key(lv.source_root):
                        conn.execute("UPDATE files SET source_root=?, rel_path=?, parent_id=? WHERE id=?",
                                     (lv.source_root, _rel(lv, ntpath.basename(en.path)), lv.parent_id,
                                      row["id"]))
                        parent_of[row["id"]] = lv.parent_id
                        changed = True
                    elif row["parent_id"] != lv.parent_id:
                        conn.execute("UPDATE files SET parent_id=? WHERE id=?", (lv.parent_id, row["id"]))
                        parent_of[row["id"]] = lv.parent_id
                        changed = True
                if changed:
                    result.updated.append(row["id"])
            elif is_failed(k):
                continue  # уровень не читался (сеть, права) — запись не трогаем
            elif k in read_ok:
                continue  # папку только что прочитали — она существует
            elif k != dest_key and covered(k):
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




def expand(conn, item_id: int, errors: list[tuple[str, str]] | None = None) -> list[int]:
    """Читает первый уровень папки-элемента, ставит loaded=1.

    Возвращает id детей папки (parent_id == item_id после записи): новых и уже известных.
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
        entries = _list_level(row["path"], skip, failed, lambda: None, errors)
    except OSError as e:
        reason = e.strerror or str(e)
        raise OSError(f"Не удалось открыть папку: {reason}") from e
    lv = _Level(row["path"], row["source_root"], row["rel_path"], row["id"])
    prefix = row["path"] + "\\"
    with conn:
        # уже известные записи этого уровня — по ключу без учёта регистра
        known = {}
        for r in conn.execute(
                "SELECT * FROM files WHERE parent_id=? OR (substr(path, 1, ?) = ? AND instr(substr(path, ?), '\\') = 0)",
                (item_id, len(prefix), prefix, len(prefix) + 1)):
            known.setdefault(_key(r["path"]), r)
        for en in entries:
            k = _key(en.path)
            r = known.get(k)
            if r is None:
                r = conn.execute("SELECT * FROM files WHERE path=?", (en.path,)).fetchone()
            if r is None:
                _insert(conn, en, lv)
                continue
            if r["kind"] != en.kind:
                if r["kind"] == "dir":
                    # уцелевших детей бывшей папки — к её родителю, иначе их унесёт будущий CASCADE
                    conn.execute("UPDATE files SET parent_id=? WHERE parent_id=?", (r["parent_id"], r["id"]))
                conn.execute("UPDATE files SET kind=?, size=?, mtime_ns=?, loaded=0 WHERE id=?",
                             (en.kind, en.size, en.mtime_ns, r["id"]))
            elif en.kind == "file" and (r["size"] != en.size or r["mtime_ns"] != en.mtime_ns):
                conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE id=?", (en.size, en.mtime_ns, r["id"]))
            if not _placed(r) and (r["parent_id"] != item_id
                                   or _key(r["source_root"]) != _key(row["source_root"])):
                conn.execute("UPDATE files SET parent_id=?, source_root=?, rel_path=? WHERE id=?",
                             (item_id, row["source_root"], _rel(lv, ntpath.basename(en.path)), r["id"]))
        conn.execute("UPDATE files SET loaded=1 WHERE id=?", (item_id,))
        found_keys = {_key(en.path) for en in entries}
        return [r["id"] for r in conn.execute("SELECT id, path FROM files WHERE parent_id=? ORDER BY id", (item_id,))
                if _key(r["path"]) in found_keys]

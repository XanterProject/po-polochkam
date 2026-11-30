"""Чистое построение плана применения: без обращений к диску, кроме переданного exists()."""
from __future__ import annotations

import hashlib
import json
import ntpath
import re
from dataclasses import dataclass, field
from typing import Callable, Literal

TRASH_DIR = "!УДАЛЕНИЕ!"
UNSORTED_DIR = "Не распределённое"


@dataclass
class Op:
    kind: Literal["move", "shortcut", "rmdir"]
    src: str | None
    dst: str
    file_id: int | None = None


@dataclass
class Plan:
    ops: list[Op] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


def plan_token(plan: "Plan") -> str:
    """Отпечаток упорядоченного списка операций: подтверждённый план = выполняемый план."""
    data = json.dumps([[o.kind, o.src, o.dst, o.file_id] for o in plan.ops], ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:32]


def _norm(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(p))


def unique_path(path: str, taken: Callable[[str], bool]) -> str:
    """`a.pdf` -> `a (2).pdf`, `a (3).pdf`…; без расширения -> `name (2)`."""
    if not taken(path):
        return path
    base, ext = ntpath.splitext(path)
    n = 2
    while True:
        cand = f"{base} ({n}){ext}"
        if not taken(cand):
            return cand
        n += 1


def _in_place(current: str, desired: str) -> bool:
    """Тот же путь или тот же каталог и имя вида `<stem> (N)<ext>`, N>=2 (результат unique_path)."""
    c, d = _norm(current), _norm(desired)
    if c == d:
        return True
    if ntpath.dirname(c) != ntpath.dirname(d):
        return False
    stem, ext = ntpath.splitext(ntpath.basename(d))
    m = re.fullmatch(re.escape(stem) + r" \((\d+)\)" + re.escape(ext), ntpath.basename(c))
    return m is not None and int(m.group(1)) >= 2


def _link_exists(desired: str, target: str, exists, read_link) -> bool:
    """Есть ли на диске `desired` (или вариант ` (N)`), указывающий на тот же target."""
    base, ext = ntpath.splitext(desired)
    cand, n = desired, 2
    while exists(cand):
        try:
            cur = read_link(cand)
        except Exception:  # noqa: BLE001 — нечитаемый ярлык считаем чужим
            cur = None
        if cur and _norm(cur) == _norm(target):
            return True
        cand = f"{base} ({n}){ext}"
        n += 1
    return False


def build_plan(snap: dict, exists: Callable[[str], bool],
               to_unc: Callable[[str], str] = lambda p: p,
               read_link: Callable[[str], str | None] = lambda p: None) -> Plan:
    dest = snap["settings"].get("destination")
    if not dest:
        raise ValueError("Не выбрана папка назначения")

    groups = {g["id"]: g for g in snap["groups"]}

    def group_parts(gid: int) -> list[str]:
        parts: list[str] = []
        seen: set[int] = set()
        while gid is not None and gid in groups and gid not in seen:
            seen.add(gid)
            parts.append(groups[gid]["name"])
            gid = groups[gid]["parent_id"]
        return parts[::-1]

    def group_dir(gid: int) -> str:
        return ntpath.join(dest, *group_parts(gid))

    # (file, desired, kind) — kind: group | trash | unsorted
    wanted = []
    for f in sorted(snap["files"], key=lambda x: x["id"]):
        g = groups.get(f["group_id"]) if f["group_id"] is not None else None
        if g is None:
            wanted.append((f, ntpath.join(dest, UNSORTED_DIR, f["rel_path"]), "unsorted"))
        elif g["kind"] == "trash":
            wanted.append((f, ntpath.join(dest, TRASH_DIR, f["rel_path"]), "trash"))
        else:
            wanted.append((f, ntpath.join(group_dir(g["id"]), f["name"]), "group"))

    reserved: set[str] = set()
    pending = []
    for f, desired, kind in wanted:
        if _in_place(f["path"], desired):
            reserved.add(_norm(f["path"]))
        else:
            pending.append((f, desired, kind))

    def taken(p: str) -> bool:
        return _norm(p) in reserved or exists(p)

    moves: list[Op] = []
    to_trash = to_unsorted = 0
    for f, desired, kind in pending:
        dst = unique_path(desired, taken)
        reserved.add(_norm(dst))
        moves.append(Op("move", f["path"], dst, f["id"]))
        if kind == "trash":
            to_trash += 1
        elif kind == "unsorted":
            to_unsorted += 1

    shortcuts: list[Op] = []
    for ln in sorted(snap["links"], key=lambda x: x["id"]):
        tgt = groups.get(ln["target_group_id"])
        cont = groups.get(ln["container_group_id"])
        if tgt is None or cont is None or tgt["kind"] == "trash" or cont["kind"] == "trash":
            continue
        desired = ntpath.join(group_dir(cont["id"]), tgt["name"] + ".lnk")
        target = to_unc(group_dir(tgt["id"]))
        if _link_exists(desired, target, exists, read_link):
            reserved.add(_norm(desired))
            continue  # такой ярлык уже лежит в папке: повторное применение не плодит копии
        dst = unique_path(desired, taken)
        reserved.add(_norm(dst))
        shortcuts.append(Op("shortcut", target, dst))

    # rmdir: исходные папки уходящих файлов и их предки до корня источника (не включая)
    # папка «занята», если она сама или её потомок — каталог назначения какого-то
    # перемещения; множество всех предков целевых папок даёт проверку за O(1)
    busy: set[str] = set()
    for m in moves:
        t = _norm(ntpath.dirname(m.dst))
        while t not in busy:
            busy.add(t)
            parent = ntpath.dirname(t)
            if parent == t:
                break
            t = parent
    by_id = {f["id"]: f for f in snap["files"]}
    cand: dict[str, tuple[str, int]] = {}
    root_keys: dict[str, str] = {}
    for m in moves:
        root = by_id[m.file_id]["source_root"]
        rk = root_keys.get(root)
        if rk is None:
            rk = root_keys[root] = _norm(root).rstrip("\\") + "\\"
        d = ntpath.dirname(m.src)
        nd = _norm(d)
        while nd.startswith(rk) and nd not in cand:  # предки уже добавленной папки уже есть
            cand[nd] = (d, nd.count("\\") + 1)
            d, nd = ntpath.dirname(d), ntpath.dirname(nd)

    rmdirs = [Op("rmdir", None, d) for nd, (d, _) in
              sorted(cand.items(), key=lambda kv: (-kv[1][1], kv[0])) if nd not in busy]

    return Plan(
        ops=moves + shortcuts + rmdirs,
        summary={"moves": len(moves), "to_trash": to_trash, "to_unsorted": to_unsorted,
                 "links": len(shortcuts), "rmdirs": len(rmdirs)},
    )

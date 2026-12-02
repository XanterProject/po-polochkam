"""Чистое построение плана применения: без обращений к диску, кроме переданного exists()."""
from __future__ import annotations

import hashlib
import heapq
import json
import ntpath
import re
from dataclasses import dataclass, field
from typing import Callable, Literal

TRASH_DIR = "!УДАЛЕНИЕ!"
UNSORTED_DIR = "Не распределённое"


@dataclass
class Op:
    kind: Literal["move", "move_dir", "rename", "shortcut", "rmdir"]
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


def unique_path(path: str, taken: Callable[[str], bool], is_dir: bool = False) -> str:
    """`a.pdf` -> `a (2).pdf`, `a (3).pdf`…; без расширения -> `name (2)`.

    У папки «расширения» нет: `proj.v1` -> `proj.v1 (2)`.
    """
    if not taken(path):
        return path
    base, ext = (path, "") if is_dir else ntpath.splitext(path)
    n = 2
    while True:
        cand = f"{base} ({n}){ext}"
        if not taken(cand):
            return cand
        n += 1


def _in_place(current: str, desired: str, is_dir: bool = False) -> bool:
    """Тот же путь или тот же каталог и имя вида `<stem> (N)<ext>`, N>=2 (результат unique_path).

    У папки расширение не отделяется: `<имя> (N)`.
    """
    c, d = _norm(current), _norm(desired)
    if c == d:
        return True
    if ntpath.dirname(c) != ntpath.dirname(d):
        return False
    name = ntpath.basename(d)
    stem, ext = (name, "") if is_dir else ntpath.splitext(name)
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


def _order_against_moving_dirs(moves: list[Op], in_place: list[str], nrm, ndir) -> list[Op]:
    """Порядок поверх «глубже по источнику — раньше»: операция, чьё назначение лежит
    внутри (или на месте) исходного пути переносимой папки, выполняется ПОСЛЕ переноса
    этой папки — иначе папка унесла бы её с собой. Противоречие (цикл) или элемент,
    который остаётся внутри уезжающей папки, — ошибка плана, а не догадка."""
    dir_src = {nrm(o.src): i for i, o in enumerate(moves) if o.kind == "move_dir"}
    if not dir_src:
        return moves

    def enclosing(pn: str, inclusive: bool) -> list[int]:
        out = [dir_src[pn]] if inclusive and pn in dir_src else []
        t = pn
        while True:
            p = ndir(t)
            if p == t:
                return out
            t = p
            if t in dir_src:
                out.append(dir_src[t])

    for path in in_place:
        hit = enclosing(nrm(path), inclusive=False)
        if hit:
            raise ValueError(
                f"План невозможен: «{path}» должен остаться на месте, но папка "
                f"«{moves[hit[0]].src}» переносится целиком. Переложите элемент или папку.")

    after: dict[int, set[int]] = {}  # i -> операции, которые должны идти раньше i
    for i, o in enumerate(moves):
        for j in enclosing(nrm(o.dst), inclusive=True):
            if j != i:
                after.setdefault(i, set()).add(j)
    if not after:
        return moves
    for i, o in enumerate(moves):  # потомок уходит до своей папки-предка
        for j in enclosing(nrm(o.src), inclusive=False):
            after.setdefault(j, set()).add(i)

    indeg = {i: len(after.get(i, ())) for i in range(len(moves))}
    users: dict[int, list[int]] = {}
    for i, deps in after.items():
        for j in deps:
            users.setdefault(j, []).append(i)
    ready = [i for i, d in indeg.items() if d == 0]
    heapq.heapify(ready)
    out: list[Op] = []
    while ready:
        i = heapq.heappop(ready)  # при прочих равных — исходный порядок
        out.append(moves[i])
        for u in users.get(i, ()):
            indeg[u] -= 1
            if indeg[u] == 0:
                heapq.heappush(ready, u)
    if len(out) != len(moves):
        stuck = next(moves[i] for i, d in indeg.items() if d > 0)
        raise ValueError(
            f"План невозможен: перенос «{stuck.src}» → «{stuck.dst}» противоречит переносу "
            f"папки, внутри которой он лежит. Измените раскладку.")
    return out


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

    dir_cache: dict[str, str] = {}

    def ndir(p: str) -> str:
        """ntpath.dirname с кэшем: обходы предков многократно проходят одни и те же папки."""
        r = dir_cache.get(p)
        if r is None:
            r = dir_cache[p] = ntpath.dirname(p)
        return r

    def ancestors_into(path_norm: str, acc: set[str]) -> None:
        """Добавляет path_norm и всех его предков; останавливается на уже добавленном."""
        t = path_norm
        while t not in acc:
            acc.add(t)
            parent = ndir(t)
            if parent == t:
                break
            t = parent

    norm_cache: dict[str, str] = {}

    def nrm(p: str) -> str:
        n = norm_cache.get(p)
        if n is None:
            n = norm_cache[p] = _norm(p)
        return n

    items = sorted(snap["files"], key=lambda x: x["id"])
    by_id = {f["id"]: f for f in items}

    def is_dir(f: dict) -> bool:
        return f.get("kind") == "dir"

    def placed(f: dict) -> bool:
        return f["group_id"] is not None and f["group_id"] in groups

    def void(f: dict) -> bool:
        """Элемент в пустоте полотна: разложен явно (в «Не распределённое»), не едет
        вместе с разложенной папкой-предком и сам — граница для своего содержимого."""
        return not placed(f) and f.get("x") is not None and f.get("y") is not None

    dest_key = nrm(dest).rstrip("\\")

    def holds_dest(f: dict) -> bool:
        """Папка — назначение или его предок: перенос целиком унёс бы назначение в себя."""
        k = nrm(f["path"]).rstrip("\\")
        return dest_key == k or dest_key.startswith(k + "\\")

    def container(f: dict) -> bool:
        """Разложенная папка: её неразложенное содержимое отдельно не планируется — оно
        едет вместе с ней или (если папка держит назначение и не переносится) остаётся на месте."""
        return is_dir(f) and placed(f)

    skipped_dirs = sum(1 for f in items if container(f) and holds_dest(f))

    def disp(f: dict) -> str:
        """Отображаемое имя: новое (ещё не применённое переименование) или исходное."""
        return f.get("new_name") or f["name"]

    def disp_rel(f: dict) -> str:
        """rel_path, у которого последний компонент и компоненты видимых предков-папок
        (цепочка parent_id в том же корне) заменены их отображаемыми именами."""
        rel = f["rel_path"]
        parts = [p for p in rel.split("\\") if p]
        if not parts:
            return rel
        changed = False
        if f.get("new_name"):
            parts[-1] = f["new_name"]
            changed = True
        root = nrm(f["source_root"]) if f.get("source_root") else None
        cur, seen = by_id.get(f.get("parent_id")), set()
        while cur is not None and cur["id"] not in seen:
            seen.add(cur["id"])
            if root is None or not cur.get("source_root") or nrm(cur["source_root"]) != root:
                break
            if cur.get("new_name"):
                cparts = [p for p in cur["rel_path"].split("\\") if p]
                k = len(cparts)
                if 0 < k < len(parts) and nrm(cparts[-1]) == nrm(parts[k - 1]):
                    parts[k - 1] = cur["new_name"]
                    changed = True
            cur = by_id.get(cur.get("parent_id"))
        return ntpath.join(*parts) if changed else rel

    def renamed_on_disk(f: dict) -> bool:
        """Новое имя задано и ещё не совпадает с именем на диске (с учётом регистра)."""
        return bool(f.get("new_name")) and ntpath.basename(f["path"]) != f["new_name"]

    # «внутри разложенной папки»: предок по цепочке parent_id или по префиксу пути разложен
    placed_dir_paths = {nrm(f["path"]) for f in items if container(f)}
    void_dir_paths = {nrm(f["path"]) for f in items if is_dir(f) and void(f)}
    chain_memo: dict[int, bool] = {}  # id -> «сам разложен или внутри разложенного»

    def inside_by_chain(f: dict) -> bool:
        if void(f):
            return False
        path: list[int] = []
        cur = by_id.get(f.get("parent_id"))
        result = False
        while cur is not None:
            cid = cur["id"]
            if cid in chain_memo:
                result = chain_memo[cid]
                break
            if cid in path:  # цикл в данных: не считаем вложенным
                break
            if container(cur):
                result = chain_memo[cid] = True
                break
            if void(cur):  # предок в пустоте: дальше вверх не смотрим
                result = chain_memo[cid] = False
                break
            path.append(cid)
            cur = by_id.get(cur.get("parent_id"))
        for cid in path:
            chain_memo[cid] = result
        return result

    path_memo: dict[str, bool] = {}  # папка -> «она или её предок разложены»

    def inside_by_path(f: dict) -> bool:
        if not placed_dir_paths or void(f):
            return False
        t = ndir(nrm(f["path"]))
        seen: list[str] = []
        res = False
        while True:
            if t in path_memo:
                res = path_memo[t]
                break
            if t in placed_dir_paths:
                res = True
                break
            if t in void_dir_paths:
                break  # папка в пустоте — граница
            seen.append(t)
            parent = ndir(t)
            if parent == t:
                break
            t = parent
        for d in seen:
            path_memo[d] = res
        return res

    # (item, desired, kind) — kind: group | trash | unsorted
    wanted = []
    for f in items:
        if is_dir(f) and holds_dest(f):
            continue
        g = groups.get(f["group_id"]) if f["group_id"] is not None else None
        if g is None:
            if inside_by_chain(f) or inside_by_path(f):
                continue  # едет вместе с разложенной папкой-предком (или остаётся с ней)
            if is_dir(f) and f.get("loaded"):
                continue  # раскрытая папка сама не переносится: её содержимое — по своим правилам
            wanted.append((f, ntpath.join(dest, UNSORTED_DIR, disp_rel(f)), "unsorted"))
        elif g["kind"] == "trash":
            wanted.append((f, ntpath.join(dest, TRASH_DIR, disp_rel(f)), "trash"))
        else:
            wanted.append((f, ntpath.join(group_dir(g["id"]), disp(f)), "group"))

    reserved: set[str] = set()
    kept_dirs: set[str] = set()  # папки, стоящие на месте, и их предки: не rmdir
    pending_files, pending_dirs = [], []
    in_place: list[str] = []  # элементы, которые остаются на своём месте
    for f, desired, kind in wanted:
        cur_n, want_n = nrm(f["path"]), nrm(desired)
        same = cur_n == want_n or (ndir(cur_n) == ndir(want_n) and _in_place(f["path"], desired, is_dir(f)))
        if same and not renamed_on_disk(f):
            reserved.add(nrm(f["path"]))
            in_place.append(f["path"])
            if is_dir(f):
                ancestors_into(nrm(f["path"]), kept_dirs)
        else:
            (pending_dirs if is_dir(f) else pending_files).append((f, desired, kind))

    def depth(p: str) -> int:
        return nrm(p).count("\\")

    # папки, которые появятся из-за операций (предки назначений, папки групп). unique_path
    # меняет только последнее имя, поэтому каталог назначения = каталог желаемого пути и
    # множество известно заранее. Ни файл, ни переносимая папка не встают на такой путь:
    # файл не помешал бы создать папку, папка не слилась бы с создаваемой.
    implicit: set[str] = set()
    for gid, g in groups.items():
        if g["kind"] != "trash":
            ancestors_into(nrm(group_dir(gid)), implicit)
    for f, desired, kind in pending_files + pending_dirs:
        ancestors_into(ndir(nrm(desired)), implicit)

    def taken_file(p: str) -> bool:
        n = nrm(p)
        return n in reserved or n in implicit or exists(p)

    def taken_dir(p: str) -> bool:
        n = nrm(p)
        return n in reserved or n in implicit or exists(p)

    moves: list[Op] = []
    kind_of: dict[int, str] = {}
    pending_files.sort(key=lambda w: (-depth(w[0]["path"]), w[0]["id"]))
    def not_self(taken, f: dict):
        """Свой текущий путь не занят: переименование в том же каталоге (в т.ч. смена регистра)."""
        own = nrm(f["path"])
        return lambda p: nrm(p) != own and taken(p)

    renames_skipped = 0  # переименования, которые применение не выполнит (✎ останется)
    for f, desired, kind in pending_files:
        dst = unique_path(desired, not_self(taken_file, f))
        reserved.add(nrm(dst))
        if dst == f["path"]:  # переименование упёрлось в конфликт: уже лежит под этим именем
            in_place.append(f["path"])
            renames_skipped += renamed_on_disk(f)
            continue
        moves.append(Op("move", f["path"], dst, f["id"]))
        kind_of[f["id"]] = kind
    # глубже по назначению — раньше: мелкая папка не займёт путь-предок глубокой
    pending_dirs.sort(key=lambda w: (-depth(w[1]), -depth(w[0]["path"]), w[0]["id"]))
    for f, desired, kind in pending_dirs:
        dst = unique_path(desired, not_self(taken_dir, f), is_dir=True)
        reserved.add(nrm(dst))
        if dst == f["path"]:  # переименование упёрлось в конфликт: уже лежит под этим именем
            in_place.append(f["path"])
            ancestors_into(nrm(f["path"]), kept_dirs)
            renames_skipped += renamed_on_disk(f)
            continue
        ancestors_into(nrm(dst), implicit)
        moves.append(Op("move_dir", f["path"], dst, f["id"]))
        kind_of[f["id"]] = kind

    # порядок: глубже по исходному пути — раньше (потомки уходят до папки-предка), затем id
    moves.sort(key=lambda o: (-depth(o.src), o.file_id))
    moves = _order_against_moving_dirs(moves, in_place, nrm, ndir)
    n_files =sum(1 for o in moves if o.kind == "move")
    to_trash = sum(1 for k in kind_of.values() if k == "trash")
    to_unsorted = sum(1 for k in kind_of.values() if k == "unsorted")

    # rmdir: исходные папки уходящих элементов и их предки до корня источника (не включая).
    # Папка «занята», если она сама или её потомок — каталог назначения какого-то
    # перемещения или папка, стоящая на месте; множество предков даёт проверку за O(1).
    busy: set[str] = set(kept_dirs)
    for m in moves:
        ancestors_into(nrm(ndir(m.dst)), busy)
    moved_dirs = {nrm(m.src) for m in moves if m.kind == "move_dir"}
    cand: dict[str, tuple[str, int]] = {}
    root_keys: dict[str, str] = {}
    for m in moves:
        root = by_id[m.file_id]["source_root"]
        rk = root_keys.get(root)
        if rk is None:
            rk = root_keys[root] = nrm(root).rstrip("\\") + "\\"
        d = ndir(m.src)
        nd = nrm(d)
        while nd.startswith(rk) and nd not in cand:  # предки уже добавленной папки уже есть
            cand[nd] = (d, nd.count("\\") + 1)
            d, nd = ndir(d), ndir(nd)

    under_memo: dict[str, bool] = {}

    def under_moved_dir(nd: str) -> bool:
        """Папка переносится целиком или лежит внутри такой: её старого пути не будет."""
        if not moved_dirs:
            return False
        seen: list[str] = []
        t, res = nd, False
        while True:
            if t in under_memo:
                res = under_memo[t]
                break
            if t in moved_dirs:
                res = True
                break
            seen.append(t)
            parent = ndir(t)
            if parent == t:
                break
            t = parent
        for s in seen:
            under_memo[s] = res
        return res

    rmdir_paths = [d for nd, (d, _) in sorted(cand.items(), key=lambda kv: (-kv[1][1], kv[0]))
                   if nd not in busy and not under_moved_dir(nd)]

    renames, skipped = _plan_renames(items, wanted, moves, in_place, rmdir_paths, reserved, implicit,
                                     exists, is_dir, holds_dest, inside_by_chain, inside_by_path,
                                     renamed_on_disk, nrm, ndir)
    renames_skipped += skipped
    # «Переименовать: N» — все переименования: отдельные операции и переносы под новым именем
    n_renames = len(renames) + sum(1 for o in moves if renamed_on_disk(by_id[o.file_id]))

    shortcuts: list[Op] = []
    for ln in sorted(snap["links"], key=lambda x: x["id"]):
        tgt = groups.get(ln["target_group_id"])
        cont = groups.get(ln["container_group_id"])
        if tgt is None or cont is None or tgt["kind"] == "trash" or cont["kind"] == "trash":
            continue
        desired = ntpath.join(group_dir(cont["id"]), tgt["name"] + ".lnk")
        target = to_unc(group_dir(tgt["id"]))
        if _link_exists(desired, target, exists, read_link):
            reserved.add(nrm(desired))
            continue  # такой ярлык уже лежит в папке: повторное применение не плодит копии
        dst = unique_path(desired, taken_file)
        reserved.add(nrm(dst))
        shortcuts.append(Op("shortcut", target, dst))

    # переименования идут раньше rmdir: путь папки под переименованной — уже новый.
    # Сама переименованная папка не опустеет (иначе её не переименовывали бы) — без rmdir.
    renamed_srcs = {nrm(r.src) for r in renames}
    rmdirs = [Op("rmdir", None, _after_renames(d, renames, nrm)) for d in rmdir_paths
              if nrm(d) not in renamed_srcs]

    return Plan(
        ops=moves + renames + shortcuts + rmdirs,
        summary={"moves": n_files, "dirs": len(moves) - n_files, "to_trash": to_trash,
                 "to_unsorted": to_unsorted, "links": len(shortcuts), "rmdirs": len(rmdirs),
                 "renames": n_renames, "renames_skipped": renames_skipped,
                 "skipped_dirs": skipped_dirs},
    )


def _under(child_n: str, parent_n: str) -> bool:
    """child строго внутри parent (оба нормализованы)."""
    return child_n.startswith(parent_n.rstrip("\\") + "\\")


def _after_renames(path: str, renames: list[Op], nrm) -> str:
    """Путь после выполнения переименований (в их порядке: глубже — раньше)."""
    for r in renames:
        rs, pn = nrm(r.src), nrm(path)
        if pn == rs:
            path = r.dst
        elif _under(pn, rs):
            path = r.dst + path[len(r.src.rstrip("\\")):]
    return path


def _plan_renames(items, wanted, moves, in_place, rmdir_paths, reserved, implicit, exists,
                  is_dir, holds_dest, inside_by_chain, inside_by_path, renamed_on_disk,
                  nrm, ndir) -> tuple[list[Op], int]:
    """Операции `rename` для переименованных элементов, которые сами не переезжают:
    потомки переносимых целиком папок и раскрытые нераспределённые папки (по содержимому).

    src — путь, где элемент окажется после всех переносов (префикс переносимой папки-предка
    заменён её dst); dst — тот же каталог с новым именем, конфликт — « (N)». Порядок —
    глубже по src раньше: путь потомка считается до переименования предка.
    Второе значение — сколько переименований выполнено не будет (папка держит назначение,
    внутри стоит элемент на месте, конфликт имён вернул текущее имя)."""
    wanted_ids = {f["id"] for f, _, _ in wanted}
    cands, skipped = [], 0
    for f in items:
        if f.get("new_name") and f["id"] not in wanted_ids:
            if is_dir(f) and holds_dest(f):
                skipped += renamed_on_disk(f)
            else:
                cands.append(f)
    if not cands:
        return [], skipped

    dir_moves = {nrm(o.src): o.dst for o in moves if o.kind == "move_dir"}
    move_dst = {nrm(o.src): o.dst for o in moves}

    def future(p: str) -> str:
        """Путь после всех переносов: ближайшая переносимая папка-предок заменяет префикс."""
        if not dir_moves:
            return p
        t = p
        while True:
            parent = ndir(t)
            if parent == t:
                return p
            t = parent
            d = dir_moves.get(nrm(t))
            if d is not None:
                return d + p[len(t.rstrip("\\")):]

    rmdir_set = {nrm(d) for d in rmdir_paths}

    def emptied(f: dict) -> bool:
        """Раскрытая папка опустеет и будет удалена rmdir: каждый известный потомок уезжает
        наружу (сам или с переносимой папкой между ним и f) или сам — папка под rmdir."""
        fn = nrm(f["path"])
        if fn not in rmdir_set:
            return False
        for e in items:
            en = nrm(e["path"])
            if not _under(en, fn) or (is_dir(e) and en in rmdir_set):
                continue
            t = en
            while t != fn and _under(t, fn):
                d = move_dst.get(t)
                if d is not None and not (nrm(d) == fn or _under(nrm(d), fn)):
                    break  # уезжает наружу
                t = ndir(t)
            else:
                return False  # остаётся
        return True

    taken_future: set[str] | None = None

    def taken(p: str) -> bool:
        nonlocal taken_future
        n = nrm(p)
        if n in reserved or n in implicit or exists(p):
            return True
        if taken_future is None:  # будущие пути известных элементов, едущих внутри папок
            taken_future = {nrm(future(e["path"])) for e in items if e["id"] not in wanted_ids}
        return n in taken_future

    in_place_n = [nrm(p) for p in in_place]
    planned: list[Op] = []
    for f in cands:
        if (is_dir(f) and f.get("loaded") and not (inside_by_chain(f) or inside_by_path(f))
                and emptied(f)):
            continue
        src = future(f["path"])
        own = nrm(src)
        desired = ntpath.join(ndir(src), f["new_name"])
        dst = unique_path(desired, lambda p, own=own: nrm(p) != own and taken(p), is_dir=is_dir(f))
        if dst == src:
            skipped += renamed_on_disk(f)
            continue
        if is_dir(f) and any(_under(ipn, own) for ipn in in_place_n):
            skipped += renamed_on_disk(f)
            continue  # внутри элемент, который должен остаться на месте: имя папки не меняем
        reserved.add(nrm(dst))
        planned.append(Op("rename", src, dst, f["id"]))
    planned.sort(key=lambda o: (-nrm(o.src).count("\\"), o.file_id))
    return planned, skipped

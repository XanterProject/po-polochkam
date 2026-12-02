"""Репозиторий состояния: группы, файлы, теги, ярлыки, настройки."""
import json
import math
import re
import sqlite3

TRASH_NAME = "!УДАЛЕНИЕ!"

_FORBIDDEN_CHARS = re.compile(r'[\\/:*?"<>|]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}

DEFAULT_SETTINGS = {
    "sources": [],
    "destination": None,
    "scan_interval_min": 10,
    "theme": "dark",
    "camera": {"x": 0, "y": 0, "zoom": 1},
}

_GROUP_COLS = "id, parent_id, name, kind, x, y, color, collapsed, w, h"
_FILE_COLS = (
    "id, path, source_root, rel_path, name, ext, size, mtime_ns, group_id, kind, parent_id, loaded, x, y, new_name, converted_group_id"
)
_UPDATABLE_GROUP_FIELDS = {"name", "x", "y", "color", "collapsed", "parent_id", "w", "h"}


# не больше стольких параметров в одном IN (...): безопасно для любой сборки SQLite
MAX_SQL_PARAMS = 900


def chunks(seq: list, size: int = MAX_SQL_PARAMS):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


class ValidationError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _key(name: str) -> str:
    return name.casefold()


MIN_GROUP_W = 220
MIN_GROUP_H = 120
UNSORTED_NAME = "Не распределённое"
# служебные папки в корне назначения: пользовательская группа с таким именем
# смешала бы свои файлы с корзиной или нераспределёнными
_SERVICE_TOP_LEVEL = {_key(TRASH_NAME), _key(UNSORTED_NAME)}


class State:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        with self.conn:
            row = self.conn.execute("SELECT id FROM groups WHERE kind='trash'").fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO groups(parent_id, name, kind) VALUES (NULL, ?, 'trash')", (TRASH_NAME,)
                )

    # ---------- чтение ----------

    def group_dicts(self, where: str = "", params: tuple = ()) -> list:
        rows = self.conn.execute(f"SELECT {_GROUP_COLS} FROM groups {where} ORDER BY id", params).fetchall()
        tags: dict = {}
        for r in self.conn.execute("SELECT group_id, tag_id FROM group_tags ORDER BY tag_id"):
            tags.setdefault(r["group_id"], []).append(r["tag_id"])
        return [
            {
                "id": r["id"], "parent_id": r["parent_id"], "name": r["name"], "kind": r["kind"],
                "x": r["x"], "y": r["y"], "w": r["w"], "h": r["h"], "color": r["color"],
                "collapsed": None if r["collapsed"] is None else bool(r["collapsed"]),
                "tags": tags.get(r["id"], []),
            }
            for r in rows
        ]

    def file_dicts(self, ids: list | None = None) -> list:
        if ids is None:
            rows = self.conn.execute(f"SELECT {_FILE_COLS} FROM files ORDER BY id").fetchall()
        else:
            if not ids:
                return []
            rows = []
            for part in chunks(list(dict.fromkeys(ids))):
                marks = ",".join("?" * len(part))
                rows += self.conn.execute(f"SELECT {_FILE_COLS} FROM files WHERE id IN ({marks})", part).fetchall()
            order = {fid: i for i, fid in enumerate(ids)}
            rows.sort(key=lambda r: order[r["id"]])
        tags: dict = {}
        for r in self.conn.execute("SELECT file_id, tag_id FROM file_tags ORDER BY tag_id"):
            tags.setdefault(r["file_id"], []).append(r["tag_id"])
        return [
            {**{k: r[k] for k in r.keys()}, "loaded": bool(r["loaded"]), "tags": tags.get(r["id"], [])}
            for r in rows
        ]

    def children(self, parent_id, source_root=None) -> list:
        """Элементы одного уровня: дети папки или элементы первого уровня (parent_id None)."""
        sql = "SELECT id FROM files WHERE parent_id IS ?"
        params: list = [parent_id]
        if source_root is not None:
            sql += " AND source_root=?"
            params.append(source_root)
        ids = [r["id"] for r in self.conn.execute(sql + " ORDER BY id", params)]
        return self.file_dicts(ids)

    def _group(self, gid: int) -> dict:
        found = self.group_dicts("WHERE id=?", (gid,))
        if not found:
            raise ValidationError("Группа не найдена")
        return found[0]

    def snapshot(self) -> dict:
        """Без ключа `scan` — его добавляет сервер."""
        return {
            "settings": self.get_settings(),
            "groups": self.group_dicts(),
            "files": self.file_dicts(),
            "tags": [dict(r) for r in self.conn.execute("SELECT id, name FROM tags ORDER BY id")],
            "links": [
                dict(r)
                for r in self.conn.execute("SELECT id, target_group_id, container_group_id FROM links ORDER BY id")
            ],
        }

    # ---------- настройки ----------

    def get_settings(self) -> dict:
        out = json.loads(json.dumps(DEFAULT_SETTINGS))
        for r in self.conn.execute("SELECT key, value FROM settings"):
            if r["key"] in out:
                out[r["key"]] = json.loads(r["value"])
        return out

    def set_settings(self, **kw) -> dict:
        for k, v in kw.items():
            if k not in DEFAULT_SETTINGS:
                raise ValidationError(f"Неизвестная настройка: {k}")
            if k == "theme" and v not in ("dark", "light"):
                raise ValidationError("Тема должна быть «dark» или «light»")
            if k == "scan_interval_min" and (not isinstance(v, int) or isinstance(v, bool) or v < 1):
                raise ValidationError("Интервал сканирования должен быть целым числом минут не меньше 1")
            if k == "sources" and (not isinstance(v, list) or not all(isinstance(s, str) for s in v)):
                raise ValidationError("Источники должны быть списком путей")
            if k == "destination" and v is not None and not isinstance(v, str):
                raise ValidationError("Назначение должно быть путём или пустым")
            if k == "camera" and not (isinstance(v, dict) and {"x", "y", "zoom"} <= set(v)):
                raise ValidationError("Камера должна содержать x, y и zoom")
        with self.conn:
            for k, v in kw.items():
                self.conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, json.dumps(v, ensure_ascii=False)),
                )
        return self.get_settings()

    # ---------- группы ----------

    def trash_group_id(self) -> int:
        return self.conn.execute("SELECT id FROM groups WHERE kind='trash'").fetchone()["id"]

    def _validate_name(self, name: str, parent_id, exclude_id=None) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Название группы не может быть пустым")
        if _FORBIDDEN_CHARS.search(name):
            raise ValidationError('Название группы не может содержать символы \\ / : * ? " < > |')
        if name.endswith(".") or name.endswith(" "):
            raise ValidationError("Название группы не может оканчиваться точкой или пробелом")
        if name.split(".")[0].strip().upper() in _RESERVED:
            raise ValidationError(f"Название «{name}» зарезервировано Windows")
        if parent_id is None and _key(name) in _SERVICE_TOP_LEVEL:
            raise ValidationError(
                f"Название «{name}» зарезервировано: так называется служебная папка назначения")
        for r in self.conn.execute(
            "SELECT id, name FROM groups WHERE parent_id IS ?", (parent_id,)
        ):
            if r["id"] != exclude_id and _key(r["name"]) == _key(name):
                raise ValidationError(f"Группа «{r['name']}» уже существует на этом уровне")

    def _check_parent(self, parent_id) -> None:
        if parent_id is None:
            return
        row = self.conn.execute("SELECT kind FROM groups WHERE id=?", (parent_id,)).fetchone()
        if row is None:
            raise ValidationError("Родительская группа не найдена")
        if row["kind"] == "trash":
            raise ValidationError("В группу «!УДАЛЕНИЕ!» нельзя вкладывать подгруппы")

    def create_group(self, name, parent_id=None, x=0.0, y=0.0, color=None) -> dict:
        self._check_parent(parent_id)
        self._validate_name(name, parent_id)
        if color is not None and not isinstance(color, str):
            raise ValidationError("Цвет должен быть строкой или пустым")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO groups(parent_id, name, kind, x, y, color) VALUES (?, ?, 'user', ?, ?, ?)",
                (parent_id, name, float(x), float(y), color),
            )
        return self._group(cur.lastrowid)

    def update_group(self, id, **fields) -> dict:
        unknown = set(fields) - _UPDATABLE_GROUP_FIELDS
        if unknown:
            raise ValidationError(f"Нельзя изменить поле: {', '.join(sorted(unknown))}")
        g = self._group(id)
        if g["kind"] == "trash" and ({"name", "parent_id"} & set(fields)):
            raise ValidationError("Группу «!УДАЛЕНИЕ!» нельзя переименовать или переместить")
        new_parent = fields.get("parent_id", g["parent_id"])
        new_name = fields.get("name", g["name"])
        if "parent_id" in fields:
            self._check_parent(new_parent)
            cur = new_parent
            while cur is not None:
                if cur == id:
                    raise ValidationError("Нельзя вложить группу в саму себя или в свою подгруппу")
                cur = self.conn.execute("SELECT parent_id FROM groups WHERE id=?", (cur,)).fetchone()["parent_id"]
        if "name" in fields or "parent_id" in fields:
            self._validate_name(new_name, new_parent, exclude_id=id)
        for dim, minimum in (("w", MIN_GROUP_W), ("h", MIN_GROUP_H)):
            v = fields.get(dim)
            if dim in fields and v is not None and (
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < minimum
            ):
                raise ValidationError(f"Минимальный размер группы по {'ширине' if dim == 'w' else 'высоте'} — {minimum}")
        values = dict(fields)
        if "collapsed" in values and values["collapsed"] is not None:
            values["collapsed"] = int(bool(values["collapsed"]))
        if values:
            cols = ", ".join(f"{k}=?" for k in values)
            with self.conn:
                self.conn.execute(f"UPDATE groups SET {cols} WHERE id=?", (*values.values(), id))
        return self._group(id)

    def disband_group(self, id) -> dict:
        g = self._group(id)
        if g["kind"] == "trash":
            raise ValidationError("Группу «!УДАЛЕНИЕ!» нельзя расформировать")
        parent = g["parent_id"]
        child_ids = [r["id"] for r in self.conn.execute("SELECT id FROM groups WHERE parent_id=?", (id,))]
        taken = {
            _key(r["name"])
            for r in self.conn.execute("SELECT name FROM groups WHERE parent_id IS ? AND id<>?", (parent, id))
        }
        for r in self.conn.execute("SELECT name FROM groups WHERE parent_id=?", (id,)):
            if parent is None and _key(r["name"]) in _SERVICE_TOP_LEVEL:
                raise ValidationError(
                    f"Нельзя расформировать: название «{r['name']}» зарезервировано на верхнем уровне")
            if _key(r["name"]) in taken:
                raise ValidationError(
                    f"Нельзя расформировать: на уровне выше уже есть группа «{r['name']}»"
                )
        file_ids = [r["id"] for r in self.conn.execute("SELECT id FROM files WHERE group_id=?", (id,))]
        link_ids = [
            r["id"]
            for r in self.conn.execute(
                "SELECT id FROM links WHERE target_group_id=? OR container_group_id=? ORDER BY id", (id, id)
            )
        ]
        with self.conn:
            self.conn.execute("UPDATE groups SET parent_id=? WHERE parent_id=?", (parent, id))
            self.conn.execute("UPDATE files SET group_id=? WHERE group_id=?", (parent, id))
            self.conn.execute("DELETE FROM links WHERE target_group_id=? OR container_group_id=?", (id, id))
            self.conn.execute("DELETE FROM groups WHERE id=?", (id,))
        children = [self._group(c) for c in child_ids]
        return {
            "upsert": {"groups": children, "files": self.file_dicts(file_ids)},
            "remove": {"groups": [id], "links": link_ids},
        }

    def group_path(self, id) -> list:
        path = []
        cur = id
        while cur is not None:
            row = self.conn.execute("SELECT name, parent_id FROM groups WHERE id=?", (cur,)).fetchone()
            if row is None:
                raise ValidationError("Группа не найдена")
            path.append(row["name"])
            cur = row["parent_id"]
        return path[::-1]

    # ---------- файлы ----------

    def assign_files(self, file_ids, group_id, x=None, y=None) -> list:
        """В группу или в панель — x, y сбрасываются; при group_id=None с x, y —
        в пустоту полотна (каждый следующий смещён на +24 по y)."""
        file_ids = list(file_ids)
        if group_id is not None:
            self._group(group_id)
        if group_id is None and (x is None) != (y is None):
            raise ValidationError("Координаты x и y нужно указывать вместе")
        if group_id is None and x is not None:
            for v in (x, y):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    raise ValidationError("Координаты должны быть конечными числами")
        void = group_id is None and x is not None and y is not None
        rows = [
            (group_id, float(x) if void else None, float(y) + 24 * i if void else None, f)
            for i, f in enumerate(file_ids)
        ]
        with self.conn:
            self.conn.executemany("UPDATE files SET group_id=?, x=?, y=? WHERE id=?", rows)
        return self.file_dicts(file_ids)

    # ---------- переименование и преобразование ----------

    @staticmethod
    def _validate_item_name(name) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Имя не может быть пустым")
        if len(name) > 255:
            raise ValidationError("Имя не может быть длиннее 255 символов")
        if _FORBIDDEN_CHARS.search(name):
            raise ValidationError('Имя не может содержать символы \\ / : * ? " < > |')
        if any(ord(ch) < 0x20 for ch in name):
            raise ValidationError("Имя не может содержать управляющие символы (табуляцию, перевод строки и т. п.)")
        if name.endswith(".") or name.endswith(" "):
            raise ValidationError("Имя не может оканчиваться точкой или пробелом")
        if name.split(".")[0].strip().upper() in _RESERVED:
            raise ValidationError(f"Имя «{name}» зарезервировано Windows")

    def rename_item(self, item_id, name) -> dict:
        row = self.conn.execute("SELECT name FROM files WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise ValidationError("Элемент не найден")
        self._validate_item_name(name)
        with self.conn:
            self.conn.execute(
                "UPDATE files SET new_name=? WHERE id=?", (None if name == row["name"] else name, item_id))
        return self.file_dicts([item_id])[0]

    def _free_group_name(self, name: str, parent_id) -> str:
        """Имя, свободное среди соседей: при конфликте добавляется « (2)», « (3)»…"""
        first = None
        for n in range(1, 1001):
            candidate = name if n == 1 else f"{name} ({n})"
            try:
                self._validate_name(candidate, parent_id)
                return candidate
            except ValidationError as e:
                first = first or e
        raise first

    def convert_item(self, item_id, color=None) -> dict:
        row = self.conn.execute(
            "SELECT name, new_name, kind, loaded, group_id, x, y FROM files WHERE id=?", (item_id,)
        ).fetchone()
        if row is None:
            raise ValidationError("Элемент не найден")
        if row["kind"] != "dir":
            raise ValidationError("Преобразовать можно только папку")
        if not row["loaded"]:
            raise ValidationError("Сначала раскройте папку")
        parent_id = row["group_id"]
        if parent_id is not None:
            if self.conn.execute("SELECT kind FROM groups WHERE id=?", (parent_id,)).fetchone()["kind"] != "user":
                raise ValidationError("Преобразовать можно только папку на поле")
            gx, gy = 0.0, 0.0  # как «Новая подгруппа»
        elif row["x"] is not None and row["y"] is not None:
            gx, gy = row["x"], row["y"]
        else:
            raise ValidationError("Преобразовать можно только папку на поле")
        if color is not None and not isinstance(color, str):
            raise ValidationError("Цвет должен быть строкой или пустым")
        name = self._free_group_name(row["new_name"] or row["name"], parent_id)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO groups(parent_id, name, kind, x, y, color) VALUES (?, ?, 'user', ?, ?, ?)",
                (parent_id, name, float(gx), float(gy), color),
            )
            gid = cur.lastrowid
            self.conn.execute(
                "INSERT INTO group_tags(group_id, tag_id) SELECT ?, tag_id FROM file_tags WHERE file_id=?",
                (gid, item_id),
            )
            kids = [
                r["id"] for r in self.conn.execute(
                    "SELECT id FROM files WHERE parent_id=? AND group_id IS NULL AND (x IS NULL OR y IS NULL) "
                    "ORDER BY id", (item_id,))
            ]
            self.conn.executemany("UPDATE files SET group_id=?, x=NULL, y=NULL WHERE id=?", [(gid, k) for k in kids])
            self.conn.execute(
                "UPDATE files SET group_id=NULL, x=NULL, y=NULL, converted_group_id=? WHERE id=?", (gid, item_id))
        return {"upsert": {"groups": [self._group(gid)], "files": self.file_dicts([item_id] + kids)}}

    # ---------- теги ----------

    def _tag(self, tag_id) -> dict:
        row = self.conn.execute("SELECT id, name FROM tags WHERE id=?", (tag_id,)).fetchone()
        if row is None:
            raise ValidationError("Тег не найден")
        return dict(row)

    def _validate_tag_name(self, name, exclude_id=None) -> str:
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Название тега не может быть пустым")
        name = name.strip()
        for r in self.conn.execute("SELECT id, name FROM tags"):
            if r["id"] != exclude_id and _key(r["name"]) == _key(name):
                raise ValidationError(f"Тег «{r['name']}» уже существует")
        return name

    def create_tag(self, name) -> dict:
        name = self._validate_tag_name(name)
        with self.conn:
            cur = self.conn.execute("INSERT INTO tags(name) VALUES (?)", (name,))
        return self._tag(cur.lastrowid)

    def update_tag(self, id, name) -> dict:
        self._tag(id)
        name = self._validate_tag_name(name, exclude_id=id)
        with self.conn:
            self.conn.execute("UPDATE tags SET name=? WHERE id=?", (name, id))
        return self._tag(id)

    def delete_tag(self, id) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM tags WHERE id=?", (id,))

    def _tag_target(self, tag_id, target, ids) -> tuple:
        self._tag(tag_id)
        if target == "group":
            ids = list(ids)
            for gid in ids:
                if self._group(gid)["kind"] == "trash":
                    raise ValidationError("Группе «!УДАЛЕНИЕ!» нельзя ставить теги")
            return "group_tags", "group_id", ids
        if target == "file":
            return "file_tags", "file_id", list(ids)
        raise ValidationError("Тег можно назначить только группе или файлу")

    def attach_tag(self, tag_id, target, ids) -> None:
        table, col, ids = self._tag_target(tag_id, target, ids)
        with self.conn:
            self.conn.executemany(
                f"INSERT OR IGNORE INTO {table}({col}, tag_id) VALUES (?, ?)", [(i, tag_id) for i in ids]
            )

    def detach_tag(self, tag_id, target, ids) -> None:
        table, col, ids = self._tag_target(tag_id, target, ids)
        with self.conn:
            self.conn.executemany(f"DELETE FROM {table} WHERE {col}=? AND tag_id=?", [(i, tag_id) for i in ids])

    # ---------- ярлыки ----------

    def _link(self, link_id) -> dict:
        row = self.conn.execute(
            "SELECT id, target_group_id, container_group_id FROM links WHERE id=?", (link_id,)
        ).fetchone()
        if row is None:
            raise ValidationError("Ярлык не найден")
        return dict(row)

    def _check_link_groups(self, target_id, container_id) -> None:
        for gid in (target_id, container_id):
            if self._group(gid)["kind"] == "trash":
                raise ValidationError("Ярлыки на группу «!УДАЛЕНИЕ!» и внутри неё невозможны")
        if target_id == container_id:
            raise ValidationError("Нельзя положить ярлык группы в неё саму")

    def create_link(self, target_group_id, container_group_id) -> dict:
        self._check_link_groups(target_group_id, container_group_id)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO links(target_group_id, container_group_id) VALUES (?, ?)",
                (target_group_id, container_group_id),
            )
        return self._link(cur.lastrowid)

    def move_link(self, id, container_group_id) -> dict:
        link = self._link(id)
        self._check_link_groups(link["target_group_id"], container_group_id)
        with self.conn:
            self.conn.execute("UPDATE links SET container_group_id=? WHERE id=?", (container_group_id, id))
        return self._link(id)

    def delete_link(self, id) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM links WHERE id=?", (id,))

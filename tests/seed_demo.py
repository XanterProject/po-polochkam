"""Демо-БД для проверки полотна: 30 000 файлов, 200 групп, без реальных папок.

Использование: python tests/seed_demo.py <путь к state.db>
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sorter import db  # noqa: E402
from sorter.state import State  # noqa: E402

SOURCE = r"\\demo-server\share\Входящие"
EXTS = ["pdf", "docx", "xlsx", "jpg", "png", "txt", "zip", "dwg", ""]
WORDS = ["Отчёт", "Договор", "Счёт", "Акт", "Смета", "План", "Фото", "Схема", "Письмо", "Протокол",
         "Приказ", "Заявка", "Report", "Invoice", "Scan"]


def seed(path: str, n_files: int = 30000, n_groups: int = 200, seed_value: int = 1) -> dict:
    rnd = random.Random(seed_value)
    conn = db.connect(path)
    st = State(conn)
    groups = []
    cols = 10
    n_top = n_groups - 50  # 150 верхнего уровня, 50 вложенных
    for i in range(n_top):
        x = (i % cols) * 700
        y = (i // cols) * 900
        groups.append(st.create_group(f"Группа {i + 1:03d}", None, x, y)["id"])
    for i in range(n_groups - n_top):
        parent = groups[i * 3 % n_top]
        groups.append(st.create_group(f"Подгруппа {i + 1:02d}", parent)["id"])
    # первые 60 групп — маленькие (≤ 50 файлов, раскрыты), три большие принудительно раскрыты
    small, rest = groups[:60], groups[60:]
    for gid in groups[:3]:
        st.update_group(gid, collapsed=False)
    for j, gid in enumerate(groups[:2]):  # высокие раскрытые группы — отдельной колонкой справа
        st.update_group(gid, x=(cols + j) * 700, y=0)
    sizes = {gid: rnd.randint(3, 40) for gid in small}
    sizes[groups[0]] = sizes[groups[1]] = 400  # раскрытые большие группы
    unsorted = 3000
    left = n_files - unsorted - sum(sizes.values())
    for j, gid in enumerate(rest):
        sizes[gid] = left // len(rest) + (1 if j < left % len(rest) else 0)
    rows = []
    k = 0
    order = [gid for gid in groups for _ in range(sizes.get(gid, 0))] + [None] * unsorted
    for gid in order:
        k += 1
        ext = rnd.choice(EXTS)
        name = f"{rnd.choice(WORDS)} {k:05d}" + (f".{ext}" if ext else "")
        rel = f"Папка {k % 97:02d}\\{name}"
        rows.append((SOURCE + "\\" + rel, SOURCE, rel, name, ext,
                     rnd.randint(1, 10 ** 7), 1_700_000_000_000_000_000 + k, gid))
    with conn:
        conn.executemany(
            "INSERT INTO files(path, source_root, rel_path, name, ext, size, mtime_ns, group_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.close()
    return {"files": len(rows), "groups": len(groups)}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Использование: python tests/seed_demo.py <путь к state.db>")
    print(seed(sys.argv[1]))

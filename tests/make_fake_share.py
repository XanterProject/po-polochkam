"""Локальная копия-«шара» для сквозной проверки применения.

Использование: python tests/make_fake_share.py [каталог]   (по умолчанию — новая временная папка)
Печатает JSON с путями. Создаёт <каталог>/share/src (вложенность, кириллица, одинаковые имена
в разных папках, папка, которая опустеет после переноса) и <каталог>/share/out (назначение,
уже содержит Документы/conflict.pdf — перенос одноимённого файла получит суффикс « (2)»).
"""
import json
import os
import sys
import tempfile

# (относительный путь в src через «/», содержимое)
SRC_FILES = [
    ("Договоры/2024/договор №1.pdf", "dogovor"),
    ("Договоры/2024/дубль.txt", "dup-dogovory"),
    ("Отчёты/Q1/отчёт.docx", "otchet"),
    ("Отчёты/Q1/дубль.txt", "dup-otchety"),
    ("Фото/Лето/фото 1.jpg", "foto1"),
    ("Прочее/нераспр.txt", "unsorted-top"),
    ("Прочее/вложенная/глубоко.txt", "unsorted-deep"),
    ("Мусор/старое.tmp", "trash1"),
    ("Мусор/подпапка/хлам.tmp", "trash2"),
    ("conflict.pdf", "from-source"),
]
OUT_FILES = [("Документы/conflict.pdf", "already-at-destination")]


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def make(base: str | None = None) -> dict:
    base = os.path.abspath(base or tempfile.mkdtemp(prefix="fake_share_"))
    src = os.path.join(base, "share", "src")
    out = os.path.join(base, "share", "out")
    os.makedirs(src, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    for rel, text in SRC_FILES:
        _write(os.path.join(src, *rel.split('/')), text)
    for rel, text in OUT_FILES:
        _write(os.path.join(out, *rel.split('/')), text)
    return {"base": base, "src": src, "out": out}


if __name__ == "__main__":
    print(json.dumps(make(sys.argv[1] if len(sys.argv) > 1 else None), ensure_ascii=False, indent=2))

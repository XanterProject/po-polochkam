"""Готовит релиз для workflow .github/workflows/release.yml: проверяет, что в
CHANGELOG.md есть раздел нужной версии, достаёт из лога pytest число
пройденных тестов, собирает zip-архив и текст заметок к релизу (раздел
CHANGELOG + строка «Тестов: N пройдено» — она нигде не хранится в репозитории,
только в заметках к релизу и в сводке запуска).

Запуск: python prepare_release.py vX.Y.Z путь-к-логу-pytest
"""
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
NAME = "po-polochkam"
ROOT_FILES = {"run.bat", "requirements.txt", "README.md", "LICENSE", "CHANGELOG.md"}
FOLDERS = ("sorter/", "web/")
SKIP = ("web/js/tests/", "web/tests.html")


def release_files() -> list[str]:
    """Только отслеживаемые git файлы, нужные для работы программы."""
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True).stdout
    tracked = set(out.decode("utf-8").split("\0")) | ROOT_FILES
    return sorted(f for f in tracked
                  if f in ROOT_FILES or (f.startswith(FOLDERS) and not f.startswith(SKIP)))


def changelog_section(version: str) -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        sys.exit(f"В CHANGELOG.md нет раздела «## {version}» — добавьте его и повторите.")
    return m.group(1).strip()


def tests_passed(log_path: Path) -> int:
    text = log_path.read_text(encoding="utf-8", errors="replace")
    found = re.findall(r"(\d+) passed", text)
    if not found:
        sys.exit("Не удалось прочитать число пройденных тестов из лога pytest — релиз не собран.")
    return int(found[-1])


def build_zip(version: str) -> Path:
    target = ROOT / "dist" / f"{NAME}-{version}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in release_files():
            data = (ROOT / name).read_bytes()
            if name.endswith(".bat"):  # cmd.exe нужны переводы строк CRLF
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            archive.writestr(f"{NAME}/{name}", data)
    return target


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("Использование: prepare_release.py vX.Y.Z путь-к-логу-pytest")
    version, log_path = sys.argv[1], Path(sys.argv[2])
    if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
        sys.exit(f"Тег «{version}» не похож на vX.Y.Z — релиз не собран.")

    notes = changelog_section(version)
    passed = tests_passed(log_path)
    archive = build_zip(version)

    full_notes = f"{notes}\n\nТестов: {passed} пройдено\n"
    notes_path = ROOT / "dist" / f"notes-{version}.md"
    notes_path.write_text(full_notes, encoding="utf-8", newline="\n")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## Релиз {version}\n\n**Тестов пройдено: {passed}**\n\nАрхив: `{archive.name}`\n")

    print(f"Архив:   {archive}\nЗаметки: {notes_path}\nТестов:  {passed}")


if __name__ == "__main__":
    main()

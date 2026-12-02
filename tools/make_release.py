"""Сборка релиза: полный прогон тестов, число пройденных в CHANGELOG, zip и заметки.

Запуск из любой папки: .venv\\Scripts\\python tools\\make_release.py v1.0.0
"""
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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


def run_tests() -> int:
    """Прогнать весь набор; вернуть число пройденных, при любой неудаче — выйти."""
    # С __COMPAT_LAYER (её ставит Windows запущенным из некоторых программ) Edge перезапускает сам
    # себя: браузерные тесты не получают вывод, а процессы остаются висеть.
    env = {k: v for k, v in os.environ.items() if k.upper() != "__COMPAT_LAYER"}
    proc = subprocess.Popen([sys.executable, "-m", "pytest"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    lines = []
    for line in proc.stdout:
        print(line, end="", flush=True)
        lines.append(line)
    if proc.wait() != 0:
        sys.exit("Тесты не прошли — релиз не собран.")
    passed = re.findall(r"(\d+) passed", "".join(lines[-5:]))
    if not passed:
        sys.exit("Не удалось прочитать число пройденных тестов — релиз не собран.")
    return int(passed[-1])


def section_pattern(version: str) -> re.Pattern:
    return re.compile(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", re.M | re.S)


def update_changelog(version: str, passed: int) -> str:
    """Вписать «Тестов: N пройдено» в раздел версии; вернуть текст раздела."""
    path = ROOT / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    match = section_pattern(version).search(text)
    body = re.sub(r"^Тестов: .*\n?", "", match.group(1), flags=re.M).strip()
    body = f"{body}\n\nТестов: {passed} пройдено"
    tail = text[match.end(1):]
    text = text[:match.start(1)] + f"\n{body}\n" + ("\n" + tail if tail else "")
    path.write_text(text, encoding="utf-8", newline="\n")
    return body


def build_zip(version: str) -> Path:
    target = ROOT / "dist" / f"{NAME}-{version}.zip"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in release_files():
            data = (ROOT / name).read_bytes()
            if name.endswith(".bat"):  # cmd.exe нужны переводы строк CRLF
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            archive.writestr(f"{NAME}/{name}", data)
    return target


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2 or not re.fullmatch(r"v\d+\.\d+\.\d+", sys.argv[1]):
        sys.exit("Использование: python tools/make_release.py vX.Y.Z")
    version = sys.argv[1]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if not section_pattern(version).search(changelog):
        sys.exit(f"В CHANGELOG.md нет раздела «## {version}» — добавьте его и повторите.")

    passed = run_tests()
    notes = update_changelog(version, passed)
    archive = build_zip(version)
    notes_path = ROOT / "dist" / f"notes-{version}.md"
    notes_path.write_text(notes + "\n", encoding="utf-8", newline="\n")

    print(f"\nАрхив:   {archive}\nЗаметки: {notes_path}\n\n{notes}")


if __name__ == "__main__":
    main()

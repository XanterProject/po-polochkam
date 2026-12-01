"""Общие помощники для путей Windows."""
import ntpath

LONG_PATH_LIMIT = 240


def long_path(path: str) -> str:
    """Префикс длинных путей — только для вызова ОС (в БД/журнале пути обычные)."""
    if len(path) <= LONG_PATH_LIMIT or path.startswith("\\\\?\\"):
        return path
    p = ntpath.normpath(path)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + ntpath.abspath(p)

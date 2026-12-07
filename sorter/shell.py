"""Действия Windows: открыть файл, показать в Проводнике, свойства, ярлыки, выбор папки.

Все функции бросают исключение при ошибке; молча ничего не глотается.
"""
import contextlib
import datetime
import os
import stat as stat_module
import subprocess
import threading

from .paths import long_path as _long


def _require_exists(path: str) -> str:
    path = os.path.normpath(path)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return path


def open_file(path: str) -> None:
    os.startfile(_require_exists(path))


def reveal(path: str) -> None:
    path = _require_exists(path)
    # Проводник капризен: ключ и путь в кавычках — одной строкой команды.
    subprocess.Popen(f'explorer /select,"{path}"', stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def properties(path: str) -> None:
    """Открыть стандартное окно «Свойства». Возвращается сразу, не дожидаясь закрытия.

    Окно принадлежит вызывающему процессу: в долгоживущем сервере остаётся открытым,
    при завершении процесса закрывается.
    """
    import win32con
    from win32com.shell import shell as win_shell, shellcon

    path = _require_exists(path)
    win_shell.ShellExecuteEx(
        lpVerb="properties",
        fMask=shellcon.SEE_MASK_INVOKEIDLIST,
        lpFile=path,
        nShow=win32con.SW_SHOW,  # по умолчанию в pywin32 0 = SW_HIDE
    )


@contextlib.contextmanager
def _com():
    """COM нужно инициализировать в каждом потоке (применение идёт в рабочем потоке)."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def _wscript_shell(dynamic: bool = False):
    """WScript.Shell: сначала раннее связывание (gencache.EnsureDispatch), при любой
    ошибке (в т. ч. повреждённый gen_py-кеш) - позднее (dynamic.Dispatch).

    С dynamic=True сразу берётся позднее связывание (запасной путь при записи).
    """
    import win32com.client
    import win32com.client.dynamic

    if not dynamic:
        try:
            return win32com.client.gencache.EnsureDispatch("WScript.Shell")
        except Exception:
            pass
    return win32com.client.dynamic.Dispatch("WScript.Shell")


def _try_both(action):
    """Выполнить action(shell) на раннем связывании; если упало - один раз на позднем.
    COM-объекты живут только внутри action: к CoUninitialize их уже нет."""
    try:
        return action(_wscript_shell())
    except Exception:
        return action(_wscript_shell(dynamic=True))


def _write_lnk(lnk: str, target: str) -> None:
    def action(shell):
        sc = shell.CreateShortcut(lnk)  # регистр важен для раннего связывания
        sc.TargetPath = target
        sc.WorkingDirectory = target
        sc.Save()

    _try_both(action)


def _read_lnk(lnk: str) -> str:
    return _try_both(lambda shell: shell.CreateShortcut(lnk).TargetPath)


def create_shortcut(lnk: str, target: str) -> None:
    lnk = os.path.abspath(lnk)
    if os.path.exists(lnk):
        raise FileExistsError(lnk)
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    with _com():
        _write_lnk(lnk, target)
    if not os.path.exists(lnk):
        raise OSError(f"ярлык не создан: {lnk}")


def read_shortcut(lnk: str) -> str:
    lnk = _require_exists(lnk)
    with _com():
        return _read_lnk(lnk)


def pick_folder(initial: str | None = None) -> str | None:
    """Диалог выбора папки в отдельном потоке со своим Tk. None, если отмена."""
    result: dict = {}

    def run():
        try:
            import tkinter
            from tkinter import filedialog

            root = tkinter.Tk()
            try:
                root.withdraw()
                root.attributes("-topmost", True)
                kwargs = {"parent": root, "mustexist": True}
                if initial:
                    kwargs["initialdir"] = initial
                chosen = filedialog.askdirectory(**kwargs)
            finally:
                root.destroy()
            result["path"] = os.path.normpath(chosen) if chosen else None
        except BaseException as e:  # передать в вызывающий поток
            result["error"] = e

    t = threading.Thread(target=run, name="pick_folder", daemon=True)
    t.start()
    t.join()
    if "error" in result:
        raise result["error"]
    return result.get("path")


_ATTRS = (("readonly", "FILE_ATTRIBUTE_READONLY"), ("hidden", "FILE_ATTRIBUTE_HIDDEN"),
          ("system", "FILE_ATTRIBUTE_SYSTEM"), ("archive", "FILE_ATTRIBUTE_ARCHIVE"))


def _iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def stat_info(path: str) -> dict:
    """Свойства для панели: вид, расширение, размер (None у папок), даты ISO, атрибуты Windows."""
    st = os.stat(_long(path))  # FileNotFoundError, если нет
    is_dir = stat_module.S_ISDIR(st.st_mode)
    bits = getattr(st, "st_file_attributes", 0)
    return {
        "name": os.path.basename(os.path.normpath(path)) or path,
        "path": path,
        "kind": "dir" if is_dir else "file",
        "ext": "" if is_dir else os.path.splitext(path)[1].lower(),
        "size": None if is_dir else st.st_size,
        "ctime": _iso(st.st_ctime), "mtime": _iso(st.st_mtime), "atime": _iso(st.st_atime),
        "attrs": [name for name, const in _ATTRS if bits & getattr(stat_module, const, 0)],
    }


def dir_size(path: str, cancelled=lambda: False):
    """Обход папки: (размер, файлов, папок) или None, если отменили. Ссылки не раскрываются;
    нечитаемые подпапки пропускаются (ошибка корня пробрасывается)."""
    size = files = dirs = 0
    stack = [path]
    while stack:
        d = stack.pop()
        if cancelled():
            return None
        try:
            with os.scandir(_long(d)) as it:
                for e in it:
                    if cancelled():
                        return None
                    try:
                        st = e.stat(follow_symlinks=False)
                        if getattr(st, "st_file_attributes", 0) & stat_module.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue  # junction/symlink: не раскрываем и не считаем
                        if e.is_dir(follow_symlinks=False):
                            dirs += 1
                            stack.append(os.path.join(d, e.name))
                        else:
                            files += 1
                            size += st.st_size
                    except OSError:
                        continue
        except OSError:
            if d == path:
                raise
    return size, files, dirs

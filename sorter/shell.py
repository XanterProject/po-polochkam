"""Действия Windows: открыть файл, показать в Проводнике, свойства, ярлыки, выбор папки.

Все функции бросают исключение при ошибке; молча ничего не глотается.
"""
import contextlib
import os
import subprocess
import threading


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
    subprocess.Popen(f'explorer /select,"{path}"')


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


def _write_lnk(lnk: str, target: str) -> None:
    # COM-объекты живут только внутри этой функции: к CoUninitialize их уже нет
    import win32com.client

    sc = win32com.client.Dispatch("WScript.Shell").CreateShortCut(lnk)
    sc.TargetPath = target
    sc.WorkingDirectory = target
    sc.Save()


def _read_lnk(lnk: str) -> str:
    import win32com.client

    sc = win32com.client.Dispatch("WScript.Shell").CreateShortCut(lnk)
    return sc.TargetPath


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

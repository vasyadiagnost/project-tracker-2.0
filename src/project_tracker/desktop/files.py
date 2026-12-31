"""File-dialog capabilities. A bridge command never supplies a local path."""
import os
from pathlib import Path
import stat
import sys


def _dialog(folder, initial=None):
    import webview
    if len(webview.windows) != 1:
        raise ValueError("Откройте диалог из окна приложения.")
    choices = webview.windows[0].create_file_dialog(
        webview.FileDialog.FOLDER if folder else webview.FileDialog.OPEN,
        directory=str(initial or ""), allow_multiple=False,
        file_types=() if folder else ("Файл клиента Google (*.json)",))
    return Path(choices[0]) if choices else None


def _local(path):
    if (not path.is_absolute() or path.anchor.startswith(("\\\\", "//"))
            or ".." in path.parts or ":" in str(path)[len(path.anchor):]):
        raise ValueError("Выберите локальный путь.")
    if sys.platform == "win32":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise ValueError("Нужен локальный диск.")
    for base in (*reversed(path.parents), path):
        info = base.lstat()
        if path != base and not stat.S_ISDIR(info.st_mode):
            raise ValueError("Некорректная папка.")
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Ссылки и перенаправления в пути запрещены.")
    return info


def _open(path):
    if sys.platform == "win32":
        os.startfile(str(path), "explore")
    elif sys.platform == "darwin":
        from AppKit import NSWorkspace
        if not NSWorkspace.sharedWorkspace().openFile_(str(path)):
            raise OSError()
    else:
        raise ValueError("Открытие папки недоступно в этой системе.")


def choose_google_client():
    path = _dialog(False)
    if path is None:
        return None
    info = _local(path)
    if (path.suffix.lower() != ".json" or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_size > 65536):
        raise ValueError("Выберите JSON-файл клиента Google для компьютера.")
    with path.open("rb") as src:
        if not os.path.samestat(info, os.fstat(src.fileno())):
            raise ValueError("Выбранный файл изменился.")
        return src.read(65537)


class ReportsFolder:
    def __init__(self, root):
        self.default = root / "exports"
        self.path = self.default
        self.identity = None

    def choose(self):
        path = _dialog(True, self.path if self.path.is_dir() else None)
        if path:
            info = _local(path)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("Выберите папку.")
            self.path, self.identity = path, info
        return {"folder": str(self.path), "changed": bool(path)}

    def target(self):
        if self.identity:
            try:
                if not os.path.samestat(self.identity, _local(self.path)):
                    raise OSError()
            except OSError:
                raise ValueError("Папка отчётов изменилась. Выберите её заново.") from None
        return self.path

    def reveal(self):
        from project_tracker.infrastructure.exports import _directory
        folder = self.target()
        info = _directory(folder)
        if not os.path.samestat(info, _local(folder)):
            raise ValueError("Папка отчётов изменилась.")
        try:
            _open(folder)
        except OSError:
            raise ValueError("Не удалось открыть папку отчётов.") from None
        return {"opened": True}

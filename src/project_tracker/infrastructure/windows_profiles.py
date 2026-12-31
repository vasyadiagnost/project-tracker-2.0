"""Fixed Windows locations shared with the isolated MAX helper (standard library only)."""
import os
from pathlib import Path
import stat


WORK = "Work"
ACCEPTANCE = "ProjectTracker-Acceptance"


def windows_profile(name: str) -> Path:
    """Resolve a profile identifier, never an arbitrary path or a legacy fallback."""
    base = Path(os.environ["LOCALAPPDATA"])
    if name == WORK:
        root = base / "ProjectTracker" / WORK
    elif name == ACCEPTANCE:
        root = base / ACCEPTANCE
    else:
        raise ValueError("Неизвестный профиль Project Tracker.")
    if not base.is_absolute() or base.anchor.startswith(("\\\\", "//")) or ".." in base.parts:
        raise ValueError("Проверьте папку локальных данных Windows.")
    # Validate before the profile lock, SQLite creation and calendar startup.
    # Work must never resolve to the old profile or to the acceptance directory.
    for folder in (*reversed(root.parents), root):
        try:
            info = folder.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Папка профиля не может быть ссылкой или файлом.")
    return root

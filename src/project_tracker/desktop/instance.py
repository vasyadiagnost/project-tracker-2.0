"""A per-profile kernel lock. OS releases it even after an unclean exit."""
from contextlib import contextmanager
from pathlib import Path
import sys


@contextmanager
def exclusive(profile: Path):
    if profile.is_symlink() or profile.is_junction():
        raise ValueError("Папка профиля не может быть ссылкой")
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = profile / "tracker.lock"
    if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_file()):
        raise ValueError("Проверьте файл блокировки")
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if sys.platform=="win32":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("В этом профиле уже запущен Project Tracker или файл недоступен") from exc
        yield

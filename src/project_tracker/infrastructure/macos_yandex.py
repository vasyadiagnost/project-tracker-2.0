"""CalDAV profile protection for macOS. Keys never leave the local login Keychain on disk."""
from contextlib import suppress
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile
from threading import RLock

from .macos_vault import _Keys

_SERVICE = "local.projecttracker.yandex.v1"
_HEADER = b"PTYA\x01"
# SecKeychainSetUserInteractionAllowed is process-wide. MAX uses a separate helper.
_LOCK = RLock()


class CalendarKeys(_Keys):
    def __init__(self, path, *, interactive=False):
        scope = "account" if path.name == "yandex-calendar.sealed" else "links"
        super().__init__(scope + "/" + sha256(os.fsencode(path.parent)).hexdigest(), interactive)

    def _query(self, sec):
        query = super()._query(sec)
        query[sec.kSecAttrService] = _SERVICE
        return query


def _check(path):
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
            or parent.st_mode & 0o022 or path.parent.resolve(strict=True) != path.parent):
        raise PermissionError
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise PermissionError
    return info


def _aad(path, keys):
    return _HEADER + f"{_SERVICE}/{keys.account}/{path.name}".encode()


def read(path, limit=65536):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    info = _check(path)
    if not info or not len(_HEADER) + 28 < info.st_size <= limit:
        raise ValueError
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        if not os.path.samestat(info, os.fstat(f.fileno())):
            raise ValueError
        data = f.read(limit + 1)
    if not data.startswith(_HEADER) or len(data) != info.st_size or _check(path) != info:
        raise ValueError
    keys = CalendarKeys(path)
    with _LOCK:
        key = keys.read()
    if key is None:
        raise PermissionError
    i = len(_HEADER)
    try:
        return AESGCM(key).decrypt(data[i:i+12], data[i+12:], _aad(path, keys))
    except InvalidTag:
        raise ValueError from None


def install(path, value, *, replace, limit):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    before = _check(path)
    if before and not replace:
        raise FileExistsError
    # Only an explicit first connection can add a key. Never regenerate a lost
    # association or create a new identity for a folder with existing links.
    initial = not replace and path.name in ("yandex-calendar.sealed", "yandex-link.sealed")
    keys = CalendarKeys(path, interactive=initial)
    with _LOCK:
        key = keys.read()
        if path.name == "yandex-link.sealed" and initial and (
                key is not None or any(path.parent.glob("yandex-sync-*.sealed"))):
            raise PermissionError
        created = key is None
        if created:
            if not initial:
                raise PermissionError
            key = keys.create()
        try:
            nonce = os.urandom(12)
            aad = _aad(path, keys)
            data = _HEADER + nonce + AESGCM(key).encrypt(nonce, value, aad)
            if (not value or len(data) > limit or CalendarKeys(path).read() != key
                    or AESGCM(key).decrypt(nonce, data[len(_HEADER)+12:], aad) != value):
                raise ValueError
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".yandex-", suffix=".sealed",
                                             delete_on_close=False) as tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                written = os.fstat(tmp.fileno())
                tmp.close()
                temp = Path(tmp.name)
                if (not os.path.samestat(_check(temp), written) or temp.read_bytes() != data
                        or _check(path) != before):
                    raise ValueError
                if before:
                    os.replace(temp, path)
                else:
                    # POSIX rename can overwrite an unrelated file. link is exclusive.
                    os.link(temp, path, follow_symlinks=False)
        except Exception:
            if created and _check(path) is None:
                with suppress(Exception):
                    keys.remove()
            raise


def disconnect(path):
    if path.name != "yandex-calendar.sealed":
        raise ValueError
    with _LOCK:
        before = _check(path)
        if before is not None:
            CalendarKeys(path, interactive=True).remove()
            if _check(path) != before:
                raise ValueError
            path.unlink()

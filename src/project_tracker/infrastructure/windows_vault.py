"""Windows user-bound encryption and isolated MAX state. No browser dependency."""
import ctypes
import json
import os
from pathlib import Path
import stat
import tempfile


def protect_user(value: bytes, *, decrypt: bool) -> bytes:
    """DPAPI CurrentUser. Never enable LOCAL_MACHINE, UI or a plaintext fallback."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32.dll", winmode=0x800)
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob)]
    transform.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(value)
    source, result = Blob(len(value), ctypes.addressof(buffer)), Blob()
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError("Windows DPAPI")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


_LIMIT = 8 * 1024 * 1024
_ORIGIN = "https://web.max.ru"


def _max_only(payload):
    """The isolated login may not be used to persist unrelated websites."""
    if not isinstance(payload, dict):
        raise ValueError("state")
    cookies = [c for c in payload.get("cookies", []) if isinstance(c, dict)
               and c.get("domain") in ("web.max.ru", ".web.max.ru", "max.ru", ".max.ru")]
    origins = [o for o in payload.get("origins", []) if isinstance(o, dict) and o.get("origin") == _ORIGIN
               and (o.get("localStorage") or o.get("indexedDB"))]
    if not cookies and not origins:
        raise ValueError("empty")
    return dict(cookies=cookies, origins=origins)


class MaxVault:
    def __init__(self, root):
        self.root = Path(root)
        self.file = self.root / "max-login.dpapi"

    def _check(self):
        if (not self.root.is_absolute() or ".." in self.root.parts
                or self.root.anchor.startswith(("//", "\\\\")) or ":" in str(self.root)[len(self.root.anchor):]):
            raise ValueError("profile")
        for parent in (*reversed(self.root.parents), self.root):
            info = parent.lstat()
            if (not stat.S_ISDIR(info.st_mode) or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("profile")
        try:
            info = self.file.lstat()
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("file")
        return info

    def exists(self):
        return self._check() is not None

    def forget(self):
        if self.exists():
            self.file.unlink()

    def _decode(self, data):
        if not 0 < len(data) <= _LIMIT:
            raise ValueError("size")
        payload = json.loads(protect_user(data, decrypt=True))
        if (not isinstance(payload, dict) or payload.get("v") != 1 or payload.get("site") != _ORIGIN
                or payload.get("profile") != self.root.name):
            raise ValueError("state")
        return _max_only(payload.get("state"))

    def load(self):
        info = self._check()
        if info is None:
            return None
        with self.file.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("file")
            return self._decode(stream.read(_LIMIT + 1))

    def save(self, payload):
        # Write only ciphertext, and check that this user can decrypt it before replacing a prior login.
        before = self._check()
        state = _max_only(payload)
        raw = json.dumps(dict(v=1, site=_ORIGIN, profile=self.root.name, state=state),
                         allow_nan=False, separators=(",", ":")).encode()
        if len(raw) > _LIMIT:
            raise ValueError("size")
        data = protect_user(raw, decrypt=False)
        if self._decode(data) != state:
            raise ValueError("verification")
        tmp = tempfile.NamedTemporaryFile(dir=self.root, prefix=".max-", suffix=".dpapi", delete=False)
        try:
            with tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            if Path(tmp.name).read_bytes() != data or self._check() != before:
                raise ValueError("changed")
            os.replace(tmp.name, self.file)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

"""MAX state for macOS. A local Keychain item holds only the encryption key."""
from contextlib import contextmanager, suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from .windows_vault import MaxVault as _StateFile, _LIMIT, _ORIGIN, _max_only


_SERVICE = "local.projecttracker.max.login.v1"
_HEADER = b"PTMAX\x01"
_LOCKED = "Нет доступа к Связке ключей. Разблокируйте её и проверьте доступ Project Tracker."


@contextmanager
def _keychain(interactive):
    """Only a headed, manually opened session may display Keychain prompts."""
    try:
        import Security as sec
        if interactive:
            yield sec
            return
        # This runs only inside the single-use helper. Suppress both the
        # file-based keychain unlock UI and authentication by SecItem.
        status, previous = sec.SecKeychainGetUserInteractionAllowed(None)
        if status != 0 or sec.SecKeychainSetUserInteractionAllowed(False) != 0:
            raise PermissionError
        try:
            yield sec
        finally:
            if sec.SecKeychainSetUserInteractionAllowed(previous) != 0:
                raise PermissionError
    except Exception:
        raise PermissionError(_LOCKED) from None


class _Keys:
    def __init__(self, account, interactive):
        self.account = account
        self.interactive = interactive

    def _query(self, sec):
        # The file-based login keychain supports an unsigned source checkout
        # and a local ad-hoc .app without provisioning or iCloud sync.
        return {sec.kSecClass: sec.kSecClassGenericPassword, sec.kSecAttrService: _SERVICE,
                sec.kSecAttrAccount: self.account, sec.kSecAttrSynchronizable: False}

    def read(self):
        with _keychain(self.interactive) as sec:
            query = self._query(sec)
            query.update({sec.kSecReturnData: True, sec.kSecMatchLimit: sec.kSecMatchLimitOne})
            if not self.interactive:
                query[sec.kSecUseAuthenticationUI] = sec.kSecUseAuthenticationUIFail
            status, found = sec.SecItemCopyMatching(query, None)
            if status == sec.errSecItemNotFound:
                return None
            if status != 0 or found is None or len(found) != 32:
                raise PermissionError
            return bytes(found)

    def create(self):
        if not self.interactive:
            raise PermissionError(_LOCKED)
        with _keychain(True) as sec:
            from Foundation import NSData
            key = os.urandom(32)
            item = self._query(sec)
            item[sec.kSecValueData] = NSData.dataWithBytes_length_(key, len(key))
            status, _ = sec.SecItemAdd(item, None)
            if status != 0:
                raise PermissionError
            return key

    def remove(self):
        if not self.interactive:
            raise PermissionError(_LOCKED)
        with _keychain(True) as sec:
            status = sec.SecItemDelete(self._query(sec))
            if status not in (0, sec.errSecItemNotFound):
                raise PermissionError


class MaxVault(_StateFile):
    """Reuse the path, hard-link, size and origin checks of the Windows vault.

    No Keychain operation is performed by construction, exists() or _check().
    Automatic delivery opens the vault with interactive=False and cannot write.
    """

    def __init__(self, root, *, interactive=True):
        super().__init__(root)
        self.file = self.root / "max-login.sealed"
        account = sha256(os.fsencode(self.root)).hexdigest()
        self._keys = _Keys(account, interactive)
        self._aad = _HEADER + f"{_SERVICE}/{account}/{_ORIGIN}".encode()

    def _check(self):
        info = super()._check()
        if hasattr(os, "getuid"):
            directory = self.root.lstat()
            if (directory.st_uid != os.getuid() or directory.st_mode & 0o022 or
                    info and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
                raise PermissionError(_LOCKED)
        return info

    def _decode(self, data):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        i = len(_HEADER)
        if not i + 12 + 16 < len(data) <= _LIMIT or not data.startswith(_HEADER):
            raise ValueError("state")
        key = self._keys.read()
        if key is None:
            raise PermissionError(_LOCKED)
        try:
            raw = AESGCM(key).decrypt(data[i:i+12], data[i+12:], self._aad)
            return _max_only(json.loads(raw))
        except Exception:
            raise ValueError("state") from None

    def save(self, payload):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if not self._keys.interactive:
            raise PermissionError(_LOCKED)
        before = self._check()
        state = _max_only(payload)
        raw = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if len(raw) + len(_HEADER) + 12 + 16 > _LIMIT:
            raise ValueError("size")
        key = self._keys.read()
        if key is None and before is not None:
            raise PermissionError(_LOCKED)
        created = key is None
        if created:
            key = self._keys.create()
        try:
            nonce = os.urandom(12)
            ciphertext = _HEADER + nonce + AESGCM(key).encrypt(nonce, raw, self._aad)
            if self._decode(ciphertext) != state:
                raise ValueError("verification")
            with tempfile.NamedTemporaryFile(dir=self.root, prefix=".max-", suffix=".sealed",
                                             delete_on_close=False) as tmp:
                tmp.write(ciphertext)
                tmp.flush()
                os.fsync(tmp.fileno())
                path = Path(tmp.name)
                written = os.fstat(tmp.fileno())
                tmp.close()
                if (not os.path.samestat(path.lstat(), written) or path.read_bytes() != ciphertext
                        or self._check() != before):
                    raise ValueError("changed")
                os.replace(path, self.file)
        except Exception:
            if created and self._check() is None:
                with suppress(Exception):
                    self._keys.remove()
            raise

    def forget(self):
        before = self._check()
        self._keys.remove()
        if before is not None:
            if self._check() != before:
                raise ValueError("changed")
            self.file.unlink()

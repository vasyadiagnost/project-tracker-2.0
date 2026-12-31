"""One selected CalDAV calendar, guarded manual and background deadline changes."""
from datetime import datetime, UTC
from functools import wraps
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
from threading import Event, Lock, Timer
from time import monotonic
from zoneinfo import ZoneInfo

from . import yandex_events as events
from .calendar_events import parse_events
from .calendar_common import _bounds, _exists, _read, _sign
from .windows_vault import protect_user
from .yandex_dav import Dav, DavAuthError, DavError

_MAC = sys.platform == "darwin"
_SUPPORTED = _MAC or sys.platform == "win32"
_SUFFIX = ".sealed" if _MAC else ".dpapi"
_HELP = "https://id.yandex.ru/security/app-passwords"


class YandexError(ValueError):
    """Only public, fixed error messages can cross the desktop bridge."""


def _operation(method):
    @wraps(method)
    def protected(self, *args):
        with self._lock:
            if self._closed.is_set():
                raise YandexError("Приложение закрывается.")
            try:
                return method(self, *args)
            except DavAuthError:
                self._denied = True
                raise YandexError("Яндекс отклонил доступ. Проверьте логин и пароль приложения «Календарь». "
                                  "При сохранённом входе отключите его и подключитесь заново.") from None
            except PermissionError:
                if _MAC:
                    raise YandexError("Проверьте доступ к профилю и Связке ключей macOS.") from None
                raise YandexError("Проверьте доступ к папке профиля Windows.") from None
            except (DavError, YandexError):
                raise
            except (ValueError, KeyError, TypeError, OverflowError, OSError, RecursionError, AttributeError):
                raise YandexError("Не удалось обработать данные Яндекс Календаря. Проверьте профиль и настройки.") from None
    return protected


def _identity(login, password):
    if (not isinstance(login, str) or not re.fullmatch(r"[a-zA-Z0-9._+-]{1,128}(?:@[a-zA-Z0-9.-]{1,128})?",login.strip())
            or not isinstance(password, str) or len(password) > 256):
        raise YandexError("Укажите почту или логин Яндекса и пароль приложения.")
    secret = password.replace(" ", "")
    if not re.fullmatch(r"[!-~]{1,128}", secret):
        raise YandexError("Введите пароль приложения «Календарь».")
    return login.strip(), secret


def _state(month, account=None):
    return dict(supported=_SUPPORTED, connected=bool(account), month=month,
                auto=bool(account and account.get("auto") is True),
                calendar=account["name"] if account else "", meetings=[], changes=[], updated=None, skipped=0)


def _unseal(path):
    if _MAC:
        from .macos_yandex import read
        return read(path)
    return protect_user(_read(path), decrypt=True)


def _install(path, value, *, replace=False, limit=65536):
    if _MAC:
        from .macos_yandex import install
        return install(path, value, replace=replace, limit=limit)
    encrypted = protect_user(value, decrypt=False)
    if not encrypted or len(encrypted) > limit:
        raise YandexError("Windows не удалось защитить настройки Яндекса.")
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".yandex-", suffix=".dpapi", delete=False)
    try:
        with temp:
            temp.write(encrypted)
            temp.flush()
            os.fsync(temp.fileno())
        if _exists(path):
            if replace:
                os.replace(temp.name, path)
                return
            raise YandexError("Подключение Яндекса изменилось. Проверьте настройки.")
        # Windows rename is exclusive and publishes a complete file in this directory.
        os.rename(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _owner(account):
    login = account["login"]
    return login if "@" in login else login + "@yandex.ru"


class _Links:
    """Store only keyed digests of the last agreed date/title, never event data.

    Yandex drops custom X-properties. An unresolved PUT needs a positive
    readback or a human decision before another write, even after restart.
    """
    LIMIT = 4 * 1024 * 1024

    def __init__(self, root, key):
        self.file = root / ("yandex-sync-" + _sign(key,"links") + _SUFFIX)
        self.key = key
        self.data = {}
        if _exists(self.file):
            if _MAC:
                from .macos_yandex import read
                self.data = json.loads(read(self.file, self.LIMIT))
            else:
                info = self.file.lstat()
                with self.file.open("rb") as f:
                    if not os.path.samestat(info, os.fstat(f.fileno())) or not 0 < info.st_size <= self.LIMIT:
                        raise ValueError
                    self.data = json.loads(protect_user(f.read(self.LIMIT), decrypt=True))
            if not isinstance(self.data, dict) or not all(
                    re.fullmatch("[0-9a-f]{64}", k) and re.fullmatch("[0-9a-f]{64}|pending", v)
                    for k, v in self.data.items()):
                raise ValueError

    def get(self, path):
        return self.data.get(_sign(self.key, "path", path))

    def set(self, path, row=None):
        self.data[_sign(self.key, "path", path)] = (
            events._base(self.key, path, row["date"], row["title"]) if row else "pending")

    def save(self):
        _install(self.file, json.dumps(self.data).encode(), replace=True, limit=self.LIMIT)


class YandexCalendar:
    def __init__(self, root: Path):
        self.root = root
        self._closed = Event()
        self._lock = Lock()
        self._session = secrets.token_bytes(32)
        self._pending = self._timer = None
        self._denied = False

    def close(self):
        self._closed.set()
        with self._lock:
            self._clear()

    def _clear(self):
        self._pending = None
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _expire(self, ticket):
        with self._lock:
            if self._pending and self._pending[0] == ticket:
                self._clear()

    def _files(self):
        if (not _SUPPORTED or not self.root.is_absolute() or ".." in self.root.parts
                or self.root.anchor.startswith(("//", "\\\\"))):
            raise YandexError("Для подключения нужен локальный профиль Project Tracker.")
        for path in (*reversed(self.root.parents), self.root):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise YandexError("Проверьте папку профиля Project Tracker.")
        return self.root / ("yandex-calendar" + _SUFFIX), self.root / ("yandex-link" + _SUFFIX)

    @staticmethod
    def help():
        if not _SUPPORTED:
            raise YandexError("Откройте раздел «Пароли приложений» в Яндекс ID.")
        if _MAC:
            from AppKit import NSWorkspace
            from Foundation import NSURL
            if not NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(_HELP)):
                raise YandexError("Откройте раздел «Пароли приложений» в Яндекс ID.")
        else:
            os.startfile(_HELP)
        return dict(opened=True)

    @_operation
    def cancel(self):
        self._clear()
        return dict(cancelled=True)

    @_operation
    def discover(self, login, password):
        self._clear()
        account, _ = self._files()
        if _exists(account):
            raise YandexError("Сначала отключите прежнее подключение Яндекса.")
        login, secret = _identity(login, password)
        choices = {}
        for folder in Dav(login, secret).discover():
            name = " ".join(folder["name"].split())[:256]
            choices[secrets.token_hex(16)] = dict(name=name or "Без названия", path=folder["path"])
        if not choices:
            raise YandexError("У аккаунта нет доступных календарей для встреч.")
        if self._closed.is_set():
            raise YandexError("Подключение отменено.")
        ticket = secrets.token_bytes(16)
        self._pending = (ticket, monotonic()+300, login, secret, choices)
        self._timer = Timer(300, self._expire, (ticket,))
        self._timer.daemon = True
        self._timer.start()
        return dict(choices=[dict(id=k, name=v["name"]) for k,v in choices.items()])

    @_operation
    def connect(self, choice, month, auto=False):
        _bounds(month)
        account, link = self._files()
        if _exists(account):
            raise YandexError("Отключите уже настроенный календарь.")
        pending = self._pending
        self._clear()
        if not pending or pending[1] < monotonic() or not isinstance(choice,str) or choice not in pending[4]:
            raise YandexError("Выберите календарь из нового списка Яндекса.")
        selected = dict(pending[4][choice], v=1, login=pending[2], secret=pending[3], auto=auto is True)
        if not _exists(link):
            _install(link, secrets.token_bytes(32))
        self._key(link, selected)
        _install(account, json.dumps(selected, ensure_ascii=False).encode("utf-8"))
        self._session = secrets.token_bytes(32)
        self._denied = False
        return _state(month, selected)

    @staticmethod
    def _key(link, account):
        secret = _unseal(link)
        if len(secret) != 32:
            raise YandexError("Не удалось проверить ключ связи календаря.")
        return _sign(secret, "yandex", account["path"]).encode("ascii")

    def _load(self, file):
        account = json.loads(_unseal(file))
        if (account.get("v") != 1 or not isinstance(account["name"], str)
                or not isinstance(account["path"],str) or not account["path"].endswith("/")):
            raise YandexError("Проверьте настройки Яндекс Календаря.")
        _identity(account["login"], account["secret"])
        return account

    def _active(self, month, zone):
        first, after = _bounds(month)
        if self._denied:
            raise YandexError("Обмен остановлен после отказа Яндекса. Отключите календарь и проверьте данные входа.")
        file, link = self._files()
        if not _exists(file):
            raise YandexError("Сначала подключите Яндекс Календарь в настройках.")
        account = self._load(file)
        key = self._key(link, account)
        client = Dav(account["login"], account["secret"])
        session = _sign(self._session, month, zone, account["path"]).encode()
        return first, after, account, key, client, session

    @_operation
    def request(self, action, month, zone, rows):
        if action == "status" and not _SUPPORTED:
            return _state(month)
        file, _ = self._files()
        if action == "disconnect":
            self._clear()
            if _MAC:
                from .macos_yandex import disconnect
                disconnect(file)
            elif _exists(file):
                file.unlink()
            self._denied = False
            self._session = secrets.token_bytes(32)
            return _state(month)
        if action == "status":
            if not _exists(file):
                return _state(month)
            try:
                return _state(month, self._load(file))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                return dict(_state(month), unreadable=True)
        if action in ("enable_auto","disable_auto"):
            account = self._load(file)
            account["auto"] = action == "enable_auto"
            _install(file, json.dumps(account).encode(), replace=True)
            self._session = secrets.token_bytes(32)
            return _state(month, account)
        if action not in ("sync", "background"):
            raise YandexError("Неизвестная команда Яндекс Календаря.")
        first, after, account, key, client, session = self._active(month, zone)
        if action == "background" and not account.get("auto"):
            return _state(month, account)
        folder = account["path"]
        tz = ZoneInfo(zone) if zone else None
        state = _state(month, account)
        paths = {events.resource(key, folder, row):row for row in rows}
        if len(paths) > 1000:
            raise YandexError("Слишком много активных сроков для одной сверки Яндекса.")
        # Read linked resources independently of the visible month to catch cross-month moves.
        remote = {item["path"]:item for item in client.tracked(folder, list(paths))} if paths else {}
        represented = set()
        links = _Links(self.root, key)
        dirty = False
        for path, row in paths.items():
            item = remote.get(path)
            change = events.difference(key, session, row, path, item,
                                       owner=_owner(account), base=links.get(path))
            if item and not change and links.get(path) != events._base(key, path, row["date"], row["title"]):
                links.set(path, row)
                dirty = True
            if item and (not change or change["action"] != "blocked"):
                represented.add(path)
            if change and (action == "background" or row["date"].startswith(month) or (change["remote"] or "").startswith(month)):
                state["changes"].append(change)
        if dirty:
            links.save()
        if action == "background":
            return state
        if self._closed.is_set():
            raise YandexError("Загрузка отменена.")
        deadline = monotonic()+15
        items = client.window(folder, first, after)
        for item in items:
            if self._closed.is_set() or monotonic() > deadline:
                raise YandexError("Загрузка встреч Яндекса прервана.")
            if item["path"] in represented:
                continue
            try:
                meetings, skipped = parse_events(item["raw"], first, after, tz)
            except ValueError:
                state["skipped"] += 1
                continue
            state["meetings"].extend(meetings)
            state["skipped"] += skipped
            if len(state["meetings"]) > 5000:
                raise YandexError("Слишком много встреч за месяц.")
        state["meetings"].sort(key=lambda m:(m["date"],m.get("time",""),m["title"]))
        return dict(state, updated=datetime.now(UTC).isoformat())

    def _transfer(self, month, zone, rows, task, token, *, write):
        row = next((r for r in rows if r["id"] == task), None)
        if row is None or not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{64}",token):
            raise YandexError("Задача изменилась. Сверьте календарь заново.")
        _, _, account, key, client, session = self._active(month, zone)
        folder = account["path"]
        path = events.resource(key, folder, row)
        def current():
            found = client.tracked(folder, [path])
            if not found:
                return None
            if len(found) != 1 or found[0]["path"] != path:
                raise YandexError("Яндекс вернул другой объект. Сверьте календарь заново.")
            return found[0]
        item = current()
        owner = _owner(account)
        links = _Links(self.root, key)
        try:
            change = events.checked_difference(key, session, row, path, item, token,
                                               owner=owner, base=links.get(path))
        except ValueError:
            raise YandexError("Срок или событие Яндекса изменились. Сверьте календарь заново.") from None
        if self._closed.is_set():
            raise YandexError("Перенос отменён.")
        if not write:
            if not change["remote"] or change["remote"] == row["date"]:
                raise YandexError("В Яндексе нет нового срока.")
            return change["remote"]
        raw = events.render(key, path, row, item, owner=owner)
        links.set(path)
        links.save()
        client.put(folder, path, raw, item["etag"] if item else None)
        saved = current()
        if saved is None or events.difference(key, session, row, path, saved, owner=owner) is not None:
            raise YandexError("Запись не подтверждена. Перед новой попыткой проверьте календарь Яндекса.")
        links.set(path, row)
        links.save()
        return dict(changed=True)

    @_operation
    def remote_due(self, month, zone, rows, task, token):
        return self._transfer(month, zone, rows, task, token, write=False)

    @_operation
    def push(self, month, zone, rows, task, token):
        return self._transfer(month, zone, rows, task, token, write=True)

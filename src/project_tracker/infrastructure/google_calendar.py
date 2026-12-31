"""Opt-in Google Calendar sync. Credentials and meeting details stay outside the tracker DB."""
import base64
from datetime import UTC, date, datetime, timedelta
import hashlib
import hmac
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import tempfile
from threading import Event, Lock
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo


_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"
_EVENTS = "/calendar/v3/calendars/primary/events"
_FIELDS = ("id,etag,summary,start,end,status,visibility,extendedProperties/private,"
           "recurrence,recurringEventId,attendees(responseStatus),attendeesOmitted,organizer(self),eventType")
_DAY = timedelta(days=1)
_LIMIT = 64 * 1024
_LOGIN_TIMEOUT = 5 * 60
_SUPPORTED = sys.platform == "win32"


class CalendarError(ValueError):
    """Only fixed messages may cross the desktop bridge."""


def _dpapi(value: bytes, *, decrypt: bool) -> bytes:
    from .windows_vault import protect_user
    try:
        return protect_user(value, decrypt=decrypt)
    except OSError:
        raise CalendarError("Не удалось использовать защиту Windows. Проверьте профиль и подключение.") from None


def _exists(path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(item.st_mode) or item.st_nlink != 1
            or getattr(item, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise CalendarError("Для Google Календаря нужны обычные файлы в профиле.")
    return True


def _read(path):
    if not _exists(path):
        raise CalendarError("Проверьте настройку Google Календаря.")
    info = path.lstat()
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())) or info.st_nlink != 1:
            raise CalendarError("Файл подключения изменился. Повторите попытку.")
        raw = stream.read(_LIMIT + 1)
    if not raw or len(raw) > _LIMIT:
        raise CalendarError("Проверьте размер файла подключения Google.")
    return raw


def _credential(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,8192}", value):
        raise CalendarError("Проверьте разрешения Google и подключитесь заново.")
    return value


def _client(raw):
    try:
        if not isinstance(raw, bytes) or len(raw) > _LIMIT:
            raise ValueError
        data = json.loads(raw)["installed"]
        client = data["client_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,240}\.apps\.googleusercontent\.com", client):
            raise ValueError
        # Ignore all URLs and redirect URIs supplied by the file.
        result = dict(client_id=client)
        if data.get("client_secret"):
            result["client_secret"] = _credential(data["client_secret"])
        return result
    except (ValueError, KeyError, TypeError, RecursionError):
        raise CalendarError("Проверьте JSON Google. Нужен OAuth-клиент для настольного приложения.") from None


def _install(path, value):
    encrypted = _dpapi(value, decrypt=False)
    if not encrypted or len(encrypted) > _LIMIT:
        raise CalendarError("Не удалось защитить настройки Google.")
    with path.open("xb") as stream:
        stream.write(encrypted)
        stream.flush()
        os.fsync(stream.fileno())


def _save(path, client_id, refresh):
    body = json.dumps(dict(client=client_id, scope=_SCOPE, refresh=_credential(refresh))).encode()
    encrypted = _dpapi(body, decrypt=False)
    if not encrypted or len(encrypted) > _LIMIT:
        raise CalendarError("Не удалось защитить ключ Google.")
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".calendar-", suffix=".dpapi", delete=False)
    try:
        with temp:
            temp.write(encrypted)
            temp.flush()
            os.fsync(temp.fileno())
        _exists(path)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _load(path, client_id):
    data = json.loads(_dpapi(_read(path), decrypt=True))
    if data["client"] != client_id or data["scope"] != _SCOPE:
        raise CalendarError("Настройки Google изменились. Отключите календарь и подключитесь заново.")
    return _credential(data["refresh"])


def _callback(raw, host, nonce):
    """Accept just the matching local GET. Never echo parameters into a page or a log."""
    try:
        head, _ = raw.split(b"\r\n\r\n", 1)
        first, *headers = head.decode("ascii").split("\r\n")
        method, target, version = first.split(" ")
        hosts = [h.split(":", 1)[1].strip() for h in headers if h.lower().startswith("host:")]
        if method != "GET" or version not in ("HTTP/1.1", "HTTP/1.0") or hosts != [host]:
            return None
        parsed = urlsplit(target)
        if not target.startswith("/?") or parsed.path != "/" or parsed.fragment:
            return None
        query = parse_qs(parsed.query, max_num_fields=16, keep_blank_values=True)
        state = query.get("state", [])
        if len(state) != 1 or not secrets.compare_digest(state[0], nonce):
            return None
        if "error" in query:
            return ""
        codes = query.get("code", [])
        if len(codes) == 1 and re.fullmatch(r"[!-~]{1,4096}", codes[0]):
            return codes[0]
    except (TypeError, ValueError):
        pass
    return None


def _authorize(client_id, closed):
    verifier, nonce = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.settimeout(.3)
        host = f"127.0.0.1:{listener.getsockname()[1]}"
        redirect = f"http://{host}/"
        args = dict(client_id=client_id, response_type="code", scope=_SCOPE, state=nonce,
                    redirect_uri=redirect, code_challenge_method="S256", code_challenge=challenge,
                    access_type="offline", prompt="select_account consent")
        if closed.is_set():
            raise CalendarError("Подключение отменено.")
        os.startfile(_AUTH + "?" + urlencode(args))
        deadline = monotonic() + _LOGIN_TIMEOUT
        while monotonic() < deadline and not closed.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(1)
                raw = b""
                try:
                    while b"\r\n\r\n" not in raw and len(raw) < 16384:
                        chunk = conn.recv(2048)
                        if not chunk or closed.is_set() or monotonic() >= deadline:
                            break
                        raw += chunk
                except OSError:
                    continue
                code = _callback(raw, host, nonce)
                status = b"400 Bad Request" if code is None else b"200 OK"
                try:
                    conn.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Type: text/plain; charset=utf-8\r\n"
                                 b"Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\n"
                                 b"Connection: close\r\n\r\n" +
                                 "Закройте эту вкладку и вернитесь в Project Tracker.".encode())
                except OSError:
                    pass
            if code is None:
                continue
            if not code or closed.is_set():
                raise CalendarError("Подключение Google отменено.")
            return dict(grant_type="authorization_code", code=code, code_verifier=verifier, redirect_uri=redirect)
    if closed.is_set():
        raise CalendarError("Подключение отменено.")
    raise CalendarError("За пять минут вход не завершён. Нажмите «Войти через Google» ещё раз.")


def _request(*, credentials=None, query=None, bearer=None, event_id=None, payload=None, etag=None):
    """Two fixed TLS destinations, no redirects, proxy inheritance, key log or remote error body."""
    if credentials is not None:
        host, path, method = "oauth2.googleapis.com", "/token", "POST"
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        body = urlencode(credentials).encode("ascii")
    else:
        host, path, method = "www.googleapis.com", _EVENTS, "GET"
        headers = {"Authorization": "Bearer " + _credential(bearer)}
        body = None
        if event_id is not None:
            if not re.fullmatch(r"pt[0-9a-f]{64}", event_id):
                raise CalendarError("Некорректный идентификатор события.")
            path += "/" + event_id
        if payload is not None:
            if event_id:
                if not isinstance(etag, str) or not re.fullmatch(r'"[!-~]{1,250}"', etag):
                    raise CalendarError("Нет подтверждённой версии события.")
                headers["If-Match"] = etag
                method = "PATCH"
            else:
                method = "POST"
            headers["Content-Type"] = "application/json; charset=utf-8"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        path += "?" + urlencode(query)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    conn = HTTPSConnection(host, timeout=10, context=context)
    try:
        conn.request(method, path, body=body, headers=headers)
        with conn.getresponse() as response:
            if response.status == 404 and event_id and method == "GET":
                return None
            if response.status in (409, 410, 412):
                raise CalendarError("Событие удалено или изменилось. Обновите календарь и проверьте снова.")
            if response.status == 401 or response.status == 400 and credentials is not None:
                raise CalendarError("Google отклонил доступ. Проверьте настройки и подключитесь заново.")
            if response.status == 403:
                raise CalendarError("Google отклонил запрос. Проверьте Calendar API и доступ приложения.")
            if response.status not in (200, 201):
                raise CalendarError("Google Календарь недоступен. Повторите попытку позже.")
            limit = _LIMIT if credentials is not None else 1024 * 1024
            data = response.read(limit + 1)
            if len(data) > limit:
                raise CalendarError("Слишком большой ответ Google Календаря.")
            return json.loads(data)
    finally:
        conn.close()


def _token(client, grant):
    reply = _request(credentials={**client, **grant})
    if (reply.get("token_type", "").lower() != "bearer" or reply.get("scope", _SCOPE) != _SCOPE):
        raise CalendarError("Google вернул неожиданные права доступа. Подключение отклонено.")
    return _credential(reply["access_token"]), reply.get("refresh_token")


def _bounds(month):
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise CalendarError("Укажите месяц календаря.")
    first = date.fromisoformat(month + "-01")
    after = (first.replace(day=28) + 4 * _DAY).replace(day=1)
    return first, after


def _local(value, zone):
    stamp = datetime.fromisoformat(value["dateTime"])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=ZoneInfo(value["timeZone"]))
    return stamp.astimezone(zone)


def _entries(item, first, after, zone):
    if item.get("status") == "cancelled":
        return
    title = " ".join((item.get("summary") or "").split())[:512] or "Без названия"
    begin, end = item["start"], item["end"]
    all_day = "date" in begin
    if all_day:
        day, stop = date.fromisoformat(begin["date"]), date.fromisoformat(end["date"])
    else:
        start, finish = _local(begin, zone), _local(end, zone)
        if finish.astimezone(UTC) <= start.astimezone(UTC):
            raise CalendarError("Google вернул некорректный интервал встречи.")
        day, stop = start.date(), finish.date()
        if finish.time() != datetime.min.time():
            stop += _DAY
    day = max(day, first)
    while day < min(stop, after):
        entry = dict(kind="meeting", title=title, date=day.isoformat(), all_day=all_day)
        if not all_day:
            entry["time"] = start.strftime("%H:%M") if day == start.date() else "00:00"
            entry["until"] = finish.strftime("%H:%M") if day == finish.date() else "24:00"
        yield entry
        day += _DAY


def _pages(access, closed, **params):
    params.update(showDeleted="false", maxResults=250)
    pages = set()
    deadline = monotonic() + 45
    while True:
        if closed.is_set() or monotonic() > deadline:
            raise CalendarError("Загрузка встреч прервана.")
        result = _request(query=dict(params), bearer=access)
        yield from result.get("items", [])
        page = result.get("nextPageToken")
        if not page:
            return
        if page in pages or len(pages) >= 19:
            raise CalendarError("Не удалось получить все страницы календаря.")
        params["pageToken"] = _credential(page)
        pages.add(page)


def _meetings(access, first, after, zone, closed, linked):
    # Calendar all-day boundaries can differ from the display zone by over a day.
    output, ids = [], set()
    events = _pages(access, closed, singleEvents="true", orderBy="startTime",
                    timeMin=(first - 2 * _DAY).isoformat() + "T00:00:00Z",
                    timeMax=(after + 2 * _DAY).isoformat() + "T00:00:00Z",
                    fields="nextPageToken,items(id,status,summary,start,end)")
    for item in events:
        if item["id"] in ids or item["id"] in linked:
            continue
        ids.add(item["id"])
        output.extend(_entries(item, first, after, zone))
        if len(output) > 5000 or len(ids) > 5000:
            raise CalendarError("Слишком много встреч за месяц. Обновление отменено.")
    return sorted(output, key=lambda x: (x["date"], x.get("time", ""), x["title"]))


def _link(path, *, create=False):
    """Keep the per-profile signing key independent of the OAuth grant."""
    if create and not _exists(path):
        _install(path, secrets.token_bytes(32))
    key = _dpapi(_read(path), decrypt=True)
    if len(key) != 32:
        raise CalendarError("Некорректный ключ связи Google.")
    return key


def _sign(key, *parts):
    return hmac.digest(key, json.dumps(parts, sort_keys=True).encode(), "sha256").hex()


def _event_id(key, row):
    return "pt" + _sign(key, "event", row["id"])


def _event(key, row):
    uid = _event_id(key, row)
    due = date.fromisoformat(row["date"])
    title = row["title"]
    metadata = dict(ptProfile=_sign(key, "profile"), ptDate=due.isoformat(),
                    ptTitle=_sign(key, "title", title))
    metadata["ptProof"] = _sign(key, uid, metadata["ptDate"], metadata["ptTitle"])
    return dict(id=uid, summary=title, start=dict(date=due.isoformat()),
                end=dict(date=(due + _DAY).isoformat()), extendedProperties=dict(private=metadata))


def _validated(key, uid, item):
    """Accept only a signed, personal, single-day, single-occurrence Tracker event."""
    meta = item.get("extendedProperties", {}).get("private", {})
    proof = _sign(key, uid, meta.get("ptDate"), meta.get("ptTitle"))
    if (item.get("id") != uid or item.get("status") != "confirmed" or item.get("visibility") != "private"
            or item.get("eventType", "default") != "default"
            or not item.get("organizer", {}).get("self")
            or item.get("attendees") or item.get("attendeesOmitted")
            or item.get("recurrence") or item.get("recurringEventId")
            or meta.get("ptProfile") != _sign(key, "profile")
            or not isinstance(meta.get("ptProof"), str) or not meta["ptProof"].isascii()
            or not hmac.compare_digest(meta["ptProof"], proof)
            or not item.get("etag")):
        return None
    try:
        day = date.fromisoformat(item["start"]["date"])
        if item["end"]["date"] == (day + _DAY).isoformat():
            return day.isoformat()
    except (KeyError, ValueError, TypeError, OverflowError):
        pass
    return None


def _difference(key, session, row, item):
    uid = _event_id(key, row)
    change = dict(id=row["id"], title=row["title"], local=row["date"], remote=None, remote_title=None)
    if item is None:
        action = "create"
    else:
        remote = _validated(key, uid, item)
        if not remote:
            return dict(change, action="blocked")
        meta = item["extendedProperties"]["private"]
        title = item.get("summary", "")
        change.update(remote=remote, remote_title=title)
        if remote == row["date"] and title == row["title"]:
            return None
        # A local date accepted from Google can remain newer than the last export.
        # Ambiguity is always resolved in the UI, never by last writer wins.
        google_changed = remote != meta["ptDate"] or _sign(key, "title", title) != meta["ptTitle"]
        local_changed = row["date"] != meta["ptDate"] or _sign(key, "title", row["title"]) != meta["ptTitle"]
        if google_changed and (local_changed or title != row["title"]):
            action = "conflict"
        else:
            action = "pull" if google_changed else "update"
    version = item["etag"] if item else None
    return dict(change, action=action, token=_sign(session, uid, action, change, version))


def _compare(access, key, session, month, rows, closed):
    # No month filter on signed records. A move across a month boundary must retain its identity.
    items = _pages(access, closed, privateExtendedProperty="ptProfile=" + _sign(key, "profile"),
                   fields=f"nextPageToken,items({_FIELDS})")
    linked, changes, represented = {}, [], set()
    for item in items:
        if item["id"] in linked or len(linked) >= 5000:
            raise CalendarError("Не удалось однозначно определить события Project Tracker.")
        linked[item["id"]] = item
    for row in rows:
        uid = _event_id(key, row)
        item = linked.get(uid)
        change = _difference(key, session, row, item)
        if item and (not change or change["action"] != "blocked"):
            represented.add(uid)
        if change and (row["date"].startswith(month) or (change["remote"] or "").startswith(month)):
            changes.append(change)
    return changes, represented


def _recheck(access, key, session, rows, selection):
    if (not isinstance(selection, dict) or set(selection) != {"id", "token"}
            or not isinstance(selection["id"], str) or not isinstance(selection["token"], str)):
        raise CalendarError("Укажите подтверждённое изменение календаря.")
    matches = [r for r in rows if r["id"] == selection["id"]]
    if len(matches) != 1:
        raise CalendarError("Задача изменилась или недоступна.")
    row, = matches
    item = _request(query=dict(fields=_FIELDS), bearer=access, event_id=_event_id(key, row))
    change = _difference(key, session, row, item)
    if (not change or not change.get("token") or not selection["token"].isascii()
            or not hmac.compare_digest(change["token"], selection["token"])):
        raise CalendarError("Срок или событие изменились. Обновите календарь.")
    return row, item, change


def _push(access, key, row, item):
    body = _event(key, row)
    query = dict(fields=_FIELDS, sendUpdates="none")
    if item is None:
        body.update(visibility="private", transparency="transparent", reminders=dict(useDefault=False))
        saved = _request(query=query, bearer=access, payload=body)
    else:
        uid = body.pop("id")
        saved = _request(query=query, bearer=access, event_id=uid, payload=body, etag=item["etag"])
    if (_validated(key, _event_id(key, row), saved) != row["date"]
            or saved.get("summary") != row["title"]):
        raise CalendarError("Google не подтвердил запись. Обновите календарь перед повтором.")


class GoogleCalendar:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._closed = Event()
        self._lock = Lock()
        self._session = secrets.token_bytes(32)

    def close(self):
        self._closed.set()

    def _files(self):
        if (not _SUPPORTED or not self.root.is_absolute() or ".." in self.root.parts
                or str(self.root).startswith(("\\\\", "//"))):
            raise CalendarError("Для подключения нужен локальный каталог профиля Windows.")
        for folder in (*reversed(self.root.parents), self.root):
            info = folder.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise CalendarError("Нужен локальный профиль без перенаправлений.")
        return (self.root / "google-client.dpapi", self.root / "google-calendar.dpapi",
                self.root / "google-link.dpapi")

    def install_client(self, raw: bytes) -> bool:
        with self._lock:
            if self._closed.is_set():
                raise CalendarError("Приложение закрывается.")
            try:
                config, key, _ = self._files()
                if _exists(config) or _exists(key):
                    raise CalendarError("Настройки Google уже существуют. Перезапись запрещена.")
                clean = json.dumps(dict(installed=_client(raw))).encode()
                _install(config, clean)
                return True
            except OSError:
                raise CalendarError("Не удалось сохранить настройки Google в профиле.") from None

    def remote_due(self, month, zone, rows, id, token):
        return self.request("pull", month, zone, rows, dict(id=id, token=token))["date"]

    def request(self, action: str, month: str, zone: str, rows=(), selection=None) -> dict:
        if action not in ("status", "connect", "sync", "disconnect", "push", "pull") or not isinstance(zone, str):
            raise CalendarError("Недопустимая команда Google Календаря.")
        with self._lock:
            if self._closed.is_set():
                raise CalendarError("Приложение закрывается.")
            try:
                return self._run(action, month, zone, rows, selection)
            except CalendarError:
                raise
            except (OSError, HTTPException, AttributeError, KeyError, ValueError, TypeError,
                    RecursionError, OverflowError):
                raise CalendarError("Не удалось обновить Google Календарь. Проверьте настройки и сеть.") from None

    def _run(self, action, month, zone, rows, selection):
        state = dict(supported=_SUPPORTED, configured=False, connected=False, month=month,
                     zone=zone, updated=None, meetings=[], changes=[])
        if not _SUPPORTED:
            if action != "status":
                raise CalendarError("Для подключения требуется защита данных Windows.")
            return state
        config, key, link = self._files()
        state.update(connected=_exists(key))
        if action == "disconnect":
            key.unlink(missing_ok=True)
            self._session = secrets.token_bytes(32)
            return dict(state, connected=False, configured=_exists(config))
        state["configured"] = _exists(config)
        if action == "status":
            return state
        first, after = _bounds(month)
        tz = ZoneInfo(zone) if zone else None
        client = _client(_dpapi(_read(config), decrypt=True))
        if action == "connect":
            if state["connected"]:
                raise CalendarError("Сначала отключите прежний календарь.")
            grant = _authorize(client["client_id"], self._closed)
            _, refresh = _token(client, grant)
            if self._closed.is_set():
                raise CalendarError("Подключение отменено.")
            _link(link, create=True)
            _save(key, client["client_id"], refresh)
            self._session = secrets.token_bytes(32)
            return dict(state, connected=True)
        if not state["connected"]:
            raise CalendarError("Подключите Google Календарь.")
        if (action in ("push", "pull") and (not isinstance(selection, dict)
                or not isinstance(selection.get("token"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", selection["token"]))):
            raise CalendarError("Требуется подтверждение синхронизации.")
        namespace = _link(link)
        refresh = _load(key, client["client_id"])
        access, rotated = _token(client, dict(grant_type="refresh_token", refresh_token=refresh))
        if rotated and rotated != refresh:
            _save(key, client["client_id"], rotated)
        session = _sign(self._session, month, zone).encode()
        if action == "sync":
            changes, linked = _compare(access, namespace, session, month, rows, self._closed)
            entries = _meetings(access, first, after, tz, self._closed, linked)
            return dict(state, meetings=entries, changes=changes, updated=datetime.now(UTC).isoformat())
        row, event, change = _recheck(access, namespace, session, rows, selection)
        if self._closed.is_set():
            raise CalendarError("Приложение закрывается.")
        if action == "pull":
            if not change["remote"] or change["remote"] == row["date"]:
                raise CalendarError("Выберите изменение срока Google.")
            return dict(date=change["remote"])
        _push(access, namespace, row, event)
        return dict(changed=True)

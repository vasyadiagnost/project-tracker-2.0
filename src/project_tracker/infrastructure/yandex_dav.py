"""Single-origin, conditional CalDAV I/O. No persistent state, cookies or retries."""
from base64 import b64encode
from datetime import date, timedelta
from functools import wraps
from http.client import HTTPSConnection
import re
import ssl
import sys
from time import monotonic
from urllib.parse import unquote
from xml.etree import ElementTree as ET


_HOST = "caldav.yandex.ru"
_D = "{DAV:}"
_C = "{urn:ietf:params:xml:ns:caldav}"
_OBJECT = 1024 * 1024
_RESPONSE = 8 * _OBJECT
_BATCH = 100
_INVALID = "Яндекс Календарь вернул неполные или некорректные данные."
_ACCESS = "Яндекс Календарь отклонил доступ. Проверьте разрешения и пароль приложения."
_SIZE = "Слишком большой объём данных Яндекс Календаря. Уменьшите период синхронизации."
_NETWORK = "Не удалось подтвердить результат запроса к Яндекс Календарю. Обновите данные."
_PATH = "Некорректный адрес календаря или события."


class DavError(ValueError):
    """Only fixed, display-safe messages cross this boundary."""


class DavAuthError(DavError):
    """Stop further requests with these credentials."""


def _public(method):
    @wraps(method)
    def safe(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except DavError:
            raise
        except (ET.ParseError, UnicodeError, LookupError):
            message = _INVALID
        except Exception:
            # An exception from the TLS, HTTP or XML stack can contain private data.
            message = _NETWORK
        raise DavError(message)
    return safe


def _require(condition, message=_INVALID):
    if not condition:
        raise DavError(message)


def _escape(match):
    octet = int(match[1], 16)
    char = chr(octet)
    if char.isascii() and (char.isalnum() or char in "-._~"):
        return char
    return f"%{octet:02X}"


def _path(value, *, preserve_login=False):
    # RFC 4918 §8.3: a full URI or an absolute path. Never join an authority
    # received from the server to a request, even for same-origin hrefs.
    _require(type(value) is str and 0 < len(value) <= 2048, _PATH)
    path = re.sub(r"^https://caldav\.yandex\.ru(?::443)?(?=/)", "", value, flags=re.I | re.ASCII)
    _require(re.fullmatch(r"/[-A-Za-z0-9._~!$&'()*+,;=:@%/]*", path)
             and "//" not in path and not re.search(r"%(?![0-9A-Fa-f]{2})", path), _PATH)
    for part in path[1:].split("/"):
        decoded = unquote(part, errors="strict")
        _require(decoded not in (".", "..") and decoded.isprintable()
                 and not any(ch in decoded for ch in "/\\?#%"), _PATH)
    path = re.sub(r"%([0-9A-Fa-f]{2})", _escape, path)
    # Yandex can alternate between a literal @ and %40 in the account
    # segment. Leave the authority, calendar IDs and event filenames alone.
    if not preserve_login:
        path = re.sub(r"^(/(?:principals|calendars)/(?:users/)?)([^/]+)",
                      lambda m: m[1] + m[2].replace("@", "%40"), path)
    _require(len(path) <= 2048, _PATH)
    return path


def _collection(value):
    path = _path(value)
    _require(path != "/", _PATH)
    return path.rstrip("/") + "/"


def _resource(calendar, value):
    path = _path(value)
    _require(path.startswith(calendar) and len(path) > len(calendar)
             and "/" not in path[len(calendar):], _PATH)
    return path


def _etag(value):
    # Yandex also emits unquoted 13-digit revisions. The validator is opaque:
    # keep its exact wire spelling, including leading zeroes or quotes.
    _require(type(value) is str and re.fullmatch(r'"[!#-~]{1,512}"|[0-9]{13}', value),
             "Не подтверждена версия события. Обновите календарь.")
    return value


def _event_etag(node, *, read_only):
    _require(node is None or not len(node))
    value = node.text if node is not None else None
    if read_only and (not value or re.fullmatch(r'W/"[!#-~]{0,512}"', value)):
        # An empty string cannot be reused as a PUT validator. None means creation.
        return ""
    return _etag(value)


def _calendar(raw):
    _require(type(raw) is bytes and raw)
    _require(len(raw) <= _OBJECT, _SIZE)
    text = raw.decode("utf-8-sig").strip("\r\n")
    _require("\x00" not in text and text.startswith(("BEGIN:VCALENDAR\n", "BEGIN:VCALENDAR\r\n"))
             and text.endswith("\nEND:VCALENDAR"))
    return raw


def _status(code, allowed):
    if code in (401, 403):
        raise DavAuthError(_ACCESS)
    if code in (409, 410, 412):
        raise DavError("Событие изменилось или недоступно. Обновите календарь и проверьте изменения.")
    if code in (413, 507):
        raise DavError(_SIZE)
    _require(code in allowed, "Яндекс Календарь не подтвердил запрос. Обновите данные.")


def _body(response, limit):
    _require(response.getheader("Content-Encoding", "identity").lower() == "identity")
    length = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding", "").lower()
    _require(not transfer or transfer == "chunked" and length is None)
    if length is not None:
        _require(re.fullmatch(r"[0-9]{1,12}", length))
        length = int(length)
        _require(length <= limit, _SIZE)
    deadline = monotonic() + 20
    data = bytearray()
    while chunk := response.read1(min(65536, limit + 1 - len(data))):
        _require(monotonic() < deadline, _NETWORK)
        data.extend(chunk)
        _require(len(data) <= limit, _SIZE)
    _require(length is None or len(data) == length)
    return bytes(data)


class _LimitedTree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = self.count = 0

    def doctype(self, name, pubid, system):
        raise DavError(_INVALID)

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        _require(self.depth <= 24 and self.count <= 100_000 and len(attrs) <= 16, _SIZE)
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _text(node):
    _require(node is not None and not len(node) and node.text)
    return node.text


def _one(parent, tag):
    nodes = parent.findall(tag)
    _require(len(nodes) == 1)
    return nodes[0]


def _code(node):
    match = re.fullmatch(r"HTTP/(?:1\.[01]|[23](?:\.0)?) ([1-5][0-9]{2})(?: [^\r\n]*)?", _text(node))
    _require(match)
    code = int(match[1])
    _status(code, (200, 404))
    return code


def _multistatus(raw):
    # Decode once, as UTF-8 only, before looking for declarations. In particular
    # UTF-16/32 cannot smuggle a DTD past a bytes-only substring check.
    xml = raw.decode("utf-8-sig")
    _require("\x00" not in xml and "<!DOCTYPE" not in xml and "<!ENTITY" not in xml)
    root = ET.fromstring(xml, parser=ET.XMLParser(target=_LimitedTree()))
    _require(root.tag == _D + "multistatus")
    if root.find(".//" + _D + "unauthenticated") is not None:
        raise DavAuthError(_ACCESS)
    responses = root.findall(_D + "response")
    _require(len(responses) == sum(1 for _ in root.iter(_D + "response")))
    _require(all(child.tag in (_D + "response", _D + "responsedescription") for child in root))
    for href in root.iter(_D + "href"):
        href.text = _path(_text(href))
    result = {}
    for row in responses:
        path = _text(_one(row, _D + "href"))
        _require(path not in result)
        groups = row.findall(_D + "propstat")
        if row.find(_D + "status") is not None:
            _require(_code(_one(row, _D + "status")) == 404 and not groups)
            result[path] = None
            continue
        _require(groups)
        props = {}
        for group in groups:
            code = _code(_one(group, _D + "status"))
            _require(code == 404 or group.find(_D + "error") is None)
            for item in _one(group, _D + "prop"):
                _require(item.tag not in props)
                props[item.tag] = item if code == 200 else None
        _require(row.find(_D + "error") is None)
        result[path] = props
    return result


def _query(tag, *properties):
    root = ET.Element(tag)
    props = ET.SubElement(root, _D + "prop")
    for prop in properties:
        ET.SubElement(props, prop)
    return root


def _events(calendar_path, rows, requested=None):
    calendar = _collection(calendar_path)
    # Existing profiles may bind their local IDs to a folder with literal @.
    # Return the same validated prefix as the caller uses for its link keys.
    folder = _path(calendar_path, preserve_login=True).rstrip("/") + "/"
    if requested is not None:
        # RFC 4791 §7.9 requires an explicit response even for a missing URL.
        _require(set(requested) == rows.keys())
    events = []
    for path in requested if requested is not None else rows:
        props = rows[path]
        if props is None and requested is not None:
            continue
        _require(props)
        filename = _resource(calendar, path)[len(calendar):]
        tag = _event_etag(props.get(_D + "getetag"), read_only=requested is None)
        events.append(dict(path=folder + filename, etag=tag,
                           raw=_calendar(_text(props.get(_C + "calendar-data")).encode("utf-8"))))
    return events


def _tls():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if sys.platform == "darwin":
        # The frozen Python build cannot rely on its build host's OpenSSL directory.
        from pathlib import Path
        import stat
        pem = Path("/etc/ssl/cert.pem").resolve(strict=True)
        for path in (pem, *pem.parents):
            info = path.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError
        if not stat.S_ISREG(pem.stat().st_mode):
            raise PermissionError
        context.load_verify_locations(cafile=str(pem))
        if not context.cert_store_stats()["x509_ca"]:
            raise ssl.SSLError
    else:
        context.load_default_certs()
    return context


class Dav:
    __slots__ = ("_auth",)

    @_public
    def __init__(self, login: str, password: str):
        _require(all(type(part) is str and 0 < len(part) <= 512 and part.isprintable()
                     and part == part.strip() for part in (login, password)) and ":" not in login,
                 "Проверьте данные для подключения к Яндекс Календарю.")
        self._auth = "Basic " + b64encode(f"{login}:{password}".encode("utf-8")).decode("ascii")

    def _request(self, method, path, body, headers):
        _require(method in ("PROPFIND", "REPORT", "PUT") and path == _path(path), _PATH)
        _require(len(body) <= _OBJECT, _SIZE)
        tls = _tls()
        connection = HTTPSConnection(_HOST, context=tls, timeout=10)
        try:
            connection.set_debuglevel(0)
            connection.request(method, path, body=body, headers={
                **headers, "Authorization": self._auth, "Accept-Encoding": "identity", "Connection": "close",
            })
            with connection.getresponse() as response:
                if method == "PUT":
                    _status(response.status, (200, 201, 204))
                    return
                _status(response.status, (207,))
                kind = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                _require(kind in ("application/xml", "text/xml"))
                return _multistatus(_body(response, _RESPONSE))
        finally:
            connection.close()

    def _xml(self, path, root, depth=None):
        headers = {"Content-Type": "application/xml; charset=utf-8", "Accept": "application/xml, text/xml"}
        if depth is not None:
            headers["Depth"] = str(depth)
        method = "PROPFIND" if root.tag == _D + "propfind" else "REPORT"
        return self._request(method, path, ET.tostring(root, encoding="utf-8", xml_declaration=True), headers)

    def _links(self, path, prop):
        rows = self._xml(path, _query(_D + "propfind", prop), 0)
        _require(len(rows) == 1)
        key, props = next(iter(rows.items()))
        _require(key.rstrip("/") == path.rstrip("/") and props and props.get(prop) is not None)
        values = props[prop]
        _require(0 < len(values) <= 8 and all(child.tag == _D + "href" for child in values))
        return [_text(child) for child in values]

    @_public
    def discover(self) -> list[dict]:
        principal = self._links("/", _D + "current-user-principal")
        _require(len(principal) == 1)
        homes = [_collection(p) for p in self._links(principal[0], _C + "calendar-home-set")]
        _require(len(set(homes)) == len(homes))
        calendars = {}
        types = _C + "supported-calendar-component-set"
        for home in homes:
            request = _query(_D + "propfind", _D + "resourcetype", _D + "displayname", types)
            for path, props in self._xml(home, request, 1).items():
                path = _collection(path)
                _require(path.startswith(home) and "/" not in path[len(home):].rstrip("/"), _PATH)
                _require(props and props.get(_D + "resourcetype") is not None)
                if props[_D + "resourcetype"].find(_C + "calendar") is None:
                    continue
                # RFC 4791 §5.2.3: an absent component set imposes no restriction.
                if props.get(types) is not None:
                    supported = props[types].findall(_C + "comp")
                    _require(supported and all(n.get("name") for n in supported))
                    if not any(n.get("name").upper() == "VEVENT" for n in supported):
                        continue
                display = props.get(_D + "displayname")
                _require(display is None or not len(display))
                name = (display.text or "") if display is not None else ""
                name = name.replace("\u00a0", " ").strip().strip("\u200d")
                # Allow joined emoji in the label only, never in a resource path.
                _require(path not in calendars and len(name) <= 512 and name.replace("\u200d", "").isprintable())
                calendars[path] = dict(path=path, name=name or f"Календарь {len(calendars) + 1}")
        return list(calendars.values())

    @_public
    def window(self, calendar_path: str, first: date, after: date) -> list[dict]:
        """UTC margin around [first, after). Preserve recurring masters and exceptions."""
        calendar = _collection(calendar_path)
        _require(type(first) is date and type(after) is date and date.min < first < after < date.max,
                 "Проверьте период синхронизации календаря.")
        request = _query(_C + "calendar-query", _D + "getetag", _C + "calendar-data")
        parent = ET.SubElement(request, _C + "filter")
        for name in ("VCALENDAR", "VEVENT"):
            parent = ET.SubElement(parent, _C + "comp-filter", name=name)
        day = timedelta(days=1)
        ET.SubElement(parent, _C + "time-range", start=(first - day).isoformat().replace("-", "") + "T000000Z",
                      end=(after + day).isoformat().replace("-", "") + "T000000Z")
        return _events(calendar_path, self._xml(calendar, request, 1))

    @_public
    def tracked(self, calendar_path: str, paths: list[str]) -> list[dict]:
        calendar = _collection(calendar_path)
        _require(type(paths) is list and len(paths) <= 1000, _SIZE)
        names = [_resource(calendar, path) for path in paths]
        _require(len(set(names)) == len(names), _PATH)
        events = []
        size = 0
        for offset in range(0, len(names), _BATCH):
            batch = names[offset:offset + _BATCH]
            request = _query(_C + "calendar-multiget", _D + "getetag", _C + "calendar-data")
            for path in batch:
                ET.SubElement(request, _D + "href").text = path
            rows = _events(calendar_path, self._xml(calendar, request), batch)
            size += sum(len(row["raw"]) for row in rows)
            _require(size <= _RESPONSE, _SIZE)
            events.extend(rows)
        return events

    @_public
    def put(self, calendar_path: str, path: str, raw: bytes, etag: str | None) -> None:
        resource = _resource(_collection(calendar_path), path)
        condition = {"If-None-Match": "*"} if etag is None else {"If-Match": _etag(etag)}
        self._request("PUT", resource, _calendar(raw), {"Content-Type": "text/calendar; charset=utf-8",
                                                      **condition})

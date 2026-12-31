"""Private, one-day Project Tracker events. Never update unrelated CalDAV resources."""
from datetime import UTC, date, datetime, timedelta
import hmac
import re

from .calendar_events import _property
from .calendar_common import _sign


def resource(key, folder, row):
    # Yandex maps a PUT to the escaped UID even when given a different filename.
    # Retain the UID of the original client so its publications are found too.
    return folder + "pt-" + _sign(key, "event", row["id"]) + "%40project-tracker.local.ics"


def _uid(path):
    return path.rsplit("/", 1)[-1][:-4].replace("%40", "@")


def _escape(value):
    return (value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n"))


def _unescape(value):
    return re.sub(r"\\([nN\\,;])", lambda m: "\n" if m[1] in "nN" else m[1], value)


def _fold(line):
    # RFC 5545 §3.1 counts octets. Never split inside a UTF-8 character.
    chunk = bytearray()
    for ch in line:
        unit = ch.encode("utf-8")
        if len(chunk) + len(unit) > 75:
            yield bytes(chunk)
            chunk = bytearray(b" ")
        chunk.extend(unit)
    yield bytes(chunk)


def _lines(raw):
    if not isinstance(raw, bytes) or len(raw) > 1024 * 1024 or b"\0" in raw:
        raise ValueError
    return re.sub(br"\r?\n[ \t]", b"", raw).decode("utf-8-sig").replace("\r\n", "\n").strip("\n").split("\n")


def _fields(lines, owner=""):
    # Preserve the rest of the resource, including display alarms and notes.
    # Refuse meetings, multiple components, scheduling operations and series.
    stack, fields, events = [], {}, 0
    if not lines or lines[0].upper() != "BEGIN:VCALENDAR" or lines[-1].upper() != "END:VCALENDAR":
        raise ValueError
    for i, line in enumerate(lines):
        if not line:
            continue
        if "\r" in line or ":" not in line:
            raise ValueError
        _, value = _property(line)
        prop = line[:len(line)-len(value)-1]
        name = prop.split(";",1)[0].upper()
        if name == "BEGIN":
            parent = stack[-1] if stack else None
            child = value.upper()
            if child not in {None:{"VCALENDAR"}, "VCALENDAR":{"VEVENT","VTIMEZONE"},
                             "VEVENT":{"VALARM"}, "VTIMEZONE":{"STANDARD","DAYLIGHT"}}.get(parent, set()):
                raise ValueError
            if child == "VCALENDAR" and i:
                raise ValueError
            if child == "VEVENT":
                events += 1
            stack.append(child)
        elif name == "END":
            if not stack or stack.pop() != value.upper():
                raise ValueError
        elif not stack or name in {"ATTENDEE", "METHOD"}:
            raise ValueError
        elif name == "ORGANIZER":
            # Yandex adds the owner even to new events without invitations.
            if (not owner or stack[-1] != "VEVENT" or name in fields
                    or value.casefold() != "mailto:" + owner.casefold()):
                raise ValueError
            fields[name] = (i, value)
        elif stack[-1] == "VEVENT":
            if name in {"RRULE","EXRULE","RECURRENCE-ID","RDATE","EXDATE","DURATION"}:
                raise ValueError
            if name in {"DTSTART","DTEND","SUMMARY","UID","DTSTAMP","STATUS","SEQUENCE","X-PT-BASE","CLASS"}:
                if name in fields or (name in {"DTSTART","DTEND"} and prop.upper() != name+";VALUE=DATE"):
                    raise ValueError
                fields[name] = (i, value)
    if stack or events != 1 or fields.get("STATUS", ("",""))[1].upper() == "CANCELLED":
        raise ValueError
    return fields


def _day(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError
    return date.fromisoformat(value)


def _read(path, item, owner=""):
    if item["path"] != path or not item.get("etag") or item["etag"].startswith("W/"):
        raise ValueError
    lines = _lines(item["raw"])
    fields = _fields(lines, owner)
    if fields["UID"][1] != _uid(path) or fields["CLASS"][1].upper() != "PRIVATE":
        raise ValueError
    start = _day(fields["DTSTART"][1])
    if "DTEND" in fields and _day(fields["DTEND"][1]) != start + timedelta(days=1):
        raise ValueError
    title = _unescape(fields.get("SUMMARY",(0,""))[1])
    if len(title) > 1024:
        raise ValueError
    return lines, fields, start.isoformat(), title


def _base(key, path, due, title):
    return _sign(key, "initial", _uid(path), due, title)


def difference(key, session, row, path, item, *, owner="", base=None):
    change = dict(id=row["id"], title=row["title"], local=row["date"], remote=None, remote_title=None)
    action = "create"
    if item is not None:
        try:
            _, fields, day, title = _read(path, item, owner)
        except (ValueError, KeyError, TypeError, OverflowError):
            return dict(change, action="blocked")
        if day == row["date"] and title == row["title"]:
            return None
        change.update(remote=day, remote_title=title)
        marker = base or fields.get("X-PT-BASE", (0, ""))[1]
        if marker == _base(key, path, day, title):
            action = "update"
        elif title == row["title"] and marker == _base(key, path, row["date"], row["title"]):
            action = "pull"
        else:
            # Some servers strip X-properties. Keep the explicit choice in both directions.
            action = "conflict"
    elif base:
        # A known publication was removed from the calendar. Do not silently
        # recreate it on every refresh. The local task is never deleted here.
        action = "conflict"
    token = _sign(session, path, change, action, item["etag"] if item else None)
    return dict(change, action=action, token=token)


def checked_difference(key, session, row, path, item, token, *, owner="", base=None):
    change = difference(key, session, row, path, item, owner=owner, base=base)
    if not (change and change.get("token") and isinstance(token, str)
            and token.isascii() and hmac.compare_digest(token, change["token"])):
        raise ValueError("Срок или событие Яндекса изменились. Сверьте календарь заново.")
    return change


def render(key, path, row, item, *, owner=""):
    day = date.fromisoformat(row["date"])
    title = row["title"]
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", title):
        raise ValueError("В названии есть неподдерживаемые символы.")
    props = {
        "DTSTAMP":"DTSTAMP:" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "SUMMARY":"SUMMARY:" + _escape(title),
        "DTSTART":"DTSTART;VALUE=DATE:" + day.strftime("%Y%m%d"),
        "DTEND":"DTEND;VALUE=DATE:" + (day + timedelta(days=1)).strftime("%Y%m%d"),
        "X-PT-BASE":"X-PT-BASE:" + _base(key, path, row["date"], title),
    }
    if item is None:
        lines = ["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Project Tracker//Calendar 2.0//RU",
                 "BEGIN:VEVENT","UID:"+_uid(path),"CLASS:PRIVATE","TRANSP:TRANSPARENT",*props.values(),
                 "END:VEVENT","END:VCALENDAR"]
    else:
        lines, fields, _, old_title = _read(path, item, owner)
        if old_title == title:
            del props["SUMMARY"]
        if "SEQUENCE" in fields:
            props["SEQUENCE"] = "SEQUENCE:" + str(int(fields["SEQUENCE"][1]) + 1)
        for name in list(props):
            if name in fields:
                lines[fields[name][0]] = props.pop(name)
        i = next(i for i, line in enumerate(lines) if line.upper() == "BEGIN:VEVENT")
        lines[i+1:i+1] = props.values()
    return b"".join(chunk+b"\r\n" for line in lines for chunk in _fold(line))

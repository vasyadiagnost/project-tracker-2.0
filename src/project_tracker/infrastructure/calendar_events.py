"""Project one CalDAV VCALENDAR onto local days, without retaining its metadata.

Accept only recurrence forms we can expand. An ambiguous override invalidates
its whole series so that a cancelled or moved meeting cannot reappear.
"""
from calendar import monthrange
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
import re
from zoneinfo import ZoneInfo


_DAY = timedelta(days=1)
_WEEK = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_FIELDS = frozenset(("UID", "DTSTART", "DTEND", "SUMMARY", "DURATION", "STATUS",
                     "RRULE", "EXRULE", "RECURRENCE-ID", "RDATE", "EXDATE"))
_ESCAPED = {"n": "\n", "N": "\n", ",": ",", ";": ";", "\\": "\\"}


class _Limit(Exception):
    pass


def _property(line):
    """Split content at the first colon outside quoted parameter values."""
    header = []
    quoted = False
    start = 0
    for pos, char in enumerate(line):
        if pos > 2048:
            raise ValueError
        if char == '"':
            quoted = not quoted
        elif not quoted and char in ";:":
            header.append(line[start:pos])
            start = pos + 1
            if char == ":":
                break
    else:
        raise ValueError
    params = {}
    for field in header[1:]:
        name, sep, value = field.partition("=")
        name = name.upper()
        if not sep or not value or name in params:
            raise ValueError
        params[name] = value[1:-1] if value.startswith('"') and value.endswith('"') else value
    return params, line[start:]


def _one(event, name, default=None):
    if name not in event:
        return {}, default
    value, = event[name]
    return value


def _read(raw):
    if len(raw) > 8 * 1024**2 or raw.count(b"\n") > 250_000:
        raise _Limit
    # A provider may even fold in the middle of a multibyte UTF-8 character.
    unfolded = re.sub(rb"\r?\n[ \t]", b"", raw)
    text = unfolded.decode("utf-8-sig").replace("\r\n", "\n").strip("\n")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text):
        raise ValueError
    lines = text.split("\n")
    if lines[0].upper() != "BEGIN:VCALENDAR" or lines[-1].upper() != "END:VCALENDAR":
        raise ValueError
    metadata, groups, stack = defaultdict(list), defaultdict(list), []
    event = None
    total = 0
    for line in lines[1:-1]:
        if not line:
            continue
        if len(line) > 262_144:
            raise _Limit
        name = re.split("[;:]", line, 1)[0].upper()
        if name in ("BEGIN", "END"):
            part = line.partition(":")[2].upper()
            if not re.fullmatch("[A-Z0-9-]{1,64}", part) or part == "VCALENDAR":
                raise ValueError
            if name == "BEGIN":
                if len(stack) >= 8:
                    raise _Limit
                if part == "VEVENT":
                    if stack:
                        raise ValueError
                    total += 1
                    if total > 10_000:
                        raise _Limit
                    event = defaultdict(list)
                stack.append(part)
            elif not stack or stack.pop() != part:
                raise ValueError
            elif part == "VEVENT":
                uid = event["UID"][0][1] if "UID" in event else ""
                if len(uid) > 1024:
                    raise _Limit
                groups[uid or total].append(event)
                event = None
        elif not stack and name in ("X-WR-TIMEZONE", "METHOD", "VERSION", "CALSCALE"):
            metadata[name].append(_property(line))
        elif stack == ["VEVENT"] and name in _FIELDS:
            try:
                prop = _property(line)
                event[name].append(prop)
            except ValueError:
                event["invalid"] = True
        elif ":" not in line:
            if event is None:
                raise ValueError
            event["invalid"] = True
    if (stack or _one(metadata, "VERSION", "2.0")[1] != "2.0"
            or _one(metadata, "CALSCALE", "GREGORIAN")[1].upper() != "GREGORIAN"):
        raise ValueError
    if _one(metadata, "METHOD", "")[1].upper() == "CANCEL":
        return None, []
    return _one(metadata, "X-WR-TIMEZONE")[1], groups.values()


def _instant(value):
    # Always compare timed recurrence identifiers as instants (also across DST).
    return value.astimezone(UTC) if isinstance(value, datetime) else value


def _day(value):
    return value.date() if isinstance(value, datetime) else value


def _exists(value):
    return (not isinstance(value, datetime)
            or _instant(value).astimezone(value.tzinfo).replace(tzinfo=None) == value.replace(tzinfo=None))


def _stamp(prop, context):
    params, raw = prop
    kind = params.get("VALUE", "").upper()
    if not raw or params.keys() - {"VALUE", "TZID"}:
        raise ValueError
    if re.fullmatch("[0-9]{8}", raw) and kind in ("", "DATE") and "TZID" not in params:
        return date.fromisoformat(raw)
    if kind not in ("", "DATE-TIME") or not re.fullmatch("[0-9]{8}T[0-9]{6}Z?", raw):
        raise ValueError
    if raw.endswith("Z"):
        if "TZID" in params:
            raise ValueError
        return datetime.fromisoformat(raw)
    tzid = params.get("TZID", context["default"])
    tz = context["zone"]
    if tzid is not None:
        # Never pass a path, URL, or user-supplied VTIMEZONE definition to ZoneInfo.
        if not re.fullmatch(r"[a-zA-Z0-9_+-]{1,64}(?:/[a-zA-Z0-9_+-]{1,64}){0,3}", tzid):
            raise ValueError
        known = context["zones"]
        if tzid not in known:
            if len(known) >= 128:
                raise _Limit
            try:
                known[tzid] = ZoneInfo(tzid)
            except (KeyError, ValueError, OSError):
                known[tzid] = None
        tz = known[tzid]
        if tz is None:
            raise ValueError
    value = datetime.fromisoformat(raw).replace(tzinfo=tz)
    if not _exists(value):
        raise ValueError
    return value


def _duration(event, start, context):
    """Return nominal days followed by exact elapsed time, in that order."""
    timed = isinstance(start, datetime)
    if "DURATION" in event:
        params, value = _one(event, "DURATION")
        match = re.fullmatch(r"\+?P(?:([0-9]{1,5})W|(?:([0-9]{1,5})D)?"
                             r"(?:T(?:([0-9]{1,5})H)?(?:([0-9]{1,5})M)?(?:([0-9]{1,5})S)?)?)", value)
        if ("DTEND" in event or params or not match or value.endswith("T")
                or not timed and "T" in value):
            raise ValueError
        weeks, days, h, m, s = (int(part or 0) for part in match.groups())
        nominal = timedelta(days=7 * weeks + days)
        elapsed = timedelta(hours=h, minutes=m, seconds=s)
    elif "DTEND" in event:
        finish = _stamp(_one(event, "DTEND"), context)
        if type(finish) is not type(start):
            raise ValueError
        delta = _instant(finish) - _instant(start)
        nominal, elapsed = (timedelta(), delta) if timed else (delta, timedelta())
    elif not timed:
        return _DAY, timedelta()
    else:
        # A zero-duration point cannot be represented as a meeting interval.
        raise ValueError
    if nominal + elapsed <= timedelta():
        raise ValueError
    return nominal, elapsed


def _positive(value):
    if not re.fullmatch("[1-9][0-9]{0,8}", value):
        raise ValueError
    return int(value)


def _dates(event, start, context):
    if "RRULE" not in event:
        yield start
        return
    params, rule = _one(event, "RRULE")
    if params or len(rule) > 1024:
        raise ValueError
    fields = {}
    for item in rule.upper().split(";"):
        k, sep, v = item.partition("=")
        if not sep or not v or k in fields:
            raise ValueError
        fields[k] = v
    freq = fields.pop("FREQ")
    step = _positive(fields.pop("INTERVAL", "1"))
    count = _positive(fields.pop("COUNT")) if "COUNT" in fields else None
    until = _stamp(({}, fields.pop("UNTIL")), context) if "UNTIL" in fields else None
    if until and (count or type(until) is not type(start)):
        raise ValueError
    week_start = _WEEK.index(fields.pop("WKST", "MO"))
    weekdays = set()
    codes = fields.pop("BYDAY").split(",") if "BYDAY" in fields else ()
    for code in codes:
        day = _WEEK.index(code[-2:])
        if len(code) == 2:
            ordinal = 0
        elif (re.fullmatch("[+-]?[1-5]", code[:-2])
              and (freq == "MONTHLY" or freq == "YEARLY" and "BYMONTH" in fields)):
            ordinal = int(code[:-2])
        else:
            raise ValueError
        weekdays.add((day, ordinal))
    months = {_positive(m) for m in fields.pop("BYMONTH").split(",")} if "BYMONTH" in fields else set()
    mdays = set()
    if "BYMONTHDAY" in fields:
        for part in fields.pop("BYMONTHDAY").split(","):
            if not re.fullmatch("[+-]?[1-9][0-9]?", part) or abs(int(part)) > 31:
                raise ValueError
            mdays.add(int(part))
    if (fields or freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
            or any(m > 12 for m in months) or freq == "WEEKLY" and mdays):
        raise ValueError

    origin = _day(start)
    # Without COUNT we can skip the entire history. With COUNT enumerate from
    # DTSTART, charging the same bounded budget across *all* series in this file.
    low = origin if count else max(origin, context["low"])
    high = context["high"]
    if until:
        high = min(high, _day(until).toordinal() + 3)
    if high - low.toordinal() > 73_200:
        # Avoid scanning centuries on a tiny COUNT rule or an implausibly
        # long recurring interval. No limit on age for ordinary open series.
        raise _Limit
    if freq == "WEEKLY" and not weekdays:
        weekdays = {(origin.weekday(), 0)}
    if freq == "YEARLY" and not (months or mdays or weekdays):
        months = {origin.month}
    if freq in ("MONTHLY", "YEARLY") and not (mdays or weekdays):
        mdays = {origin.day}
    diff = (origin.weekday() - week_start) % 7
    first = low.toordinal()
    if freq == "DAILY":
        first += (origin.toordinal() - first) % step
    for number in range(first, high, step if freq == "DAILY" else 1):
        context["budget"] -= 1
        if context["budget"] < 0:
            raise _Limit
        day = date.fromordinal(number)
        if months and day.month not in months:
            continue
        if freq == "WEEKLY" and ((day - origin).days + diff) // 7 % step:
            continue
        if freq == "MONTHLY" and ((day.year - origin.year) * 12 + day.month - origin.month) % step:
            continue
        if freq == "YEARLY" and (day.year - origin.year) % step:
            continue
        if weekdays or mdays:
            back = day.day - monthrange(day.year, day.month)[1] - 1
            if mdays and day.day not in mdays and back not in mdays:
                continue
            wd = day.weekday()
            if weekdays and not ((wd, 0) in weekdays or (wd, (day.day - 1) // 7 + 1) in weekdays
                                 or (wd, -((6 - back) // 7)) in weekdays):
                continue
        value = start.replace(year=day.year, month=day.month, day=day.day)
        if not _exists(value):
            continue
        if until and _instant(value) > _instant(until):
            break
        if day >= context["low"]:
            yield value
        if count:
            count -= 1
            if not count:
                break


def _overrides(event, field, start, context):
    for params, raw in event.get(field, ()):
        for value in raw.split(","):
            context["budget"] -= 1
            if context["budget"] < 0:
                raise _Limit
            item = _stamp((params, value), context)
            if type(item) is not type(start):
                raise ValueError
            yield item


def _title(event, fallback=""):
    if "SUMMARY" not in event:
        return fallback
    params, title = _one(event, "SUMMARY")
    if "ENCODING" in params or params.get("VALUE", "TEXT").upper() != "TEXT":
        raise ValueError
    title = re.sub(r"\\([nN,;\\])", lambda m: _ESCAPED[m[1]], title)
    return " ".join(title.split())[:512]


def _expand(event, context, replaced, title):
    from .google_calendar import _entries

    if "EXRULE" in event:
        raise ValueError
    start = _stamp(_one(event, "DTSTART"), context)
    nominal, elapsed = _duration(event, start, context)
    first, after = context["first"], context["after"]
    # Include occurrences starting before the window, even across a date-line
    # change. Only _entries clips an interval to the exact local day boundaries.
    context["low"] = date.fromordinal(max(1, first.toordinal() - (nominal + elapsed).days - 3))
    blocked = set(replaced)
    blocked.update(_instant(v) for v in _overrides(event, "EXDATE", start, context))
    for values in (_dates(event, start, context), _overrides(event, "RDATE", start, context)):
        for value in values:
            key = _instant(value)
            if key in blocked:
                continue
            blocked.add(key)
            if isinstance(value, datetime):
                end = _instant(value + nominal) + elapsed
                bounds = dict(start={"dateTime": key.isoformat()}, end={"dateTime": end.isoformat()})
            else:
                bounds = dict(start={"date": value.isoformat()}, end={"date": (value + nominal).isoformat()})
            yield from _entries(dict(summary=title, **bounds), first, after, context["zone"])


def _series(events, context):
    primary = [e for e in events if "RECURRENCE-ID" not in e]
    if len(primary) > 1:
        raise ValueError
    root = primary[0] if primary else None
    for event in events:
        if ("invalid" in event or not event
                or _one(event, "STATUS", "CONFIRMED")[1].upper() not in ("TENTATIVE", "CONFIRMED", "CANCELLED")):
            raise ValueError
        _one(event, "UID")
    if root and _one(root, "STATUS", "")[1].upper() == "CANCELLED":
        return
    replaced = set()
    fallback = _title(root) if root else ""
    original = _stamp(_one(root, "DTSTART"), context) if root else None
    for event in events:
        if event is root:
            continue
        rid = _stamp(_one(event, "RECURRENCE-ID"), context)
        if ((original and type(original) is not type(rid)) or _instant(rid) in replaced
                or any(k in event for k in ("RRULE", "RDATE", "EXDATE"))):
            raise ValueError
        replaced.add(_instant(rid))
        if _one(event, "STATUS", "")[1].upper() != "CANCELLED":
            yield from _expand(event, context, set(), _title(event, fallback))
    if root:
        yield from _expand(root, context, replaced, fallback)


def parse_events(raw: bytes, first: date, after: date,
                 zone: ZoneInfo | None) -> tuple[list[dict], int]:
    """Return sanitized meetings in [first, after) and skipped VEVENT count."""
    try:
        if (not isinstance(raw, bytes) or type(first) is not date or type(after) is not date
                or not 1 <= (after - first).days <= 366):
            raise ValueError
        default, groups = _read(raw)
        context = dict(first=first, after=after, zone=zone, default=default, zones={},
                       budget=500_000, high=min(date.max.toordinal() + 1, after.toordinal() + 2))
        meetings, skipped = [], 0
        for group in groups:
            before = len(meetings)
            try:
                for entry in _series(group, context):
                    context["budget"] -= 1
                    if context["budget"] < 0 or len(meetings) >= 5000:
                        raise _Limit
                    meetings.append(entry)
            except (ValueError, KeyError, OverflowError, OSError):
                del meetings[before:]
                skipped += len(group)
        meetings.sort(key=lambda entry: (entry["date"], entry.get("time", ""), entry["title"]))
        return meetings, skipped
    except _Limit:
        raise ValueError("Превышен лимит размера или числа встреч календаря.") from None
    except (ValueError, OverflowError):
        raise ValueError("Проверьте формат календаря и диапазон дат.") from None

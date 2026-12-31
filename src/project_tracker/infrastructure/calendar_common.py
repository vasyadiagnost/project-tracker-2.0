"""Provider-neutral calendar intervals, event rendering and profile file checks."""
from datetime import UTC, date, datetime, timedelta
import hmac
import json
import os
import re
import stat
from zoneinfo import ZoneInfo


_DAY = timedelta(days=1)
_LIMIT = 64 * 1024


class CalendarError(ValueError):
    """Only fixed messages may cross the desktop bridge."""


def _exists(path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(item.st_mode) or item.st_nlink != 1
            or getattr(item, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise CalendarError("Для календаря нужны обычные файлы в профиле.")
    return True


def _read(path):
    if not _exists(path):
        raise CalendarError("Проверьте настройку календаря.")
    info = path.lstat()
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())) or info.st_nlink != 1:
            raise CalendarError("Файл подключения изменился. Повторите попытку.")
        raw = stream.read(_LIMIT + 1)
    if not raw or len(raw) > _LIMIT:
        raise CalendarError("Проверьте размер файла подключения календаря.")
    return raw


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
            raise CalendarError("Календарь вернул некорректный интервал встречи.")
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


def _sign(key, *parts):
    return hmac.digest(key, json.dumps(parts, sort_keys=True).encode(), "sha256").hex()

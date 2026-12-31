"""Local work dates and injectable UTC clocks. No database or UI dependencies."""

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from itertools import accumulate
from types import MappingProxyType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self, zone: str = "") -> date:
        if not isinstance(zone, str):
            raise ValueError("Укажите строку с именем часового пояса.")
        try:
            return self.now().astimezone(ZoneInfo(zone) if zone else None).date()
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("Неизвестный часовой пояс.") from error


class FixedClock(Clock):
    def __init__(self, instant: datetime):
        self.instant = instant

    @property
    def instant(self) -> datetime:
        return self._instant

    @instant.setter
    def instant(self, value: datetime) -> None:
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("Момент времени должен содержать часовой пояс.")
        self._instant = value.astimezone(UTC)

    def now(self) -> datetime:
        return self.instant


def _ordinal(day: date) -> int:
    if type(day) is not date:
        raise ValueError("Нужна календарная дата без времени.")
    return day.toordinal()


@dataclass(frozen=True, slots=True)
class Calendar:
    """Weekdays follow date.weekday() with Monday = 0. Exceptions override either way."""

    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    exceptions: Mapping[str, bool] = field(default_factory=dict)
    version: int = 1
    source: str = "Ручной ввод"
    _week: tuple[int, ...] = field(init=False, repr=False)
    _days: tuple[int, ...] = field(init=False, repr=False)
    _adjustments: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self):
        week = self.weekdays
        if (not isinstance(week, (list, tuple, range)) or not 1 <= len(week) <= 7
                or any(type(d) is not int or not 0 <= d <= 6 for d in week)
                or len(set(week)) != len(week)):
            raise ValueError("Выберите рабочие дни недели без повторов, от 0 до 6.")
        if type(self.version) is not int or self.version < 1 or not isinstance(self.source, str):
            raise ValueError("Некорректная версия или источник календаря.")
        if not isinstance(self.exceptions, Mapping):
            raise ValueError("Исключения должны быть словарём дат и признаков рабочего дня.")
        overrides = {}
        for key, enabled in self.exceptions.items():
            if not isinstance(key, str) or type(enabled) is not bool:
                raise ValueError("Нужна дата исключения ГГГГ-ММ-ДД и признак рабочего дня.")
            try:
                day = date.fromisoformat(key)
                if day.isoformat() != key:
                    raise ValueError
            except ValueError as error:
                raise ValueError("Ожидается дата исключения ГГГГ-ММ-ДД.") from error
            if enabled != (day.weekday() in week):
                overrides[day.toordinal()] = 1 if enabled else -1

        days = tuple(sorted(overrides))
        object.__setattr__(self, "weekdays", tuple(sorted(week)))
        object.__setattr__(self, "exceptions", MappingProxyType(dict(self.exceptions)))
        object.__setattr__(self, "_week", tuple(accumulate((d in week for d in range(7)), initial=0)))
        object.__setattr__(self, "_days", days)
        object.__setattr__(self, "_adjustments", tuple(accumulate((overrides[d] for d in days), initial=0)))

    @classmethod
    def from_dict(cls, data: Mapping) -> "Calendar":
        if not isinstance(data, Mapping):
            raise ValueError("Не указан календарь.")
        return cls(**{k: data[k] for k in ("weekdays", "exceptions", "version", "source") if k in data})

    def to_dict(self) -> dict:
        return {"weekdays": list(self.weekdays), "exceptions": dict(self.exceptions),
                "version": self.version, "source": self.source}

    def _count(self, ordinal: int) -> int:
        # 0001-01-01 was a Monday. The count through day zero is exactly zero.
        weeks, rest = divmod(ordinal, 7)
        changes = self._adjustments[bisect_right(self._days, ordinal)]
        return weeks * len(self.weekdays) + self._week[rest] + changes

    def workday(self, day: date) -> bool:
        n = _ordinal(day)
        return self._count(n) != self._count(n - 1)

    def next_or_same_workday(self, day: date) -> date:
        return self.add_workdays_inclusive(day, 1)

    def next_workday_after(self, day: date) -> date:
        return self._find(_ordinal(day) + 1, 1)

    def add_workdays_inclusive(self, start: date, duration: int) -> date:
        if type(duration) is not int or duration < 1:
            raise ValueError("Длительность работы должна быть целым числом от 1.")
        return self._find(_ordinal(start), duration)

    def _find(self, start: int, duration: int) -> date:
        target = self._count(start - 1) + duration
        if not self._days:
            weeks, i = divmod(target - 1, len(self.weekdays))
            ordinal = 7 * weeks + self.weekdays[i] + 1
            if ordinal > date.max.toordinal():
                raise ValueError("Рабочая дата выходит за границы календаря.")
            return date.fromordinal(ordinal)

        # Bound the search even if every subsequent day is excluded. No day-by-day scan.
        lo = start
        hi = min(date.max.toordinal(), start + 7 * (duration + len(self._days)) - 1)
        if self._count(hi) < target:
            raise ValueError("Рабочая дата выходит за границы календаря.")
        while lo < hi:
            mid = (lo + hi) // 2
            if self._count(mid) < target:
                lo = mid + 1
            else:
                hi = mid
        return date.fromordinal(lo)

    def delta(self, start: date, finish: date) -> int:
        """Signed number of working days in (start, finish] for a forward interval."""
        return self._count(_ordinal(finish)) - self._count(_ordinal(start))

    def duration(self, start: date, finish: date) -> int:
        if not self.workday(start) or not self.workday(finish) or finish < start:
            raise ValueError("Проверьте порядок дат и укажите рабочие дни начала и окончания.")
        return self.delta(start, finish) + 1

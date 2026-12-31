"""Local scheduler independent of the webview, page visibility and external transports."""
from contextlib import contextmanager
from datetime import UTC, timedelta
from math import isfinite
import sqlite3
from threading import Event, RLock, Thread, current_thread
from time import monotonic
from zoneinfo import ZoneInfo

from sqlalchemy.exc import OperationalError

from project_tracker.application.planning import load
from project_tracker.infrastructure import db


class Scheduler:
    """Run startup synchronously. Project dates and offsets drive subsequent work."""

    def __init__(self, planner, interval=30, on_change=None, *, on_minute=None):
        if (type(interval) not in (int, float) or not isfinite(interval)
                or not 0 < interval <= 60):
            raise ValueError("Интервал проверки должен быть от 0 до 60 секунд, исключая 0.")
        self.planner = planner
        self.interval = interval
        self.on_change = on_change
        self.on_minute = on_minute
        self._stop = Event()
        self._lifecycle = RLock()
        self._lock = RLock()
        self._thread = None
        self._delay = interval
        self._signature = self._wall = self._steady = self._minute = None
        with planner.store.uow(read=True) as c:
            checkpoint = db.meta(c, "scheduler", {})
        self._status = dict(last_success=checkpoint.get("last_success"),
                            last_date=checkpoint.get("last_date"), next_check=None,
                            error=checkpoint.get("error"))

    def diagnostics(self):
        with self._lock:
            return self._status.copy()

    def start(self):
        with self._lifecycle:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            with self._lock:
                self.tick(force=True)
                # Capture this tick, not an earlier persisted success or a later wake.
                ready = bool(self._status["last_success"] and not self._status["error"])
            self._thread = Thread(target=self._loop, name="ProjectTrackerScheduler", daemon=True)
            self._thread.start()
            return ready

    def _loop(self):
        while not self._stop.wait(self._delay):
            self.tick()

    def stop(self):
        with self._lifecycle:
            self._stop.set()
            thread = self._thread
        if thread and thread is not current_thread():
            thread.join()
        with self._lock:
            self._status["next_check"] = None

    @contextmanager
    def suspend(self):
        """Quiesce the timer, wake and foreground callbacks during a profile switch."""
        with self._lock:
            try:
                yield
            finally:
                self._signature = self._minute = None

    def wake(self):
        return self.tick(force=True)

    def foreground(self):
        return self.tick()

    def _probe(self, c, now):
        """Read only zone configuration. Avoid loading tasks and graph on idle polls."""
        zone = db.meta(c, "settings", {}).get("zone", "")
        projects = tuple((pid, project_zone or zone) for pid, project_zone in c.exec_driver_sql(
            "SELECT id, json_extract(payload,'$.zone') FROM projects ORDER BY id"))
        zones = {zone, *(name for _, name in projects)}
        local = {name: now.astimezone(ZoneInfo(name) if name else None) for name in zones}
        signature = (zone, projects, {k: (v.date(), v.utcoffset(), v.tzname()) for k, v in local.items()})
        # Also wake at the nearest midnight. Re-evaluating the offsets after each
        # bounded wait handles daylight-saving and system zone changes.
        delay = self.interval
        for value in local.values():
            elapsed = (value.hour * 60 + value.minute) * 60 + value.second + value.microsecond / 1e6
            delay = min(delay, 86400 - elapsed)
        if self.on_minute:
            delay = min(delay, 60 - now.second - now.microsecond / 1e6)
        self._delay = max(0.01, delay)
        return signature, local[zone].date().isoformat()

    def _next(self, now):
        return (now + timedelta(seconds=self._delay)).isoformat()

    def _refresh(self):
        # BEGIN IMMEDIATE serializes the whole read/compute/persist operation with
        # edits. A busy retry takes a new clock sample and a fresh input snapshot.
        for attempt in range(2):
            try:
                with self.planner.store.uow() as c:
                    now = self.planner.clock.now().astimezone(UTC)
                    signature, today = self._probe(c, now)
                    self.planner.refresh(c, load(c))
                    status = dict(last_success=now.isoformat(), last_date=today,
                                  next_check=self._next(now), error=None)
                    db.save(c, "scheduler", status)
                self._status = status
                self._signature = signature
                return now
            except OperationalError as error:
                code = getattr(error.orig, "sqlite_errorcode", 0) & 255
                if attempt or code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise

    def _problem(self, message):
        # Never pass exception text, paths, SQL parameters or contact data to UI.
        self._status["error"] = message
        self._delay = self.interval
        try:
            self._status["next_check"] = self._next(self.planner.clock.now().astimezone(UTC))
            with self.planner.store.uow() as c:
                db.save(c, "scheduler", self._status)
        except Exception:
            # Keep the error visible in memory if the database itself is unavailable.
            pass

    def _check(self, force):
        now = self.planner.clock.now().astimezone(UTC)
        steady = monotonic()
        if self._wall is not None:
            wall_elapsed = (now - self._wall).total_seconds()
            elapsed = steady - self._steady
            force |= wall_elapsed < 0 or abs(wall_elapsed - elapsed) > 2
        if not force and self._signature is not None and not self._status["error"]:
            with self.planner.store.uow(read=True) as c:
                signature, _ = self._probe(c, now)
            if signature == self._signature:
                self._wall, self._steady = now, steady
                self._status["next_check"] = self._next(now)
                return False
        self._wall = self._refresh()
        self._steady = monotonic()
        return True

    def tick(self, force=False):
        """Return whether work changed. No missed minutes or dates are replayed."""
        with self._lock:
            try:
                changed = self._check(force)
            except Exception:
                self._problem("Ошибка пересчёта. Проверьте календарь, часовой пояс и доступ к базе.")
                changed = False
            else:
                minute = self._wall.replace(second=0, microsecond=0)
                if self.on_minute and minute != self._minute:
                    try:
                        # The optional worker runs only after the forecast commit.
                        changed |= bool(self.on_minute())
                        self._minute = minute
                    except Exception:
                        self._problem("Ошибка фоновой обработки уведомлений.")
            notify = changed or self._status["error"]
        if notify and self.on_change:
            try:
                self.on_change()
            except Exception:
                with self._lock:
                    self._problem("Не удалось обновить окно приложения.")
        return changed

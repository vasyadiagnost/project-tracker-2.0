"""Serial Yandex sync for the active desktop profile. No window or renderer dependency."""
from datetime import UTC, datetime
from threading import Event, Thread

from project_tracker.infrastructure import db
from project_tracker.infrastructure.yandex_calendar import YandexError
from project_tracker.infrastructure.yandex_dav import DavError


class CalendarSync:
    def __init__(self, bridge, interval=60):
        self.bridge = bridge
        self.interval = interval
        self._wake = Event()
        self._stop = Event()
        self._thread = None
        self._generation = 0
        self.enabled = self.running = False
        self.last = self.error = None
        self.conflicts = set()

    def start(self):
        # Starting the application never upgrades an existing manual connection.
        try:
            self.configure(self.bridge.yandex.request("status", "", "", [])["auto"])
        except (ValueError, OSError):
            self.configure(False)

    def configure(self, enabled):
        # Called under bridge.lock on connection and profile changes.
        self._generation += 1
        self.enabled = enabled
        self.last = self.error = None
        self.conflicts = set()
        self.running = False
        if enabled:
            if not self._thread:
                self._thread = Thread(target=self._loop, name="YandexCalendarSync", daemon=True)
                self._thread.start()
            self.wake()

    def close(self):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join()

    def wake(self):
        if self.enabled and not self._stop.is_set():
            self._wake.set()

    def status(self, response):
        if response["auto"]:
            response["changes"] = [c for c in response["changes"]
                                   if c["action"] in ("conflict", "blocked") or c["id"] in self.conflicts]
        return dict(response, running=self.running or (self.enabled and self._wake.is_set()),
                    syncError=self.error, lastSync=self.last, conflicts=len(self.conflicts))

    def _loop(self):
        while not self._stop.is_set():
            self._wake.wait(self.interval if self.enabled else None)
            with self.bridge.lock:
                self._wake.clear()
                if self._stop.is_set() or not self.enabled:
                    continue
                generation = self._generation
                self.running = True
            error = None
            try:
                self._cycle(generation)
            except (YandexError, DavError) as exc:
                error = str(exc)
            except Exception:
                # Never log request data, credentials, URLs or user content.
                error = "Не удалось завершить автосинхронизацию Яндекса. Проверьте подключение."
            with self.bridge.lock:
                if self._valid(generation):
                    self.running = False
                    self.error = error
                    if not error and not self._wake.is_set():
                        self.last = datetime.now(UTC).isoformat()

    def _valid(self, generation):
        return self.enabled and not self._stop.is_set() and self._generation == generation

    def _cycle(self, generation):
        b = self.bridge
        with b.lock:
            if not self._valid(generation):
                return
            zone, rows, data = b.calendar_data()
        month, version = data["today"][:7], data["version"]
        snapshot = b.yandex.request("background", month, zone, rows)
        changes = snapshot["changes"]
        conflicts = {c["id"] for c in changes if c["action"] in ("blocked", "conflict")}
        imported = False
        # Pull first. A changed predecessor can reschedule many other exports.
        # Use the same fresh DAV version, editor, backup policy and checks as the UI.
        for change in sorted(changes, key=lambda c: c["action"] != "pull"):
            if change["id"] in conflicts:
                continue
            with b.lock:
                if not self._valid(generation):
                    return
                with b.store.uow(read=True) as conn:
                    current = db.meta(conn, "version", 0)
                if current != version:
                    self.wake()
                    return
                if change["action"] == "pull":
                    action = dict(kind="yandex_due", version=version, month=month,
                                  id=change["id"], token=change["token"])
                    try:
                        preview = b._dispatch(dict(op="preview", action=action))
                        if preview.get("conflicts"):
                            conflicts.add(change["id"])
                            continue
                        b._dispatch(dict(op="confirm", action=action, token=preview["token"]))
                    except (DavError, YandexError):
                        raise
                    except ValueError:
                        # Working calendar or a predecessor may forbid this date.
                        conflicts.add(change["id"])
                        continue
                    # The editor returns the version it compared. A successful
                    # save commits exactly one new revision.
                    version += 1
                    imported = True
                    if b.scheduler.on_change:
                        b.scheduler.on_change()
                elif imported:
                    break
                elif change["action"] in ("create", "update"):
                    b.yandex.push(month, zone, rows, change["id"], change["token"])
        with b.lock:
            if self._valid(generation):
                self.conflicts = conflicts
                if imported:
                    self.wake()

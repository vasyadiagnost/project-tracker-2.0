"""Profile maintenance. Only the native application composes this with an exclusive profile."""
from datetime import UTC, datetime, timedelta
from threading import RLock
import platform
import sqlite3

from project_tracker import __version__
from project_tracker.infrastructure import backup, db


class Maintenance:
    def __init__(self, scheduler):
        self.scheduler = scheduler
        self.store = scheduler.planner.store
        self.clock = scheduler.planner.clock
        self.lock = RLock()
        self.error = None
        self.retry = None

    def diagnostics(self):
        with self.lock:
            records = backup.catalog(self.store)
            with self.store.uow(read=True) as c:
                paused = bool(db.meta(c,"delivery_paused",False))
                last = db.meta(c,"last_rolling")
                schema = c.exec_driver_sql("PRAGMA user_version").scalar()
            return dict(records=records, version=__version__, schema=schema,
                        platform=platform.system(), sqlite=sqlite3.sqlite_version,
                        folder=str(self.store.path.parent.parent/"backups"), paused=paused,
                        error_message=self.error, last=last)

    def auto(self):
        """Invoked after a successful calculation, including the first check after sleep."""
        now = self.clock.now().astimezone(UTC)
        if self.retry and self.retry > now:
            return False
        with self.lock:
            try:
                with self.store.uow(read=True) as c:
                    settings = db.meta(c,"settings",{})
                    if not settings.get("backup_enabled", True) or not db.meta(c,"version",0):
                        return False
                    last = db.meta(c,"last_rolling")
                    if last:
                        elapsed = now - datetime.fromisoformat(last)
                        if elapsed < timedelta(hours=settings.get("backup_hours",24)):
                            return False
                backup.create(self.store,now,"rolling")
                with self.store.uow() as c:
                    db.save(c,"last_rolling",now.isoformat())
                backup.prune(self.store,settings.get("backup_keep",7))
                self.retry = self.error = None
                return True
            except Exception:
                self.retry = now + timedelta(minutes=15)
                self.error = "Ошибка автоматической копии. Проверьте права, свободное место и папку backups."
                return True

    def create(self, kind="manual"):
        with self.lock:
            try:
                return backup.create(self.store,self.clock.now(),kind)
            except Exception:
                raise ValueError("Не удалось создать и проверить резервную копию. Изменение отменено.") from None

    def before_confirm(self, action, token, editor):
        kind = action.get("kind")
        # Emptying the bin verifies its snapshot under the Editor's write lock,
        # even when called directly outside the desktop bridge.
        if kind in ("baseline","discard","recovery","convert","empty_trash") or (
                kind == "save" and action.get("table") in ("notes","contacts","settings")):
            return
        preview = editor.preview(action)
        if preview.get("token") != token:
            raise ValueError("Предпросмотр устарел. Повторите проверку.")
        if kind in ("batch","approve","undo","wizard","trash","restore") or len(preview.get("differences",{})) >= 10:
            self.create("before-change")

    def restore(self, name, sha256, version):
        if not isinstance(name,str) or not isinstance(sha256,str) or type(version) is not int:
            raise ValueError("Выберите проверенную копию.")
        # The bridge serializes user commands. Always take the scheduler lock before
        # the backup lock, in the same order as its minute hook.
        with self.scheduler.suspend(), self.lock:
            with self.store.uow(read=True) as c:
                if version != db.meta(c,"version",0):
                    raise ValueError("Профиль изменился. Проверьте копию ещё раз.")
            try:
                previous = backup.restore(self.store,self.clock.now(),name,sha256)
                self.retry = self.error = None
            except Exception:
                raise ValueError("Восстановление не подтверждено. Проверьте архив, версию, права и место на диске.") from None
        self.scheduler.wake()
        return {"previous":previous}

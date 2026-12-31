"""The webview can issue only validated application commands."""
import json
import logging
from threading import RLock
from project_tracker.application import inbox, view
from project_tracker.infrastructure import db
from project_tracker.infrastructure.google_calendar import GoogleCalendar
from project_tracker.infrastructure.yandex_calendar import YandexCalendar
from .files import ReportsFolder, choose_google_client
from .max_session import MaxSession, personal
from .max_startup import MaxStartup
from .calendar_sync import CalendarSync

LOG = logging.getLogger(__name__)
FIELDS = {
    "yandex":{"action","month"}, "yandex_push":{"month","id","token"},
    "yandex_discover":{"login","password"}, "yandex_connect":{"id","month"},
    "yandex_cancel":set(), "yandex_help":set(), "yandex_connect_auto":{"id","month"},
    "max_inspect":{"id"},
    "max_auto_status":set(), "max_auto_preview":{"config"}, "max_auto_save":{"config","token","confirmed"},
    "max_auto_disable":set(), "max_auto_stop":set(), "max_auto_resolve":{"id","action","confirmed"},
    "google_client":set(), "google":{"action","month"}, "google_push":{"month","id","token"},
    "max_session":{"action"}, "max_review":{"id"}, "max_submit":{"id","token","chat"},
    "report_folder":set(), "choose_report_folder":set(), "open_report_folder":set(),
    "read":set(), "max_pause":{"paused"}, "history":{"table","id"}, "baseline":{"project_id","id"},
    "backups":set(), "backup":set(), "restore":{"name","sha256","version"},
    "report":{"filters"}, "export":{"filters","format","fingerprint"},
    "preview":{"action"}, "confirm":{"action","token"}, "seen":{"id","seen"}, "refresh":set(),
}


class Bridge:
    def __init__(self, scheduler, maintenance=None):
        self.lock = RLock()
        self.closed = False
        self.maintenance = maintenance
        self.scheduler = scheduler
        self.editor = scheduler.planner
        self.store = self.editor.store
        self.clock = self.editor.clock
        root = self.store.path.parent.parent
        self.folders = ReportsFolder(root)
        self.google = GoogleCalendar(root)
        self.yandex = YandexCalendar(root)
        self.max_session = MaxSession(root)
        self.max_auto = MaxStartup(self)
        self.calendar_sync = CalendarSync(self)
        self.calendar_sync.start()

    def close(self):
        self.max_auto.shutdown()
        self.closed = True
        self.max_session.close()
        thread = self.max_auto.thread
        if thread and thread.is_alive():
            thread.join(timeout=3)
        self.calendar_sync.close()
        self.google.close()
        self.yandex.close()
        with self.lock:
            self.closed = True
            self.max_session.close()

    def calendar_data(self):
        with self.store.uow(read=True) as c:
            data = view.read(c, self.clock)
        rows = [dict(id=t["id"], title=t["title"], date=t["finish"]) for t in data["tasks"]
                if t["can_remind"]]
        return data["settings"].get("zone", ""), rows, data

    def request(self, dto):
        try:
            if (not isinstance(dto,dict) or not isinstance(dto.get("op"),str)
                    or dto["op"] not in FIELDS or dto.keys() != FIELDS[dto["op"]] | {"op"}
                    or len(db.encode(dto)) > 1_000_000):
                raise ValueError("Недопустимая команда")
            # The sidecar can wait for navigation. Never block edits or calendar
            # updates while it waits. One channel serializes manual and startup use.
            if dto["op"] in ("max_session", "max_submit", "max_inspect"):
                return self.max_auto.manual(dto)
            with self.lock:
                if self.closed:
                    raise ValueError("Приложение закрывается")
                if dto["op"] == "yandex_discover":
                    pass  # release the lock before DAV discovery
                elif dto["op"] in ("yandex_connect", "yandex_connect_auto"):
                    state = self.yandex.connect(dto["id"], dto["month"], dto["op"] == "yandex_connect_auto")
                    self.calendar_sync.configure(state["auto"])
                    return self.calendar_sync.status(state)
                elif dto["op"] == "yandex":
                    action = dto["action"]
                    if action not in ("status", "sync", "disconnect", "enable_auto", "disable_auto", "wake"):
                        raise ValueError("Неизвестная команда календаря.")
                    if action != "sync":
                        state = self.yandex.request("status" if action == "wake" else action, dto["month"], "", [])
                        if action in ("enable_auto", "disable_auto", "disconnect"):
                            self.calendar_sync.configure(state["auto"])
                        if action == "wake":
                            self.calendar_sync.wake()
                        return self.calendar_sync.status(state)
                    zone, rows, _ = self.calendar_data()
                elif dto["op"] != "google":
                    result = self._dispatch(dto)
                    if dto["op"] in ("confirm", "yandex_push"):
                        self.calendar_sync.wake()
                    return result
                else:
                    if dto["action"] not in ("status", "connect", "sync", "disconnect"):
                        raise ValueError("Неизвестная команда календаря.")
                    zone, rows, _ = self.calendar_data()
            # Do not keep SQLite or the command lock open during discovery or calendar reads.
            if dto["op"] == "yandex_discover":
                return self.yandex.discover(dto["login"], dto["password"])
            if dto["op"] == "yandex":
                return self.calendar_sync.status(self.yandex.request("sync", dto["month"], zone, rows))
            return self.google.request(dto["action"], dto["month"], zone, rows)
        except ValueError as error:
            return {"error":str(error)[:1000]}
        except (TypeError, KeyError, RecursionError, OverflowError):
            return {"error":"Проверьте формат данных"}
        except Exception as error:
            LOG.error("Command failure %s",type(error).__name__)
            return {"error":"Не удалось выполнить операцию. Проверьте профиль и повторите попытку."}

    def _dispatch(self, d):
        op = d["op"]
        if op == "yandex_help":
            return self.yandex.help()
        if op == "yandex_cancel":
            return self.yandex.cancel()
        if op == "yandex_push":
            zone, rows, _ = self.calendar_data()
            return self.yandex.push(d["month"], zone, rows, d["id"], d["token"])
        if op == "google_client":
            raw = choose_google_client()
            return {"configured": self.google.install_client(raw) if raw is not None else False}
        if op == "google_push":
            zone, rows, _ = self.calendar_data()
            return self.google.request("push", d["month"], zone, rows, dict(id=d["id"],token=d["token"]))
        if op.startswith("max_auto_"):
            return self.max_auto.command(d)
        if op == "max_review":
            return personal(self, d)
        if op == "report_folder":
            return {"folder":str(self.folders.path)}
        if op == "choose_report_folder":
            return self.folders.choose()
        if op == "open_report_folder":
            return self.folders.reveal()
        if op == "read":
            diagnostics = self.scheduler.diagnostics()
            if self.maintenance and self.maintenance.error:
                diagnostics["backup_error"] = self.maintenance.error
            with self.store.uow(read=True) as c:
                return dict(view.read(c,self.clock),diagnostics=diagnostics,profile=str(self.store.path.parent.parent),
                            max_auto=self.max_auto.status(c, short=True))
        if op in {"backups","backup","restore"}:
            if self.maintenance is None:
                raise ValueError("В этом профиле резервирование недоступно.")
            if op == "backups":
                return self.maintenance.diagnostics()
            if op == "backup":
                return self.maintenance.create()
            if not self.max_auto.channel.acquire(blocking=False):
                raise ValueError("Остановите отправку и дождитесь завершения операции MAX.")
            try:
                self.max_auto.stopped.set()
                self.max_session.close()
                if self.calendar_sync.enabled:
                    self.yandex.request("disable_auto", "", "", [])
                    self.calendar_sync.configure(False)
                return self.maintenance.restore(d["name"],d["sha256"],d["version"])
            finally:
                self.max_auto.channel.release()
        if op == "max_pause":
            paused = d["paused"]
            with self.store.uow() as c:
                self.max_auto.set_paused(c, paused)
            return {"paused": paused}
        if op == "history":
            if d["table"] not in db.TABLES or not isinstance(d["id"],str):
                raise ValueError("Неизвестная карточка")
            with self.store.uow(read=True) as c:
                return view.history(c,d["table"],d["id"])
        if op == "baseline":
            if type(d["id"])!=int or not isinstance(d["project_id"],str):
                raise ValueError("Неизвестная версия")
            with self.store.uow(read=True) as c:
                text = c.exec_driver_sql("SELECT payload FROM plans WHERE id=? AND project_id=? AND kind='baseline'",
                                         (d["id"],d["project_id"])).scalar()
                if not text:
                    raise ValueError("Снимок отсутствует")
                return json.loads(text)
        if op in {"report","export"}:
            from project_tracker.application.reports import report
            with self.store.uow(read=True) as c:
                data = report(view.read(c,self.clock),d["filters"])
            fingerprint = db.digest(data)
            if op == "report":
                return dict(data,fingerprint=fingerprint)
            if d["fingerprint"] != fingerprint:
                raise ValueError("Срез изменился. Обновите отчёт перед выгрузкой.")
            from project_tracker.infrastructure.exports import export
            path = export(self.folders.target(),data,d["format"])
            return {"path":str(path)}
        if op == "seen":
            return {"changed":inbox.mark_seen(self.store,self.clock,d["id"],d["seen"])}
        if op == "refresh":
            self.scheduler.wake()
            return self.scheduler.diagnostics()
        if not isinstance(d["action"],dict):
            raise ValueError("Проверьте параметры команды")
        transfer = None
        if d["action"].get("kind") in ("google_due", "yandex_due"):
            a = d["action"]
            if set(a) - {"title"} != {"kind","id","month","token","version"}:
                raise ValueError("Неверные параметры переноса срока.")
            zone, rows, data = self.calendar_data()
            job = next((t for t in data["tasks"] if t["id"] == a["id"] and t["active"]), None)
            if not job or a["version"] != data["version"]:
                raise ValueError("Задача изменилась. Обновите календарь.")
            provider = self.yandex if a["kind"] == "yandex_due" else self.google
            due = provider.remote_due(a["month"], zone, rows, job["id"], a["token"])
            patch = {"id": job["id"], "planned_due" if job.get("project_id") else "due_date": due}
            transfer = dict(title=job["title"], before=job["finish"], after=due)
            if provider is self.yandex:
                transfer["source"] = "yandex"
            d = dict(d, action=dict(kind="save", table="tasks", version=a["version"], data=patch))
        if op == "preview":
            result = self.editor.preview(d["action"])
            if transfer:
                result["transfer"] = transfer
            # The comparison page needs changed spans only. Never transport full DAGs twice.
            for name in ("before","after","forecast"):
                plan = result.get(name)
                if plan:
                    section = {k:plan.get(k) for k in ("incomplete","finish","delta","work_delta")}
                    if name!="forecast":
                        section["rows"] = {k:plan["rows"][k] for k in result["differences"] if k in plan["rows"]}
                    result[name]=section
            return result
        if self.maintenance:
            self.maintenance.before_confirm(d["action"],d["token"],self.editor)
        result = self.editor.confirm(d["action"],d["token"])
        return {k:v for k,v in result.items() if k in {"id","titles","version","as_of"}}

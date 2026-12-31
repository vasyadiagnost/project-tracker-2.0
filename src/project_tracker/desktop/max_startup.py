"""One owner-controlled pass per main process. No timer, polling or queue consumer."""
from collections import Counter
from datetime import UTC
from hashlib import sha256
import os
from threading import Event, Lock, Thread
from uuid import uuid4

from project_tracker.application import max_journal as journal, max_messages
from project_tracker.application.notifications import _local
from project_tracker.infrastructure import db
from project_tracker.infrastructure.max_transport import valid_chat_id
from .max_session import REFUSALS, Unavailable, _pause, authorize_input, check_limit, personal

FLAGS = ("owner", "personal", "reminders", "today", "overdue", "soon")
DEFAULT = dict.fromkeys(FLAGS, False) | dict(days=list(range(5)), recipients=[])
TEST_ONLY = "Только предпросмотр. Автоотправка доступна в рабочем профиле."
STALE = "Изменились данные или разрешения. Отправка отменена."
STOPPED = "Автоотправка остановлена."
NO_DATA = "Нет новых разрешённых событий."
ERROR = "Не удалось выполнить проверку. Сверьте журнал MAX."
EXPLAIN = {
    "start_failed": "Не удалось запустить помощник MAX. Проверьте комплект и сохранённый вход.",
    "guard_failed": "Защитная проверка браузера не пройдена.",
    "navigation_failed": "MAX недоступен. Проверьте интернет.",
    "login_required": "Вход истёк. Войдите заново в настройках MAX Sender.",
    "editor_busy": "Проверьте черновик и доступность поля ввода.",
    "route_changed": "MAX открыл другой адрес. Проверьте ID чата.",
    "chat_unavailable": "Чат недоступен. Проверьте ID и доступность MAX.",
    "editor_missing": "Поле ввода MAX не найдено.",
    "editor_ambiguous": "Не удалось однозначно определить поле ввода.",
    "focus_failed": "Не удалось выбрать поле ввода.",
    "refused": "Отказ до ввода текста.",
    **{code: str(Unavailable(code)) for code in ("unreadable", "vault_locked", "browser_missing")},
}


def _options(raw):
    if (not isinstance(raw, dict) or raw.keys() != DEFAULT.keys()
            or any(type(raw[k]) is not bool for k in FLAGS)
            or not isinstance(raw["days"], list)
            or not all(type(d) is int and 0 <= d <= 6 for d in raw["days"])
            or not isinstance(raw["recipients"], list)
            or not all(isinstance(k, str) and 0 < len(k) <= 128 for k in raw["recipients"])
            or any(len(set(raw[k])) != len(raw[k]) for k in ("days", "recipients"))):
        raise ValueError("Проверьте настройки автоотправки.")
    return raw


def _contacts(c):
    return {r["id"]: r for r in db.rows(c, "contacts")}


def _routes(c, contacts, options):
    counts = Counter(p.get("chat_id") for p in contacts.values())
    routes, issues = {}, []
    for key in options["recipients"]:
        row = contacts.get(key, {})
        chat = row.get("chat_id")
        if not (row.get("active") and row.get("confirmed") and row.get("notify")
                and isinstance(chat, str) and len(chat) <= 255 and valid_chat_id(chat)):
            issues.append(row.get("name", "Контакт") + " · проверьте активность, ID и разрешения.")
        elif counts[chat] != 1:
            issues.append(row["name"] + " · один чат указан у нескольких контактов.")
        else:
            routes[key] = db.digest([key, chat, db.meta(c, "max_auto/route/" + db.digest(key), 0)])
    return routes, issues


def _invalid(options):
    if not (options["owner"] or options["personal"] or options["reminders"]):
        return "Выберите хотя бы один тип отправки."
    if not options["recipients"]:
        return "Выберите получателей."
    if options["owner"] and "me" not in options["recipients"]:
        return "Для сводки руководителю выберите проверенный чат «Я»."
    if not options["days"]:
        return "Выберите дни для сводок и переноса выходных сроков."
    if options["reminders"] and not any(options[k] for k in ("today", "overdue", "soon")):
        return "Выберите повод для напоминаний."
    return ""


class MaxStartup:
    def __init__(self, bridge):
        self.bridge = bridge
        self.store, self.clock = bridge.store, bridge.clock
        self.work = False
        self.armed = self.started = self.day = self.initial_pause = None
        self.closing, self.stopped = Event(), Event()
        self.channel, self.once = Lock(), Lock()
        self.thread = None
        self.active = None

    def arm(self):
        # A later login, consent, restore or settings change must not start a pass.
        with self.store.uow(read=True) as c:
            self.work = not c.exec_driver_sql("SELECT 1 FROM meta WHERE key GLOB 'examples/*' LIMIT 1").scalar()
            self.armed = db.meta(c, journal.CONFIG, {}).get("revision")
            self.started = self.clock.now()
            if self.work and self.armed:
                settings = db.meta(c, "settings", {})
                try:
                    self.initial_pause = _pause(c, self.started, settings)
                    self.day = _local(self.started, settings).date()
                except (ValueError, KeyError):
                    self.initial_pause = "Проверьте часовой пояс профиля."

    def identity(self):
        vault = self.bridge.max_session.vault
        try:
            info = vault._check()
            if not info or not 0 < info.st_size <= 9 * 1024 * 1024:
                return None
            with vault.file.open("rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    return None
                fingerprint = sha256(stream.read(info.st_size)).hexdigest()
            database = self.store.path.stat()
            return db.digest([str(self.store.path), database.st_dev, database.st_ino,
                              info.st_ino, info.st_mtime_ns, fingerprint])
        except (OSError, ValueError):
            return None

    def _work(self, c):
        return self.work and not c.exec_driver_sql(
            "SELECT 1 FROM meta WHERE key GLOB 'examples/*' LIMIT 1").scalar()

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def _permitted(self, c, saved, identity, contacts):
        if not self._work(c):
            return [], [TEST_ONLY]
        if not saved:
            return [], ["Автоотправка выключена."]
        if not identity or saved["sender"] != identity:
            return [], ["Вход или профиль изменился. Заново подтвердите аккаунт и чаты."]
        options = _options(saved["config"])
        routes, issues = _routes(c, contacts, options)
        valid = []
        for key, route in routes.items():
            if saved["routes"].get(key) == route:
                valid.append(key)
            else:
                issues.append(contacts[key]["name"] + " · подтвердите чат заново.")
        return valid, issues

    def set_paused(self, c, paused):
        if type(paused) is not bool:
            raise ValueError("Укажите состояние паузы MAX.")
        if paused:
            # Resuming cannot restart the interrupted launch or replay its messages.
            self.stopped.set()
        if bool(db.meta(c, "delivery_paused", False)) != paused:
            now = self.clock.now().astimezone(UTC)
            action = "pause" if paused else "resume"
            db.save(c, "delivery_paused", paused)
            db.audit(c, now, db.digest([action, now.isoformat()]), "delivery", "delivery_" + action,
                     dict(paused=paused))

    def status(self, c, *, short=False):
        saved = db.meta(c, journal.CONFIG, {})
        identity = self.identity() if saved or not short else None
        contacts = _contacts(c) if saved or not short else {}
        valid, issues = self._permitted(c, saved, identity, contacts)
        last = db.meta(c, journal.LAST) if self._work(c) else None
        if short:
            reason = next(iter(issues), "")
            if last and last["reasons"] and saved and not self.running:
                reason = last["reasons"][0]
            return dict(running=self.running, enabled=bool(valid), reason=reason,
                        paused=bool(db.meta(c, "delivery_paused", False)))
        return dict(config=saved.get("config", DEFAULT), work=self._work(c), saved=bool(identity),
                    consent=bool(valid), reason=" ".join(issues), running=self.running, last=last,
                    history=journal.history(c, contacts, self.active), revision=saved.get("revision", ""))

    def preview(self, c, raw):
        options = _options(raw)
        contacts, now = _contacts(c), self.clock.now()
        identity = self.identity()
        routes, issues = _routes(c, contacts, options)
        reason = (TEST_ONLY if not self._work(c) else
                  "Сначала сохраните вход в MAX." if not identity else
                  _invalid(options) or next(iter(issues), ""))
        snap = journal.Snapshot(c)
        result = max_messages.build(c, now, options, snap, snap.cursor)
        skipped = [*issues, *result["skipped"]]
        settings = db.meta(c, "settings", {})
        if pause := _pause(c, now, settings):
            skipped.insert(0, pause)
        if not result["parts"] and not skipped:
            skipped.append(NO_DATA)
        parts = [dict(recipient=contacts[p["recipient"]]["name"], **{
            k: p[k] for k in ("chat", "text", "part", "total", "overdue")}) for p in result["parts"]]
        deferred = []
        if _local(now, settings).weekday() not in options["days"]:
            example = max_messages.build(c, now, options, snap, snap.cursor, illustrative=True)
            present = {(p["recipient"], rev) for p in result["parts"] for rev in p["overdue_revisions"]}
            for p in example["parts"]:
                overdue = [line for rev, line in zip(p["overdue_revisions"], p["overdue"], strict=True)
                           if (p["recipient"], rev) not in present]
                if overdue:
                    deferred.append(dict(recipient=contacts[p["recipient"]]["name"], chat=p["chat"],
                                         overdue=overdue))
        token = db.digest([db.meta(c, "version", 0), db.meta(c, journal.CONFIG),
                           _local(now, settings).date().isoformat(), options, routes, identity,
                           result, deferred, skipped, reason])
        return (dict(token=token, allowed=not reason, reason=reason, skipped=skipped, parts=parts, deferred=deferred),
                dict(config=options, sender=identity, routes=routes))

    def command(self, dto):
        op = dto["op"]
        if op == "max_auto_stop":
            self.stopped.set()
        if op in ("max_auto_status", "max_auto_preview", "max_auto_stop"):
            with self.store.uow(read=True) as c:
                if op == "max_auto_preview":
                    return self.preview(c, dto["config"])[0]
                return self.status(c)
        if op == "max_auto_disable":
            self.stopped.set()
            with self.store.uow() as c:
                c.exec_driver_sql("DELETE FROM meta WHERE key=?", (journal.CONFIG,))
                db.audit(c, self.clock.now(), uuid4().hex, "max_auto", "disabled", {})
                return self.status(c)
        if dto["confirmed"] is not True:
            raise ValueError("Подтвердите действие.")
        if not self.channel.acquire(blocking=False):
            raise ValueError("Дождитесь завершения операции MAX.")
        try:
            with self.store.uow() as c:
                if op == "max_auto_save":
                    data, config = self.preview(c, dto["config"])
                    if not data["allowed"] or dto["token"] != data["token"] or self.bridge.max_session.proc:
                        raise ValueError(data["reason"] or "Закройте окно входа и обновите предпросмотр.")
                    revision = uuid4().hex
                    db.save(c, journal.CONFIG, dict(config, revision=revision))
                    db.audit(c, self.clock.now(), revision, "max_auto", "consent", {})
                else:
                    if (not isinstance(dto["id"], str) or len(dto["id"]) != 32
                            or dto["action"] not in ("retry", "submitted")):
                        raise ValueError("Выберите попытку и результат сверки.")
                    if dto["action"] == "retry":
                        journal.finish(c, self.clock.now(), dto["id"], "retry",
                                       "Разрешён повтор при следующем подходящем запуске.")
                    else:
                        journal.finish(c, self.clock.now(), dto["id"], "verified", "Владелец нашёл сообщение в MAX.")
                return self.status(c)
        finally:
            self.channel.release()

    def manual(self, dto):
        if not self.channel.acquire(blocking=False):
            if dto.get("action") == "status":
                return dict(status="closed", saved=bool(self.identity()))
            raise ValueError("MAX Sender занят. Дождитесь окончания операции.")
        try:
            if self.closing.is_set():
                raise ValueError("Приложение закрывается.")
            result = personal(self.bridge, dto)
            if dto.get("action") in ("save", "forget"):
                with self.store.uow() as c:
                    c.exec_driver_sql("DELETE FROM meta WHERE key=?", (journal.CONFIG,))
            return result
        finally:
            self.channel.release()

    def ready(self, initial_ok):
        if not self.work or not self.once.acquire(blocking=False) or self.closing.is_set():
            return
        self.thread = Thread(target=self._pass, args=(initial_ok,), name="TrackerMaxStartup", daemon=True)
        self.thread.start()

    def shutdown(self):
        self.closing.set()
        self.stopped.set()

    def _redraw(self):
        if self.bridge.scheduler.on_change and not self.closing.is_set():
            self.bridge.scheduler.on_change()

    def _pass(self, initial_ok):
        result = dict(time=(self.started or self.clock.now()).astimezone(UTC).isoformat(),
                      processed=0, submitted=0, unknown=0, reasons=[])
        acquired = self.channel.acquire(blocking=False)
        try:
            self._redraw()
            if not initial_ok:
                result["reasons"].append("Не выполнен первичный пересчёт. Проверьте диагностику.")
            elif not acquired or self.bridge.max_session.proc:
                result["reasons"].append("MAX Sender занят.")
            elif not self.armed:
                result["reasons"].append("Автоотправка была выключена при запуске.")
            elif self.initial_pause:
                result["reasons"].append(self.initial_pause)
            else:
                self._send(result)
        except Exception:
            result["reasons"].append(ERROR)
        finally:
            # Even a crash before this commit leaves a reviewable reservation.
            try:
                result["reasons"] = list(dict.fromkeys(result["reasons"]))
                with self.store.uow() as c:
                    db.save(c, journal.LAST, result)
            except Exception:
                pass  # No retry, especially not after an ambiguous acknowledgement.
            self.active = None
            if acquired:
                self.channel.release()
            self.thread = None
            self._redraw()

    def _state(self, c, now):
        if self.stopped.is_set():
            return None, [STOPPED]
        saved = db.meta(c, journal.CONFIG, {})
        if self.armed != saved.get("revision") or db.meta(c, "scheduler", {}).get("error"):
            return None, [STALE]
        eligible, issues = self._permitted(c, saved, self.identity(), _contacts(c))
        settings = db.meta(c, "settings", {})
        if self.day != _local(now, settings).date():
            return None, ["Во время запуска сменилась дата. Отправка отменена."]
        if pause := _pause(c, now, settings):
            return None, [pause, *issues]
        if not eligible:
            return None, issues or [NO_DATA]
        return dict(saved["config"], recipients=eligible), issues

    def _check(self, c, now, snap, part):
        options, issues = self._state(c, now)
        if not options:
            return issues[0]
        if part["recipient"] not in options["recipients"]:
            return STALE
        # The frozen exclusions reproduce the initial numbering, even after
        # previous parts of the same digest were reserved by this process.
        current = max_messages.build(c, now, options, snap, snap.cursor)
        if part not in current["parts"]:
            return STALE
        return STOPPED if self.stopped.is_set() else ""

    def _attempt(self, part, plan, snap):
        with self.store.uow() as c:
            now = self.clock.now()
            if reason := self._check(c, now, snap, part):
                return "cancelled", reason
            try:
                check_limit(c, now)
                batch_id = journal.reserve(c, now, part, plan, snap)
            except ValueError as exc:
                return "cancelled", str(exc)
            self.active = batch_id

        denied = ""
        approved = False

        def authorize():
            nonlocal denied, approved
            if approved or self.stopped.is_set():
                denied = STOPPED
                return False
            with self.store.uow() as c:
                denied = self._check(c, self.clock.now(), snap, part)
                if not journal.owns(c, batch_id, part["keys"]):
                    denied = STALE
                if not denied and not authorize_input(c, self.clock.now(), batch_id):
                    denied = "Достигнут лимит сообщений MAX за минуту."
            approved = not denied and not self.stopped.is_set()
            return approved

        try:
            if self.stopped.is_set():
                denied, outcome = STOPPED, "refused"
            else:
                outcome = self.bridge.max_session.submit(part["chat"], part["text"], authorize=authorize)
        except Exception:
            outcome = "unknown"
        if outcome == "submitted" and approved:
            status, reason = "submitted", "Команда передана в MAX. Доставка и прочтение не подтверждены."
        elif outcome in REFUSALS:
            status, reason = ("cancelled" if denied else "refused"), denied or EXPLAIN[outcome]
        else:
            status, reason = "unknown", journal.CHECK
        with self.store.uow() as c:
            journal.finish(c, self.clock.now(), batch_id, status, reason)
        self.active = None
        return status, reason

    def _send(self, result):
        reasons = result["reasons"]
        with self.store.uow(read=True) as c:
            now = self.clock.now()
            options, issues = self._state(c, now)
            reasons.extend(issues)
            if not options:
                return
            snap = journal.Snapshot(c)
            plan = max_messages.build(c, now, options, snap, snap.cursor)
            names = _contacts(c)
        reasons.extend(plan["skipped"])
        seen, skip = set(), set()
        for part in plan["parts"]:
            if self.stopped.is_set():
                reasons.insert(0, STOPPED)
                break
            key = part["recipient"]
            if key in skip:
                continue
            seen.add(key)
            result["processed"] = len(seen)
            status, reason = self._attempt(part, plan["parts"], snap)
            if status in ("submitted", "unknown"):
                result[status] += 1
            if status != "submitted":
                skip.add(key)
                reasons.insert(0, names[key]["name"] + " · " + reason)
                if (self.bridge.max_session.failed or reason in
                        {EXPLAIN[k] for k in ("navigation_failed", "vault_locked", "login_required",
                                              "unreadable", "guard_failed", "browser_missing", "start_failed")}):
                    break
            self._redraw()
        if not seen and not reasons:
            reasons.append(NO_DATA)

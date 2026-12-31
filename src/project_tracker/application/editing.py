"""Versioned form and batch commands. The wizard shares validation and commit logic."""
from copy import deepcopy
import re
import uuid

from project_tracker.domain.calendar import Calendar
from project_tracker.domain.forecast import validate_start
from project_tracker.domain.records import CANCELLED, PRIORITIES, STATUSES, day, integer
from project_tracker.infrastructure import db

from .events import standalone_events
from . import handover
from .planning import (Planner, calculate, edit_plan, latest, load, local_day, persist,
                       project_tasks, record_forecast, revision, snapshot, validate_change)


FIELDS = {
    "projects": "title description goal initiator dri participants priority status start_date target_date "
                "calendar notes archived notify zone",
    "stages": "title project_id notes sort_order dri status target_date archived",
    "tasks": "title description project_id stage_id dri initiator controller co_executors status priority "
             "kind anchor duration finish incoming due_date control_date actual_start actual_finish "
             "remaining progress next_step expected_result waiting_for blocker_note archived notify reminders",
    "contacts": "name position organization details chat_id active notify confirmed notify_types",
    "settings": "risk_days zone theme digest_time digest_enabled daily_overdue quiet_start quiet_end backup_enabled backup_hours backup_keep",
}
STATUSES_BY_TABLE = {
    "projects": ("Инициирован", "В работе", "На паузе", "Завершён", "Отменён"),
    "stages": ("Не начат", "В работе", "На паузе", "Завершён"),
    "tasks": STATUSES,
}
TEXT = set("title name description goal notes next_step expected_result waiting_for blocker_note "
           "position organization details chat_id zone".split())
DATES = set("start_date target_date anchor due_date control_date actual_start actual_finish finish".split())
CONTACTS = {"dri", "initiator", "controller", "participants", "co_executors"}


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("Укажите местное время в формате ЧЧ:ММ")


def _reminders(items):
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("Проверьте список напоминаний")
    for rule in items:
        if not isinstance(rule, dict) or set(rule) - {"source", "time", "days", "date"}:
            raise ValueError("Проверьте параметры напоминания")
        if rule["source"] not in ("due", "control", "date"):
            raise ValueError("Укажите срок, контрольную дату или дату напоминания")
        integer(rule["days"], 0, 36500, "Дней до события")
        _time(rule["time"])
        if (rule["source"] == "date") != bool(day(rule.get("date"))):
            raise ValueError("Проверьте дату напоминания")


def _assignments(state, prior, patch):
    for field in CONTACTS & patch.keys():
        if field in ("participants", "co_executors"):
            ids, previous = patch[field], prior.get(field, [])
            if not isinstance(ids, list) or len(ids) != len(set(ids)) or len(ids) > 10000:
                raise ValueError("Проверьте список участников и повторы")
        else:
            ids = [patch[field]] if patch[field] is not None else []
            previous = [prior.get(field)]
        for key in ids:
            contact = state["contacts"].get(key)
            if not contact or (not contact["active"] and key not in previous):
                raise ValueError("Нельзя назначить отсутствующий или архивный контакт")


def _validate(state, table, prior, patch, clock):
    if set(patch) - set(FIELDS[table].split()):
        raise ValueError("Есть недопустимые поля записи")
    for field in TEXT & patch.keys():
        value = patch[field]
        limit = 255 if field in ("title", "name", "chat_id", "zone") else 100_000
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError(f"Недопустимый текст или превышен лимит {limit} символов")
        if field in ("title", "name", "chat_id", "zone"):
            patch[field] = value.strip()
    for field in DATES & patch.keys():
        if not day(patch[field]):
            patch[field] = None
    for field in {"active", "archived", "confirmed", "notify", "digest_enabled", "daily_overdue", "backup_enabled"} & patch.keys():
        if type(patch[field]) is not bool:
            raise ValueError("Некорректный логический признак")
    if "zone" in patch:
        clock.today(patch["zone"])
    if "status" in patch and patch["status"] not in STATUSES_BY_TABLE[table]:
        raise ValueError("Неизвестный статус")
    if "priority" in patch and patch["priority"] not in PRIORITIES:
        if not patch["priority"] or patch["priority"] != prior.get("priority"):
            raise ValueError("Неизвестный приоритет")
    if "sort_order" in patch:
        integer(patch["sort_order"], 0, 1_000_000, "Порядок фазы")
    if "reminders" in patch:
        _reminders(patch["reminders"])
    for field in {"digest_time", "quiet_start", "quiet_end"} & patch.keys():
        _time(patch[field])
    if "notify_types" in patch:
        from .notifications import TYPES
        selected = patch["notify_types"]
        if (not isinstance(selected, list) or any(k not in TYPES for k in selected)
                or len(selected) != len(set(selected))):
            raise ValueError("Проверьте типы уведомлений")
    if "backup_hours" in patch:
        integer(patch["backup_hours"], 1, 720, "Период резервирования")
    if "backup_keep" in patch:
        integer(patch["backup_keep"], 1, 100, "Хранимые автокопии")
    if "risk_days" in patch:
        integer(patch["risk_days"], 0, 365, "Горизонт риска")
    if "theme" in patch and patch["theme"] not in ("light", "dark"):
        raise ValueError("Выберите светлую или тёмную тему")
    _assignments(state, prior, patch)


def _calendar(raw, prior):
    if not isinstance(raw, dict) or set(raw) - {"weekdays", "version", "exceptions", "source"}:
        raise ValueError("Проверьте настройки календаря")
    cal = Calendar.from_dict(raw).to_dict()
    cal["version"] = prior.get("version", 1) if prior else 1
    if prior and prior != cal:
        cal["version"] += 1
    return cal


def apply_rows(state, table, rows, ids, now, clock):
    """Apply one table's changes in memory. All edits to the graph form one batch."""
    warnings, plans, check, projects = [], [], [], set()
    if len(set(ids)) != len(ids):
        raise ValueError("Записи повторяются")
    for data, key in zip(rows, ids, strict=True):
        patch = deepcopy(data)
        if table == "settings":
            _validate(state, table, state["settings"], patch, clock)
            state["settings"].update(patch)
            continue
        prior = state[table].get(key)
        if "id" in patch:
            if patch.pop("id") != key or not prior:
                raise ValueError("Запись не найдена")
        elif prior is not None:
            raise ValueError("Идентификатор уже занят")
        if table == "tasks" and "planned_due" in patch:
            target = patch.pop("planned_due")
            job = dict(prior or {}, **patch)
            if not job.get("project_id") or set(patch) & {"anchor","duration","finish"}:
                raise ValueError("Для проектной работы укажите либо срок, либо параметры плана.")
            project = state["projects"][job["project_id"]]
            patch.update(handover.deadline_patch(project, job, target))
        _validate(state, table, prior or {}, patch, clock)
        row = dict(prior) if prior else dict(id=key, created_at=now.isoformat())
        if not prior:
            if table in STATUSES_BY_TABLE:
                row.update(archived=False, status=STATUSES_BY_TABLE[table][0])
            if table in ("projects", "tasks"):
                row.update(priority="Средний", notify=table == "tasks")
            if table == "contacts":
                row.update(active=True, chat_id="", notify=False, confirmed=False)
            if table == "projects":
                row.update(calendar=Calendar().to_dict(), participants=[], zone="")
            if table == "tasks":
                row.update(kind="work", project_id=None, stage_id=None, progress=0,
                           co_executors=[], reminders=[], dri=None if patch.get("project_id") else "me")
        row.update(patch, updated_at=now.isoformat())
        name = "name" if table == "contacts" else "title"
        if not row.get(name):
            raise ValueError("Заполните ФИО" if table == "contacts" else "Заполните название")
        if table == "contacts":
            if key == "me" and (not row["active"] or row["name"] != "Я"):
                raise ValueError("Нельзя переименовать или архивировать системный контакт")
            if prior and row["chat_id"] != prior.get("chat_id") and "confirmed" not in patch:
                row["confirmed"] = False
            if row.get("confirmed") and not row["chat_id"]:
                raise ValueError("Для подтверждения маршрута укажите MAX chat ID")
        if table == "projects":
            projects.add(key)
            if "calendar" in patch:
                row["calendar"] = _calendar(patch["calendar"], prior and prior["calendar"])
            if not row.get("legacy_baseline") and not row.get("original_target_date") and row.get("target_date"):
                row["original_target_date"] = row["target_date"]
        if table in ("stages", "tasks"):
            pid = row.get("project_id")
            if prior and pid != prior.get("project_id"):
                raise ValueError("Нельзя менять проект существующей записи")
            if (pid is not None or table == "stages") and pid not in state["projects"]:
                raise ValueError("Проект не найден")
            projects.add(pid)
        if table == "tasks":
            if prior and row.get("actual_start") != prior.get("actual_start"):
                row.pop("handover", None)
            stage = row.get("stage_id")
            if stage is not None:
                phase = state["stages"].get(stage)
                if not phase or phase["project_id"] != pid:
                    raise ValueError("Выберите фазу этого проекта")
            if pid and row.get("due_date"):
                raise ValueError("Срок проектной работы задаётся через план")
            if not pid and (row.get("incoming") or row.get("finish")):
                raise ValueError("У отдельной задачи нет зависимостей или планового финиша")
            if pid:
                edit = {"id": key}
                if "incoming" in patch:
                    edit["incoming"] = patch["incoming"]
                if row.get("finish"):
                    edit["finish"] = row["finish"]
                    if row.get("duration") is None:
                        # The graph derives D from the dependency-constrained start and supplied end.
                        row["duration"] = 1
                plans.append(edit)
            row.pop("incoming", None)
            row.pop("finish", None)
            if row.get("status") == CANCELLED or row.get("archived"):
                warnings.append("Архив и отмена не снимают зависимостей. Проверьте связанные работы.")
            if row.get("status") == "Ожидаем ответ" and not row.get("control_date"):
                warnings.append("Ожидание ответа без контрольной даты.")
            today = local_day(state, pid, clock) if pid else clock.today(state["settings"].get("zone", ""))
            when = validate_change(row, prior or {}, today)
            if pid and when:
                check.append((key, when))
                if not row.get("actual_start") and not row.get("actual_finish"):
                    warnings.append("Начало работы не подтверждено фактической датой.")
        state[table][key] = row
    if len(projects) > 1:
        raise ValueError("Изменяйте задачи одного проекта за раз")
    pid = next(iter(projects), None)
    if plans:
        edit_plan(state, {"project_id": pid, "edits": plans})
        if any("planned_due" in row for row in rows):
            calculated = snapshot(state, pid)
            for key, row in zip(ids, rows, strict=True):
                if "planned_due" in row and calculated["rows"][key]["finish"] != row["planned_due"]:
                    raise ValueError("Срок противоречит связям. Проверьте предшественников и рабочий календарь.")
    if check:
        plan = snapshot(state, pid)
        tasks = project_tasks(state, pid)
        for key, observed in check:
            validate_start(plan, tasks, key, observed)
    return pid, warnings


class Editor(Planner):
    def _prepare(self, c, action, token):
        kind = action.get("kind")
        if kind == "empty_trash":
            from .trash import empty
            return empty(self, c, action, token)
        if kind in ("trash", "restore"):
            from .trash import prepare
            return prepare(self, c, action, token)
        if kind=="convert" or (kind=="save" and action.get("table")=="notes"):
            from .notes import prepare_note
            return prepare_note(self,c,action,token)
        if kind == "wizard":
            from .wizard import prepare
            return prepare(self, c, action, token)
        if kind not in ("save", "batch", "complete"):
            return super()._prepare(c, action, token)
        if set(action) != {"kind", "table", "data", "version"} or action["table"] not in FIELDS:
            raise ValueError("Недопустимая команда сохранения")
        table, data = action["table"], action["data"]
        version = db.meta(c, "version", 0)
        if type(action["version"]) is not int or action["version"] != version:
            raise ValueError("Версия устарела. Откройте запись заново.")
        if kind == "batch":
            if (table != "tasks" or not isinstance(data, list) or not 1 <= len(data) <= 10000
                    or not all(isinstance(row, dict) and row.get("id") for row in data)):
                raise ValueError("Для массовой правки выберите существующие задачи")
            rows = data
        else:
            if not isinstance(data, dict):
                raise ValueError("Проверьте формат записи")
            rows = [data]
        ids = [row["id"] if "id" in row else db.digest([version, table, row])[:32] for row in rows]
        state = load(c)
        old, now = deepcopy(state), self.clock.now()
        if kind == "complete":
            if table != "tasks" or not data.get("id") or data.get("archived"):
                raise ValueError("Выберите активную задачу.")
            rows = [handover.complete(state, data, self.clock)]
        pid, warnings = apply_rows(state, table, rows, ids, now, self.clock)
        return self.finish(c, action, token, old, state, now, table, ids, pid, warnings)

    def finish(self, c, action, token, old, state, now, table, ids, pid, warnings, *, baseline=False):
        """Bind confirmation to the exact graph and dates before publishing a single transaction."""
        version = db.meta(c, "version", 0)
        if type(action["version"]) is not int or action["version"] != version:
            raise ValueError("Версия устарела. Откройте запись заново.")
        started = handover.advance(state, ids[0], now) if action["kind"] == "complete" else []
        before = snapshot(old, pid) if pid in old["projects"] else None
        after = snapshot(state, pid) if pid else None
        today = local_day(state, pid, self.clock) if pid else self.clock.today(state["settings"].get("zone", ""))
        forecast = calculate(state, pid, after, today) if pid else None
        conflicts = []
        if after:
            for key, dates in after["rows"].items():
                task = state["tasks"][key]
                observed = task.get("actual_start") or task.get("actual_finish")
                if forecast["rows"][key]["conflict"] or (not task.get("handover") and observed and dates["start"] and dates["start"] > observed):
                    conflicts.append(key)
            if after["tasks"] and after["incomplete"]:
                warnings.append("Есть задачи с нерассчитанными сроками.")
        if baseline and (not after or after["incomplete"]):
            raise ValueError("Первоначальный план требует заполненных и согласованных сроков")
        result = dict(before=before, after=after, forecast=forecast, conflicts=conflicts, id=ids[0],
                      version=version, warnings=list(dict.fromkeys(warnings)), as_of=today.isoformat())
        from .planning import differences
        result["differences"] = differences(before,after)
        if action["kind"] == "complete":
            result.update(started=started, completed=state["tasks"][ids[0]]["actual_finish"])
        result["token"] = db.digest([action, result])
        if token is None:
            return result
        if token != result["token"]:
            raise ValueError("Предпросмотр устарел, проверьте изменения снова")
        run = uuid.uuid4().hex
        changed = before and after and any(before[k] != after[k] for k in ("tasks", "edges", "calendar"))
        reason = "plan_edited" if changed else "save"
        if changed and before["calendar"] != after["calendar"]:
            reason = "calendar_changed"
        persist(c, old, state, now, run, reason)
        if table == "settings":
            db.save(c, "settings", state["settings"])
            db.audit(c, now, run, "settings", "save", {"fields": sorted(action["data"])})
            self.refresh(c, state)
        elif pid:
            current = latest(c, pid)
            base = current["id"] if current else None
            if changed and not base:
                base = revision(c, pid, "current", None, now, before)
            if not baseline and (action["kind"] == "complete" or
                    (changed and before and any(before["tasks"].get(k) and before["tasks"][k] != t
                                                for k, t in after["tasks"].items()))):
                handover.freeze(c, pid, base, before, now, run)
            key = revision(c, pid, "current", base, now, after) if changed or not base else base
            if baseline:
                revision(c, pid, "baseline", key, now, after)
            if changed:
                from .planning import audit_cascade
                audit_cascade(c,pid,before,after,key,now,today,run,reason)
            if changed or baseline:
                db.audit(c, now, run, "projects/" + pid, reason, dict(base=base, revision=key, baseline=baseline))
            record_forecast(c, state, pid, forecast, key, now, today, run, reason, after)
        elif table == "tasks":
            standalone_events(c, state, now, today)
        db.save(c, "version", version + 1)
        return result

"""Transactional notification policy. No transport calls, credentials or retry logic."""
from datetime import datetime
import json
from zoneinfo import ZoneInfo

from project_tracker.domain.calendar import FixedClock
from project_tracker.domain.records import CANCELLED, DONE
from project_tracker.infrastructure import db

from .agenda import reminder_date
from .events import emit


TYPES = ("assignment", "due", "overdue", "current", "forecast", "available", "reminder")


def _local(now, settings, project=None):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Для расчёта уведомлений требуется время с часовым поясом")
    zone = (project or {}).get("zone") or settings.get("zone")
    return now.astimezone(ZoneInfo(zone) if zone else None)


def recipients(task):
    return {k for k in (task.get("dri"), *task.get("co_executors", [])) if k}


def _active(task):
    return "_trash" not in task and not task.get("archived") and task.get("status") not in (DONE, CANCELLED)


def open_container(record):
    return (bool(record) and "_trash" not in record and not record.get("archived")
            and record.get("status") not in ("Отменён", "Завершён"))


def visible(task, projects, stages):
    return (_active(task)
            and (not task.get("project_id") or open_container(projects.get(task["project_id"])))
            and (not task.get("stage_id") or open_container(stages.get(task["stage_id"]))))


def _allowed(task, project):
    return task.get("notify") is True and (not task.get("project_id") or project.get("notify") is True)


def _enabled(contact):
    return contact.get("active") is True and contact.get("notify") is True


def _history(c, pid):
    if pid:
        return db.meta(c, "notifications/project/" + pid, {}).get("tasks", {})
    return db.meta(c, "notifications/standalone", {})


def _reserve(c, channel, recipient, key):
    # Reserve each logical item, not the group: the same deadline can reappear
    # in a different batch. A rollback undoes these reservations with the outbox.
    marker = "notice/" + db.digest([channel, recipient, key])
    return c.exec_driver_sql("INSERT INTO meta(key,value) VALUES(?, 'true') ON CONFLICT DO NOTHING",
                             (marker,)).rowcount == 1


def reminders(c, state, task, info, now, signals):
    project = state["projects"].get(task.get("project_id"), {})
    local = _local(now, state["settings"], project)
    today, time = local.date().isoformat(), local.strftime("%H:%M")
    for rule in task.get("reminders", []):
        when = reminder_date(rule, info["due"][0], info["control"][0])
        if when != today or time < rule["time"]:
            continue
        reference = info.get(rule["source"])
        key = [rule, reference, when]
        if _reserve(c, "internal", "me", ["reminder", task["id"], key]):
            emit(c, now, "reminder", "tasks/" + task["id"],
                 f"Напоминание на {rule['time']} · {task['title']}", key,
                 payload=dict(task_id=task["id"], date=when, time=rule["time"]))
        signals.append(("reminder", key, dict(rule=rule, reference=reference, date=when)))


def _digest_tasks(state, external=False):
    projects = {p["id"]: p for p in state["projects"]}
    stages = {s["id"]: s for s in state["stages"]}
    return {t["id"]: t for t in state["tasks"] if visible(t, projects, stages)
            and (not external or _allowed(t, projects.get(t.get("project_id"), {})))}


def _digest(c, now, settings, local):
    from .reports import REASONS
    from .view import read
    if not settings.get("digest_enabled", True) or local.strftime("%H:%M") < settings.get("digest_time", "09:00"):
        return
    last = db.meta(c, "notifications/digest", {})
    today = local.date().isoformat()
    if today <= last.get("date", ""):
        return
    state = read(c, FixedClock(now))
    active = _digest_tasks(state)
    if not active:
        return
    new = {subject for subject, in c.exec_driver_sql(
        "SELECT subject FROM events WHERE rowid>? AND kind='overdue'", (last.get("events", 0),))}
    late = [t for t in active.values() if t["overdue"]]
    risks = [t for t in active.values() if t["risk"]]
    controls = [t for t in active.values() if t["control_overdue"] or t["control_today"] or t["control_soon"]]
    lines = [f"Утренняя сводка · {today}", f"Просрочено — {len(late)}. "
             f"Новых — {sum('tasks/'+t['id'] in new for t in late)}."]
    lines.extend(f"• {t['title']} · срок {t['finish']}" for t in late)
    lines.append(f"Контрольные точки — {len(controls)}")
    lines.extend(f"• {t['title']} · {t['control_date']}" for t in controls)
    lines.append(f"Задачи с риском — {len(risks)}")
    lines.extend(f"• {t['title']} · {', '.join(t['signals'])}" for t in risks)
    changes = {}
    for subject, reason, raw in c.exec_driver_sql(
            "SELECT subject,reason,changes FROM audit WHERE id>? AND reason IN ('current_diff','forecast_diff') "
            "ORDER BY id", (last.get("audit", 0),)):
        key = subject.removeprefix("tasks/")
        info = json.loads(raw)
        old, updated = info.get("old"), info.get("new")
        if key not in active or not old or not updated or old.get("finish") == updated.get("finish"):
            continue
        label = "План" if reason == "current_diff" else "Прогноз"
        why = info.get("explanation") or [REASONS[r] for r in updated.get("reasons", []) if r in REASONS]
        changes[key, label] = (f"• {active[key]['title']} · {label} · "
                               f"{updated.get('finish') or 'не определён'} · {', '.join(why) or 'Изменение сроков'}")
    lines.append(f"Изменения сроков — {len(changes)}")
    lines.extend(changes.values())
    lines.append("Следующие действия")
    lines.extend(f"• {t['title']} · {t.get('next_step') or t['status']}" for t in active.values()
                 if t["risk"] or t["status"] in ("На проверке", "Ожидаем ответ"))
    emit(c, now, "digest", "dashboard/me", "\n".join(lines), today, payload={"date": today})
    if sink := c.get_execution_options().get("notification_sink"):
        sink.digest(c, now, settings, state, today)
    db.save(c, "notifications/digest", dict(date=today,
            audit=c.exec_driver_sql("SELECT coalesce(max(id),0) FROM audit").scalar(),
            events=c.exec_driver_sql("SELECT coalesce(max(rowid),0) FROM events").scalar()))


def minute(c, now: datetime) -> bool:
    """Evaluate only current local minute/day, inside the caller's short write UoW."""
    connection = c.connection.driver_connection
    before = connection.total_changes
    settings = db.meta(c, "settings", {})
    local = _local(now, settings)
    _digest(c, now, settings, local)
    groups = {}
    for raw, in c.exec_driver_sql("SELECT payload FROM tasks WHERE json_array_length(payload,'$.reminders') > 0"):
        task = json.loads(raw)
        if _active(task):
            groups.setdefault(task.get("project_id"), []).append(task)
    if groups:
        sink = c.get_execution_options().get("notification_sink")
        state = dict(settings=settings,
                     projects={r["id"]: r for r in db.rows(c, "projects")},
                     stages={r["id"]: r for r in db.rows(c, "stages")})
        if sink:
            state["contacts"] = {r["id"]: r for r in db.rows(c, "contacts")}
        for pid, tasks in groups.items():
            pending, history = {}, _history(c, pid)
            for task in tasks:
                info = history.get(task["id"])
                if not info or not visible(task, state["projects"], state["stages"]):
                    continue
                signals = []
                reminders(c, state, task, info, now, signals)
                if sink and signals:
                    sink.collect(c, state, task, info, signals, pending, assignment=False)
            if sink:
                sink.flush(c, state, pid, now, pending)
    return connection.total_changes != before

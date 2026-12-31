"""Local notification policies. All writes use the caller's transaction.

For the internal channel, 'sent' means that the in-app inbox entry exists.
It says nothing about the owner's read state or an external acknowledgement.
"""
from datetime import UTC, date, datetime

from project_tracker.domain.records import day
from project_tracker.infrastructure import db


def emit(c, now, kind, subject, message, business_key, recipient="me", channel="internal", payload=None) -> str:
    """Reserve one logical event and one outbox row per recipient and channel."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Для события требуется время с часовым поясом")
    if channel not in ("internal", "mock"):
        raise ValueError("Канал уведомлений не подключён")
    if not all(isinstance(s, str) and s.strip() for s in (kind, subject, message, recipient)):
        raise ValueError("Проверьте параметры уведомления")
    if business_key is None or business_key == "":
        raise ValueError("Нужен устойчивый ключ события")
    stamp = now.astimezone(UTC).isoformat()
    event_id = db.digest([kind, subject, business_key])
    delivery_id = db.digest([event_id, recipient, channel])
    data = db.encode(payload if payload is not None else {})
    c.exec_driver_sql(
        """INSERT INTO events(id,stamp,kind,subject,message) VALUES(?,?,?,?,?)
           ON CONFLICT(id) DO NOTHING""",
        (event_id, stamp, kind, subject, message),
    )
    status = "sent" if channel == "internal" else "pending"
    c.exec_driver_sql(
        """INSERT INTO outbox(id,event_id,recipient,channel,status,payload,updated)
           VALUES(?,?,?,?,?,?,?) ON CONFLICT(event_id,recipient,channel) DO NOTHING""",
        (delivery_id, event_id, recipient, channel, status, data, stamp),
    )
    return event_id


def _revision(previous, value):
    """A → B → A is a new commitment. Editing progress or another task is not."""
    old, number = previous or (None, 0)
    return [value, number + int(old != value)]


def _task_events(c, state, pid, tasks, now, today, previous, context, moved=()):
    from . import notifications
    # One small revision map per project, including changes while a task is archived.
    sink = c.get_execution_options().get("notification_sink")
    revisions, pending = {}, {}
    horizon = state.get("settings", {}).get("risk_days", 3)
    for task, due, available in tasks:
        key = task["id"]
        control = task.get("control_date") or None
        prior = previous.get(key, {})
        deadline = _revision(prior.get("due"), due)
        check = _revision(prior.get("control"), control)
        assigned = _revision(prior.get("assigned"), sorted(notifications.recipients(task)))
        # A new co-executor does not invalidate the unchanged DRI's assignment.
        assignments = {k: prior.get("assignments", {}).get(k, assigned[1]) for k in assigned[0]}
        # A DRI and a co-executor may swap roles without changing the set above.
        primary = _revision(prior.get("primary"), task.get("dri"))
        revisions[key] = info = {"due": deadline, "control": check, "assigned": assigned,
                                 "assignments": assignments, "primary": primary}
        if not notifications.visible(task, state.get("projects", {}), state.get("stages", {})):
            continue

        def notice(kind, label, reference):
            payload = dict(context, project_id=pid, task_id=key, due=due,
                           deadline_revision=deadline[1], control=control)
            emit(c, now, kind, "tasks/" + key, f"{label} · {task['title']}",
                 [pid, reference], payload=payload)

        signals = []
        if prior and prior.get("due") != deadline:
            signals.append(("current", deadline, {}))
        if key in moved:
            signals.append(("forecast", context["forecast_revision"], {"forecast": moved[key]}))
        if due:
            left = (day(due) - today).days
            if left < 0:
                notice("overdue", f"Срок истёк {due}", deadline)
                first = prior.get("overdue_since") if prior.get("due") == deadline else None
                info["overdue_since"] = first or today.isoformat()
                if state.get("settings", {}).get("daily_overdue") and first and first < today.isoformat():
                    notice("overdue_daily", f"Срок истёк {due}", [deadline, today.isoformat()])
                    signals.append(("overdue", [deadline, today.isoformat()], {"daily": today.isoformat()}))
                else:
                    signals.append(("overdue", deadline, {}))
            elif left == 0:
                notice("today", f"Срок сегодня, {due}", deadline)
                signals.append(("due", [deadline, "today"], {"today": True}))
            elif left <= horizon:
                notice("soon", f"Близится срок {due}", deadline)
                signals.append(("due", [deadline, "soon"], {"today": False}))
        if control and day(control) <= today:
            notice("control", f"Контрольная дата {control}", check)
        if available:
            notice("available", "Можно приступать", [deadline, available])
            signals.append(("available", [deadline, available], {}))
        if task.get("status") == "Ожидаем ответ":
            notice("waiting", "Ожидается ответ", deadline)
        if task.get("blocker_note"):
            notice("blocker", "Есть препятствие", deadline)
        if task.get("reminders"):
            notifications.reminders(c, state, task, info, now, signals)
        if sink:
            sink.collect(c, state, task, info, signals, pending)
    if sink:
        sink.flush(c, state, pid, now, pending, context.get("correlation"))
    return revisions


def standalone_events(c, state, now, today: date):
    key = "notifications/standalone"
    previous = db.meta(c, key, {})
    tasks = ((t, t.get("due_date"), None) for t in state["tasks"].values() if not t.get("project_id"))
    revisions = _task_events(c, state, None, tasks, now, today, previous, {})
    if revisions != previous:
        db.save(c, key, revisions)


def project_events(c, state, pid, plan, fc, prev, base, revision, now, today: date, run, reason):
    from . import notifications
    project = state["projects"][pid]
    if not notifications.open_container(project):
        return
    subject = "projects/" + pid
    title = project["title"]
    key = "notifications/project/" + pid
    previous = db.meta(c, key, {})
    context = dict(correlation=run, current_revision=base, forecast_revision=revision, reason=reason)
    if reason in ("plan_edited", "calendar_changed", "approve", "undo"):
        changed = c.exec_driver_sql(
            """SELECT p.hash != old.hash FROM plans p JOIN plans old ON old.id=p.base
               WHERE p.project_id=? AND p.id=?""", (pid, base)
        ).scalar()
        if changed:
            emit(c, now, "current_diff", subject, f"Изменён актуальный план · {title}", base, payload=context)

    # A clock correction may revisit a historical forecast revision. Recalculate
    # anyway, but never replay cascades for dates already crossed by this clock.
    latest = previous.get("latest", "")
    replay = reason == "as_of_advanced" and today.isoformat() <= latest
    moved = []
    if prev and not replay:
        old = prev["rows"]
        moved = sorted(k for k, row in fc["rows"].items() if k in old
                       and notifications.visible(state["tasks"][k], state["projects"], state["stages"]) and any(
            row.get(field) != old[k].get(field) for field in ("start", "finish", "unresolved")))
        if moved:
            emit(c, now, "forecast_diff", subject,
                 f"Изменился прогноз для {len(moved)} задач · {title}", revision,
                 payload=dict(context, tasks=moved, finish=fc["finish"]))
    if not replay and (fc.get("delta") or 0) > 0 and not fc["incomplete"]:
        target = project.get("target_date")
        emit(c, now, "finish_risk", subject, f"Прогноз {fc['finish']} позже цели {target} · {title}",
             [base, target, fc["finish"]], payload=context)

    # Availability concerns FS successors only. The domain checks all actual
    # completions, lags, planned start, working date and absence of an actual start.
    incoming = {}
    for edge in plan["edges"]:
        pred, succ = edge["pred"], edge["succ"]
        incoming.setdefault(succ, {})[pred] = [edge["lag"], state["tasks"][pred].get("actual_finish")]
    tasks = ((state["tasks"][k], row["finish"], incoming.get(k) if fc["rows"][k]["available"] else None)
             for k, row in plan["rows"].items())
    revisions = _task_events(c, state, pid, tasks, now, today, previous.get("tasks", {}), context,
                            {k: fc["rows"][k]["finish"] for k in moved})
    updated = {"tasks": revisions, "latest": max(latest, today.isoformat())}
    if updated != previous:
        db.save(c, key, updated)

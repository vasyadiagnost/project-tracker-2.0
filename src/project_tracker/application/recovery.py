"""Prepare isolated plan revisions. Persistence belongs to Planner.confirm."""
import json

from project_tracker.domain.calendar import Calendar
from project_tracker.domain.graph import availability
from project_tracker.domain.records import CANCELLED, DONE, day, integer


def active(c, pid):
    """A discard record also closes the draft after successful approval."""
    from .planning import latest

    draft = latest(c, pid, "recovery")
    closed = latest(c, pid, "discard")
    if draft and (closed is None or draft["id"] > closed["id"]):
        return draft
    return None


def _can_estimate(task):
    return (task.get("status") not in (DONE, CANCELLED) and not task.get("actual_finish")
            and not task.get("archived") and task.get("kind") != "milestone")


def estimates_stale(tasks, draft):
    """Recheck draft estimates against live facts and the task type in the scenario."""
    for key, vertex in draft["tasks"].items():
        task = tasks.get(key)
        if not task:
            return True
        if key in draft.get("remaining_before", {}):
            if (task.get("remaining") != draft["remaining_before"][key]
                    or not _can_estimate(dict(task, kind=vertex.get("kind")))):
                return True
        elif vertex.get("kind") == "milestone" and task.get("remaining") is not None:
            return True
    return False


def _apply_inputs(state, pid, tasks, plan, *, undo=False):
    # Forecast rows and all facts are deliberately absent from the write set.
    if tasks.keys() != plan["tasks"].keys():
        raise ValueError("Состав задач изменился. Нельзя заменить план этой версией.")
    calendar = Calendar.from_dict(plan["calendar"]).to_dict()
    current = state["projects"][pid]["calendar"]
    if undo and calendar != current:
        calendar["version"] = current.get("version", 1) + 1
    state["projects"][pid]["calendar"] = calendar
    edges = [e for e in state["edges"] if e["project_id"] != pid]
    for edge in plan["edges"]:
        if edge["project_id"] != pid:
            raise ValueError("В плане обнаружена связь другого проекта.")
        edges.append(dict(project_id=pid, pred=edge["pred"], succ=edge["succ"], lag=edge["lag"]))
    state["edges"] = edges
    for key, task in tasks.items():
        row = plan["tasks"][key]
        if row["project_id"] != pid or row["id"] != key:
            raise ValueError("Задача не соответствует проекту.")
        for field in ("anchor", "duration", "kind", "needs_resolution"):
            if field in row:
                task[field] = row[field]
            else:
                task.pop(field, None)


def _seed_forecast(c, pid, base, tasks, calendar):
    saved = c.exec_driver_sql(
        "SELECT base,payload FROM forecasts WHERE project_id=? ORDER BY id DESC LIMIT 1", (pid,)
    ).first()
    if not saved or saved.base != base:
        raise ValueError("Нет прогноза для актуальной версии плана.")
    rows = json.loads(saved.payload)["rows"]
    for key, task in tasks.items():
        row = rows.get(key, {})
        if task.get("status") in (DONE, CANCELLED) or task.get("archived"):
            continue
        start, finish = day(row.get("start")), day(row.get("finish"))
        if not start or not finish or row.get("unresolved"):
            continue
        # A recorded start may fall on a weekend. Normalize the plan only.
        start = calendar.next_or_same_workday(start)
        task["anchor"] = start.isoformat()
        if task.get("kind") != "milestone":
            task["duration"] = calendar.duration(start, finish)


def _validate_facts(tasks, before, plan):
    """A new constraint must not forbid an already recorded start."""
    calendar = Calendar.from_dict(plan["calendar"])
    previous = {(e["pred"], e["succ"], e["lag"]) for e in before["edges"]}
    for edge in plan["edges"]:
        pred, succ, lag = edge["pred"], edge["succ"], edge["lag"]
        if ((pred, succ, lag) in previous and before["calendar"] == plan["calendar"]
                and tasks[pred].get("kind") == before["tasks"][pred].get("kind")):
            continue
        started = day(tasks[succ].get("actual_start") or tasks[succ].get("actual_finish"))
        if not started:
            continue
        finished = day(tasks[pred].get("actual_finish"))
        milestone = tasks[pred].get("kind") == "milestone"
        if (tasks[pred]["status"] != DONE or not finished
                or availability(calendar, finished, milestone, lag) > started):
            raise ValueError(f"Связь {pred} → {succ} противоречит факту начала работы.")
    for key, task in tasks.items():
        started = day(task.get("actual_start") or task.get("actual_finish"))
        if not started:
            continue
        if task.get("kind") != before["tasks"][key].get("kind"):
            raise ValueError(f"Уже есть факт по задаче {key}. Нельзя менять её тип.")
        start = day(plan["rows"][key]["start"])
        if start and start > started and start != day(before["rows"][key]["start"]):
            raise ValueError(f"Плановый старт {key} оказался позже фактического.")


def prepare(c, state, action, now):
    """Only mutate the supplied in-memory copy. Both preview and confirm run validation."""
    from .planning import edit_plan, latest, project_tasks, snapshot

    kind, pid = action["kind"], action["project_id"]
    if kind not in {"recovery", "discard", "approve", "undo"} or pid not in state["projects"]:
        raise ValueError("Неизвестная команда или проект.")
    allowed = {"kind", "project_id"}
    if kind == "recovery":
        allowed.update(("edits", "calendar", "from_forecast"))
    if set(action) - allowed or type(action.get("from_forecast", False)) is not bool:
        raise ValueError("Недопустимые параметры команды.")
    current = latest(c, pid)
    base = current["id"] if current else 0
    before = snapshot(state, pid)
    tasks = {t["id"]: t for t in project_tasks(state, pid)}
    if kind == "undo":
        previous = c.exec_driver_sql(
            "SELECT payload FROM plans WHERE project_id=? AND kind='current' AND id<? ORDER BY id DESC LIMIT 1",
            (pid, base),
        ).scalar()
        if not previous:
            raise ValueError("Нет предыдущей версии актуального плана.")
        _apply_inputs(state, pid, tasks, json.loads(previous), undo=True)
        return dict(kind="current", base=base, source=None, plan=snapshot(state, pid))

    draft = active(c, pid)
    source = draft["id"] if draft else None
    if not draft and kind != "recovery":
        raise ValueError("Нет активного антикризисного плана.")
    if kind == "discard":
        return dict(kind=kind, base=base, source=source, plan=before)
    remaining, original = {}, {}
    if draft:
        if draft["base"] != base:
            raise ValueError("Черновик устарел. Актуальный план изменён, создайте новый черновик.")
        _apply_inputs(state, pid, tasks, draft["plan"])
        remaining.update(draft["plan"]["remaining"])
        original.update(draft["plan"]["remaining_before"])
    elif action.get("from_forecast"):
        _seed_forecast(c, pid, base, tasks, Calendar.from_dict(before["calendar"]))
    if kind == "recovery":
        edits = []
        for edit in action.get("edits", []):
            key = edit["id"]
            if key not in tasks:
                raise ValueError("Задача отсутствует в проекте.")
            if "remaining" in edit:
                original.setdefault(key, tasks[key].get("remaining"))
                remaining[key] = edit["remaining"]
            edits.append({k: v for k, v in edit.items() if k != "remaining"})
        edit_plan(state, dict(action, edits=edits))
    for key, estimate in remaining.items():
        task = tasks[key]
        if not _can_estimate(task):
            raise ValueError(f"Остаток можно указать только для незавершённой работы. Задача {key}.")
        if task.get("remaining") != original[key]:
            raise ValueError(f"Оценка остатка {key} изменилась. Черновик устарел.")
        if estimate is not None:
            integer(estimate, 1, 36500, "Остаток")
        task["remaining"] = estimate
    plan = snapshot(state, pid)
    if kind == "approve":
        _validate_facts(tasks, before, plan)
        return dict(kind="current", base=base, source=source, plan=plan)
    plan.update(remaining=remaining, remaining_before=original)
    return dict(kind="recovery", base=base, source=source, plan=plan)

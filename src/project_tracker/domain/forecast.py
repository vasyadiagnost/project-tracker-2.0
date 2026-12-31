"""Rebuild project forecasts exclusively from Current, observed facts and a local date."""

from datetime import date

from .calendar import Calendar
from .graph import availability, topology
from .records import CANCELLED, DONE, day, integer


def _inputs(plan, tasks):
    vertices = plan["tasks"]
    graph = topology(list(vertices.values()), plan["edges"])
    if graph.keys() != vertices.keys():
        raise ValueError("Идентификаторы задач в плане не совпадают.")
    facts = {}
    for task in tasks:
        key = task["id"]
        if key not in vertices:
            continue
        if key in facts or task.get("project_id") != vertices[key]["project_id"]:
            raise ValueError("Фактические данные неоднозначны или относятся к другому проекту.")
        facts[key] = task
    raw = plan.get("calendar")
    return graph, facts, Calendar.from_dict(raw) if raw is not None else None


def _confirmed_limit(calendar, vertex, fact, lag):
    finish = day(fact.get("actual_finish"))
    if fact.get("status") == DONE and finish and calendar:
        return availability(calendar, finish, vertex.get("kind") == "milestone", lag)
    return None


def _observed_limit(calendar, vertex, fact, lag, successor, pred):
    # Explicit same-day handover is valid only for the exact recorded predecessor facts.
    start = successor.get("actual_start")
    finish = fact.get("actual_finish")
    if (start and finish and fact.get("status") == DONE
            and successor.get("handover", {}).get(pred) == finish and finish <= start):
        return day(finish)
    return _confirmed_limit(calendar, vertex, fact, lag)


def validate_start(plan: dict, tasks: list[dict], key: str, when: date) -> None:
    """A forecast date never authorizes an actual start or completion."""
    graph, facts, calendar = _inputs(plan, tasks)
    if type(when) is not date or key not in graph or key not in facts:
        raise ValueError("Укажите фактическую дату и задачу проекта.")
    if plan["tasks"][key].get("needs_resolution"):
        raise ValueError("Сначала разрешите спорную зависимость задачи.")
    for pred, lag in graph[key].items():
        limit = _observed_limit(calendar, plan["tasks"][pred], facts.get(pred, {}), lag, facts[key], pred)
        if not limit:
            raise ValueError(f"Нет подтверждённой даты доступности по предшественнику {pred}.")
        if when < limit:
            raise ValueError(f"После предшественника {pred} начало допустимо с {limit.isoformat()}.")


def _constraints(plan, parents, facts, rows, calendar, as_of, observed, task):
    """Separate authorization by actuals from dated, conditional projections."""
    forecasts, blockers, conflicts, unknown = {}, [], [], []
    for pred, lag in parents.items():
        vertex = plan["tasks"][pred]
        confirmed = _observed_limit(calendar, vertex, facts.get(pred, {}), lag, task, pred)
        if not confirmed or confirmed > as_of:
            blockers.append(pred)
        if observed and (not confirmed or confirmed > observed):
            conflicts.append(pred)
        projected = day(rows[pred]["finish"])
        if confirmed:
            forecasts[pred] = confirmed
        elif projected and calendar and not rows[pred]["unresolved"]:
            forecasts[pred] = availability(calendar, projected, vertex.get("kind") == "milestone", lag)
        else:
            unknown.append(pred)
    return forecasts, blockers, conflicts, unknown


def _row(plan, key, parents, facts, rows, calendar, as_of):
    task, vertex = facts.get(key, {}), plan["tasks"][key]
    current = plan["rows"].get(key, {})
    planned, due = day(current.get("start")), day(current.get("finish"))
    control = day(task.get("control_date"))
    actual, completed = day(task.get("actual_start")), day(task.get("actual_finish"))
    status = task.get("status")
    done, cancelled = status == DONE, status == CANCELLED
    archived = bool(task.get("archived"))
    active = key in facts and not (done or cancelled or archived)
    milestone, duration = vertex.get("kind") == "milestone", vertex.get("duration")
    remaining = task.get("remaining")
    if remaining is not None:
        integer(remaining, 1, 36500, "Остаток")
        if milestone:
            raise ValueError("У вехи нет остатка.")

    limits, blockers, conflicts, unknown = _constraints(
        plan, parents, facts, rows, calendar, as_of, actual or (completed if done else None), task)
    reasons, causes = [], list(conflicts)
    start, finish = actual, None
    optimistic = False
    missing_plan = (not calendar or not planned or not due or duration is None
                    or current.get("unresolved") or vertex.get("needs_resolution"))
    conflict = bool(conflicts or (completed and not done) or (actual and completed and completed < actual))
    if conflict:
        reasons.append("actual_conflict")
    if not calendar:
        reasons.append("calendar_missing")
    if done:
        finish = completed
        reasons.append("actual_completion" if finish else "unknown_actual_finish")
    elif cancelled or archived:
        reasons.append("cancelled" if cancelled else "archived")
    elif missing_plan or key not in facts or unknown:
        causes.extend(unknown)
        if missing_plan:
            reasons.append("unscheduled")
        if key not in facts:
            reasons.append("missing_task")
    else:
        # A started task keeps its observed start. Only the unfinished part
        # is shifted to respect the date of calculation and all FS constraints.
        started = actual is not None and not milestone
        lower = actual if started else planned
        if started and remaining is None:
            estimate = calendar.add_workdays_inclusive(actual, duration) if task.get("handover") else due
            lower = max(lower, estimate)
            optimistic = as_of > estimate
            reasons.append("remaining_unknown")
        if as_of > lower:
            reasons.append("as_of_advanced")
        if remaining is not None:
            reasons.append("remaining_estimate")
        earliest = calendar.next_or_same_workday(max(lower, as_of))
        latest_limit = max(limits.values(), default=None)
        if latest_limit and latest_limit >= earliest:
            earliest = latest_limit
            causes.extend(p for p, limit in limits.items() if limit == earliest)
            reasons.append("predecessor_forecast")
        if not started:
            start = earliest
        if milestone or (started and remaining is None):
            finish = earliest
        else:
            finish = calendar.add_workdays_inclusive(earliest, remaining or duration)

    unresolved = finish is None or not calendar
    if unresolved:
        reasons.append("unresolved")
    blocked = bool(active and (blockers or vertex.get("needs_resolution")))
    if blocked:
        reasons.append("blocked")
    ready = bool(active and not blocked and not unresolved and not actual and planned
                 and as_of >= planned and calendar.workday(as_of))
    return dict(
        start=start.isoformat() if start else None, finish=finish.isoformat() if finish else None,
        overdue=max(0, (as_of - due).days) if active and due else 0,
        start_overdue=max(0, (as_of - planned).days) if active and planned and not actual else 0,
        today=active and due == as_of, control_today=active and control == as_of,
        control_overdue=max(0, (as_of - control).days) if active and control else 0,
        delta=(finish - due).days if finish and due else None,
        work_delta=calendar.delta(due, finish) if calendar and finish and due else None,
        blocked=blocked, blockers=blockers, available=ready, conflict=conflict,
        unresolved=unresolved, reasons=reasons, causes=list(dict.fromkeys(causes)), optimistic=optimistic,
    )


def forecast(plan: dict, tasks: list[dict], as_of: date, target: str | None = None) -> dict:
    if type(as_of) is not date:
        raise ValueError("Нужна локальная дата расчёта без времени.")
    graph, facts, calendar = _inputs(plan, tasks)
    rows, included = {}, []
    for key, parents in graph.items():
        rows[key] = _row(plan, key, parents, facts, rows, calendar, as_of)
        task = facts.get(key, {})
        if task.get("status") != CANCELLED and (not task.get("archived") or task.get("status") == DONE):
            included.append(rows[key])
    incomplete = not included or any(row["unresolved"] for row in included)
    finish = max((r["finish"] for r in included if r["finish"]), default=None)
    deadline = day(target)
    end = day(finish) if not incomplete and deadline else None
    return dict(rows=rows, finish=finish, incomplete=incomplete,
                delta=(end - deadline).days if end else None,
                work_delta=calendar.delta(deadline, end) if calendar and end else None)

"""Total float in the approved plan. Actual dates and forecasts do not shift Current."""

from .calendar import Calendar
from .graph import topology
from .records import CANCELLED, DONE, day, integer


def _included(vertices, tasks):
    seen, included = set(), set()
    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str):
            raise ValueError("Не удалось определить задачу проекта.")
        key = task["id"]
        if key not in vertices:
            continue
        if key in seen or task.get("project_id") != vertices[key]["project_id"]:
            raise ValueError("Данные задач неоднозначны или относятся к другому проекту.")
        seen.add(key)
        if task.get("status") != CANCELLED and (not task.get("archived") or task.get("status") == DONE):
            included.add(key)
    if seen != vertices.keys():
        raise ValueError("В проекте отсутствуют задачи актуального плана.")
    if not included:
        raise ValueError("В проекте нет работ или вех для расчёта.")
    return included


def _calculate(plan, tasks, target):
    if (not isinstance(plan, dict) or not isinstance(plan.get("tasks"), dict)
            or not isinstance(plan.get("rows"), dict) or not isinstance(plan.get("edges"), list)):
        raise ValueError("Не хватает данных актуального плана.")
    vertices = plan["tasks"]
    graph = topology(list(vertices.values()), plan["edges"])
    if any(key != vertex["id"] for key, vertex in vertices.items()):
        raise ValueError("Идентификаторы задач в плане не совпадают.")
    included = _included(vertices, tasks)
    if not plan.get("calendar"):
        raise ValueError("Не задан рабочий календарь проекта.")
    calendar = Calendar.from_dict(plan["calendar"])
    finish = day(plan.get("finish"))
    if plan.get("incomplete") or not finish or not calendar.workday(finish):
        raise ValueError("Актуальный план неполный. Проверьте даты, длительности и связи.")

    # Workday coordinate 0 is the project's inclusive finish date. An ordinary
    # task occupies D dates, a milestone occupies none but still has a date.
    earliest, latest, durations = {}, {}, {}
    last_end = None
    for key, parents in graph.items():
        if key not in included:
            continue
        if not included.issuperset(parents):
            raise ValueError("Отменённая или архивная незавершённая задача остаётся предшественником.")
        vertex, row = vertices[key], plan["rows"].get(key)
        if not isinstance(row, dict):
            raise ValueError("В актуальном плане отсутствует расчёт задачи.")
        anchor, start, end = day(vertex.get("anchor")), day(row.get("start")), day(row.get("finish"))
        if (vertex.get("needs_resolution") or row.get("unresolved") or not anchor or not start or not end
                or vertex.get("duration") is None):
            raise ValueError("Для расчёта нужны даты, длительности и разрешённые зависимости всех задач.")
        milestone = vertex.get("kind") == "milestone"
        duration = integer(vertex["duration"], 0 if milestone else 1, 0 if milestone else 36500, "Длительность")
        durations[key] = duration
        first = calendar.delta(finish, calendar.next_or_same_workday(anchor))
        for pred, lag in parents.items():
            first = max(first, earliest[pred] + durations[pred] + lag)
        span = max(0, duration - 1)
        if (not calendar.workday(start) or not calendar.workday(end)
                or calendar.delta(finish, start) != first or calendar.delta(finish, end) != first + span):
            raise ValueError("Даты актуального плана не согласованы с календарём, длительностями или связями.")
        earliest[key] = first
        latest[key] = -span
        last_end = max(last_end, end) if last_end else end
    if last_end != finish:
        raise ValueError("Финиш актуального плана не совпадает с финишем учтённых работ и вех.")

    # All successors must remain feasible. Anchors only constrain lower bounds.
    for key in reversed(earliest):
        for pred, lag in graph[key].items():
            latest[pred] = min(latest[pred], latest[key] - durations[pred] - lag)
    rows = {k: dict(float=latest[k] - first, critical=latest[k] == first) for k, first in earliest.items()}
    deadline = day(target)
    return dict(reason=None, rows=rows, slack=calendar.delta(finish, deadline) if deadline else None)


def cpm(plan: dict, tasks: list[dict], target: str | None = None) -> dict:
    """Return no partial critical path when Current cannot be verified."""
    try:
        return _calculate(plan, tasks, target)
    except ValueError as exc:
        return dict(reason=str(exc), rows={}, slack=None)

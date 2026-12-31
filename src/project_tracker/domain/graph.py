"""FS constraints for a single project's approved plan, independent of actuals and time."""

from collections import deque
from collections.abc import Mapping
from datetime import date

from .calendar import Calendar
from .records import day, integer


def _lag(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Лаг FS должен быть целым неотрицательным числом рабочих дней.")
    return value


def availability(calendar: Calendar, finish: date, milestone: bool, lag: int = 0) -> date:
    """First admissible work date at the successor end of an FS link."""
    _lag(lag)
    if type(milestone) is not bool:
        raise ValueError("Укажите признак вехи.")
    earliest = (calendar.next_or_same_workday(finish) if milestone
                else calendar.next_workday_after(finish))
    return calendar.add_workdays_inclusive(earliest, lag + 1) if lag else earliest


def _cycle(incoming: dict[str, dict[str, int]], counts: dict[str, int]) -> str:
    # Each unprocessed node still has a predecessor in the residue. Walking
    # backwards from any of them eventually repeats a node in an actual cycle.
    node = next(n for n, count in counts.items() if count)
    path, seen = [], {}
    while node not in seen:
        seen[node] = len(path)
        path.append(node)
        node = next(pred for pred in incoming[node] if counts[pred])
    cycle = path[seen[node]:][::-1]
    i = cycle.index(min(cycle))
    return " → ".join(cycle[i:] + cycle[:i] + [cycle[i]])


def topology(tasks: list[dict], edges: list[dict]) -> dict[str, dict[str, int]]:
    """Return ordered incoming lags by ID after validating the whole DAG."""
    ids = set()
    project = None
    for task in tasks:
        if not isinstance(task, Mapping):
            raise ValueError("Некорректная запись задачи.")
        key, owner = task.get("id"), task.get("project_id")
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("Нужен уникальный непустой идентификатор задачи.")
        if not isinstance(owner, str) or not owner.strip() or (project and owner != project):
            raise ValueError("Граф должен содержать задачи одного проекта.")
        if task.get("kind", "work") not in ("work", "milestone"):
            raise ValueError("Граф допускает только работы и вехи.")
        ids.add(key)
        project = owner

    # Canonicalize IDs once. The two linear transposes build stable adjacency
    # lists without sorting every edge. Kahn's pass then takes O(V + E).
    ordered = sorted(ids)
    incoming = {key: {} for key in ordered}
    for edge in edges:
        if not isinstance(edge, Mapping):
            raise ValueError("Некорректная запись связи.")
        pred, succ = edge.get("pred"), edge.get("succ")
        if any(not isinstance(key, str) or key not in ids for key in (pred, succ)):
            raise ValueError("Связь указывает на отсутствующую задачу проекта.")
        if edge.get("project_id", project) != project:
            raise ValueError("Связь относится к другому проекту.")
        if edge.get("type", "FS") != "FS" or edge.get("kind", "FS") != "FS":
            raise ValueError("Поддерживается только связь FS (финиш → старт).")
        if pred == succ:
            raise ValueError(f"Цикл зависимостей: {pred} → {succ}")
        if pred in incoming[succ]:
            raise ValueError(f"Повтор связи {pred} → {succ}.")
        incoming[succ][pred] = _lag(edge.get("lag", 0))

    outgoing = {key: {} for key in ordered}
    for succ, parents in incoming.items():
        for pred, lag in parents.items():
            outgoing[pred][succ] = lag
    incoming = {key: {} for key in ordered}
    for pred, children in outgoing.items():
        for succ, lag in children.items():
            incoming[succ][pred] = lag

    counts = {key: len(parents) for key, parents in incoming.items()}
    ready = deque(key for key in ordered if not counts[key])
    result = {}
    while ready:
        key = ready.popleft()
        result[key] = incoming[key]
        for succ in outgoing[key]:
            counts[succ] -= 1
            if counts[succ] == 0:
                ready.append(succ)
    if len(result) != len(ids):
        raise ValueError("Цикл зависимостей: " + _cycle(incoming, counts))
    return result


def current(tasks: list[dict], edges: list[dict], calendar: Calendar, *,
            ends: dict[str, str] | None = None) -> dict[str, dict]:
    """Compute Current in a single forward pass. No mutation of requested anchors."""
    graph = topology(tasks, edges)
    by_id = {task["id"]: task for task in tasks}
    if ends is None:
        ends = {}
    if not isinstance(ends, dict) or any(key not in graph for key in ends):
        raise ValueError("Для изменения финиша нужна существующая задача проекта.")
    if calendar is not None and not isinstance(calendar, Calendar):
        raise ValueError("Некорректный календарь проекта.")
    rows = {}
    for key, parents in graph.items():
        task = by_id[key]
        anchor, duration = day(task.get("anchor")), task.get("duration")
        milestone = task.get("kind") == "milestone"
        if key in ends and milestone:
            raise ValueError("У вехи нельзя менять длительность.")
        if duration is not None:
            integer(duration, 0 if milestone else 1, 0 if milestone else 36500, "Длительность")
        unknown = [p for p in parents if rows[p]["unresolved"]]
        if unknown or not anchor or duration is None or calendar is None or task.get("needs_resolution"):
            if key in ends:
                raise ValueError("Нельзя менять финиш нерассчитанной задачи.")
            rows[key] = dict(start=None, finish=None, causes=unknown, unresolved=True)
            continue

        start = calendar.next_or_same_workday(anchor)
        causes = []
        for pred, lag in parents.items():
            limit = availability(calendar, date.fromisoformat(rows[pred]["finish"]),
                                 by_id[pred].get("kind") == "milestone", lag)
            if limit > start:
                start = limit
                causes = [pred]
            elif limit == start:
                causes.append(pred)
        if key in ends:
            requested_finish = day(ends[key])
            if not requested_finish:
                raise ValueError("Укажите дату окончания работы.")
            duration = integer(calendar.duration(start, requested_finish), 1, 36500, "Длительность")
        finish = start if milestone else calendar.add_workdays_inclusive(start, duration)
        rows[key] = dict(start=start.isoformat(), finish=finish.isoformat(),
                         causes=causes, unresolved=False)
    return rows

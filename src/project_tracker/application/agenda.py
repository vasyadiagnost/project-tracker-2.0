"""Calendar and assignment projections. All intervals are agreed local plan dates."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date

from project_tracker.domain.records import CANCELLED, DONE, day, integer


def reminder_date(rule: dict, due: str | None, control: str | None) -> str | None:
    """Resolve one rule against Current or a standalone deadline, never Forecast."""
    source = rule["source"]
    if source not in ("due", "control", "date"):
        raise ValueError("Неизвестный ориентир напоминания")
    reference = day({"due": due, "control": control, "date": rule.get("date")}[source])
    if reference is None:
        return None
    if source == "date":
        return reference.isoformat()
    offset = integer(rule["days"], 0, 36500, "Дней до события")
    ordinal = reference.toordinal() - offset
    return date.fromordinal(ordinal).isoformat() if ordinal > 0 else None


def _active(task):
    return (task.get("active", True) and not task.get("archived")
            and task.get("status") not in (DONE, CANCELLED))


def calendar(tasks, stages, projects):
    """Completed items retain their agreed dates, but generate no more reminders."""
    hidden_projects = {p["id"] for p in projects if p.get("archived") or p.get("status") == "Отменён"}
    hidden_stages = {s["id"] for s in stages if s.get("archived")}
    entries = []
    for task in tasks:
        if (task.get("archived") or task.get("status") == CANCELLED
                or task.get("project_id") in hidden_projects or task.get("stage_id") in hidden_stages):
            continue
        key = task["id"]
        due = task.get("finish") if task.get("project_id") else task.get("due_date")
        control = task.get("control_date")
        if due:
            kind = "milestone" if task.get("kind") == "milestone" else "due"
            entries.append(dict(date=due, task_id=key, kind=kind))
        if control:
            entries.append(dict(date=control, task_id=key, kind="control"))
        if _active(task):
            for rule in task.get("reminders", []):
                when = reminder_date(rule, due, control)
                if when:
                    entries.append(dict(date=when, task_id=key, kind="reminder", time=rule["time"]))
    return sorted(entries, key=lambda e: (e["date"], e.get("time", ""), e["task_id"], e["kind"]))


def _intersections(rows):
    """Inclusive spans, O(n log n) per contact even if every assignment overlaps."""
    starts, finishes, boundaries = [], [], Counter()
    for row in rows:
        if row["start"]:
            starts.append(row["start"])
            finishes.append(row["finish"])
            boundaries[day(row["start"]).toordinal()] += 1
            boundaries[day(row["finish"]).toordinal() + 1] -= 1
    starts.sort()
    finishes.sort()
    for row in rows:
        if row["start"]:
            # Starts on/before the end, excluding tasks finished strictly before
            # this start, and excluding this assignment itself.
            row["overlaps"] = bisect_right(starts, row["finish"]) - bisect_left(finishes, row["start"]) - 1
    ranges = []
    previous, count = None, 0
    for point in sorted(p for p, change in boundaries.items() if change):
        if count >= 2:
            ranges.append(dict(start=date.fromordinal(previous).isoformat(),
                               finish=date.fromordinal(point - 1).isoformat(), count=count))
        count += boundaries[point]
        previous = point
    return ranges


def workload(tasks, contacts):
    """Retain all assignment roles. Only DRI and co-executors carry work intervals."""
    result = {c["id"]: dict(assignments=[], overlaps=[]) for c in contacts}
    for task in tasks:
        if not _active(task):
            continue
        roles = defaultdict(list)
        if task.get("dri"):
            roles[task["dri"]].append("dri")
        for contact in dict.fromkeys(task.get("co_executors", [])):
            roles[contact].append("co_executor")
        for role in ("controller", "initiator"):
            if task.get(role):
                roles[task[role]].append(role)
        for contact, responsibilities in roles.items():
            if contact not in result:
                continue
            start = finish = None
            if (task.get("project_id") and task.get("kind", "work") == "work"
                    and ("dri" in responsibilities or "co_executor" in responsibilities)):
                a, b = task.get("start"), task.get("finish")
                if a and b and a <= b:
                    start, finish = a, b
            result[contact]["assignments"].append(dict(task_id=task["id"], roles=responsibilities,
                                                       start=start, finish=finish, overlaps=0))
    for item in result.values():
        rows = item["assignments"]
        rows.sort(key=lambda r: (r["start"] is None, r["start"], r["task_id"]))
        item["overlaps"] = _intersections(rows)
    return result

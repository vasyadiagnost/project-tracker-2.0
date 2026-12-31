"""Simple deadline entry and the explicit completion command used by the desktop."""
from datetime import date

from project_tracker.domain.calendar import Calendar
from project_tracker.domain.records import CANCELLED, DONE, day, integer
from project_tracker.infrastructure import db


def deadline_patch(project, task, value):
    """Move a job preserving its duration. Links are checked by the graph afterwards."""
    finish = day(value)
    if not finish:
        raise ValueError("Укажите срок.")
    if not project:
        return {"due_date": value}
    cal = Calendar.from_dict(project["calendar"])
    if not cal.workday(finish):
        raise ValueError("Этот срок выпадает на нерабочий день. Выберите рабочий день или измените календарь проекта.")
    if task.get("kind") == "milestone":
        return {"anchor": value, "duration": 0}
    duration = task.get("duration")
    if duration is None:
        duration = 1
    integer(duration, 1, 36500, "Длительность")
    lo, hi = 1, finish.toordinal()
    while lo < hi:
        mid = (lo + hi) // 2
        if cal.delta(date.fromordinal(mid), finish) > duration - 1:
            lo = mid + 1
        else:
            hi = mid
    start = date.fromordinal(lo)
    if cal.duration(start, finish) != duration:
        raise ValueError("Не удалось подобрать начало работы для этого срока.")
    return {"anchor": start.isoformat(), "duration": duration}


def complete(state, data, clock):
    from .planning import local_day
    prior = state["tasks"].get(data.get("id"))
    if not prior or prior.get("archived") or prior["status"] in (DONE, CANCELLED):
        raise ValueError("Для завершения выберите активную задачу.")
    pid = prior.get("project_id")
    project = state["projects"].get(pid, {})
    if project.get("archived") or project.get("status") == "Отменён":
        raise ValueError("Сначала верните проект в работу.")
    today = local_day(state, pid, clock) if pid else clock.today(state["settings"].get("zone", ""))
    return dict(data, status=DONE, actual_finish=today.isoformat(), progress=100, remaining=None)


def advance(state, key, now):
    """Handover is an observed day. Planned FS lags stay in the plan."""
    pid = state["tasks"][key].get("project_id")
    if not pid:
        return []
    started = []
    children = {e["succ"]: [] for e in state["edges"] if e["pred"] == key}
    for edge in state["edges"]:
        if edge["succ"] in children:
            children[edge["succ"]].append(edge["pred"])
    for child, parents in sorted(children.items()):
        row = state["tasks"][child]
        if (row["status"] not in ("Новая", "В работе") or row.get("actual_start")
                or row.get("actual_finish") or row.get("archived") or row.get("needs_resolution")
                or row.get("kind") == "milestone" or state["stages"].get(row.get("stage_id"), {}).get("archived")):
            continue
        previous = [state["tasks"][pred] for pred in parents]
        if not all(t["status"] == DONE and t.get("actual_finish") for t in previous):
            continue
        handover = {t["id"]: t["actual_finish"] for t in previous}
        start = max(handover.values())
        row.update(actual_start=start, handover=handover, status="В работе", updated_at=now.isoformat())
        started.append(dict(id=child, title=row["title"], start=start))
    return started


def freeze(c, pid, base, plan, now, run):
    """Keep the original graph just before the first change, even without an explicit baseline."""
    from .planning import latest, revision
    if not plan or not plan["tasks"] or plan["incomplete"] or latest(c, pid, "baseline"):
        return
    version = revision(c, pid, "baseline", base, now, plan)
    db.audit(c, now, run, "projects/" + pid, "initial_snapshot", dict(base=base, revision=version))

"""Read-only projections for desktop views, derived from one SQLite snapshot."""
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from project_tracker.domain.calendar import FixedClock
from project_tracker.domain.cpm import cpm
from project_tracker.domain.records import CANCELLED, DONE, day
from project_tracker.infrastructure import db

from . import planning, recovery, agenda, reports, trash, notifications
from project_tracker.domain.records import STATUSES
from .inbox import read_inbox


def _plans(c, state, pid, today):
    revision = planning.latest(c, pid)
    base = revision["id"] if revision else 0
    tasks = planning.project_tasks(state, pid)
    current = (planning.project_totals(revision["plan"], tasks) if revision
               else planning.snapshot(state, pid))
    baseline = planning.latest(c, pid, "baseline")
    versions = [dict(row) for row in c.exec_driver_sql(
        "SELECT id,stamp FROM plans WHERE project_id=? AND kind='baseline' ORDER BY id DESC",
        (pid,)).mappings()]
    original = None
    if len(versions) > 1:
        original = json.loads(c.exec_driver_sql("SELECT payload FROM plans WHERE id=?",
                                               (versions[-1]["id"],)).scalar_one())
    draft = recovery.active(c, pid)
    scenario = draft["plan"] if draft else None
    stale = bool(draft and (draft["base"] != base or recovery.estimates_stale(state["tasks"], scenario)))
    saved = c.exec_driver_sql(
        "SELECT base,as_of,payload FROM forecasts WHERE project_id=? ORDER BY id DESC LIMIT 1",
        (pid,)).first()
    payload = json.loads(saved.payload) if saved else {}
    project = state["projects"][pid]
    zone = project.get("zone") or state["settings"].get("zone", "")
    outdated = (not saved or saved.base != base or saved.as_of != today.isoformat()
                or payload.get("zone") != zone
                or payload.get("calendar_version") != project["calendar"].get("version", 1))
    if outdated:
        # A previous day's calculation is history. The scheduler owns refreshes.
        payload = dict(rows={}, finish=None, incomplete=True, delta=None, work_delta=None)
    what_if = None
    if draft and not stale:
        scenario = planning.project_totals(scenario, tasks)
        estimates = scenario.get("remaining", {})
        sandbox = dict(state, tasks=dict(state["tasks"]))
        for key,value in estimates.items():
            sandbox["tasks"][key] = dict(state["tasks"][key], remaining=value)
        what_if = planning.calculate(sandbox,pid,scenario,today)
        agreed = baseline and baseline["plan"]
        for name, ref in (("vs_current", current), ("vs_baseline", agreed), ("vs_original", original or agreed)):
            if ref and not ref["incomplete"] and not what_if["incomplete"]:
                what_if[name] = (day(what_if["finish"]) - day(ref["finish"])).days
            else:
                what_if[name] = None
    return dict(current=current, forecast=payload, baseline=baseline["plan"] if baseline else None,
                original=original,
                recovery_forecast=what_if,
                cpm=cpm(current, tasks, project.get("target_date")),
                recovery=scenario, base=base, baseline_versions=versions,
                stale=stale, forecast_stale=outdated, as_of=saved.as_of if saved else None)


def _stuck(task, today, zone):
    """Preserve v1's five-day rule. Old naive timestamps were local wall times."""
    stamp = task.get("updated_at")
    if not stamp or task.get("status") not in ("В работе", "Ожидаем ответ", "На проверке"):
        return False
    try:
        updated = datetime.fromisoformat(stamp)
    except (ValueError, TypeError):
        return False
    if updated.tzinfo:
        updated = updated.astimezone(ZoneInfo(zone) if zone else None)
    return (today - updated.date()).days >= 5


def _enrich(task, plan, today, zone, horizon, archived):
    key = task["id"]
    status = task.get("status")
    active = not task.get("archived") and not archived and status not in (DONE, CANCELLED)
    current = plan["current"]["rows"].get(key, {}) if plan else {}
    baseline = (plan["original"] or plan["baseline"])["rows"].get(key, {}) if plan and plan["baseline"] else {}
    fc = plan["forecast"]["rows"].get(key, {}) if plan else {}
    finish = current.get("finish") if plan else task.get("due_date")
    due, control = day(finish), day(task.get("control_date"))
    overdue = max(0, (today - due).days) if active and due else 0
    control_late = max(0, (today - control).days) if active and control else 0
    soon = bool(active and due and 0 < (due - today).days <= horizon)
    control_soon = bool(active and control and 0 < (control - today).days <= horizon)
    blocked = bool(active and fc.get("blocked"))
    unresolved = bool(not due or (plan and (not fc or current.get("unresolved") or fc.get("unresolved"))))
    stuck = active and _stuck(task, today, zone)
    blocker = bool((task.get("blocker_note") or "").strip())
    waiting = status == "Ожидаем ответ"
    late = (fc.get("delta") or 0) > 0
    signals = []
    if active:
        if overdue:
            signals.append(f"Просрочено на {overdue} дн.")
        elif due == today:
            signals.append("Срок сегодня")
        elif soon:
            signals.append(f"Срок через {(due - today).days} дн.")
        if control_late:
            signals.append(f"Контроль просрочен на {control_late} дн.")
        elif control == today:
            signals.append("Контроль сегодня")
        elif control_soon:
            signals.append(f"Контроль через {(control - today).days} дн.")
        if waiting:
            signals.append("Ждём ответ")
            if not control:
                signals.append("Нет контрольной даты")
        if status == "На проверке":
            signals.append("На проверке")
        if stuck:
            signals.append("Зависла без обновлений 5 дней или дольше")
        if blocker:
            signals.append("Блокер")
        if not (task.get("next_step") or "").strip():
            signals.append("Нет следующего шага")
        if not task.get("dri"):
            signals.append("Не назначен ответственный")
        if unresolved:
            signals.append("Прогноз не рассчитан" if plan else "Нет срока")
        if blocked:
            signals.append("Старт заблокирован зависимостями")
        if fc.get("start_overdue"):
            signals.append("Пропущен плановый старт")
        if late:
            signals.append(f"Прогноз позже плана на {fc['delta']} дн.")
        if "remaining_unknown" in fc.get("reasons", []):
            signals.append("Остаток не оценён" + (", прогноз минимальный" if fc["optimistic"] else ""))
    elif status == DONE:
        if not task.get("actual_finish"):
            signals.append("Неизвестна дата завершения")
        elif late:
            signals.append(f"Завершено позже плана на {fc['delta']} дн.")
    if fc.get("conflict"):
        signals.append("Факт противоречит зависимостям")
    risk = bool(active and (overdue or control_late or due == today or control == today
                or soon or control_soon or blocked or unresolved or stuck or blocker or late
                or fc.get("conflict") or fc.get("start_overdue") or (waiting and not control)))
    return dict(task, start=current.get("start"), finish=finish, forecast_start=fc.get("start"),
                forecast_finish=fc.get("finish"), baseline_start=baseline.get("start"),
                baseline_finish=baseline.get("finish"), overdue=overdue, control_overdue=control_late,
                blocked=blocked, unresolved=unresolved, today=active and due == today, soon=soon,
                control_today=active and control == today, control_soon=control_soon,
                stuck=stuck, active=active, risk=risk, signals=signals)


def _summary(tasks):
    # Each non-cancelled work item or milestone contributes once, including completed archives.
    items = [t for t in tasks if planning.contributes(t)]
    done = sum(t.get("status") == DONE for t in items)
    progress = sum(100 if t.get("status") == DONE else t.get("progress", 0) for t in items)
    return dict(task_count=len(items), done_count=done, progress=round(progress / len(items)) if items else 0,
                start=min((t["start"] for t in items if t["start"]), default=None),
                finish=max((t["finish"] for t in items if t["finish"]), default=None),
                forecast_finish=max((t["forecast_finish"] for t in items if t["forecast_finish"]), default=None),
                incomplete=not items or any(t["unresolved"] for t in items))


def read(c, clock):
    state = planning.load(c)
    settings = state["settings"]
    settings.pop("mock_enabled", None)  # Legacy profile, never a desktop setting.
    # Use one instant even if a large read spans midnight.
    instant = FixedClock(clock.now())
    default_zone = settings.get("zone", "")
    today = instant.today(default_zone)
    dates = {pid: planning.local_day(state, pid, instant) for pid in state["projects"]}
    plans = {pid: _plans(c, state, pid, when) for pid, when in dates.items()}
    tasks, projects, by_project, by_stage = [], [], defaultdict(list), defaultdict(list)
    for task in state["tasks"].values():
        pid = task.get("project_id")
        project = state["projects"].get(pid, {})
        stage = state["stages"].get(task.get("stage_id"),{})
        hidden = project.get("archived") or stage.get("archived") or project.get("status")=="Отменён"
        row = _enrich(task, plans.get(pid), dates.get(pid, today), project.get("zone") or default_zone,
                      settings.get("risk_days", 3), hidden)
        flags = reports.flags(row)
        row.update(red=flags["red"],waiting=flags["waiting"],review=flags["review"],
                   can_remind=bool(row["active"] and row.get("finish")
                                   and notifications.visible(row, state["projects"], state["stages"])))
        tasks.append(row)
        by_project[pid].append(row)
        by_stage[task.get("stage_id")].append(row)
    stages = [dict(stage, **_summary(by_stage[key])) for key, stage in state["stages"].items()]
    for pid, project in state["projects"].items():
        plan = plans[pid]
        fc = plan["forecast"]
        summary = _summary(by_project[pid])
        summary["incomplete"] |= fc["incomplete"]
        jobs = [t for t in by_project[pid] if planning.contributes(t)]
        actual = (max(t["actual_finish"] for t in jobs)
                  if jobs and all(t.get("actual_finish") and t["status"]==DONE for t in jobs) else None)
        first = (plan["original"] or plan["baseline"] or {}).get("finish")
        end = actual or (None if summary["incomplete"] else summary["forecast_finish"])
        summary.update(initial_end=first, actual_end=actual, gap=(day(end)-day(first)).days if end and first else None)
        projects.append(dict(project, **summary, delta=fc["delta"], work_delta=fc["work_delta"],
                             baseline_finish=first,
                             today=dates[pid].isoformat()))
    templates = Path(__file__).resolve().parents[1] / "domain/templates.json"
    return dict(projects=projects, stages=stages, tasks=tasks, contacts=list(state["contacts"].values()),
                notes=list(state["notes"].values()), settings=settings, today=today.isoformat(),
                version=db.meta(c, "version", 0), edges=state["edges"], plans=plans,
                calendar=agenda.calendar(tasks,stages,projects), statuses=list(STATUSES),
                workload=agenda.workload(tasks,list(state["contacts"].values())),
                events=read_inbox(c), trash=trash.listing(c, state),
                custom_templates=[json.loads(r.value) for r in c.exec_driver_sql(
                    "SELECT value FROM meta WHERE key GLOB 'template/*' ORDER BY rowid DESC")],
                templates=json.loads(templates.read_text("utf-8")))


def history(c, table, id):
    if table not in db.TABLES or not isinstance(id, str) or not id:
        raise ValueError("Укажите тип записи и идентификатор.")
    subject = f"{table}/{id}"
    result = [dict(row, changes=json.loads(row["changes"]), legacy=False) for row in c.exec_driver_sql(
        "SELECT id,stamp,subject,reason,changes FROM audit WHERE subject=? ORDER BY id DESC",
        (subject,)).mappings()]
    if table == "tasks":
        rows = c.exec_driver_sql(
            """SELECT id,payload FROM legacy WHERE kind='task_history'
               AND CAST(json_extract(payload,'$.task_id') AS TEXT)=? ORDER BY rowid DESC""", (id,))
        for key, payload in rows:
            item = json.loads(payload)
            changes = {k: item[k] for k in ("old_value", "new_value", "comment", "author") if k in item}
            result.append(dict(id=f"v1/{key}", stamp=item.get("created_at"), subject=subject,
                               reason=item["event_type"], changes=changes, legacy=True))
    return result

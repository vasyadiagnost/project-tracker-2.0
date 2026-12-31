"""One filtered, read-only view for text, workbook and PDF reports.

Carries forward the v1 Project Tracker ReportService selections and text fields.
All schedule dates, risk flags and as-of dates come from the desktop read model.
"""
from project_tracker.domain.records import STATUSES, day
from project_tracker.domain.report_view import visual_report


VIEWS = {
    "": "Сводка по задачам", "active": "Активные задачи", "red": "Красная зона",
    "risk": "Задачи с риском", "today": "Срок сегодня", "soon": "Ближайшие сроки",
    "overdue": "Просроченные задачи", "blocked": "Заблокированные работы",
    "waiting": "Ожидаем ответ", "review": "На проверке", "stuck": "Зависшие задачи",
    "milestone": "Вехи",
}
REASONS = {
    "as_of_advanced": "Сдвиг к дате среза",
    "predecessor_forecast": "Ограничение по финишу предшественника",
    "actual_completion": "Фактическое завершение",
    "remaining_estimate": "Учтена оценка остатка",
    "remaining_unknown": "Остаток не оценён",
    "unknown_actual_finish": "Фактическая дата завершения неизвестна",
    "actual_conflict": "Факт противоречит зависимостям",
    "calendar_missing": "Нет календаря", "unscheduled": "Нет плановых дат",
    "unresolved": "Недостаточно данных для прогноза", "missing_task": "Нет данных о задаче",
    "blocked": "Старт заблокирован", "cancelled": "Работа отменена", "archived": "В архиве",
}
COLUMNS = [
    "Сигнал", "Задача", "Проект", "Фаза", "Ответственный (DRI)", "Контролёр", "Срок", "Контроль",
    "Статус", "Следующий шаг", "Тип", "Приоритет", "Описание", "Ожидаемый результат",
    "Ждём ответ от", "Блокер", "Инициатор", "Соисполнители", "Дата среза", "Часовой пояс",
    "Первоначальный старт", "Первоначальный финиш", "Актуальный старт", "Актуальный финиш",
    "Прогноз старта", "Прогноз финиша", "Фактический старт", "Фактический финиш",
    "Длительность, раб. дн.", "Остаток, раб. дн.", "Прогресс, %", "Просрочка, кал. дн.",
    "Просрочка контроля, кал. дн.", "Актуальный к первоначальному, кал. дн.",
    "Прогноз к первоначальному, кал. дн.", "Прогноз к актуальному, кал. дн.",
    "Прогноз к актуальному, раб. дн.", "Факт к сроку, кал. дн.", "Причина",
    "Цель проекта", "Исходный дедлайн проекта", "Целевой дедлайн проекта",
    "Первоначальный финиш проекта", "Актуальный финиш проекта", "Прогноз финиша проекта",
    "Прогноз проекта к дедлайну, кал. дн.", "Прогноз проекта к дедлайну, раб. дн.", "Архив",
]


def _date(value):
    return day(value).strftime("%d.%m.%Y") if value else ""


def _delta(a, b):
    return (day(a) - day(b)).days if a and b else None


def _signed(value):
    return "" if value is None else f"{value:+d}" if value else "0"


def flags(t):
    active = t["active"]
    # v1 red zone includes missing next steps even when no deadline is overdue.
    red = active and bool(t["overdue"] or t["blocked"] or (t.get("blocker_note") or "").strip()
                          or not (t.get("next_step") or "").strip())
    return dict(active=active, red=red, risk=t["risk"], today=t["today"], soon=t["soon"],
                overdue=bool(t["overdue"]), blocked=t["blocked"], stuck=t["stuck"],
                waiting=active and t["status"] == "Ожидаем ответ",
                review=active and t["status"] == "На проверке", milestone=t.get("kind") == "milestone")


def _validate(filters, projects, contacts):
    if not isinstance(filters, dict) or set(filters) - {"project_id", "dri", "status", "risk", "archive"}:
        raise ValueError("Недопустимый фильтр отчёта")
    if type(filters.get("archive", False)) is not bool:
        raise ValueError("Проверьте режим архива")
    allowed = dict(project_id={"", "standalone", *projects}, dri={"", "unassigned", *contacts},
                   risk=VIEWS, status={"", *STATUSES})
    for key, choices in allowed.items():
        value = filters.get(key, "")
        if not isinstance(value, str) or value not in choices:
            raise ValueError("Проверьте фильтры отчёта и выбранные записи")


def _explain(plan, row, titles):
    if not plan:
        return "Отдельная задача с фиксированным сроком"
    if plan["forecast_stale"]:
        return "Прогноз требует пересчёта"
    reasons = [REASONS.get(code, "Неизвестная причина") for code in row.get("reasons", [])]
    if row.get("optimistic"):
        reasons.append("Минимальная оценка")
    linked = dict.fromkeys(row.get("causes", []) + row.get("blockers", []))
    if linked:
        reasons.append("Предшественники — " + ", ".join(titles.get(k, "Недоступная работа") for k in linked))
    return ". ".join(reasons)


def _baseline(plan, project, task):
    if not project:
        return ""
    if not plan["baseline"]:
        return ("Исторический план недоступен" if project.get("legacy_baseline") == "unavailable"
                else "Не зафиксирован")
    return _date(task.get("baseline_finish")) or "Нет в версии"


def _fields(t, state, project, stage, names, titles, archived):
    plan = state["plans"].get(t.get("project_id"), {})
    fc = plan.get("forecast", {}).get("rows", {}).get(t["id"], {})
    forecast_end = t.get("forecast_finish")
    initial = t.get("baseline_finish")
    due = t.get("finish")
    standalone = not project
    category = "Отдельная задача" if standalone else "Веха" if t.get("kind") == "milestone" else "Работа"
    zone = project.get("zone") or state["settings"].get("zone") or "Системный"
    partial = project.get("incomplete")
    projected = "Не рассчитан" if partial else _date(project.get("forecast_finish"))
    fields = [
        " · ".join(t["signals"]), t["title"], project.get("title", "Без проекта"), stage.get("title"),
        names.get(t.get("dri"), "Не назначен"), names.get(t.get("controller")), _date(due),
        _date(t.get("control_date")), t["status"], t.get("next_step"), category, t.get("priority"),
        t.get("description"), t.get("expected_result"), t.get("waiting_for"), t.get("blocker_note"),
        names.get(t.get("initiator")), ", ".join(names.get(k, "Нет контакта") for k in t.get("co_executors", [])),
        _date(project.get("today") or state["today"]), zone,
        _date(t.get("baseline_start")), _baseline(plan, project, t), _date(t.get("start")), _date(due) if plan else "",
        _date(t.get("forecast_start")), _date(forecast_end), _date(t.get("actual_start")), _date(t.get("actual_finish")),
        t.get("duration"), t.get("remaining"), t.get("progress"), t["overdue"], t["control_overdue"],
        _signed(_delta(due, initial)), _signed(_delta(forecast_end, initial)), _signed(fc.get("delta")),
        _signed(fc.get("work_delta")), _signed(_delta(t.get("actual_finish"), due)),
        _explain(plan, fc, titles), project.get("goal"), _date(project.get("original_target_date")),
        _date(project.get("target_date")), _date(project.get("baseline_finish")), _date(project.get("finish")),
        projected, "" if partial else _signed(project.get("delta")), "" if partial else _signed(project.get("work_delta")),
        "Да" if archived else "Нет",
    ]
    return [str(value) if value is not None else "" for value in fields]


def _text(row):
    # Preserve the compact v1 headline. Supplement it with the same fields as the workbook.
    item = dict(zip(COLUMNS, row, strict=True))
    title = f"- [{item['Сигнал'] or item['Статус']}] {item['Задача']}"
    lines = [title]
    for left, right in ((2, 6), (6, 10), (10, 14), (14, 18), (18, 20), (20, 24), (24, 28),
                        (28, 33), (33, 38), (38, 39), (39, 42), (42, 45), (45, 48)):
        text = " | ".join(f"{key} — {item[key]}" for key in COLUMNS[left:right] if item[key])
        if text:
            lines.append("  " + text)
    return "\n".join(lines)


def report(state: dict, filters: dict) -> dict:
    projects = {p["id"]: p for p in state["projects"]}
    stages = {s["id"]: s for s in state["stages"]}
    names = {p["id"]: p["name"] for p in state["contacts"]}
    titles = {t["id"]: t["title"] for t in state["tasks"]}
    _validate(filters, projects, names)
    pid, dri = filters.get("project_id", ""), filters.get("dri", "")
    status, mode = filters.get("status", ""), filters.get("risk", "")
    archive = filters.get("archive", False)
    horizon = state["settings"].get("risk_days", 3)
    title = VIEWS[mode]
    if mode == "soon":
        title += f" на {horizon} дн."
    labels = [title]
    if pid:
        labels.append("Отдельные задачи" if pid == "standalone" else projects[pid]["title"])
    if dri:
        labels.append("Без ответственного" if dri == "unassigned" else "Ответственный — " + names[dri])
    if status:
        labels.append(status)
    if archive:
        labels.append("С архивом")
    title = " · ".join(labels)
    kpi = dict(total=0, standalone=0, milestones=0, control_overdue=0, control_today=0,
               **{k: 0 for k in VIEWS if k and k != "milestone"})
    rows = []
    for task in state["tasks"]:
        project = projects.get(task.get("project_id"), {})
        stage = stages.get(task.get("stage_id"), {})
        archived = bool(task.get("archived") or project.get("archived"))
        signals = flags(task)
        if ((archived and not archive) or (pid and (task.get("project_id") or "standalone") != pid)
                or (dri and (task.get("dri") or "unassigned") != dri)
                or (status and task["status"] != status) or (mode and not signals[mode])):
            continue
        rows.append(_fields(task, state, project, stage, names, titles, archived))
        kpi["total"] += 1
        kpi["standalone"] += int(not project)
        kpi["control_overdue"] += int(bool(task["control_overdue"]))
        kpi["control_today"] += int(task["control_today"])
        for flag, value in signals.items():
            kpi["milestones" if flag == "milestone" else flag] += int(value)
    lines = [
        title, f"Срез на {_date(state['today'])} · {state['settings'].get('zone') or 'Системный часовой пояс'}",
        f"Всего — {len(rows)} | Активные — {kpi['active']} | Отдельные — {kpi['standalone']} | Вехи — {kpi['milestones']}",
        f"Срок сегодня — {kpi['today']} | Ближайшие {horizon} дн. — {kpi['soon']} | Просрочено — {kpi['overdue']}",
        f"Контроль сегодня — {kpi['control_today']} | Контроль просрочен — {kpi['control_overdue']}",
        f"Красная зона — {kpi['red']} | Есть риск — {kpi['risk']} | Старт заблокирован — {kpi['blocked']}",
        f"Ожидаем ответ — {kpi['waiting']} | На проверке — {kpi['review']} | Зависли — {kpi['stuck']}",
        "Положительное отклонение означает более позднюю дату. Финиши проектов показаны по всему графу.",
        "",
    ]
    lines.extend((_text(row) + "\n" for row in rows) if rows else ["Данных нет."])
    result = dict(title=title, as_of=state["today"], summary="\n".join(lines).strip(),
                  columns=COLUMNS.copy(), rows=rows, kpi=kpi)
    result["visual"] = visual_report(result, state["settings"].get("zone") or "Системный часовой пояс", horizon)
    return result

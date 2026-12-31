"""Shared presentation data for the desktop and PDF. No renderer or storage dependencies."""
from collections import Counter
from datetime import datetime

from .records import DONE, STATUSES


def _attention(rows):
    """Rank actual incidents first. Use the report's own local-day signals."""
    incidents = []
    for number, row in enumerate(rows, 1):
        late = int(row["Просрочка, кал. дн."] or 0)
        control = int(row["Просрочка контроля, кал. дн."] or 0)
        signals = row["Сигнал"].split(" · ")
        if late:
            priority, reason = 0, f"Просрочка {late} дн."
        elif control:
            priority, reason = 1, f"Контроль просрочен на {control} дн."
        elif "Старт заблокирован зависимостями" in signals or "Блокер" in signals:
            priority, reason = 2, row["Блокер"].strip() or "Старт заблокирован"
        elif row["Сигнал"]:
            priority, reason = 3, signals[0]
        else:
            continue
        incidents.append(((priority, -late, -control, number), number, row, reason))
    return sorted(incidents)


def _gap(row):
    """Calendar days between a known forecast and the project's original finish."""
    start = row["Первоначальный финиш проекта"]
    end = row["Прогноз финиша проекта"]
    if not start or not end or end == "Не рассчитан":
        return ""
    delta = (datetime.strptime(end, "%d.%m.%Y") - datetime.strptime(start, "%d.%m.%Y")).days
    return f"{delta:+d}" if delta else "0"


def _deadlines(rows):
    # Project dates represent the whole graph even for a single filtered task.
    projections = {}
    for row in rows:
        if row["Тип"] != "Отдельная задача":
            key = (row["Проект"], row["Первоначальный финиш проекта"], row["Актуальный финиш проекта"],
                   row["Прогноз финиша проекта"], row["Целевой дедлайн проекта"], _gap(row),
                   row["Прогноз проекта к дедлайну, кал. дн."])
            projections[key] = None
    return sorted(projections, key=lambda r: (not r[-1], -int(r[-1] or 0), r[0]))


def _details(rows):
    """Cards reference source cells so long descriptions cross the bridge only once per table."""
    project_fields = (
        ("Цель проекта",),
        ("Целевой дедлайн проекта", "Исходный дедлайн проекта"),
        ("Первоначальный финиш проекта", "Актуальный финиш проекта"),
        ("Прогноз финиша проекта",),
        ("Прогноз проекта к дедлайну, кал. дн.", "Прогноз проекта к дедлайну, раб. дн."),
    )
    task_fields = (
        ("Проект", "Фаза", "Тип", "Архив"),
        ("Ответственный (DRI)", "Контролёр"),
        ("Статус", "Приоритет", "Прогресс, %"),
        ("Сигнал",), ("Следующий шаг",), ("Блокер",), ("Ждём ответ от",),
        ("Ожидаемый результат",), ("Инициатор", "Соисполнители"),
        ("Срок", "Контроль", "Дата среза", "Часовой пояс"),
        ("Первоначальный финиш", "Первоначальный старт"),
        ("Актуальный финиш", "Актуальный старт"),
        ("Прогноз финиша", "Прогноз старта"),
        ("Фактический финиш", "Фактический старт"),
        ("Длительность, раб. дн.", "Остаток, раб. дн."),
        ("Просрочка, кал. дн.", "Просрочка контроля, кал. дн."),
        ("Актуальный к первоначальному, кал. дн.", "Прогноз к первоначальному, кал. дн."),
        ("Прогноз к актуальному, кал. дн.", "Прогноз к актуальному, раб. дн.", "Факт к сроку, кал. дн."),
        ("Причина",), ("Описание",),
    )
    projects, cards, tasks = {}, [], []
    for index, row in enumerate(rows):
        reference = ""
        if row["Тип"] != "Отдельная задача":
            key = (row["Проект"], *(row[k] for group in project_fields for k in group))
            if key not in projects:
                projects[key] = str(len(projects)+1)
                extra = [["Прогноз к первоначальному финишу, кал. дн.", _gap(row) or "Нет данных"]]
                cards.append(dict(tag="Проект " + projects[key], kind="Проект", index=index,
                                  extra=extra, reference=""))
            reference = projects[key]
        tasks.append(dict(tag=f"№ {index+1}", kind="Задача", index=index, extra=[], reference=reference))
    groups = {"Проект": [list(g) for g in project_fields], "Задача": [list(g) for g in task_fields]}
    return dict(groups=groups, cards=cards + tasks)


def visual_report(report, zone="Системный часовой пояс", horizon=None):
    """Create a JSON-safe, deterministic presentation for exactly these filtered rows."""
    rows = [dict(zip(report["columns"], row, strict=True)) for row in report["rows"]]
    kpi = report["kpi"]
    total = kpi["total"]
    if total != len(rows):
        raise ValueError("Число задач не совпадает со сводкой отчёта")
    counts = Counter(row["Статус"] for row in rows)
    metrics = [["Всего задач", total], ["Активные", kpi["active"]], ["Выполнено", counts[DONE]],
               ["Просрочено", kpi["overdue"]], ["Есть риск", kpi["risk"]]]
    flags = [("Красная зона", "red"), ("Заблокированы", "blocked"), ("Зависли", "stuck"),
             ("Срок сегодня", "today"), ("Контроль сегодня", "control_today"), ("Контроль просрочен", "control_overdue")]
    charts = [
        dict(title="Статусы задач", rows=[[s, counts[s]] for s in STATUSES]),
        dict(title="Риски и контроль", rows=[[s, kpi[k]] for s, k in flags]),
    ]
    soon = f"Ближайшие {horizon} дн." if horizon is not None else "Ближайшие сроки"
    incidents = _attention(rows)
    issues = []
    for key, number, row, reason in incidents[:3]:
        action = row["Следующий шаг"].strip()
        issues.append(dict(number=number, title=row["Задача"], owner=row["Ответственный (DRI)"],
                           overdue=key[0] < 2, reason=reason, due="Срок " + (row["Срок"] or "не задан"),
                           action="Далее — " + action if action else "Следующий шаг не указан"))
    dates = _deadlines(rows)
    return dict(
        subtitle=f"{zone}   /   Отдельные задачи — {kpi['standalone']}   /   Вехи — {kpi['milestones']}",
        metrics=metrics, charts=charts,
        scale=f"Обе шкалы от 0 до {total}. Одна задача может иметь несколько сигналов.",
        upcoming=f"{soon} — {kpi['soon']}     /     Ожидаем ответ — {kpi['waiting']}     /     На проверке — {kpi['review']}",
        attention=dict(title="Что требует внимания", count=len(incidents), items=issues,
                       empty="У выбранных задач нет сигналов."),
        schedule=dict(title="Сроки проектов", count=len(dates), items=[list(d) for d in dates[:3]],
                      labels=["Проект", "Исходный", "План", "Прогноз", "Дедлайн", "К исходному", "К сроку"],
                      empty="В выборке только отдельные задачи. Их сроки указаны в детализации.",
                      note=["Финиши по всему графу. Прогноз сравнивается с первоначальным финишем и дедлайном",
                            "в календарных днях. Знак «+» означает опоздание. Прочерк означает отсутствие данных."]),
        details=_details(rows),
    )

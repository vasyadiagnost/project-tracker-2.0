"""Domain validation shared by standalone and project tasks."""
from datetime import date
from typing import Literal, TypedDict

STATUSES = ("Новая", "В работе", "Ожидаем ответ", "На проверке", "Выполнена", "Отменена")
DONE, CANCELLED = STATUSES[-2:]
PRIORITIES = ("Низкий", "Средний", "Высокий", "Критичный")


class Edge(TypedDict):
    pred: str
    succ: str
    lag: int


class Task(TypedDict, total=False):
    id: str
    project_id: str | None
    stage_id: str | None
    title: str
    dri: str | None
    status: str
    kind: Literal["work", "milestone"]
    anchor: str | None
    duration: int | None
    actual_start: str | None
    actual_finish: str | None
    remaining: int | None
    progress: int
    archived: bool
    due_date: str | None
    control_date: str | None


def day(raw):
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            d = date.fromisoformat(raw)
            if raw == d.isoformat():
                return d
        except ValueError:
            pass
    raise ValueError("Дата должна иметь формат ГГГГ-ММ-ДД")


def integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} — целое число от {minimum} до {maximum}")
    return value


def validate_task(t: Task, today: date, *, legacy=False):
    if t.get("status") not in STATUSES:
        raise ValueError("Неизвестный статус")
    kind = t.get("kind", "work")
    if kind not in ("work", "milestone"):
        raise ValueError("Неизвестный тип задачи")
    milestone = kind == "milestone"
    if not t.get("project_id"):
        if milestone or t.get("stage_id") or t.get("anchor") or t.get("duration") is not None:
            raise ValueError("У отдельной задачи нет графа и фазы")
        if not day(t.get("due_date")) or not t.get("dri"):
            raise ValueError("Укажите срок и ответственного")
    if t.get("duration") is not None or milestone:
        integer(t.get("duration"), 0 if milestone else 1, 0 if milestone else 36500, "Длительность")
    if t.get("remaining") is not None:
        integer(t["remaining"], 1, 36500, "Остаток")
        if milestone:
            raise ValueError("У вехи нет остатка")
    integer(t.get("progress", 0), 0, 100, "Прогресс")
    day(t.get("control_date"))
    day(t.get("anchor"))
    a, f = day(t.get("actual_start")), day(t.get("actual_finish"))
    if (a and a > today) or (f and f > today):
        raise ValueError("Факт не может быть в будущем")
    if a and f and (f < a or (milestone and a != f)):
        raise ValueError("Проверьте интервал фактических дат")
    if f and t["status"] != DONE:
        raise ValueError("Финиш требует статуса «Выполнена»")
    if not legacy and not f and t["status"] == DONE:
        raise ValueError("Укажите фактическое завершение")

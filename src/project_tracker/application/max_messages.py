"""Read-only, consent-filtered MAX previews for a single startup snapshot.

The caller binds consent to the account and routes, controls startup and quiet
hours, and reserves keys. No outbox, inbox marker or external session is used.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
import json

from project_tracker.domain.calendar import FixedClock
from project_tracker.domain.records import day
from project_tracker.infrastructure import db
from project_tracker.infrastructure.max_transport import (
    MaxConfig, MaxTransport, _starts, _units, valid_chat_id,
)

from . import notifications, view


_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
           "июля", "августа", "сентября", "октября", "ноября", "декабря")
_LIMIT = 3500  # split_message, including the part header, in UTF-16 units.


def _when(value, today):
    d = day(value)
    year = f" {d.year}" if d.year != today.year else ""
    return f"{d.day} {_MONTHS[d.month-1]}{year}"


def _late(days):
    word = "дней"
    if days % 100 not in range(11, 15):
        if days % 10 == 1:
            word = "день"
        elif days % 10 in (2, 3, 4):
            word = "дня"
    return f"Просрочено на {days} {word}"


def _line(value, limit=510):
    """Keep title and name (≤255 characters) intact. Bound free-form next steps."""
    text = " ".join((value or "").split())
    if _units(text) <= limit:
        return text
    head = text[:limit + 1]
    for stop in reversed(_starts(head)):
        if _units(head[:stop]) < limit:
            return head[:stop].rstrip() + "…"
    return "…"


def _since(c, checkpoint, tasks):
    """Read only movement flags. Never copy history, old titles or explanations."""
    new = {subject.removeprefix("tasks/") for subject, in c.exec_driver_sql(
        "SELECT subject FROM events WHERE rowid>? AND kind='overdue'",
        (checkpoint.get("events", 0),))}
    changes = defaultdict(set)
    for subject, reason, raw in c.exec_driver_sql(
            """SELECT subject,reason,changes FROM audit
               WHERE id>? AND subject GLOB 'tasks/*' AND
               (reason IN ('current_diff','forecast_diff') OR json_type(changes,'$.due_date')='array')""",
            (checkpoint.get("audit", 0),)):
        key = subject.removeprefix("tasks/")
        if key not in tasks:
            continue
        diff = json.loads(raw)
        if reason in ("current_diff", "forecast_diff"):
            old, updated = diff.get("old"), diff.get("new")
            if old and updated and any(old.get(k) != updated.get(k) for k in ("start", "finish")):
                changes[key].add("current" if reason == "current_diff" else "forecast")
        elif not tasks[key].get("project_id") and diff["due_date"][0] != diff["due_date"][1]:
            # A new one-off task also has a due_date audit row.
            if "status" not in diff or diff["status"][0] is not None:
                changes[key].add("current")
    return new, changes


def _reminders(task, info, generation, options, allowed, today, local, daily, blocked):
    due = day(task["finish"])
    days = options["days"]
    if not due or (today.weekday() >= 5 and today.weekday() not in days):
        return []
    primary = info.get("primary", [task["dri"], 1])
    deadline = info.get("due")
    if not deadline or deadline[0] != task["finish"] or primary[0] != task["dri"]:
        # A stale recalculation is never a new commitment.
        return []
    base = ["max-reminder", task["dri"], task["id"], generation, primary, deadline]

    def once(kind):
        key = db.digest([*base, kind])
        return [] if blocked(key) else [key]

    if task["soon"] and options.get("soon") and "due" in allowed:
        return once("soon")
    deferred = False
    if due.weekday() >= 5 and local >= due:
        if not days:
            return []
        wait = min((d - due.weekday()) % 7 for d in days)
        if (local - due).days < wait:
            return []
        deferred = wait > 0 and (local - due).days == wait
    if task["today"] and options.get("today") and "due" in allowed:
        return once("today")
    if not task["overdue"] or "overdue" not in allowed:
        return []

    # A deferred due date is now late. Record both meanings together, including
    # the day's key even when daily repetition is not currently enabled.
    # Changing weekdays must not redeliver an already reserved weekend due
    # notification under a disabled overdue category.
    shifted = once("today") if deferred and options.get("today") and "due" in allowed else []
    if not (shifted or options.get("overdue")):
        return []
    first = once("overdue")
    repeat = db.digest([*base, "overdue_daily", today.isoformat()])
    if blocked(repeat) or (not first and not (daily and options.get("overdue"))):
        return []
    return [*shifted, *first, repeat]


def _manager_details(t, allowed, changed, plan, today):
    details = []
    assignment = "assignment" in allowed
    control = assignment and (t["control_overdue"] or t["control_today"] or t["control_soon"])
    if control:
        details.append("Контроль " + _when(t["control_date"], today))
    movement = changed & allowed
    forecast = "forecast" in allowed and not plan.get("forecast_stale")
    if "current" in movement:
        details.append("План изменён" if t["finish"] else "Срок снят")
    if "forecast" in movement and forecast:
        when = t["forecast_finish"]
        details.append("Прогноз изменён · " + (_when(when, today) if when else "дата не определена"))
    rank = 3 if control else 4 if details else 7
    risks = []
    if assignment:
        if t.get("blocker_note"):
            risks.append("Есть препятствие")
        if t["stuck"]:
            risks.append("Нет обновлений")
        if t["status"] in ("Ожидаем ответ", "На проверке"):
            risks.append(t["status"])
        if not t["finish"] and "current" not in movement:
            risks.append("Срок не определён")
    if forecast:
        row = plan.get("forecast", {}).get("rows", {}).get(t["id"], {})
        if t["blocked"]:
            risks.append("Старт заблокирован")
        if row.get("conflict") or row.get("start_overdue"):
            risks.append("Проверьте начало работы")
        if (row.get("delta") or 0) > 0:
            risks.append("Прогноз позже срока")
        if t["finish"] and row.get("unresolved"):
            risks.append("Прогноз не определён")
    if risks:
        rank = min(rank, 5)
        details.extend(risks)
    if assignment and (step := _line(t.get("next_step"), 320)):
        rank = min(rank, 6)
        details.append("Далее — " + step)
    return rank, details


@dataclass
class _Row:
    order: tuple
    section: str
    line: str
    keys: list[str]
    digest: str | None
    overdue: str | None
    new: bool
    revision: str


def _row(t, today, *, assignee, disclose, details, rank, new, keys, digest, revision):
    due = " · срок " + _when(t["finish"], today) if t["finish"] and disclose else ""
    title = _line(t["title"])
    line = title + due
    if assignee:
        line += " · " + assignee
    if details:
        line += "\n  " + " · ".join(details)
    if t["overdue"]:
        rank = 0
        section = _late(t["overdue"]) + (" · новая просрочка" if new else "")
    elif t["today"]:
        rank, section = 1, "Срок сегодня"
    elif t["soon"]:
        rank, section = 2, "Ближайший срок"
    else:
        section = {3: "Контрольные точки", 4: "Изменения сроков", 5: "Риски",
                   6: "Следующие действия", 7: "Открытые поручения"}[rank]
    order = (rank, -t["overdue"], not new, t["control_date"] if rank == 3 else t["finish"] or "9999",
             title.casefold(), t["id"])
    return _Row(order, section, line, keys, digest, title + due if t["overdue"] else None, new, revision)


def _parts(recipient, chat, name, rows, today, owner):
    rows.sort(key=lambda r: r.order)
    digest = next((r.digest for r in rows if r.digest), None)
    manager = owner and bool(digest)
    heading = "Обзор дня" if manager else "Поручения"
    label = _when(today.isoformat(), today)
    greeting = f"{name}, добрый день!\n\n" if recipient != "me" else ""
    header = f"{greeting}{heading} на {label}"
    reminder_header = f"{greeting}Напоминания на {label}"
    if manager:
        summary = [r for r in rows if r.digest]
        late = sum(bool(r.overdue) for r in summary)
        header += f"\nВсего поручений — {len(summary)}"
        if late:
            header += f" · просрочено — {late} · новых — {sum(r.new for r in summary)}"
    # Pack whole tasks. The longest possible prefix is bounded by the row count.
    room = (_LIMIT - _units(f"Часть {len(rows)}/{len(rows)}\n")
            - max(_units(header), _units(reminder_header)))
    batches = []
    batch = []
    text, section = "", None
    for row in rows:
        line = ("\n" if section == row.section else f"\n\n{row.section}\n") + row.line
        if batch and _units(text + line) > room:
            batches.append((text, batch))
            text = ""
            batch = []
            line = f"\n\n{row.section}\n" + row.line
        text += line
        batch.append(row)
        section = row.section
    batches.append((text, batch))
    formatter = MaxTransport(MaxConfig(frozenset({chat})))
    for index, (text, batch) in enumerate(batches, 1):
        members = [row.keys[0] for row in batch if row.digest]
        text = (header if members else reminder_header) + text
        if len(batches) > 1:
            text = f"Часть {index}/{len(batches)}\n" + text
        if formatter.preview(chat, text).parts != (text,):
            raise ValueError("Не удалось разделить сообщение по целым поручениям")
        yield dict(recipient=recipient, chat=chat, text=text, part=index, total=len(batches),
                   keys=[key for row in batch for key in row.keys], digest=digest if members else None,
                   members=members, owner=bool(manager and members),
                   snapshot=db.digest([row.revision for row in batch]),
                   overdue_revisions=[row.revision for row in batch if row.overdue],
                   overdue=[row.overdue for row in batch if row.overdue])


def _route(contact, duplicates):
    chat = contact.get("chat_id")
    if not notifications._enabled(contact):
        return "Контакт неактивен или уведомления отключены"
    if contact.get("confirmed") is not True or not valid_chat_id(chat) or len(chat) > 255:
        return "Нет подтверждённого чата MAX"
    if duplicates[chat] != 1:
        return "У нескольких контактов указан один чат MAX"


def build(c, now: datetime, options: dict, blocked, checkpoint: dict, *, illustrative=False) -> dict:
    """Build deterministic, non-reserving parts with one key per logical reason."""
    state = view.read(c, FixedClock(now))
    today = day(state["today"])
    if illustrative and today.weekday() not in options["days"]:
        options = dict(options, days=[*options["days"], today.weekday()])
    scheduled = today.weekday() in options["days"]
    daily = state["settings"].get("daily_overdue") is True
    contacts = {x["id"]: x for x in state["contacts"]}
    names = {k: _line(v.get("name")) for k, v in contacts.items()}
    routes = Counter(x["chat_id"] for x in contacts.values() if valid_chat_id(x.get("chat_id")))
    dates = {p["id"]: day(p["today"]) for p in state["projects"]}
    tasks = notifications._digest_tasks(state, external=True)
    assigned = defaultdict(list)
    for task in tasks.values():
        assigned[task.get("dri")].append(task)
    histories = {}
    generations = {key: json.loads(raw) for key, raw in c.exec_driver_sql(
        "SELECT key,value FROM meta WHERE key GLOB 'trash/delivery/*'")}
    member = getattr(blocked, "member", lambda *_: True)
    parts, skipped = [], []
    recipients = set(options.get("recipients", ()))
    for recipient in sorted(recipients, key=lambda k: (k != "me", names.get(k, "").casefold(), k)):
        contact = contacts.get(recipient, {})
        name = names.get(recipient) or "Контакт"
        if reason := _route(contact, routes):
            skipped.append(f"{name} · {reason}")
            continue
        allowed = set(contact.get("notify_types", notifications.TYPES))
        owner = recipient == "me" and options.get("owner")
        summary = owner or options.get("personal")
        kind = "owner" if owner else "personal"
        digest = db.digest(["max-summary", recipient, kind, state["today"]]) if summary and scheduled else None
        # Switching the owner's mode during the day cannot replay a delivered
        # personal digest as a team overview, or vice versa.
        other = "personal" if owner else "owner"
        if digest and (blocked(digest) or (recipient == "me" and blocked(
                db.digest(["max-summary", recipient, other, state["today"]])))):
            skipped.append(f"{name} · Сводка за сегодня уже учтена")
            digest = None
        elif summary and not scheduled:
            skipped.append(f"{name} · День сводки не выбран")
        if digest and owner:
            new, changes = _since(c, checkpoint, tasks)
        rows = []
        for task in tasks.values() if digest and owner else assigned[recipient]:
            key, pid = task["id"], task.get("project_id")
            if task["overdue"] and "overdue" not in allowed:
                continue
            if (task["today"] or task["soon"]) and "due" not in allowed:
                continue
            urgent = bool(task["overdue"] or task["today"] or task["soon"])
            if pid not in histories:
                histories[pid] = notifications._history(c, pid)
            info = histories[pid].get(key, {})
            generation = generations.get("trash/delivery/" + db.digest(key))
            keys = []
            rank, details, included, fresh = 7, [], None, False
            if digest and member(digest, key):
                summary_key = db.digest([digest, key])
                if not blocked(summary_key):
                    if owner:
                        rank, details = _manager_details(task, allowed, changes.get(key, set()),
                                                         state["plans"].get(pid, {}), today)
                        fresh = bool(task["overdue"] and key in new)
                    if urgent or details or "assignment" in allowed:
                        included = digest
                        keys.append(summary_key)
            if urgent and options.get("reminders") and recipient == task.get("dri"):
                # An overdue line in today's digest also covers today's repeat.
                # This cannot create a new row when daily repeats are disabled.
                keys.extend(_reminders(task, info, generation, options, allowed, today,
                                       dates.get(pid, today), daily or bool(included), blocked))
            if keys:
                # Same text may represent a different open status, assignment or
                # A → B → A commitment. This fingerprint never enters the journal.
                revision = db.digest([key, pid, task.get("stage_id"), task["status"], task.get("dri"),
                                      task["finish"], info.get("primary"), info.get("due"), generation])
                assignee = None
                if owner and included:
                    assignee = names.get(task.get("dri")) or "ответственный не назначен"
                rows.append(_row(task, today, assignee=assignee, details=details, rank=rank, new=fresh,
                                 disclose=urgent or allowed & {"due", "current", "assignment"},
                                 keys=keys, digest=included, revision=revision))
        if rows:
            parts.extend(_parts(recipient, contact["chat_id"], name, rows, today, owner))
        elif not summary or digest or options.get("reminders"):
            skipped.append(f"{name} · Нет новых разрешённых поручений или напоминаний")
    if not recipients:
        skipped.append("Не выбраны получатели автоотправки")
    return dict(parts=parts, skipped=skipped)

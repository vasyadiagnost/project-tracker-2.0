"""Versioned removal, restoration and explicit, checkpointed emptying of the bin."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from uuid import uuid4

from project_tracker.infrastructure import db
from . import planning, recovery
from .events import standalone_events


TABLES = ("projects", "stages", "tasks")


def _belongs(table, key, child, row):
    return ((table == child and row["id"] == key)
            or (table == "projects" and child != table and row.get("project_id") == key)
            or (table == "stages" and child == "tasks" and row.get("stage_id") == key))


def _groups(c):
    groups = defaultdict(dict)
    for table in TABLES:
        for row in db.rows(c, table, trashed=True):
            marker = row["_trash"]
            group = marker["table"], marker["id"]
            groups[group][table, row["id"]] = row
    return groups


def validate(c, state):
    """Validate saved groups and ownership, including older nested removals."""
    groups = _groups(c)
    schema = c.exec_driver_sql("PRAGMA user_version").scalar()
    if groups and schema < 2:
        raise ValueError("Версия базы не поддерживает корзину.")
    for pid, payload in c.exec_driver_sql(
            "SELECT id,payload FROM projects WHERE json_type(payload,'$._history_only') IS NOT NULL"):
        if (schema < db.HISTORY_ONLY_VERSION or payload != db.encode(dict(id=pid, _history_only=True))
                or not _has_history(c, pid) or c.exec_driver_sql(
                    """SELECT 1 FROM tasks WHERE project_id=? UNION ALL
                       SELECT 1 FROM stages WHERE project_id=? UNION ALL
                       SELECT 1 FROM notes WHERE project_id=? LIMIT 1""", (pid, pid, pid)).first()):
            raise ValueError("Нарушена связь истории удалённого проекта.")
    for (table, key), members in groups.items():
        marker = members[table, key]["_trash"]
        if (set(marker) != {"table", "id", "stamp"}
                or datetime.fromisoformat(marker["stamp"]).utcoffset() is None
                or any(not _belongs(table, key, child, row) or row["_trash"] != marker
                       for (child, _), row in members.items())):
            raise ValueError("Нарушен состав группы в корзине.")
    for table in ("stages", "tasks"):
        for row in state[table].values():
            if ((row.get("project_id") and row["project_id"] not in state["projects"])
                    or (row.get("stage_id") and row["stage_id"] not in state["stages"])):
                raise ValueError("Родитель активной записи находится в корзине.")


def _summary(group, members, projects, stages, notes, links):
    table, key = group
    item = members[group]
    pid = key if table == "projects" else item.get("project_id")
    project = projects.get(pid, {})
    blocked = None
    if table != "projects" and pid and "_trash" in project:
        blocked = "Сначала восстановите проект."
    elif table == "tasks" and "_trash" in stages.get(item.get("stage_id"), {}):
        blocked = "Сначала восстановите фазу."
    counts = Counter(child for child, _ in members)
    return dict(table=table, id=key, title=item["title"], stamp=item.get("_trash", {}).get("stamp"),
                project_id=pid, project_title=project.get("title"), stages=counts["stages"],
                tasks=counts["tasks"], edges=links, notes=notes[pid] if table == "projects" else 0,
                blocked=blocked)


def _notes(c):
    return Counter(row.get("project_id") for row in db.rows(c, "notes"))


def listing(c, state):
    groups = _groups(c)
    if not groups:
        return []
    projects, stages = dict(state["projects"]), dict(state["stages"])
    owners = {}
    for group, members in groups.items():
        for (table, key), row in members.items():
            if table == "tasks":
                owners[key] = group
            elif table == "projects":
                projects[key] = row
            else:
                stages[key] = row
    # Count a link within one group once. Across groups it belongs to both.
    links = Counter()
    for pred, succ in c.exec_driver_sql("SELECT pred,succ FROM edges"):
        links.update({owners.get(pred), owners.get(succ)} - {None})
    notes = _notes(c)
    items = [_summary(g, rows, projects, stages, notes, links[g]) for g, rows in groups.items()]
    return sorted(items, key=lambda item: item["stamp"], reverse=True)


def _invalidate(c, tasks, now, run):
    if not tasks:
        return
    for key in tasks:
        db.save(c, "trash/delivery/" + db.digest(key), run)
    # A mixed job retains its other recipients' work. resolve() checks every
    # item's generation. Leave already dispatched or uncertain outcomes alone.
    outbox = c.exec_driver_sql("""SELECT id,payload FROM outbox
        WHERE channel='mock' AND status IN ('pending','retry_wait','leased')""").all()
    for row in outbox:
        items = json.loads(row.payload).get("items", [])
        if items and all(item["task_id"] in tasks for item in items):
            c.exec_driver_sql("""UPDATE outbox SET status='cancelled',retry=NULL,lease=NULL,
                updated=? WHERE id=?""", (now.isoformat(), row.id))
            db.audit(c, now, run, "delivery/" + row.id, "trash", dict(status="cancelled"))


def prepare(editor, c, action, token):
    if (set(action) != {"kind", "table", "id", "version"} or action["table"] not in TABLES
            or not isinstance(action["id"], str) or not action["id"]):
        raise ValueError("Проверьте параметры операции с корзиной.")
    version = db.meta(c, "version", 0)
    if type(action["version"]) is not int or action["version"] != version:
        raise ValueError("Версия устарела. Проверьте корзину заново.")
    table, key, kind = action["table"], action["id"], action["kind"]
    group = table, key
    removing = kind == "trash"
    state = planning.load(c)
    if removing:
        members = {(child, i): row for child in TABLES for i, row in state[child].items()
                   if _belongs(table, key, child, row)}
        if group not in members:
            raise ValueError("Запись не найдена или уже в корзине.")
        impact = _summary(group, members, state["projects"], state["stages"], _notes(c), 0)
    else:
        impact = next((r for r in listing(c, state) if (r["table"], r["id"]) == group), None)
        if impact is None:
            raise ValueError("Запись в корзине не найдена.")
        if impact["blocked"]:
            raise ValueError(impact["blocked"])
        members = _groups(c)[group]

    now = editor.clock.now()
    pid = impact["project_id"]
    before = planning.snapshot(state, pid) if pid in state["projects"] else None
    affected = {i for child, i in members if child == "tasks"}
    marker = dict(table=table, id=key, stamp=now.isoformat())
    for (child, i), row in members.items():
        if removing:
            del state[child][i]
            row["_trash"] = marker
        else:
            row.pop("_trash")
            state[child][i] = row
    state["edges"] = planning.active_edges(c, state["tasks"])
    after = planning.snapshot(state, pid) if pid in state["projects"] else None
    today = (planning.local_day(state, pid, editor.clock) if after
             else editor.clock.today(state["settings"].get("zone", "")))
    fc = planning.calculate(state, pid, after, today) if after else None
    links = [edge for edge in ((before if removing else after) or {}).get("edges", [])
             if edge["pred"] in affected or edge["succ"] in affected]
    warnings = []
    if removing:
        impact["edges"] = len(links)
        warnings.append("Записи останутся в корзине с историей. Уведомления по ним прекратятся.")
    elif impact["edges"] > len(links):
        warnings.append("Часть связей останется выключенной до восстановления связанных задач.")
    if links:
        warnings.append(("Отключатся" if removing else "Вернутся") + f" связи FS ({len(links)}). Проверьте сроки.")
    if impact["notes"]:
        warnings.append("Заметки останутся доступны. При изменении заметки без проекта её связь с ним снимется.")
    if pid and table != "projects" and affected and recovery.active(c, pid):
        warnings.append("Изменится состав плана. Черновик антикризисного сценария устареет.")
    if after and after["tasks"] and after["incomplete"]:
        warnings.append("Есть задачи с нерассчитанными сроками.")
    conflicts = []
    for i, row in (fc or {}).get("rows", {}).items():
        task, start = state["tasks"][i], after["rows"][i]["start"]
        actual = task.get("actual_start") or task.get("actual_finish")
        if row.get("conflict") or (start and actual and start > actual):
            conflicts.append(i)
    titles = {i: row["title"] for i, row in state["tasks"].items() if row.get("project_id") == pid and pid}
    titles.update({i: members["tasks", i]["title"] for i in affected})
    changes = planning.differences(before, after)
    for i in affected:
        changes[i] = ["В корзину" if removing else "Из корзины"]
    result = dict(before=before, after=after, forecast=fc, conflicts=conflicts, id=key, version=version,
                  warnings=warnings, differences=changes, impact=impact, titles=titles, links=links,
                  as_of=today.isoformat())
    result["token"] = db.digest([action, result])
    if token is None:
        return result
    if token != result["token"]:
        raise ValueError("Предпросмотр устарел, проверьте изменения снова.")

    run = uuid4().hex
    if removing:
        # Upgrade only at the first use of this feature, in the same transaction.
        if c.exec_driver_sql("PRAGMA user_version").scalar() < db.VERSION:
            c.exec_driver_sql(f"PRAGMA user_version={db.VERSION}")
        _invalidate(c, affected, now, run)
    for (child, i), row in members.items():
        db.put(c, child, row)
        db.audit(c, now, run, child + "/" + i, kind,
                 dict(root=group, trash=[not removing, removing], links=links if (child, i) == group else []))
    if after:
        current = planning.latest(c, pid)
        base = current["id"] if current else None
        if not base and before:
            base = planning.revision(c, pid, "current", None, now, before)
        revision = base
        if not base or (before and affected):
            if removing and affected:
                from .handover import freeze
                freeze(c, pid, base, before, now, run)
            revision = planning.revision(c, pid, "current", base, now, after)
            planning.audit_cascade(c, pid, before, after, revision, now, today, run, kind)
            db.audit(c, now, run, "projects/" + pid, kind, dict(base=base, revision=revision))
        planning.record_forecast(c, state, pid, fc, revision, now, today, run, kind, after)
    elif not pid:
        standalone_events(c, state, now, today)
    db.save(c, "version", version + 1)
    return result


def _has_history(c, pid):
    return c.exec_driver_sql(
        """SELECT 1 FROM plans WHERE project_id=? UNION ALL
           SELECT 1 FROM forecasts WHERE project_id=? LIMIT 1""", (pid, pid)).first() is not None


def _contents(c, action):
    version = db.meta(c, "version", 0)
    if set(action) != {"kind", "version"} or type(action["version"]) is not int:
        raise ValueError("Проверьте параметры очистки корзины.")
    if version != action["version"]:
        raise ValueError("Версия устарела. Проверьте корзину заново.")
    validate(c, planning.load(c))
    removed = {table: {r["id"]: r for r in db.rows(c, table, trashed=True)} for table in TABLES}
    if not any(removed.values()):
        raise ValueError("Корзина пуста.")
    tasks, projects = removed["tasks"], removed["projects"]
    linked = [tuple(row) for row in c.exec_driver_sql(
        "SELECT project_id,pred,succ,lag FROM edges ORDER BY project_id,pred,succ")
        if row.pred in tasks or row.succ in tasks]
    notes = [n for n in db.rows(c, "notes")
             if n.get("project_id") in projects or n.get("converted_id") in tasks]
    identities = sorted(pid for pid in projects if _has_history(c, pid))
    counts = {table: len(rows) for table, rows in removed.items()}
    counts.update(edges=len(linked), notes=len(notes), identities=len(identities))
    # Bind confirmation to exact contents, including nested groups and suspended
    # links. Sorting by key keeps this stable after SQLite VACUUM on the copy.
    token = db.digest([action, removed, linked, sorted(notes, key=lambda n: n["id"]), identities])
    return dict(token=token, version=version, purge=counts), removed, notes, identities


def empty(editor, c, action, token):
    """Run only on explicit confirmation, with a matching restorable backup."""
    from project_tracker.infrastructure import backup

    preview, removed, notes, identities = _contents(c, action)
    if token is None:
        return preview
    if not isinstance(token, str) or token != preview["token"]:
        raise ValueError("Состав корзины изменился. Проверьте удаление заново.")

    def verify(staged):
        if _contents(staged, action)[0] != preview:
            raise ValueError("Состав копии не совпадает с корзиной.")

    now, run = editor.clock.now(), uuid4().hex
    record = backup.verified_checkpoint(editor.store, now, verify)
    for note in notes:
        changes = {}
        for field, table in (("project_id", "projects"), ("converted_id", "tasks")):
            if note.get(field) in removed[table]:
                changes[field] = [note[field], None]
                note[field] = None
        note["updated_at"] = now.isoformat()
        db.put(c, "notes", note)
        db.audit(c, now, run, "notes/" + note["id"], "empty_trash", changes)

    c.exec_driver_sql("""WITH discarded AS (
            SELECT id FROM tasks WHERE json_type(payload,'$._trash')='object')
        DELETE FROM edges WHERE pred IN discarded OR succ IN discarded""")
    if c.exec_driver_sql("SELECT changes()").scalar() != preview["purge"]["edges"]:
        raise ValueError("Состав связей изменился. Очистка отменена.")
    for table in ("tasks", "stages"):
        deleted = c.exec_driver_sql(f"DELETE FROM {table} WHERE json_type(payload,'$._trash')='object'")
        if deleted.rowcount != len(removed[table]):
            raise ValueError("Состав корзины изменился. Очистка отменена.")

    # plans and forecasts have non-null foreign keys and immutable rows.
    # Keep only their technical parent, never a project payload or trash entry.
    if identities:
        c.exec_driver_sql(f"PRAGMA user_version={db.HISTORY_ONLY_VERSION}")
        c.exec_driver_sql("UPDATE projects SET payload=? WHERE id=? AND json_type(payload,'$._trash')='object'",
                          [(db.encode(dict(id=pid, _history_only=True)), pid) for pid in identities])
    deleted = c.exec_driver_sql("DELETE FROM projects WHERE json_type(payload,'$._trash')='object'")
    if deleted.rowcount + len(identities) != len(removed["projects"]):
        raise ValueError("Состав проектов изменился. Очистка отменена.")
    for pid in removed["projects"]:
        c.exec_driver_sql("DELETE FROM meta WHERE key=?", ("notifications/project/" + pid,))
    for table, rows in removed.items():
        for key in rows:
            db.audit(c, now, run, table + "/" + key, "empty_trash", dict(removed=True))
    db.audit(c, now, run, "trash", "empty_trash",
             dict(counts=preview["purge"], backup=record["name"], sha256=record["sha256"]))
    db.save(c, "version", preview["version"] + 1)
    if c.exec_driver_sql("PRAGMA foreign_key_check").first() or _groups(c):
        raise ValueError("Проверка связей после очистки не прошла. Изменения отменены.")
    validate(c, planning.load(c))
    return preview

"""SQLite journal for one profile, independent of both notification queues.

All mutations run under Store.uow() (BEGIN IMMEDIATE). The existing meta primary
key provides uniqueness across processes and preserves v2/v3 backup compatibility.
No rendered message, chat address or login state is stored in this journal.
"""
from datetime import UTC
import json
from uuid import uuid4

from project_tracker.infrastructure import db

CONFIG = "max_auto/config"
LAST = "max_auto/last"
CHECKPOINT = "max_auto/checkpoint"
BATCH = "max_auto/batch/"
EVENT = "max_auto/event/"
GROUP = "max_auto/group/"
CHECK = "Требует проверки в MAX. Автоматический повтор заблокирован."
SUCCESS = ("submitted", "verified")


def position(c):
    return dict(audit=c.exec_driver_sql("SELECT coalesce(max(id),0) FROM audit").scalar_one(),
                events=c.exec_driver_sql("SELECT coalesce(max(rowid),0) FROM events").scalar_one())


class Snapshot:
    """Stable exclusions for rechecking the same numbered parts during a pass."""
    def __init__(self, c):
        self.cursor = db.meta(c, CHECKPOINT, {})
        self.position = position(c)
        self.keys = {key[len(EVENT):] for key, in c.exec_driver_sql(
            "SELECT key FROM meta WHERE key GLOB 'max_auto/event/*'")}
        self.members = {}
        for key, value in c.exec_driver_sql("SELECT key,value FROM meta WHERE key GLOB 'max_auto/group/*'"):
            group = json.loads(value)
            if group["sealed"]:
                self.keys.add(key[len(GROUP):])
            else:
                self.members[key[len(GROUP):]] = set(group["members"])

    def __call__(self, key):
        return key in self.keys

    def member(self, digest, task_id):
        return digest not in self.members or db.digest([digest, task_id]) in self.members[digest]


def reserve(c, now, part, plan, snapshot):
    batch_id = uuid4().hex
    keys = list(dict.fromkeys(part["keys"]))
    digest = part["digest"]
    if not keys or any(db.meta(c, EVENT + key) for key in keys):
        raise ValueError("Эти события уже зарегистрированы.")
    if digest:
        group = db.meta(c, GROUP + digest)
        if not group:
            members = [key for row in plan if row["digest"] == digest for key in row["members"]]
            if not members:
                raise ValueError("Нет разрешённых строк сводки.")
            group = dict(members=members, checkpoint=snapshot.position, sealed=False, owner=part["owner"])
            db.save(c, GROUP + digest, group)
        if group["sealed"] or not set(part["members"]).issubset(group["members"]):
            raise ValueError("Сводка уже зарегистрирована.")
    for key in keys:
        c.exec_driver_sql("INSERT INTO meta(key,value) VALUES(?,?)", (EVENT + key, db.encode(batch_id)))
    record = dict(id=batch_id, time=now.astimezone(UTC).isoformat(), recipient=part["recipient"],
                  part=part["part"], total=part["total"], status="reserved", reason=CHECK,
                  keys=keys, digest=digest, route=db.digest(part["chat"]) if "chat" in part else None)
    db.save(c, BATCH + batch_id, record)
    db.audit(c, now, batch_id, "max_auto", "max_reserved", {})
    return batch_id


def owns(c, batch_id, keys):
    return all(db.meta(c, EVENT + key) == batch_id for key in keys)


def _complete(c, record):
    digest = record["digest"]
    if not digest:
        return
    group = db.meta(c, GROUP + digest)
    owners = {db.meta(c, EVENT + key) for key in group["members"]}
    if owners == {None}:
        c.exec_driver_sql("DELETE FROM meta WHERE key=?", (GROUP + digest,))
        return
    group["sealed"] = None not in owners
    db.save(c, GROUP + digest, group)
    if (group["sealed"] and group["owner"] and record["recipient"] == "me"
            and all(db.meta(c, BATCH + key)["status"] in SUCCESS for key in owners)):
        old = db.meta(c, CHECKPOINT, {})
        db.save(c, CHECKPOINT, {k: max(old.get(k, 0), v) for k, v in group["checkpoint"].items()})


def finish(c, now, batch_id, status, reason):
    record = db.meta(c, BATCH + batch_id)
    if (not record or record["status"] not in ("unknown", "reserved")
            or not owns(c, batch_id, record["keys"])):
        raise ValueError("Сверка уже выполнена или запись изменилась.")
    if status in ("refused", "cancelled", "retry"):
        c.exec_driver_sql("DELETE FROM meta WHERE key=? AND value=?",
                          [(EVENT + key, db.encode(batch_id)) for key in record["keys"]])
    record.update(status=status, reason=reason)
    db.save(c, BATCH + batch_id, record)
    _complete(c, record)
    db.audit(c, now, batch_id, "max_auto", "max_auto_" + status, {})


def history(c, contacts, active):
    # A reservation from a previous process might have crossed the input boundary.
    results = []
    sql = """SELECT value FROM meta WHERE key GLOB 'max_auto/batch/*'
             ORDER BY json_extract(value,'$.time') DESC, rowid DESC"""
    for raw, in c.exec_driver_sql(sql):
        row = json.loads(raw)
        review = row["status"] in ("unknown", "reserved") and row["id"] != active
        if not review and len(results) >= 100:
            continue
        if review:
            contact = contacts.get(row["recipient"], {})
            changed = row.get("route") and row["route"] != db.digest(contact.get("chat_id"))
            note = " Чат изменился. Сверьте прежний адрес в MAX." if changed else ""
            row.update(status="unknown", reason=CHECK + note)
        results.append(dict(id=row["id"], time=row["time"], part=row["part"], total=row["total"],
                            status=row["status"], reason=row["reason"], review=review,
                            recipient=contacts.get(row["recipient"], {}).get("name", "Удалённый контакт")))
    return results

def restore_overlay(c, local):
    """Overlay newer local decisions on a staged backup, never its credentials."""
    c.exec_driver_sql("DELETE FROM meta WHERE key IN ('max_auto/config','max_auto/last','max_auto/checkpoint')")
    for key, raw in local:
        c.exec_driver_sql("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, raw))
    # A backup may have captured an in-flight batch before it was refused or
    # the operator allowed a retry. Such keys have since been released.
    c.exec_driver_sql("""DELETE FROM meta AS e WHERE e.key GLOB 'max_auto/event/*'
        AND EXISTS (SELECT 1 FROM meta AS b WHERE b.key='max_auto/batch/'||json_extract(e.value,'$')
                    AND json_extract(b.value,'$.status') IN ('refused','retry','cancelled'))""")
    for key, raw in c.exec_driver_sql("SELECT key,value FROM meta WHERE key GLOB 'max_auto/group/*'").all():
        group = json.loads(raw)
        owners = {db.meta(c, EVENT + member) for member in group["members"]}
        if owners == {None}:
            c.exec_driver_sql("DELETE FROM meta WHERE key=?", (key,))
        else:
            # Watermarks refer to the audit/event sequence before the rollback.
            db.save(c, key, dict(group, sealed=None not in owners, checkpoint={}, owner=False))

"""The inbox is independent of the state of any delivery transport."""
from project_tracker.infrastructure import db


def read_inbox(c, limit=300, offset=0):
    if type(limit) != int or not 1 <= limit <= 1000 or type(offset)!=int or offset < 0:
        raise ValueError("Неверный размер страницы уведомлений")
    return [dict(r) for r in c.exec_driver_sql(
        """SELECT e.* FROM events e JOIN outbox o ON o.event_id=e.id
           WHERE o.channel='internal' AND o.recipient='me'
             AND NOT (e.kind='delivery_error' AND e.subject GLOB 'delivery/*')
           ORDER BY e.rowid DESC LIMIT ? OFFSET ?""", (limit,offset)).mappings()]


def mark_seen(store, clock, key, seen):
    if type(seen) is not bool or not isinstance(key,str) or len(key)!=64:
        raise ValueError("Недопустимая команда уведомления")
    with store.uow() as c:
        changed = c.exec_driver_sql("""UPDATE events SET seen=? WHERE id=? AND seen!=?
            AND NOT (kind='delivery_error' AND subject GLOB 'delivery/*')
            AND EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=events.id
                       AND o.channel='internal' AND o.recipient='me')""", (seen,key,seen))
        if changed.rowcount:
            db.audit(c,clock.now(),key,"events/"+key,"read_state",{"seen":seen})
        return bool(changed.rowcount)

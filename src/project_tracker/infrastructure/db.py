"""Single SQLite database. Reads and writes share an explicit transaction boundary."""
import sys
import json
import hashlib
from pathlib import Path
from contextlib import contextmanager
from sqlalchemy import create_engine, event, URL
from sqlalchemy.pool import NullPool

# v2 uses the same SQLite schema but suspends links to items in the bin.
# A v1 reader would silently put those links back into the live plan.
VERSION = 2
# Only needed after clearing a project referenced by immutable revisions.
# Old clients cannot interpret an identity-only project row.
HISTORY_ONLY_VERSION = 3
READABLE_VERSIONS = (1, VERSION, HISTORY_ONLY_VERSION)
TABLES = ("contacts", "projects", "stages", "tasks", "notes")
ID = """id TEXT PRIMARY KEY NOT NULL CHECK(length(id)>0), payload TEXT NOT NULL
    CHECK(json_valid(payload) AND json_extract(payload,'$.id') IS id)"""
PROJECT = "project_id TEXT GENERATED ALWAYS AS (json_extract(payload,'$.project_id'))"
DRI = "dri TEXT GENERATED ALWAYS AS (json_extract(payload,'$.dri')) REFERENCES contacts(id)"
SCHEMA = [
    f"CREATE TABLE contacts({ID})",
    f"CREATE TABLE projects({ID}, {DRI})",
    f"CREATE TABLE stages({ID}, {PROJECT} NOT NULL REFERENCES projects(id), {DRI}, UNIQUE(project_id,id))",
    f"""CREATE TABLE tasks({ID}, {PROJECT} REFERENCES projects(id), {DRI},
    stage_id TEXT GENERATED ALWAYS AS (json_extract(payload,'$.stage_id')),
    CHECK(stage_id IS NULL OR project_id IS NOT NULL),
    UNIQUE(project_id,id), FOREIGN KEY(project_id,stage_id) REFERENCES stages(project_id,id))""",
    "CREATE INDEX by_dri ON tasks(dri)",
    f"CREATE TABLE notes({ID}, {PROJECT} REFERENCES projects(id))",
    """CREATE TABLE edges(project_id TEXT NOT NULL, pred TEXT NOT NULL, succ TEXT NOT NULL,
    lag INTEGER NOT NULL CHECK(typeof(lag)='integer' AND lag>=0), CHECK(pred<>succ),
    FOREIGN KEY(project_id,pred) REFERENCES tasks(project_id,id),
    FOREIGN KEY(project_id,succ) REFERENCES tasks(project_id,id), PRIMARY KEY(project_id,pred,succ))""",
    "CREATE INDEX incoming ON edges(project_id,succ)",
    "CREATE TABLE legacy(kind TEXT,id TEXT,payload TEXT,PRIMARY KEY(kind,id))",
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL CHECK(json_valid(value)))",
    """CREATE TABLE plans(id INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL CHECK(kind IN ('current','baseline','recovery','discard')),
    base INTEGER, stamp TEXT NOT NULL, hash TEXT NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)))""",
    "CREATE INDEX plan_lookup ON plans(project_id,kind,id)",
    """CREATE TABLE forecasts(id INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    base INTEGER NOT NULL, as_of TEXT NOT NULL, stamp TEXT NOT NULL, hash TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)))""",
    "CREATE INDEX latest ON forecasts(project_id,id)",
    """CREATE TABLE audit(id INTEGER PRIMARY KEY, stamp TEXT NOT NULL, correlation TEXT NOT NULL,
    subject TEXT NOT NULL, reason TEXT NOT NULL, changes TEXT NOT NULL CHECK(json_valid(changes)))""",
    "CREATE INDEX history ON audit(subject,id)",
    """CREATE TABLE events(id TEXT PRIMARY KEY, stamp TEXT NOT NULL, subject TEXT NOT NULL,
    kind TEXT NOT NULL, message TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE outbox(id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
    recipient TEXT NOT NULL REFERENCES contacts(id), channel TEXT NOT NULL, status TEXT NOT NULL,
    payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry TEXT, lease TEXT, result TEXT, updated TEXT NOT NULL,
    UNIQUE(event_id,recipient,channel))""",
    "CREATE INDEX delivery ON outbox(status,retry)"
]
for table in ("plans", "audit", "forecasts"):
    for action in ("UPDATE", "DELETE"):
        SCHEMA.append(f"""CREATE TRIGGER immutable_{table}_{action} BEFORE {action} ON {table}
        BEGIN SELECT RAISE(ABORT,'Immutable history'); END""")


def profile():
    if sys.platform == 'win32':
        from .windows_profiles import WORK, windows_profile
        return windows_profile(WORK)
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/ProjectTracker'
    return Path.home() / '.local/share/ProjectTracker'


def acceptance_profile():
    if sys.platform == "win32":
        from .windows_profiles import ACCEPTANCE, windows_profile
        return windows_profile(ACCEPTANCE)
    return profile().with_name("ProjectTracker-Acceptance")


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def put(c, table, data):
    if table not in TABLES:
        raise ValueError("Неизвестная запись")
    if table == "contacts":
        # Replacing a route and later restoring the same ID must not revive consent.
        raw = c.exec_driver_sql("SELECT payload FROM contacts WHERE id=?", (data["id"],)).scalar()
        if raw:
            prior = json.loads(raw)
            if any(prior.get(k) != data.get(k) for k in ("chat_id", "confirmed", "active", "notify")):
                key = "max_auto/route/" + digest(data["id"])
                save(c, key, meta(c, key, 0) + 1)
    guard = ""
    if table == "projects":
        if "_history_only" in data:
            raise ValueError("Нельзя записать служебный ключ как проект.")
        guard = " WHERE json_type(projects.payload,'$._history_only') IS NULL"
    result = c.exec_driver_sql(f"""INSERT INTO {table}(id,payload) VALUES(?,?)
        ON CONFLICT(id) DO UPDATE SET payload=excluded.payload{guard}""", (data["id"], encode(data)))
    if guard and not result.rowcount:
        raise ValueError("Этот идентификатор проекта сохранён для истории.")


def rows(c, table, *, trashed=False):
    if table not in TABLES:
        raise ValueError("Неизвестная запись")
    where = ""
    if table in ("projects", "stages", "tasks"):
        where = "WHERE json_type(payload,'$._trash') IS " + ("NOT NULL" if trashed else "NULL")
        if table == "projects":
            where += " AND json_type(payload,'$._history_only') IS NULL"
    elif trashed:
        raise ValueError("У этой записи нет корзины")
    return [json.loads(r[0]) for r in c.exec_driver_sql(f"SELECT payload FROM {table} {where} ORDER BY rowid")]


def meta(c, key, default=None):
    r = c.exec_driver_sql("SELECT value FROM meta WHERE key=?", (key,)).scalar()
    return default if r is None else json.loads(r)


def save(c, key, data):
    c.exec_driver_sql("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, encode(data)))


def audit(c, now, correlation, subject, reason, changes):
    c.exec_driver_sql("INSERT INTO audit(stamp,correlation,subject,reason,changes) VALUES(?,?,?,?,?)",
                      (now.isoformat(), correlation, subject, reason, encode(changes)))


def configure(raw, _):
    raw.execute("PRAGMA foreign_keys=ON")
    raw.execute("PRAGMA trusted_schema=OFF")
    raw.execute("PRAGMA busy_timeout=8000")


class Store:
    def __init__(self, path: Path):
        path = Path(path)
        if (path.is_symlink() or path.is_junction() or path.parent.is_symlink()
                or path.parent.is_junction() or (path.exists() and path.stat().st_nlink != 1)):
            raise ValueError("Недопустимый путь к базе")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = path.resolve()
        self.engine = create_engine(URL.create("sqlite", database=str(self.path)), poolclass=NullPool)
        event.listen(self.engine, "connect", configure)
        with self.uow() as c:
            sql = c.exec_driver_sql
            version = sql("PRAGMA user_version").scalar()
            if version == 0 and not sql("SELECT 1 FROM sqlite_schema LIMIT 1").scalar():
                for statement in SCHEMA:
                    sql(statement)
                put(c, "contacts", dict(id="me", name="Я", active=True, chat_id=""))
                sql("PRAGMA application_id=1347695154")
                sql(f"PRAGMA user_version={VERSION}")
            elif version not in READABLE_VERSIONS or sql("PRAGMA application_id").scalar() != 1347695154:
                raise ValueError("Неизвестный формат или версия базы")

    @contextmanager
    def uow(self, *, read=False):
        with self.engine.connect() as c:
            if read:
                c.exec_driver_sql("PRAGMA query_only=1")
            c.exec_driver_sql("BEGIN" if read else "BEGIN IMMEDIATE")
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    def close(self):
        self.engine.dispose()

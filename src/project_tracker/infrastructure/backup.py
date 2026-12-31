"""Profile-local SQLite snapshots and staged replacement under the desktop lock."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import struct
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile

from project_tracker import __version__
from project_tracker.application import planning, trash, view
from project_tracker.domain.calendar import Calendar, FixedClock
from project_tracker.domain.graph import current
from project_tracker.domain.records import day

from . import db


LIMIT = 512 * 1024**2
KINDS = ("manual", "rolling", "before-change", "before-restore")
NAME = re.compile(r"PT2-([0-9]{8}T[0-9]{12}Z)-(manual|rolling|before-change|before-restore)-[0-9a-f]{32}\.ptbackup")
STAMP = "%Y%m%dT%H%M%S%fZ"
INDEX = "backup/rolling"
DATABASE = "tracker.sqlite"
MANIFEST = "manifest.json"
SENSITIVE = re.compile(r"password|passwd|secret|credential|cookie|session|token|api[_-]?key|authorization", re.I)


@contextmanager
def _errors(message):
    try:
        yield
    except Exception as exc:
        # No SQL parameters, paths, contact details or untrusted manifest values in the bridge.
        raise ValueError(message) from exc


def _utc(now):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("Для резервной копии нужны дата и часовой пояс.")
    return now.astimezone(UTC)


def _plain(path, *, folder=False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise ValueError("Недопустимый тип файла или ссылка.")
    return info


def _folder(store):
    path = store.path
    if (not path.is_absolute() or path.anchor.startswith(("//", "\\\\")) or ".." in path.parts
            or ":" in str(path)[len(path.anchor):]):
        raise ValueError("Нужен локальный профиль.")
    for parent in path.parents:
        _plain(parent, folder=True)
    _plain(path)
    root = path.parent.parent / "backups"
    root.mkdir(mode=0o700, exist_ok=True)
    _plain(root, folder=True)
    return root


def _hash(path):
    info = _plain(path)
    if info.st_size > LIMIT + 8192:
        raise ValueError("Размер файла превышает лимит.")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Файл подменён.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    latest = _plain(path)
    if not os.path.samestat(info, latest) or info.st_mtime_ns != latest.st_mtime_ns:
        raise ValueError("Файл изменился.")
    return digest


def _sync(path):
    with path.open("r+b") as stream:
        os.fsync(stream.fileno())


def _schema(conn):
    return conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall()


@lru_cache(maxsize=1)
def _known_schema():
    with closing(sqlite3.connect(":memory:")) as conn:
        for statement in db.SCHEMA:
            conn.execute(statement)
        return _schema(conn)


def _verify_sqlite(path):
    """Validate the immutable file before opening it with a write-capable Store."""
    if not 0 < _plain(path).st_size <= LIMIT:
        raise ValueError("Размер базы вне лимита.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 32 * 1024**2)
        until = monotonic() + 90
        conn.set_progress_handler(lambda: monotonic() > until, 10000)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if (conn.execute("PRAGMA application_id").fetchone()[0] != 1347695154
                or version not in db.READABLE_VERSIONS
                or _schema(conn) != _known_schema()
                or conn.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or conn.execute("PRAGMA foreign_key_check").fetchone() is not None):
            raise ValueError("Проверьте схему и целостность базы.")
        return version


def _checked(raw, digest):
    data = json.loads(raw)
    if not isinstance(data, dict) or db.digest(data) != digest:
        raise ValueError("Нарушена целостность снимка.")
    return data


def _graphs(c):
    state = planning.load(c)
    trash.validate(c, state)
    version = db.meta(c, "version", 0)
    if "me" not in state["contacts"] or type(version) is not int or not 0 <= version < 2**53 - 1:
        raise ValueError("Повреждены данные профиля.")
    for pid in state["projects"]:
        actual = planning.snapshot(state, pid)
        last = planning.latest(c, pid)
        if last and any(actual[k] != last["plan"][k] for k in ("calendar", "tasks", "edges", "rows")):
            raise ValueError("Актуальная версия плана расходится с задачами.")
    for row in c.exec_driver_sql("SELECT * FROM plans"):
        data = _checked(row.payload, row.hash)
        if row.kind == "discard" and not data:
            continue
        tasks = data["tasks"]
        if any(t["id"] != k or t["project_id"] != row.project_id for k, t in tasks.items()):
            raise ValueError("План относится к другому проекту.")
        if current(list(tasks.values()), data["edges"], Calendar.from_dict(data["calendar"])) != data["rows"]:
            raise ValueError("Нарушены связи или даты снимка плана.")
    if c.exec_driver_sql("""SELECT 1 FROM plans p LEFT JOIN plans b ON b.id=p.base
            WHERE p.base IS NOT NULL AND (b.id IS NULL OR b.id>=p.id OR p.project_id<>b.project_id)
            LIMIT 1""").first():
        raise ValueError("Повреждена история версий.")
    for row in c.exec_driver_sql("""SELECT f.*,p.id AS plan_id,p.payload AS plan_json FROM forecasts f
            LEFT JOIN plans p ON p.id=f.base AND p.project_id=f.project_id AND p.kind='current'"""):
        data = _checked(row.payload, row.hash)
        if not day(row.as_of) or not row.plan_id or data["rows"].keys() != json.loads(row.plan_json)["tasks"].keys():
            raise ValueError("Прогноз не соответствует версии плана.")
    return state


def _clean(data):
    if isinstance(data, list):
        return [_clean(item) for item in data]
    if isinstance(data, dict):
        return {k: _clean(v) for k, v in data.items() if not SENSITIVE.search(k)}
    return data


def _sanitize(conn):
    """Credentials live outside the database. Also exclude old settings with credential keys."""
    conn.execute("PRAGMA secure_delete=ON")
    entries = conn.execute("""SELECT key,value FROM meta
                              WHERE key NOT LIKE 'notice/%' AND key NOT LIKE 'notifications/%'""").fetchall()
    for key, raw in entries:
        if key in (INDEX, "max_auto/config") or SENSITIVE.search(key):
            conn.execute("DELETE FROM meta WHERE key=?", (key,))
        else:
            original = json.loads(raw)
            data = _clean(original)
            if data != original:
                conn.execute("UPDATE meta SET value=? WHERE key=?", (db.encode(data), key))
    for key, raw in conn.execute("SELECT id,payload FROM legacy WHERE kind='app_settings'").fetchall():
        data = json.loads(raw)
        if SENSITIVE.search(str(data.get("key", ""))):
            conn.execute("DELETE FROM legacy WHERE kind='app_settings' AND id=?", (key,))
        else:
            conn.execute("UPDATE legacy SET payload=? WHERE kind='app_settings' AND id=?", (db.encode(_clean(data)), key))
    conn.commit()
    # Do not publish free pages left over from previously removed settings.
    conn.execute("VACUUM")


def _snapshot(source, target):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(target)) as dst:
        src.execute("PRAGMA trusted_schema=OFF")
        size = src.execute("PRAGMA page_size").fetchone()[0]
        until = monotonic() + 90

        def guard(status, remaining, total):
            if total * size > LIMIT or monotonic() > until:
                raise ValueError("Превышен лимит времени или размера копии.")

        src.backup(dst, pages=128, progress=guard)
        dst.execute("PRAGMA trusted_schema=OFF")
        dst.execute("PRAGMA journal_mode=DELETE")
    _verify_sqlite(target)
    with closing(sqlite3.connect(target)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        _sanitize(conn)
    _verify_sqlite(target)
    with closing(db.Store(target)) as staged, staged.uow(read=True) as c:
        _graphs(c)
        return c.exec_driver_sql("PRAGMA user_version").scalar()


def _record(path, digest, manifest):
    return dict(name=manifest["name"], created=manifest["created"], kind=manifest["kind"],
                size=path.stat().st_size, sha256=digest)


def create(store, now: datetime, kind="manual") -> dict:
    now = _utc(now)
    if kind not in KINDS:
        raise ValueError("Неизвестный тип резервной копии.")
    with _errors("Не удалось создать проверенную копию. Проверьте базу, свободное место и доступ к профилю."):
        root = _folder(store)
        identity = _plain(root, folder=True)
        name = f"PT2-{now.strftime(STAMP)}-{kind}-{uuid4().hex}.ptbackup"
        with TemporaryDirectory(dir=root, prefix=".pt-copy-") as tmp:
            snapshot = Path(tmp) / DATABASE
            archive = Path(tmp) / "archive.part"
            schema = _snapshot(store.path, snapshot)
            manifest = dict(name=name, created=now.isoformat(), kind=kind, format=1, schema=schema,
                            app_version=__version__, size=snapshot.stat().st_size, sha256=_hash(snapshot))
            with ZipFile(archive, "x", ZIP_STORED, allowZip64=False) as out:
                out.writestr(MANIFEST, db.encode(manifest))
                out.write(snapshot, DATABASE)
            archive.chmod(0o600)
            _sync(archive)
            record = _record(archive, _hash(archive), manifest)
            if not os.path.samestat(identity, _plain(_folder(store), folder=True)):
                raise ValueError("Папка резервных копий изменилась.")
            if os.name == "nt":
                os.rename(archive, root / name)
            else:
                os.link(archive, root / name, follow_symlinks=False)
                archive.unlink()
        if kind == "rolling":
            with store.uow() as c:
                db.save(c, INDEX, db.meta(c, INDEX, []) + [[name, record["sha256"]]])
        return record


def _entries(stream, size):
    # Bound central directory allocation before ZipFile parses untrusted data.
    stream.seek(-22, os.SEEK_END)
    header = struct.unpack("<4s4H2LH", stream.read(22))
    if (header[:5] != (b"PK\x05\x06", 0, 0, 2, 2) or header[5] > 4096
            or header[5] + header[6] + 22 != size or header[7]):
        raise ValueError("Структура ZIP не поддерживается.")


def _unpack(path, target, expected=None):
    match = NAME.fullmatch(path.name)
    info = _plain(path)
    if not match or not 22 < info.st_size <= LIMIT + 8192:
        raise ValueError("Недопустимое имя или размер архива.")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Файл подменён.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if expected is not None and digest != expected:
            raise ValueError("Файл изменился после предпросмотра.")
        _entries(stream, info.st_size)
        with ZipFile(stream) as archive:
            items = archive.infolist()
            if [x.orig_filename for x in items] != [MANIFEST, DATABASE]:
                raise ValueError("Неизвестный состав архива.")
            for entry, limit in zip(items, [4096, LIMIT], strict=True):
                if (entry.flag_bits or entry.extra or entry.comment or entry.compress_type != ZIP_STORED
                        or entry.compress_size != entry.file_size or not 0 < entry.file_size <= limit
                        or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                        or entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise ValueError("Недопустимый элемент архива.")
            raw = archive.read(MANIFEST)
            manifest = json.loads(raw)
            created = _utc(datetime.fromisoformat(manifest["created"]))
            schema = manifest["schema"]
            if type(schema) is not int or schema not in db.READABLE_VERSIONS:
                raise ValueError("Неизвестная версия базы.")
            version = manifest["app_version"]
            if version != __version__ and (version, schema) != ("2.0.0.dev0", 1):
                raise ValueError("Неизвестная версия приложения.")
            valid = dict(name=path.name, created=created.isoformat(), kind=match[2], format=1, schema=schema,
                         app_version=version, size=items[1].file_size, sha256=manifest["sha256"])
            if (created.strftime(STAMP) != match[1] or raw != db.encode(valid).encode()
                    or not re.fullmatch("[0-9a-f]{64}", manifest["sha256"])):
                raise ValueError("Манифест или версия не соответствует архиву.")
            with archive.open(DATABASE) as source, target.open("xb") as dst:
                while block := source.read(1024 * 1024):
                    dst.write(block)
            if target.stat().st_size != valid["size"] or _hash(target) != valid["sha256"]:
                raise ValueError("Повреждён снимок SQLite.")
        if not os.path.samestat(info, _plain(path)) or info.st_mtime_ns != path.stat().st_mtime_ns:
            raise ValueError("Файл изменился.")
    if _verify_sqlite(target) != schema:
        raise ValueError("Версия снимка не соответствует манифесту.")
    return _record(path, digest, manifest)


@lru_cache(maxsize=256)
def _catalog_entry(path, digest, scratch):
    # Each lookup rechecks file identity and SHA-256. Only the costly structural
    # checks are cached, and restore always performs them again on its own copy.
    with TemporaryDirectory(dir=scratch, prefix=".pt-check-") as tmp:
        target = Path(tmp) / DATABASE
        record = _unpack(path, target, digest)
        with closing(db.Store(target)) as staged, staged.uow(read=True) as c:
            _graphs(c)
        return record


def verified_checkpoint(store, now, verify):
    """Re-open the published archive before an irreversible change.

    The caller holds BEGIN IMMEDIATE and has not mutated the database yet.
    A second, read-only connection can safely copy that committed state.
    """
    with _errors("Не удалось подтвердить резервную копию. Корзина не очищена."):
        record = create(store, now, "before-change")
        path = _folder(store) / record["name"]
        with TemporaryDirectory(dir=store.path.parent, prefix=".pt-check-") as tmp:
            target = Path(tmp) / DATABASE
            _unpack(path, target, record["sha256"])
            with closing(db.Store(target)) as staged, staged.uow(read=True) as c:
                _graphs(c)
                verify(c)
        if _hash(path) != record["sha256"]:
            raise ValueError("Копия изменилась во время проверки.")
        return record


def catalog(store) -> list[dict]:
    with _errors("Не удалось открыть папку резервных копий."):
        root = _folder(store)
        result = []
        for path in root.iterdir():
            if NAME.fullmatch(path.name):
                try:
                    result.append(_catalog_entry(path, _hash(path), store.path.parent).copy())
                except Exception:
                    # A foreign or damaged file must not hide valid restore points.
                    continue
        return sorted(result, key=lambda x: x["name"], reverse=True)


def prune(store, keep: int) -> int:
    """A filename alone never proves that this profile created a rolling backup."""
    if type(keep) is not int or keep < 1:
        raise ValueError("Сохраните хотя бы одну автоматическую копию.")
    with _errors("Не удалось проверить автоматические копии."):
        root = _folder(store)
        with store.uow() as c:
            records = db.meta(c, INDEX, [])
            own = []
            for name, digest in records:
                match = NAME.fullmatch(name)
                if match and match[2] == "rolling":
                    path = root / name
                    try:
                        identity = _plain(path)
                    except (ValueError, FileNotFoundError):
                        continue
                    if identity.st_size <= LIMIT + 8192 and _hash(path) == digest:
                        own.append((path, digest, identity))
            for path, digest, identity in own[:-keep]:
                if os.path.samestat(identity, _plain(path)) and _hash(path) == digest:
                    path.unlink()
            db.save(c, INDEX, [[p.name, d] for p, d, _ in own[-keep:]])
            return max(0, len(own) - keep)


def _prepare(path, now, version, owned, digest, journal=()):
    with closing(db.Store(path)) as staged, staged.uow() as c:
        _graphs(c)
        revision = 1 + max(version, db.meta(c, "version", 0))
        db.save(c, "version", revision)
        settings = db.meta(c, "settings", {})
        if "mock_enabled" in settings:
            settings.pop("mock_enabled")
            db.save(c, "settings", settings)
        db.save(c, "delivery_paused", True)
        # A restore never grants consent. Keep later local attempts, including
        # uncertain ones, even if the backup predates the attempted submission.
        from project_tracker.application.max_journal import restore_overlay
        restore_overlay(c, journal)
        db.save(c, "last_rolling", None)
        db.save(c, INDEX, owned)
        c.exec_driver_sql("""UPDATE outbox SET status='unknown',lease=NULL,retry=NULL,
                            result='unconfirmed',updated=? WHERE status IN ('leased','sending')""", (now.isoformat(),))
        db.audit(c, now, uuid4().hex, "profile", "restore", dict(source=digest, version=revision))
        clock = FixedClock(now)
        planning.Planner(staged, clock).refresh(c, planning.load(c))
        view.read(c, clock)
    _verify_sqlite(path)
    _sync(path)
    return revision


def _read_back(store, now, version):
    with store.uow(read=True) as c:
        state = view.read(c, FixedClock(now))
        if state["version"] != version or "mock_enabled" in db.meta(c, "settings", {}) or db.meta(c, "delivery_paused") is not True:
            raise ValueError("Не удалось открыть восстановленный профиль.")


def restore(store, now: datetime, name: str, sha256: str) -> dict:
    """Caller holds the profile lock and has stopped both background writers."""
    now = _utc(now)
    if (not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(sha256, str)
            or not re.fullmatch("[0-9a-f]{64}", sha256)):
        raise ValueError("Выберите проверенную копию из списка.")
    with _errors("Восстановление не выполнено. Проверьте архив, доступ к профилю и свободное место."):
        root = _folder(store)
        active = store.path
        with TemporaryDirectory(dir=active.parent, prefix=".pt-restore-") as tmp:
            stage, previous = Path(tmp) / DATABASE, Path(tmp) / "original.sqlite"
            _unpack(root / name, stage, sha256)
            with store.uow(read=True) as c:
                version = db.meta(c, "version", 0)
                owned = db.meta(c, INDEX, [])
                journal = c.exec_driver_sql("""SELECT key,value FROM meta
                    WHERE key GLOB 'max_auto/batch/*' OR key GLOB 'max_auto/event/*'
                       OR key GLOB 'max_auto/group/*'""").all()
            revised = _prepare(stage, now, version, owned, sha256, journal)
            stage.chmod(0o600)
            before = create(store, now, "before-restore")
            for path in (active, stage):
                _plain(path)
                if any(os.path.lexists(str(path) + s) for s in ("-wal", "-shm", "-journal")):
                    raise ValueError("Обнаружен незакрытый журнал базы.")
            # Keep the exact original inode for rollback. The old database remains
            # at its public path until a single atomic replacement succeeds.
            os.link(active, previous, follow_symlinks=False)
            os.replace(stage, active)
            try:
                _read_back(store, now, revised)
            except BaseException:
                os.replace(previous, active)
                raise
            return before

"""Verified interactive sidecar. Own session only. No shell or access to other browsers."""
from datetime import UTC, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Queue, Empty
import stat
import subprocess
import sys
from threading import Thread

from project_tracker.application.notifications import _local, visible
from project_tracker.infrastructure import db
if sys.platform == "darwin":
    from project_tracker.infrastructure.macos_vault import MaxVault
else:
    from project_tracker.infrastructure.windows_vault import MaxVault
from project_tracker.infrastructure.max_transport import MaxConfig, MaxTransport, valid_chat_id

PER_MINUTE = 30

# These are terminal results before any possible insertion. A new review is safe.
REFUSALS = {"refused", "login_required", "chat_unavailable", "editor_busy", "start_failed",
            "guard_failed", "navigation_failed", "focus_failed", "editor_missing",
            "editor_ambiguous", "route_changed", "browser_missing", "vault_locked", "unreadable"}
OUTCOMES = REFUSALS | {"staged", "unknown", "submitted", "insert_unverified",
                       "send_unavailable", "not_cleared"}

# Only the Windows release includes a digest bound to its own bundled helper.
MANIFEST_SHA = None
if sys.platform == "win32" and getattr(sys, "frozen", False) and Path(sys.executable).name != "ProjectTrackerQA.exe":
    from pt_max_manifest import MANIFEST_SHA

SOURCE_SHA = {
    "scripts/max_personal.py": "9efc88af1caff6d5965935c02ad95d09f3233b541a67050f0c465b4a244640c5",
    "src/project_tracker/infrastructure/macos_max.py": "4d9d0d2396b641b25751630d8ec968fde6c10becfc2cbcc484a101ebc972fd6e",
    "src/project_tracker/infrastructure/macos_vault.py": "4a5d77039d14d7b7f32c78d38592df5bb47ba12ddb9d4de8c0e9f5b5b8b7dc09",
    "tests/chromium_guard.py": "7191b41861d43f1b06d717e9e357c1e5060f27b997334b316053ecca3b4bf5a1",
    "src/project_tracker/infrastructure/windows_profiles.py": "6a80ef7dff1659b69c91378477ab578d88814ea4533c108e67a364e27a83ee90",
    "src/project_tracker/infrastructure/windows_vault.py": "af741e85a5bf1271afc01c86e5e2e7820b632af17bb4f4ea3a324c3403bea20a",
}


def verified_exe(root, expected):
    def plain(path):
        info = path.lstat()
        if path.is_symlink() or path.is_junction() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Недопустимая ссылка в папке MAX Sender.")
        if not stat.S_ISDIR(info.st_mode) and not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
            raise ValueError("Недопустимый файл MAX Sender.")

    error = "Не удалось подтвердить целостность MAX Sender. Распакуйте проверенный комплект целиком."
    plain(root)
    manifest = root / "manifest.json"
    plain(manifest)
    raw = manifest.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(error)
    meta = json.loads(raw)
    actual = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            plain(path)
            if path.is_dir():
                pending.append(path)
            elif path != manifest:
                with path.open("rb") as f:
                    import hashlib
                    actual[path.relative_to(root).as_posix()] = hashlib.file_digest(f, "sha256").hexdigest()
    exe = "ProjectTrackerMax.exe"
    if meta["schema"] != 1 or actual != meta["files"] or exe not in actual:
        raise ValueError(error)
    return root / exe


def helper_command():
    if sys.platform == "darwin":
        from project_tracker.infrastructure.macos_max import mac_command
        return mac_command(SOURCE_SHA)
    if getattr(sys, "frozen", False):
        # The dev0 helper speaks the old, memory-only protocol. Never send it new requests.
        if not MANIFEST_SHA:
            raise ValueError("В этом комплекте нет проверенного помощника для сохранения входа MAX.")
        exe = verified_exe(Path(sys.executable).parent / "MAX", MANIFEST_SHA)
        return [str(exe), "--interactive"], exe.parent
    root = Path(__file__).resolve().parents[3]
    script = root / "scripts/max_personal.py"
    for name, expected in SOURCE_SHA.items():
        path = root / name
        if (path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1
                or getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != expected):
            raise ValueError("Проверьте исходные файлы MAX Sender.")
    return [sys.executable, "-I", "-B", "-X", "utf8", str(script), "--interactive"], script.parent


class Unavailable(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__({
            "vault_locked": "Связка ключей macOS недоступна. Разблокируйте её и проверьте вход MAX.",
            "browser_missing": "Для MAX требуется проверенный Google Chrome в /Applications.",
            "unreadable": "Не удалось прочитать сохранённый вход. Проверьте его в настройках MAX.",
        }[code])


def _reply_timeout(message, platform):
    op = message.get("op") if message else None
    if op in ("send", "inspect"):
        return 185
    if platform == "darwin" and op in (None, "save"):
        # Startup can include two code signature checks, Keychain access,
        # Chrome launch and login page navigation before the first reply.
        return 120
    return 45


class MaxSession:
    """One visible login or one confirmed send. Status polling never starts a process."""
    def __init__(self, root):
        self.vault = MaxVault(root)
        self.proc = None
        self.failed = False
        self.inspection = None
        self.manual_guard = None

    def _exchange(self, message=None, *, authorize=None):
        proc = self.proc
        if not proc:
            return "closed"
        reply = Queue(maxsize=1)

        def communicate():
            try:
                if message is not None:
                    proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
                    proc.stdin.flush()
                packet = json.loads(proc.stdout.readline(512))
                status = packet["status"]
                if authorize is not None:
                    approved = False
                    if status == "authorize":
                        approved = self.proc is proc and authorize() and self.proc is proc
                        proc.stdin.write(b'{"op":"proceed"}\n' if approved else b'{"op":"abort"}\n')
                        proc.stdin.flush()
                        status = json.loads(proc.stdout.readline(512))["status"]
                    if not approved and status not in REFUSALS:
                        status = "fault"
                if message and message.get("op") == "inspect" and status in {"editor_missing", "route_changed"}:
                    bits = packet.get("diagnostics")
                    if isinstance(bits, list) and len(bits) == 15 and all(type(v) is bool for v in bits):
                        self.inspection = tuple(bits)
                if (status in {"opened", "ready", "signed", "loading", "login", "closed",
                               "saved", "unsaved", "unreadable", "refused", "guard_failed", "vault_locked", "browser_missing"}
                        or (message and message.get("op") == "send" and status in OUTCOMES)
                        or (message and message.get("op") == "inspect" and status in REFUSALS | {"editor_found"})
                        or (message == {"op":"chat"} and isinstance(status, str) and status.startswith("chat:")
                            and len(status) <= 260 and valid_chat_id(status[5:]))):
                    reply.put(status)
                    return
            except Exception:  # Fail closed, including a failed database check before input.
                pass
            reply.put("fault")

        Thread(target=communicate, daemon=True).start()
        try:
            # Allow for navigation, the editor, the acknowledgement and graceful close.
            status = reply.get(timeout=_reply_timeout(message, sys.platform))
        except Empty:
            status = "fault"
        if status in {"fault", "closed", "unreadable", "saved"}:
            # An explicit closed frame is an ordinary window close, not a launch failure.
            if status == "fault":
                self.failed = True
            self.close()
        return status

    def control(self, action):
        if action == "close":
            self.close()
            return "closed"
        if action == "forget":
            self.close()
            self.vault.forget()
            return "closed"
        if action == "status":
            return self._exchange({"op":"status"}) if not self.failed else "fault"
        if action in ("save", "chat"):
            result = self._exchange({"op":action})
            if action == "chat":
                if result.startswith("chat:"):
                    return result
                raise ValueError("Откройте нужный чат с пустой строкой ввода в окне MAX.")
            if result == "unsaved":
                raise ValueError("Сеанс не сохранён. Проверьте доступ к защищённому хранилищу. Окно MAX остаётся открытым.")
            if result != "saved":
                raise ValueError("Вход не распознан. Завершите вход в MAX, откройте любой чат и нажмите «Сохранить данные входа».")
            return "closed"
        if action != "login":
            raise ValueError("Неизвестная команда MAX.")
        if self.proc:
            return self.control("status")
        return self._start("login")

    def _start(self, mode):
        if self.failed:
            raise ValueError("MAX Sender не удалось запустить. Повтор после сбоя заблокирован.")
        root = self.vault.root
        if sys.platform == "darwin":
            from project_tracker.infrastructure.macos_max import mac_environment
            env = mac_environment(root, mode)
            args, cwd = helper_command()
            flags = 0
        else:
            from project_tracker.infrastructure.windows_profiles import windows_profile
            if sys.platform != "win32" or root != windows_profile(root.name):
                raise ValueError("Для входа нужен локальный профиль Project Tracker в Windows.")
            self.vault.exists()  # Validate the fixed profile and reject links before launch.
            args, cwd = helper_command()
            env = {k:v for k,v in os.environ.items() if k.upper() in {
                "SYSTEMROOT","WINDIR","TEMP","TMP","LOCALAPPDATA","APPDATA","PROGRAMFILES",
                "PROGRAMFILES(X86)","PROGRAMW6432","PROGRAMDATA","USERPROFILE","PROCESSOR_ARCHITECTURE",
                "NUMBER_OF_PROCESSORS","COMSPEC","OS","HOMEDRIVE","HOMEPATH"}}
            env.update(PATH=str(Path(os.environ["SystemRoot"]) / "System32"), PYINSTALLER_RESET_ENVIRONMENT="1",
                       PT_MAX_MODE=mode, PT_MAX_PROFILE=root.name)
            flags = subprocess.CREATE_NO_WINDOW
        try:
            self.proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, creationflags=flags)
            result = self._exchange()
        except OSError:
            result = "fault"
        if result in {"unreadable", "vault_locked", "browser_missing"}:
            self.close()
            raise Unavailable(result)
        if result != "opened":
            self.failed = True
            self.close()
            if result == "guard_failed":
                raise RuntimeError("Не пройдена проверка безопасных параметров браузера MAX.")
            raise ValueError("MAX Sender не открыл окно. После ошибки запуска повторная попытка заблокирована.")
        return result

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()  # EOF requests graceful browser cleanup on the owning thread.
            except OSError:
                pass
            self.proc = None

    def inspect(self, chat):
        self.inspection = None
        if self.proc or not self.vault.exists() or not valid_chat_id(chat) or len(chat)>255:
            raise ValueError("Закройте окно входа, проверьте сохранённый сеанс и ID чата.")
        try:
            self._start("inspect")
            result = self._exchange(dict(op="inspect", chat_id=chat))
            return result if result in REFUSALS | {"editor_found"} else "start_failed"
        except RuntimeError:
            return "guard_failed"
        finally:
            self.close()

    def submit(self, chat, text, *, authorize=None):
        check = authorize or self.manual_guard
        if check is None or self.proc is not None:
            return "refused"
        try:
            self._start("delivery")
        except RuntimeError:
            return "guard_failed"
        except Unavailable as error:
            return error.code
        except (ValueError, OSError):
            return "start_failed"
        try:
            result = self._exchange(dict(op="send", chat_id=chat, text=text, authorize=True), authorize=check)
            return result if result in OUTCOMES else "unknown"
        finally:
            self.close()


def _pause(c, now, settings):
    if db.meta(c, "delivery_paused", False):
        return "Отправка приостановлена. Откройте «Настройки → MAX Sender» и нажмите «Возобновить отправку»."
    local = _local(now, settings).strftime("%H:%M")
    start, end = settings.get("quiet_start", "22:00"), settings.get("quiet_end", "08:00")
    quiet = start <= local < end if start <= end else local >= start or local < end
    if quiet:
        return f"Сейчас тихие часы. Повторите проверку после {end} по времени профиля."


def check_limit(c, now):
    since = (now.astimezone(UTC) - timedelta(minutes=1)).isoformat()
    count = c.exec_driver_sql(
        """SELECT COUNT(*) FROM audit WHERE reason IN ('max_reserved','max_input')
           AND julianday(stamp)>julianday(?) GROUP BY reason ORDER BY COUNT(*) DESC LIMIT 1""",
        (since,)).scalar() or 0
    if count >= PER_MINUTE:
        raise ValueError("Достигнут лимит сообщений MAX за минуту.")


def authorize_input(c, now, reservation):
    # A slow browser may push actual input into the next minute. Count that
    # boundary separately, so a series of slow starts cannot bunch submissions.
    since = (now.astimezone(UTC) - timedelta(minutes=1)).isoformat()
    count = c.exec_driver_sql(
        "SELECT COUNT(*) FROM audit WHERE reason='max_input' AND julianday(stamp)>julianday(?)",
        (since,)).scalar()
    if count >= PER_MINUTE:
        return False
    db.audit(c, now, reservation, "max_sender", "max_input", {})
    return True


def _review(c, clock, task_id, vault, *, pending=None):
    from project_tracker.application import view
    state = view.read(c, clock)
    job = next((v for v in state["tasks"] if v["id"] == task_id and v["active"]), None)
    if (not job or not job.get("finish")
            or not visible(job, {p["id"]:p for p in state["projects"]}, {s["id"]:s for s in state["stages"]})):
        raise ValueError("Выберите активную задачу со сроком.")
    contact = next((v for v in state["contacts"] if v["id"] == job.get("dri")), {})
    project = next((v for v in state["projects"] if v["id"] == job.get("project_id")), {})
    chat = contact.get("chat_id")
    due = ".".join(reversed(job["finish"].split("-")))
    text = f"Задача «{job['title']}». Срок {due}."
    issues = []
    if not contact or not contact.get("active"):
        issues.append(dict(table="tasks", id=task_id, reason="Назначьте действующего ответственного."))
    else:
        missing = []
        if not chat:
            missing.append("Укажите и подтвердите ID чата MAX.")
        elif not valid_chat_id(chat) or len(chat) > 255:
            missing.append("Нужен числовой ID из адреса чата MAX без пробелов и ведущих нулей.")
        elif sum(row.get("chat_id") == chat for row in state["contacts"]) != 1:
            missing.append("Этот чат указан у нескольких контактов. Проверьте адресата.")
        elif not contact.get("confirmed"):
            missing.append("Проверьте получателя и подтвердите ID чата MAX в карточке.")
        if not contact.get("notify"):
            missing.append("Разрешите уведомления для этого контакта.")
        elif "due" not in contact.get("notify_types", ["due"]):
            missing.append("Включите «Близкий срок» в карточке контакта.")
        if missing:
            issues.append(dict(table="contacts", id=contact["id"], reason=" ".join(missing)))
    if not job.get("notify"):
        issues.append(dict(table="tasks", id=task_id, reason="Включите уведомления в задаче."))
    if project and not project.get("notify"):
        issues.append(dict(table="projects", id=project["id"], reason="Включите уведомления в проекте."))
    draft = dict(recipient=contact.get("name") or "Не назначен", text=text, issues=issues)
    if issues:
        return draft, None, state["settings"]
    parts = MaxTransport(MaxConfig(frozenset({chat}))).preview(chat, text).parts
    if len(parts) != 1:
        raise ValueError("Доступна одна часть текста.")
    key = db.digest(["max-personal", task_id, chat, parts[0]])
    last = c.exec_driver_sql("SELECT reason FROM audit WHERE subject=? AND correlation=? ORDER BY id DESC LIMIT 1",
                              ("tasks/" + task_id, key)).scalar()
    if pending == key and last == "max_reserved":
        last = None
    if last and last not in {"max_" + reason for reason in REFUSALS}:
        raise ValueError("Попытка уже зарегистрирована. Сверьте результат в MAX. Повтора не будет.")
    info = vault._check()
    identity = [info.st_ino, info.st_size, info.st_mtime_ns] if info else None
    token = db.digest([key, state["version"], contact["name"], state["today"], identity])
    return dict(draft, chat=chat, text=parts[0], token=token), key, state["settings"]


def personal(bridge, dto):
    session = bridge.max_session
    if dto["op"] == "max_session":
        action = dto["action"]
        result = session.control(action)
        if action == "chat":
            return {"chat": result[5:]}
        return {"status": result, "saved": session.vault.exists()}
    key = dto["id"]
    if not isinstance(key, str) or not key or len(key) > 128:
        raise ValueError("Выберите задачу.")
    if dto["op"] == "max_inspect":
        with bridge.store.uow(read=True) as c:
            contact = next((r for r in db.rows(c, "contacts") if r["id"] == key), None)
        if not contact or not contact.get("active") or not contact.get("confirmed") or not contact.get("chat_id"):
            raise ValueError("Выберите контакт и подтвердите ID чата MAX.")
        return {"status": session.inspect(contact["chat_id"])}
    if dto["op"] == "max_review":
        with bridge.store.uow(read=True) as c:
            draft, _, settings = _review(c, bridge.clock, key, session.vault)
            pause = _pause(c, bridge.clock.now(), settings)
            if pause:
                draft.pop("token", None)
                draft["pause"] = pause
            return draft
    if session.control("status") != "closed" or not session.vault.exists():
        raise ValueError("В настройках MAX завершите вход и нажмите «Сохранить данные входа».")
    with bridge.store.uow() as c:
        data, reservation, settings = _review(c, bridge.clock, key, session.vault)
        if not reservation or dto["token"] != data["token"] or dto["chat"] != data["chat"]:
            raise ValueError("Получатель, сеанс или текст изменились. Проверьте заново.")
        now = bridge.clock.now()
        if pause := _pause(c, now, settings):
            raise ValueError(pause)
        check_limit(c, now)
        db.audit(c, now, reservation, "tasks/" + key, "max_reserved", {})
    def still_valid():
        if bridge.closed or bridge.max_auto.closing.is_set():
            return False
        with bridge.store.uow() as c:
            current, match, settings = _review(c, bridge.clock, key, session.vault, pending=reservation)
            return (match == reservation and current == data
                    and not _pause(c, bridge.clock.now(), settings)
                    and authorize_input(c, bridge.clock.now(), reservation))

    session.manual_guard = still_valid
    try:
        outcome = session.submit(data["chat"], data["text"])
    finally:
        session.manual_guard = None
    with bridge.store.uow() as c:
        db.audit(c, bridge.clock.now(), reservation, "tasks/" + key, "max_" + outcome, {})
    return {"status": outcome}

"""macOS source smoke. Only called in a fresh workspace by scripts/macos.py."""
from contextlib import closing
from datetime import datetime, UTC
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time


def keychain(profile):
    """Explicit, independent Keychain check. No browser, sockets or MAX account."""
    from project_tracker.infrastructure.macos_vault import MaxVault
    profile.mkdir(mode=0o700)
    vault = MaxVault(profile)
    # A randomized temporary directory owns its own Keychain account. Refuse to
    # delete or replace anything if a record already exists under that account.
    if vault.exists() or vault._keys.read() is not None:
        raise RuntimeError("Expected a fresh synthetic account")
    fixture = dict(cookies=[], origins=[dict(origin="https://web.max.ru",
                   localStorage=[dict(name="offline-check", value="only-in-memory-" + "x" * 65000)])])
    try:
        vault.save(fixture)
        assert vault.load() == fixture and b"only-in-memory" not in vault.file.read_bytes()
        code = """
import sys
sys.path.insert(0,sys.argv[1])
from project_tracker.infrastructure.macos_vault import MaxVault
record = MaxVault(sys.argv[2], interactive=False).load()
assert len(record['origins'][0]['localStorage'][0]['value']) > 65000
"""
        source = Path(__file__).resolve().parents[1] / "src"
        subprocess.run([sys.executable, "-I", "-B", "-c", code, source, profile],
                       check=True, timeout=25, stdin=subprocess.DEVNULL)
        original = vault.file.read_bytes()
        vault.save(fixture)
        assert original != vault.file.read_bytes()
        vault.file.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        try:
            vault.load()
        except ValueError:
            pass
        else:
            raise RuntimeError("Altered state accepted")
    finally:
        vault.forget()
    assert not vault.exists() and vault._keys.read() is None
    print("Synthetic Keychain save, fresh non-interactive process, authenticated state, removal")
    calendar_check(profile / "Календарь")


def calendar_check(profile):
    """Use a disposable local DAV peer. Real Keychain, storage, desktop commands and worker."""
    import secrets
    from unittest.mock import patch
    from project_tracker.desktop.main import compose
    from project_tracker.domain.calendar import FixedClock
    from project_tracker.infrastructure import yandex_calendar as yc
    from project_tracker.infrastructure.db import Store
    from project_tracker.infrastructure.macos_yandex import CalendarKeys

    folder = "/calendars/offline/selected/"
    cred = secrets.token_urlsafe(24)
    month = "2026-12"
    profile.mkdir(mode=0o700)
    account, link = yc.YandexCalendar(profile)._files()
    assert account.suffix == ".sealed" and not account.exists() and not link.exists()
    assert all(CalendarKeys(p).read() is None for p in (account, link))

    class LocalDAV:
        record = None
        puts = 0

        def discover(self):
            return [dict(name="Сроки", path=folder)]

        def tracked(self, home, paths):
            assert home == folder and len(paths) == 1
            if self.record:
                assert self.record["path"] == paths[0]
                return [self.record.copy()]
            return []

        def put(self, home, path, raw, etag):
            assert self.puts == 0 and home == folder and etag is None
            self.record = dict(path=path, raw=raw, etag='"one"')
            self.puts += 1

    peer = LocalDAV()

    def connect(login, password):
        assert login == "calendar@example.invalid" and password == cred
        return peer

    def request(op, **fields):
        result = bridge.request(dict(op=op, **fields))
        assert not result.get("error"), op
        return result

    def settled():
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = request("yandex", action="status", month=month)
            assert not status["syncError"] and not status["conflicts"]
            if status["auto"] and status["lastSync"] and not status["running"]:
                return
            time.sleep(0.1)
        raise TimeoutError("Yandex background check")

    try:
        clock = FixedClock(datetime(2026, 12, 29, 9, tzinfo=UTC))
        with patch.object(yc, "Dav", connect), closing(Store(profile / "data/tracker.sqlite")) as store:
            with closing(compose(store, clock)) as bridge:
                status = request("yandex", action="status", month=month)
                assert status["supported"] and not status["connected"]
                assert "error" in bridge.request(dict(op="google", action="status", month=month))
                action = dict(kind="save", table="tasks", version=request("read")["version"],
                              data=dict(title="Согласование", due_date="2026-12-29"))
                draft = request("preview", action=action)
                request("confirm", action=action, token=draft["token"])
                pick = request("yandex_discover", login="calendar@example.invalid", password=cred)
                assert cred not in str(pick)
                request("yandex_connect_auto", id=pick["choices"][0]["id"], month=month)
                settled()
                assert peer.puts == 1 and b"20261229" in peer.record["raw"]
                files = list(profile.glob("*.sealed"))
                assert len(files) == 3 and all(cred.encode() not in p.read_bytes() for p in files)
                if sys.platform == "darwin":
                    assert all(not p.stat().st_mode & 0o077 for p in files)
            peer.record.update(etag='"two"', raw=peer.record["raw"].replace(
                b"20261230", b"20270102").replace(b"20261229", b"20270101"))
            with closing(compose(store, clock)) as bridge:
                settled()
                assert peer.puts == 1 and request("read")["tasks"][0]["due_date"] == "2027-01-01"
                request("yandex", action="disable_auto", month=month)
                raw = account.read_bytes()
                account.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
                assert request("yandex", action="status", month=month)["unreadable"]
                assert not request("yandex", action="disconnect", month=month)["connected"]
                assert not account.exists() and CalendarKeys(account).read() is None
                assert link.exists() and CalendarKeys(link).read() is not None
    finally:
        for path in (account, link):
            key = CalendarKeys(path, interactive=True)
            if key.read() is not None:
                key.remove()
            assert key.read() is None
    print("Yandex local DAV fixture: real Keychain, auto push, restart, cross-month pull, tamper rejection, disconnect and cleanup")


def max_preview(request, project):
    """Check the same deadline preview as the settings page, without a login or consent."""
    from project_tracker.desktop.max_startup import DEFAULT

    def save(table, **data):
        action = dict(kind="save", table=table, version=request("read")["version"], data=data)
        draft = request("preview", action=action)
        return request("confirm", action=action, token=draft["token"])["id"]

    save("settings", zone="UTC", daily_overdue=True, backup_enabled=False)
    contact = save("contacts", name="Тест", chat_id="0", confirmed=True, notify=True,
                   notify_types=["due", "overdue"])
    save("projects", id=project, notify=True)
    task = next(t for t in request("read")["tasks"] if t["title"] == "Сверка")
    save("tasks", id=task["id"], dri=contact, notify=True)
    config = dict(DEFAULT, recipients=[contact], reminders=True, today=True, overdue=True)
    status = request("max_auto_status")
    assert not (status["work"] or status["saved"] or status["consent"] or status["running"])
    preview = request("max_auto_preview", config=config)
    assert not preview["allowed"]
    part, = preview["parts"]
    assert part["chat"] == "0" and part["text"].count("Сверка") == 1
    assert "Срок сегодня" in part["text"] and not request("max_auto_status")["history"]


def reports_and_recovery(request, profile):
    """Check actual files and recovery via the desktop DTOs in the temporary profile."""
    from zipfile import ZipFile

    current = request("read")
    report = request("report", filters={})
    for extension in ("xlsx", "pdf"):
        exported = request("export", filters={}, format=extension, fingerprint=report["fingerprint"])
        path = Path(exported["path"])
        assert path.resolve(strict=True).parent == profile / "exports"
        assert path.suffix == "." + extension and path.stat().st_size > 1000
        if extension == "xlsx":
            with ZipFile(path) as book:
                assert book.testzip() is None and "xl/workbook.xml" in book.namelist()
        else:
            raw = path.read_bytes()
            assert raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF")
        print("Native report", extension, path.stat().st_size, flush=True)

    backup = request("backup")
    action = dict(kind="save", table="notes", version=current["version"],
                  data={"text": "Проверка восстановления"})
    draft = request("preview", action=action)
    request("confirm", action=action, token=draft["token"])
    modified = request("read")
    assert len(modified["notes"]) == len(current["notes"]) + 1
    request("restore", name=backup["name"], sha256=backup["sha256"], version=modified["version"])
    restored = request("read")
    assert restored["notes"] == current["notes"] and restored["tasks"] == current["tasks"]
    assert restored["version"] > modified["version"] and restored["max_auto"]["paused"]
    print("Manual backup, changed data, restore, tasks and MAX pause verified", flush=True)


def smoke(source, profile):
    attempts = []

    def offline(event, args):
        if event.startswith("socket."):
            attempts.append(event)
            raise PermissionError("Unexpected socket access")

    sys.addaudithook(offline)
    from macos_runtime import activate
    activate(source)
    import webview
    from project_tracker.desktop.main import launch
    from project_tracker.domain.calendar import FixedClock

    completed = []
    title = "Проект «Проверка»"
    clock = FixedClock(datetime(2026, 12, 30, 9, tzinfo=UTC))

    def test(window):
        def wait(expression):
            end = time.monotonic() + 12
            while time.monotonic() < end:
                answer = window.run_js(expression)
                if answer:
                    return answer
                time.sleep(0.1)
            raise TimeoutError("WKWebView did not respond to the expected local operation")

        def request(op, **fields):
            dto = json.dumps(dict(op=op, **fields))
            window.run_js("window.macResult=null;window.pywebview.api.request(" + dto + ")"
                          ".then(value => window.macResult = JSON.stringify(value));true")
            result = json.loads(wait("window.macResult"))
            assert not result.get("error"), (op, fields.get("format"), result.get("error"))
            return result

        wait("!!document.querySelector('main')")
        assert window.run_js("location.href") == "about:blank"
        assert window.run_js("Object.keys(window.pywebview.api).join()") == "request"
        assert window.run_js("document.querySelector('meta[http-equiv]').content.includes(\"connect-src 'none'\")")
        calendar = request("yandex", action="status", month="2026-12")
        assert calendar["supported"] and not calendar["connected"] and not calendar["auto"]
        assert not list(profile.glob("*.sealed")) and not list(profile.glob("*.dpapi"))
        window.run_js("""document.querySelector('nav button[aria-label="Настройки"]').click();true""")
        wait("!!document.querySelector('.service-tabs button')")
        assert window.run_js("""![...document.querySelectorAll('.service-tabs button')]
            .some(b => b.textContent.includes('Google'))""")
        window.run_js("""[...document.querySelectorAll('.service-tabs button')]
            .find(b => b.textContent.trim() === 'Яндекс Календарь').click();true""")
        wait("""!!document.querySelector('#yandex-settings input[type="password"]')""")
        assert window.run_js("""[...document.querySelectorAll('#yandex-settings input')]
            .filter(e => e.type !== 'checkbox').every(e => !e.value)""")
        window.run_js("""document.querySelector('nav button[aria-label="Главная"]').click();true""")
        wait("!document.querySelector('#yandex-settings')")
        print("Yandex settings in WKWebView: supported, disconnected, blank login fields, Google Calendar absent")
        state = request("read")
        assert Path(state["profile"]).resolve() == profile and state["version"] == 0
        action = dict(kind="wizard", version=0, baseline=True, project={"title": title, "zone": "UTC"},
                      stages=[dict(key="1", title="Подготовка")],
                      tasks=[dict(key="a", stage="1", title="Сверка", anchor="2026-12-30",
                                  duration=1, incoming=[]),
                             dict(key="b", stage="1", title="Проверка", anchor="2026-12-31",
                                  duration=1, incoming=[dict(pred="a", lag=0)])])
        preview = request("preview", action=action)
        assert not request("read")["projects"]
        pid = request("confirm", action=action, token=preview["token"])["id"]
        state = request("read")
        assert state["projects"][0]["title"] == title and len(state["tasks"]) == 2
        assert state["plans"][pid]["current"]["finish"] == "2026-12-31"
        window.run_js("window.dispatchEvent(new Event('trackerchange')); true")
        wait("!!document.querySelector('.project-line')")
        window.run_js("document.querySelector('.project-line').click();true")
        wait("!!document.querySelector('.views')")
        window.run_js("[...document.querySelectorAll('.views button')]"
                      ".find(e => e.textContent.trim() === 'Гант').click();true")
        wait("document.querySelectorAll('.gantt-bar').length===2")
        assert window.run_js("document.querySelectorAll('path.gantt-link').length===1")
        assert not window.run_js("performance.getEntriesByType('resource').length")
        assert not state["max_auto"]["enabled"] and "mock_enabled" not in state["settings"]
        window.run_js("window.dispatchEvent(new KeyboardEvent('keydown',"
                      "{key:'k',code:'KeyK',metaKey:true,cancelable:true}));true")
        wait("document.activeElement === document.querySelector('.search input')")
        print("WKWebView Command-K keyboard event focused search", flush=True)
        max_preview(request, pid)
        reports_and_recovery(request, profile)
        completed.append(pid)

    assert not profile.exists()
    launch(profile, test=test, clock=clock)
    assert webview.guilib.renderer == "wkwebview" and len(completed) == 1
    assert not attempts, attempts
    uri = (profile / "data/tracker.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT id FROM projects").fetchall() == [(completed[0],)]
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 2
    print("Source WKWebView local bridge, CSP, Cyrillic profile, Gantt, MAX preview, persistence, no Python sockets")

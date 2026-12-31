"""Run the packaged app under a disposable HOME on a hosted Apple Silicon runner."""
from contextlib import closing
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time


def snapshot(database):
    if not database.is_file():
        return None
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
            return None
        row = db.execute("SELECT value FROM meta WHERE key='max_auto/last'").fetchone()
        if not row:
            return None
        result = json.loads(row[0])
        assert result["processed"] == result["submitted"] == result["unknown"] == 0
        assert result["reasons"] == ["Автоотправка была выключена при запуске."]
        for table in ("projects", "tasks", "notes", "stages", "edges", "legacy", "plans", "forecasts", "outbox"):
            assert not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        contact, = db.execute("SELECT payload FROM contacts").fetchall()
        assert json.loads(contact[0]) == dict(active=True, chat_id="", id="me", name="Я")
        assert not db.execute("SELECT 1 FROM meta WHERE key='max_auto/config'").fetchone()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return result["time"]


def check(executable, home, previous):
    from AppKit import NSRunningApplication
    database = home / "Library/Application Support/ProjectTracker/data/tracker.sqlite"
    env = dict(HOME=str(home), TMPDIR=str(home / "tmp") + "/", LANG="en_US.UTF-8",
               PATH="/usr/bin:/bin:/usr/sbin:/sbin", PYINSTALLER_RESET_ENVIRONMENT="1")
    child = subprocess.Popen([str(executable)], cwd=home, env=env, stdin=subprocess.DEVNULL)
    deadline = time.monotonic() + 55
    try:
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError(f"Packaged app exited early ({child.returncode})")
            stamp = snapshot(database)
            if stamp and stamp != previous:
                # Written only after the first successful frontend read AND window load.
                profile = database.parent.parent
                assert not any(p.suffix in (".dpapi", ".sealed", ".ptbackup", ".session")
                               or p.name in ("google-client.json", "storage_state.json", "Cookies")
                               for p in profile.rglob("*"))
                print("Fresh packaged profile contains no login, calendar credentials or backups")
                print("Packaged WKWebView loaded, initial read, empty SQLite and MAX disabled", flush=True)
                return stamp
            time.sleep(0.4)
        raise TimeoutError(f"App did not complete initial read, database created = {database.exists()}")
    finally:
        if child.poll() is None:
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(child.pid)
            if not app or Path(app.executableURL().path()).resolve() != executable:
                raise RuntimeError("Could not verify our own test window")
            # Send the ordinary macOS Quit request only to the child just launched.
            if not app.terminate() or child.wait(timeout=20) != 0:
                raise RuntimeError("Packaged app did not quit normally")


def main():
    if not (__debug__ and sys.platform == "darwin" and platform.machine() == "arm64"
            and os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("PT_RUNNER_ENVIRONMENT") == "github-hosted"):
        raise RuntimeError("Requires an isolated hosted Apple Silicon runner")
    root = Path(__file__).resolve().parents[1]
    app = root / "dist/macos-arm64/ProjectTracker.app"
    executable = app / "Contents/MacOS/ProjectTracker"
    assert executable.resolve(strict=True) == executable
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    with tempfile.TemporaryDirectory(prefix="tracker-bundle-") as raw:
        home = Path(raw).resolve()
        (home / "tmp").mkdir()
        first = check(executable, home, None)
        check(executable, home, first)
    print("PASS: two independent packaged application launches and clean quits")


if __name__ == "__main__":
    main()

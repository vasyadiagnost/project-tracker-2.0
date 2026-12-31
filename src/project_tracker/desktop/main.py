import sys
from contextlib import closing
from pathlib import Path

from project_tracker.application.editing import Editor
from project_tracker.application.maintenance import Maintenance
from project_tracker.application.notifications import minute
from project_tracker.application.scheduler import Scheduler
from project_tracker.desktop.bridge import Bridge
from project_tracker.desktop.host import run
from project_tracker.desktop.instance import exclusive
from project_tracker.domain.calendar import Clock
from project_tracker.infrastructure.db import Store, profile


def compose(store, clock=None):
    clock = clock or Clock()
    def periodic():
        with store.uow() as c:
            changed = minute(c,clock.now())
        return maintenance.auto() or changed

    scheduler = Scheduler(Editor(store,clock),on_minute=periodic)
    maintenance = Maintenance(scheduler)
    return Bridge(scheduler, maintenance=maintenance)


def launch(root: Path, *, test=None, clock=None, hidden=False, title="Project Tracker 2.0"):
    with exclusive(root), closing(Store(root/"data"/"tracker.sqlite")) as store:
        bridge = compose(store, clock)
        startup = bridge.max_auto
        if test is None and not hidden and clock is None and root == profile() and root.resolve() == root:
            startup.arm()
        run(bridge.request, bridge.scheduler, test=test, hidden=hidden,
            on_ready=startup.ready, on_closing=startup.shutdown, on_close=bridge.close, title=title)


def main():
    try:
        launch(profile())
    except Exception as error:
        text = ("Не удалось открыть Project Tracker. Проверьте доступ к профилю и убедитесь, "
                "что приложение не запущено.")
        if sys.platform == "win32":
            text += " В Windows требуется WebView2 и обычный режим пользователя."
        if isinstance(error,RuntimeError):
            text = str(error)
        if sys.platform=="win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,text,"Project Tracker",16)
        else:
            print(text, type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()

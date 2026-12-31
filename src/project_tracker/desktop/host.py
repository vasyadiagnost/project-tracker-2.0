"""One local document and one exposed DTO method. Backend hooks target pywebview 6.2.1."""

import json
import os
import re
import sys
import tempfile
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Lock, Thread

import webview
from webview.util import js_bridge_call

from .bundle import document


def _dispatch(window, name, args, value_id):
    # pywebview accepts nested Python attributes and interpolates callback IDs
    # into JavaScript. Only allow the one exposed function and numeric IDs.
    if (name == "request" and isinstance(value_id, str)
            and re.fullmatch(r"[0-9]{1,24}(?:e-[0-9]{1,3})?", value_id)
            and isinstance(args, list) and len(args) == 1 and isinstance(args[0], dict)):
        js_bridge_call(window, name, args, value_id)


def _require_edge():
    import winreg

    if any(name in os.environ for name in ("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", "WEBVIEW2_USER_DATA_FOLDER")):
        raise RuntimeError("Удалите переопределения параметров WebView2 для этого процесса.")
    client = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, client, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as key:
                if int(winreg.QueryValueEx(key, "pv")[0].split(".")[0]) >= 86:
                    return
        except (OSError, ValueError):
            continue
    raise RuntimeError("Для запуска требуется Microsoft Edge WebView2 Runtime.")


@contextmanager
def _windows(window, submit, scheduler, errors):
    _require_edge()
    from webview.platforms import winforms
    if winforms.renderer != "edgechromium":
        raise RuntimeError("Недоступен WebView2. Другие браузеры отключены.")
    from webview.platforms import edgechromium
    from Microsoft.Win32 import PowerModes, SystemEvents

    original = edgechromium.EdgeChrome

    class LocalEdge(original):
        _initial = True
        _loaded = False

        def on_navigation_start(self, sender, args):
            expected = "data:text/html;charset=utf-8;base64," + b64encode(self.html.encode()).decode()
            args.Cancel = not (self._initial and not args.IsUserInitiated and str(args.Uri) == expected)
            self._initial = False

        def on_navigation_completed(self, sender, args):
            if not self._loaded and args.IsSuccess and str(sender.Source) == "about:blank":
                self._loaded = True
                super().on_navigation_completed(sender, args)

        def on_new_window_request(self, sender, args):
            args.Handled = True

        def on_web_resource_request(self, sender, args):
            # The entire UI is in NavigateToString. No subresource needs a network request.
            args.Response = sender.Environment.CreateWebResourceResponse(None, 403, "Forbidden", "")

        def on_script_notify(self, sender, args):
            if not self._loaded or str(args.Source) != "about:blank":
                return
            try:
                message = args.get_WebMessageAsJson()
                if len(message) > 4_000_000:
                    return
                name, params, value_id = json.loads(message)
                _dispatch(self.pywebview_window, name, json.loads(params), value_id)
            except (TypeError, ValueError, RecursionError):
                return

        def on_webview_ready(self, sender, args):
            if not args.IsSuccess:
                errors.append(RuntimeError("Не удалось запустить WebView2 без повышенных прав."))
                self.form.Close()
                return
            super().on_webview_ready(sender, args)
            sender.CoreWebView2.Settings.AreDefaultScriptDialogsEnabled = False

    def activated(*_):
        submit(scheduler.foreground)

    def power(_, args):
        if args.Mode == PowerModes.Resume:
            submit(scheduler.wake)

    def before_show():
        window.native.Activated += activated

    window.events.before_show += before_show
    SystemEvents.PowerModeChanged += power
    edgechromium.EdgeChrome = LocalEdge
    try:
        yield "edgechromium"
    finally:
        edgechromium.EdgeChrome = original
        SystemEvents.PowerModeChanged -= power


@contextmanager
def _mac(window, submit, scheduler, errors):
    if not getattr(webview, "_tracker_cocoa_hardened", False):
        raise RuntimeError("Для macOS используйте проверенную сборку WKWebView.")
    from webview.platforms import cocoa

    browser = cocoa.BrowserView
    delegate, host, bridge = browser.BrowserDelegate, browser.WindowDelegate, cocoa.js_bridge_call

    class TrackerNavigation(delegate):
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, handler):
            url = str(action.request().URL().absoluteString())
            initial = not getattr(self, "_started", False) and url in ("", "about:blank")
            self._started = True
            handler(1 if initial else 0)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
                self, view, config, action, features):
            return None

    class TrackerWindow(host):
        def windowDidBecomeKey_(self, notification):
            host.windowDidBecomeKey_(self, notification)
            submit(scheduler.foreground)

    browser.BrowserDelegate, browser.WindowDelegate = TrackerNavigation, TrackerWindow
    cocoa.js_bridge_call = _dispatch
    try:
        yield "cocoa"
    finally:
        browser.BrowserDelegate, browser.WindowDelegate = delegate, host
        cocoa.js_bridge_call = bridge


def _local_scripts(files):
    """pywebview 6.2.1 normally reserves slot 0 for an unused MSHTML polyfill."""
    order = ("api.js", "state.js", "customize.js", "dom_json.js", "finish.js")
    selected = {}
    base = Path(webview.util.get_js_dir()).resolve()
    for path in files:
        file = Path(path)
        key = file.name
        if key == "polyfill.js":
            continue
        if (key not in order or key in selected or file.is_symlink()
                or not file.resolve().is_relative_to(base)):
            raise ValueError("Неизвестный модуль окна")
        selected[key] = path
    if set(selected) != set(order):
        raise ValueError("Неполный комплект модулей окна")
    return [selected[key] for key in order]


@contextmanager
def _ordered_scripts():
    original = webview.util.sort_js_files
    webview.util.sort_js_files = _local_scripts
    try:
        yield
    finally:
        webview.util.sort_js_files = original


def _expose(window, callback):
    def request(dto):
        try:
            return callback(dto)
        except Exception:
            # Never return a Python traceback, paths or private DTO contents to the webview.
            return {"error": "Не удалось выполнить команду."}
    window.expose(request)


class _StartupGate:
    """A loaded WebView alone does not mean the JS bridge was installed."""
    def __init__(self, request, ready, closed):
        self.request, self.ready, self.closed = request, ready, closed
        self.lock = Lock()
        self.loaded = self.read = self.finished = False

    def _signal(self, *, loaded=False, read=False, failed=False):
        with self.lock:
            if self.finished:
                return
            if failed or self.closed.is_set():
                self.finished = True
                return
            self.loaded |= loaded
            self.read |= read
            if not (self.loaded and self.read):
                return
            self.finished = True
        if not self.closed.is_set():
            self.ready()

    def document_loaded(self):
        self._signal(loaded=True)

    def __call__(self, dto):
        if dto != {"op": "read"} or self.finished:
            return self.request(dto)
        try:
            result = self.request(dto)
        except Exception:
            self._signal(failed=True)
            raise
        valid = isinstance(result, dict) and "error" not in result and "version" in result
        self._signal(read=valid, failed=not valid)
        return result


def run(request, scheduler, *, test=None, hidden=False, on_close=None,
        on_ready=None, on_closing=None, title="Project Tracker 2.0"):
    """Run on the main thread. The optional native QA callback receives the loaded window."""
    backend = {"win32": _windows, "darwin": _mac}.get(sys.platform)
    if backend is None:
        raise RuntimeError("Поддерживаются Windows и macOS.")
    for key in ("ALLOW_DOWNLOADS", "ALLOW_FILE_URLS", "OPEN_EXTERNAL_LINKS_IN_BROWSER",
                "OPEN_DEVTOOLS_IN_DEBUG", "SHOW_DEFAULT_MENUS", "IGNORE_SSL_ERRORS"):
        webview.settings[key] = False
    webview.settings["REMOTE_DEBUGGING_PORT"] = None
    window = webview.create_window(title, html=document(), hidden=hidden,
                                   width=1320, height=850, min_size=(840, 560), text_select=True)
    closed, changed, errors = Event(), Event(), []
    if on_ready:
        gate = _StartupGate(request, lambda: on_ready(initial_ok), closed)
        window.events.loaded += gate.document_loaded
        _expose(window, gate)
    else:
        _expose(window, request)
    previous = scheduler.on_change

    def notify():
        if previous:
            previous()
        if window.events.loaded.is_set() and not closed.is_set():
            changed.set()

    def render():
        # A stopped renderer must never stall the scheduler or hold its transaction.
        while changed.wait():
            changed.clear()
            if closed.is_set():
                return
            window.run_js("window.dispatchEvent(new Event('trackerchange'))")

    def check():
        try:
            if not window.events.loaded.wait(15):
                raise TimeoutError("Не загрузилось окно.")
            test(window)
        except BaseException as error:
            errors.append(error)
        finally:
            window.destroy()

    window.events.closing += closed.set
    if on_closing:
        window.events.closing += on_closing
    with tempfile.TemporaryDirectory(prefix="tracker-web-") as folder, ThreadPoolExecutor(1) as events:
        def submit(callback):
            if not closed.is_set():
                events.submit(callback)

        window.events.restored += lambda: submit(scheduler.foreground)
        with _ordered_scripts(), backend(window, submit, scheduler, errors) as gui:
            scheduler.on_change = notify
            try:
                initial_ok = scheduler.start()
                Thread(target=render, name="TrackerDisplay", daemon=True).start()
                webview.start(check if test else None, gui=gui, debug=False, http_server=False,
                              private_mode=True, storage_path=str(Path(folder) / "web"))
            finally:
                closed.set()
                changed.set()
                if on_close:
                    on_close()
                scheduler.stop()
                scheduler.on_change = previous
    if errors:
        raise errors[0]

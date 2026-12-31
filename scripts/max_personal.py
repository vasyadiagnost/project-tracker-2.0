"""Isolated MAX personal-account helper. Windows or macOS, UTF-8 NDJSON over private pipes.

Text-only adaptation of MAX Sender 1.0.0 max_sender/{_ui,sender,session}.py.
Copyright (c) 2026 vasyadiagnost, MIT. See docs/licenses/MAX-Sender-1.0.0.txt.
Only login is visible. Inspection and delivery use separate one-shot headless contexts.
The parent owns recipient opt-in, rate limits and durable attempt reservations.
"""
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

if __name__ == "__main__" and not getattr(sys, "frozen", False):
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "tests"), str(root / "src"), str(root / "src/project_tracker/infrastructure")]
from chromium_guard import protect


HOME = "https://web.max.ru/"
CHAT = re.compile(r"0|-?[1-9][0-9]*")
ADDRESS = re.compile(r"https://web\.max\.ru/(?:0|-?[1-9][0-9]*)/?")
MAX_LINE = 32 * 1024
CHAT_READY_TIMEOUT_SECONDS = 45
CHAT_SETTLE_MS = 2500
TEXT_SETTLE_MS = 2500
EDITOR = ("textarea, [contenteditable='true'], [contenteditable=''], "
          "[contenteditable='plaintext-only'], [role='textbox']")

# Playwright sends trusted input as in MAX Sender. Validate the same target
# again in the browser at event time. No text or details of the page leave it.
CHECK = r"""
(el, {op, route, selector, text}) => {
    const matches = () => location.href === route || location.href === route + '/';
    if (!matches() || !el.isConnected || !el.matches(selector)) return false;
    const visible = e => {
        const style = getComputedStyle(e);
        return !!e.getClientRects().length && style.visibility === 'visible'
            && style.display !== 'none' && style.opacity !== '0';
    };
    const active = e => visible(e) &&
        !e.closest('[hidden],[inert],[aria-hidden=true],[aria-disabled=true],:disabled');
    const composer = "[class*='composer' i],[data-testid*='composer' i]," +
        "[class*='chat-input' i],[class*='chatInput' i],[class*='messageInput' i]," +
        "[class*='message-input' i],[data-testid*='message-input' i]";
    const composerOf = e => e.closest("[class~='composer']") || e.parentElement?.closest(composer);
    // The editor need not be a descendant of a literal composer class.
    // Exclude the chat-list search field, login, filters and unrelated forms.
    function owner(e) {
        if (!active(e) || e.readOnly || e.getAttribute('aria-readonly') === 'true' ||
            !(e.isContentEditable || e.matches('textarea,input[type=text],input:not([type])')) ||
            e.closest('[role=search],[role=searchbox],[class*="search" i],[data-testid*="search" i]') ||
            e.matches('[autocomplete="one-time-code"],[autocomplete*="password"]')) return null;
        const label = ['placeholder','aria-label','data-placeholder','title']
            .map(k=>e.getAttribute(k)||'').join(' ');
        if (/поиск|найти|search|фильтр|телефон|password|пароль/i.test(label)) return null;
        const explicit = composerOf(e);
        if (explicit) return explicit;
        const wrapper = e.parentElement;
        if (!wrapper || wrapper === document.body) return null;
        // A single, identifiable MAX editor is safe even if MAX has changed
        // the surrounding CSS. Never fall back to an arbitrary visible input.
        const area = e.closest("div[class*='editor' i],[role='textbox'][aria-multiline=true]");
        if (/сообщени|написать|message/i.test(label) || area) return area && area !== e ? area : wrapper;
        const container = wrapper.closest("div[class*='input' i],footer");
        if (container && (e.isContentEditable || e.matches('textarea')) &&
            container.querySelector("input[type=file],button[aria-label*='Прикреп'],button[aria-label*='Attach'],"+
                "button[aria-label*='Загрузить файл'],[role=button][aria-label*='Прикреп'],"+
                "[data-placeholder*='сообщени'],[data-placeholder*='Сообщени']"))
            return container;
        return null;
    }
    const root = owner(el);
    if (!root) return false;
    if (op === 'candidate') return true;
    const focused = () => el === document.activeElement || el.contains(document.activeElement);
    const editable = el.isContentEditable;
    const expected = ['verify','action','send','enter'].includes(op) ? text : '';
    function valid() {
        if (!matches() || !el.isConnected || owner(el) !== root ||
            [...document.querySelectorAll(selector)].filter(e=>owner(e)).length !== 1 ||
            [...root.querySelectorAll("input[type=file]")].some(e => e.files && e.files.length) ||
            [...root.querySelectorAll("[class*='preview' i],[class~='reply'],[class~='forward'],[class~='editing']")].some(visible) ||
            [...document.querySelectorAll("[role=dialog],[aria-modal=true]")].some(visible)) return false;
        const value = editable ? el.innerText : el.value;
        const actual = editable && value === '\n' ? '' : value.replace(/\r\n/g, '\n');
        return actual === expected;
    }
    if (!valid()) return false;
    if (op === 'probe') return true;
    if (!focused()) return false;
    if (op === 'focus' || op === 'verify') return true;
    function guard(type, target, condition) {
        const intercept = event => {
            let allow = false;
            try { allow = valid() && target.contains(event.target) && condition(event); } catch {}
            if (!allow) {
                event.preventDefault();
                event.stopImmediatePropagation();
            }
        };
        window.addEventListener(type, intercept, {capture:true,once:true});
    }
    if (op === 'insert') {
        if (editable) {
            const selection = document.getSelection();
            if (!selection || !selection.isCollapsed || !el.contains(selection.anchorNode)) return false;
        }
        guard('beforeinput', el, e=>focused() && e.data === text);
        return true;
    }
    if (!['action','send','enter'].includes(op)) return false;
    const buttons = () => [...root.querySelectorAll(
        "button[aria-label*='Отправ'],button[aria-label*='Send']," +
        "[role=button][aria-label*='Отправ'],[role=button][aria-label*='Send']"
    )].filter(visible);
    const found = buttons();
    if (found.length === 0) {
        if (op === 'action') return 'absent';
        if (op !== 'enter') return false;
        guard('keydown', el, e=>e.key === 'Enter' && focused() && buttons().length === 0);
        return true;
    }
    const button = found[0];
    const enabled = () => active(button) &&
        /^(Отправить( сообщение)?|Send( message)?)(\s*\((Ctrl\+)?Enter\))?$/i.test((button.ariaLabel||'').trim());
    if (found.length !== 1 || composerOf(button) !== root) return false;
    if (!active(button)) return op === 'action' ? 'waiting' : false;
    if (!enabled()) return false;
    if (op === 'action') return 'button';
    if (op !== 'send') return false;
    guard('click', button, ()=>enabled() && buttons().length === 1 && composerOf(button) === root);
    return button;
}
"""


def _editors(page):
    candidates = page.locator(EDITOR).element_handles()
    try:
        route = page.url.rstrip("/")
        ready = [e for e in candidates if e.is_visible() and e.is_enabled()
                 and _check(page, e, route, "candidate")]
        if len(ready) == 1:
            candidates.remove(ready[0])
            return ready[0], None
        return None, "editor_ambiguous" if ready else "editor_missing"
    finally:
        for candidate in candidates:
            candidate.dispose()


def _editor(page):
    return _editors(page)[0]


def _inspect(page, editor, route, op, text=""):
    return (editor is not None and len(page.context.pages) == 1
            and page.url in (route, route + "/")
            and editor.evaluate(CHECK, dict(op=op, route=route, selector=EDITOR, text=text)))


def _check(page, editor, route, op, text=""):
    return _inspect(page, editor, route, op, text) is True


def _poll_page_condition(page, predicate, *, timeout_seconds, interval_ms=250):
    """MAX Sender _ui._poll_page_condition. Only poll observations, never actions."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        if page.is_closed():
            return False
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        page.wait_for_timeout(interval_ms)


def _text_action(page, editor, route, text):
    # A reactive editor can render its Send button after the input event.
    # Only use Enter if there was no button, never after any attempted click.
    action = None

    def available():
        nonlocal action
        action = _inspect(page, editor, route, "action", text)
        return action not in ("waiting", "absent")

    _poll_page_condition(page, available, timeout_seconds=1.5, interval_ms=100)
    if action == "button":
        if page.url not in (route, route + "/") or len(page.context.pages) != 1:
            return False
        handle = editor.evaluate_handle(CHECK, dict(op="send", route=route, selector=EDITOR, text=text))
        try:
            button = handle.as_element()
            if button is None or page.url not in (route, route + "/") or len(page.context.pages) != 1:
                return False
            button.click(timeout=7000)
            return True
        finally:
            handle.dispose()
    if action == "absent" and _check(page, editor, route, "verify", text):
        editor.click(timeout=5000)
        if _check(page, editor, route, "enter", text):
            page.keyboard.press("Enter")
            return True
    return False


def wait_for_text_confirmation(page, route):
    """As in MAX Sender, re-locate the editor after a possible re-render."""
    def confirmed():
        if page.url not in (route, route + "/") or len(page.context.pages) != 1:
            raise RuntimeError("chat changed")
        editor = _editor(page)
        if editor is None:
            return False
        try:
            return _check(page, editor, route, "probe")
        finally:
            editor.dispose()

    return _poll_page_condition(page, confirmed, timeout_seconds=CHAT_READY_TIMEOUT_SECONDS)


# Positive signals from the chat list or composer, never cookies or a URL alone.
LOGIN_VIEW = r"""() => {
    if (location.origin !== 'https://web.max.ru') return 'other';
    const visible = q => [...document.querySelectorAll(q)].some(el =>
        el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
        && !el.closest('[hidden],[aria-hidden=true]'));
    if (visible('input[type=tel],input[autocomplete=one-time-code],input[type=password],'
        + '[data-testid*="qr-code" i],[class~="qr-code"],[class~="qrCode"]')) return 'challenge';
    if (visible('[class~="composer"],[class~="chat-list"],[class~="chatList"],'
        + '[data-testid="chat-list"],[data-testid="chats-list"],[class*="chatList_"],'
        + '[class*="chat-list_"],[aria-label="Список чатов"],[aria-label="Чаты"]')) return 'signed';
    const chats = [...document.querySelectorAll('a[href]')].some(a =>
        a.getClientRects().length && a.origin === location.origin && /^\/-?\d+\/?$/.test(a.pathname));
    const list = visible('[class~="chat-item"],[class~="chatItem"],[data-testid="chat-item"],'
        + '[class~="chats"],[aria-label="Новый чат"],[aria-label="Создать чат"],[title="Создать чат"]');
    if ((chats || list) && visible('input[type=search],input[placeholder*="Поиск"],[role=searchbox]')) return 'signed';
    return 'login';
}"""


def status(page):
    editor = None
    try:
        # Reading page.url alone may miss navigation events while blocked on stdin.
        if page.is_closed():
            return "closed"
        auth = page.evaluate(LOGIN_VIEW)
        if auth in ("other", "challenge") or len(page.context.pages) != 1 or not page.url.startswith(HOME):
            return "login"
        if not ADDRESS.fullmatch(page.url):
            return "signed" if auth == "signed" else "login"
        route = page.url.rstrip("/")
        editor = _editor(page)
        if _check(page, editor, route, "probe"):
            return "ready"
        return "signed" if auth == "signed" else "login"
    except Exception:
        return "closed" if page.is_closed() else "loading"
    finally:
        if editor is not None:
            with suppress(Exception):
                editor.dispose()


def send(page, attempted, chat_id, text, authorize=None):
    """Never retry or infer delivery from a click, navigation or cleared editor."""
    editor, failure = None, "refused"
    try:
        if (not isinstance(chat_id, str) or not CHAT.fullmatch(chat_id) or len(chat_id) > 255
                or not isinstance(text, str) or not text.strip() or len(text.encode("utf-16-le")) > 7000
                or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text)):
            return "refused"
        route = HOME + chat_id
        fingerprint = hashlib.sha256((chat_id + "\0" + text).encode()).digest()
        if fingerprint in attempted or page.url not in (route, route + "/"):
            return "refused"
        # A document replacement would discard the per-editor event guards.
        # Suppress all trusted inputs in any future document in this one-use
        # headless page. A navigated chat must never inherit an in-flight key.
        page.add_init_script("""for (const name of ['beforeinput','keydown','keypress','keyup','click'])
            window.addEventListener(name, e => {
                if (e.isTrusted) {e.preventDefault(); e.stopImmediatePropagation();}
            }, true);""")
        editor = _editor(page)
        if not _check(page, editor, route, "probe"):
            return "refused"
        failure = "focus_failed"
        editor.click(timeout=6000)
        if authorize is not None:
            if not _check(page, editor, route, "focus") or not authorize():
                return "refused"
            # The page, its draft or the route can change while the parent
            # verifies the current consent, account, task and limits.
        if not _check(page, editor, route, "focus") or not _check(page, editor, route, "insert", text):
            return "route_changed" if page.url not in (route, route + "/") else failure
        if page.url not in (route, route + "/") or len(page.context.pages) != 1:
            return "route_changed"
        # Draft synchronisation is already an external effect. Reserve before
        # inserting anything, even when the following browser call times out.
        attempted.add(fingerprint)
        failure = "insert_unverified"
        page.keyboard.insert_text(text)
        if not _check(page, editor, route, "verify", text):
            return failure
        failure = "unknown"
        if not _text_action(page, editor, route, text):
            return "send_unavailable" if page.url in (route, route + "/") else "unknown"
        if not wait_for_text_confirmation(page, route):
            return "not_cleared"
        page.wait_for_timeout(TEXT_SETTLE_MS)
        if page.is_closed() or page.url not in (route, route + "/") or len(page.context.pages) != 1:
            return "unknown"
        return "submitted"  # MAX UI completed the action. Server delivery is unverified.
    except Exception:
        return failure
    finally:
        if editor is not None:
            with suppress(Exception):
                editor.dispose()


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _reply(out, state, diagnostics=None):
    frame = {"status": state}
    if diagnostics:
        frame["diagnostics"] = diagnostics
    out.write((json.dumps(frame, separators=(",", ":")) + "\n").encode("utf-8"))
    out.flush()


def save_login(page, vault):
    if not vault or status(page) not in ("ready", "signed"):
        return "login"
    try:
        state = page.context.storage_state(indexed_db=True)
        if status(page) not in ("ready", "signed"):
            return "login"
        vault.save(state)
        return "saved"
    except Exception:
        return "unsaved"


# A fixed-length observation, strictly limited to visible controls and route
# categories. Never return the location, DOM, labels, classes or message text.
DIAGNOSTICS = r"""
({route, selector}) => {
    const expected = new URL(route);
    if (location.origin !== expected.origin)
        return [false,false,false,false,false,false,false,false,false,false,false,false,false,true,false];
    const visible = el => el.getClientRects().length > 0 &&
        getComputedStyle(el).visibility === 'visible' && getComputedStyle(el).opacity !== '0' &&
        !el.closest('[hidden],[aria-hidden=true]');
    const fields = [...document.querySelectorAll(selector)].filter(visible);
    const any = css => fields.some(el => el.matches(css));
    const inside = css => fields.some(el => el.closest(css) !== null);
    const exact = location.href === route || location.href === route + '/';
    const same = location.pathname === expected.pathname || location.pathname === expected.pathname + '/';
    const root = location.pathname === '/';
    return [
        any('textarea'), any('[contenteditable=true]'), any('[contenteditable=""]'),
        any('[contenteditable=plaintext-only]'), any('[role=textbox]'),
        inside('[class~="composer"]'),
        inside('[class*="editor" i],[class*="input" i],[class*="composer" i]'),
        inside('[class*="search" i],[role=search],[role=searchbox]'),
        any('textarea[placeholder*="Сообщени"],textarea[placeholder*="сообщени"],textarea[placeholder*="message" i]'),
        [...document.querySelectorAll('iframe')].some(visible),
        exact, same && !exact, root, !same && !root, fields.length > 1
    ];
}
"""


def _authorize(inp, out):
    """Single bounded acknowledgement from the process holding the reservation."""
    _reply(out, "authorize")
    try:
        raw = inp.readline(129)
        return (len(raw) <= 128 and raw.endswith(b"\n")
                and json.loads(raw.decode("utf-8"), object_pairs_hook=_object) == {"op": "proceed"})
    except (OSError, ValueError, RecursionError):
        return False


def serve(page, inp, out, vault=None, delivery=False, inspect=False, diagnostics=None):
    attempted = set()
    _reply(out, "opened")
    while True:
        raw = inp.readline(MAX_LINE + 1)
        if not raw:
            return
        if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
            _reply(out, "refused")
            return
        try:
            cmd = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        except (ValueError, RecursionError):
            cmd = None
        if inspect:
            if isinstance(cmd, dict) and set(cmd) == {"op", "chat_id"} and cmd["op"] == "inspect":
                result = inspect_chat(page, cmd["chat_id"])
                if diagnostics is not None and result in ("editor_missing", "route_changed"):
                    with suppress(Exception):
                        flags = page.evaluate(DIAGNOSTICS, {"route": HOME + cmd["chat_id"], "selector": EDITOR})
                        if type(flags) is list and len(flags) == 15 and all(type(v) is bool for v in flags):
                            diagnostics.extend(flags)
                return result
            return "refused"
        if delivery:
            if (isinstance(cmd, dict) and set(cmd) == {"op", "chat_id", "text", "authorize"}
                    and cmd["op"] == "send" and cmd["authorize"] is True):
                return deliver(page, attempted, cmd["chat_id"], cmd["text"], lambda: _authorize(inp, out))
            return "refused"
        if cmd == {"op": "close"}:
            _reply(out, "closed")
            return
        if cmd == {"op": "status"}:
            result = status(page)
        elif cmd == {"op": "save"}:
            result = save_login(page, vault)
            if result == "saved":
                return result  # Acknowledge only after the browser is closed.
        elif cmd == {"op": "chat"}:
            result = "refused"
            if status(page) == "ready" and ADDRESS.fullmatch(page.url):
                result = "chat:" + page.url[len(HOME):].rstrip("/")
        else:
            result = "refused"
        _reply(out, result)
        del raw, cmd
        if result == "closed":
            return


def inspect_chat(page, chat):
    """Observe the requested editor only. Never focus it or read messages."""
    if not isinstance(chat, str) or not CHAT.fullmatch(chat) or len(chat) > 255:
        return "refused"
    route = HOME + chat
    try:
        page.goto(route, wait_until="domcontentloaded", timeout=60_000)
        # MAX repaints the selected conversation after restoring its state.
        page.wait_for_timeout(CHAT_SETTLE_MS)
    except Exception:
        return "navigation_failed"
    try:
        def loaded():
            if not page.url.startswith(HOME) or len(page.context.pages) != 1:
                return "route_changed"
            if page.evaluate(LOGIN_VIEW) == "challenge":
                return "login_required"
            if page.url not in (route, route + "/"):
                return "route_changed"
            editor, problem = _editors(page)
            if editor is None:
                return problem
            try:
                return "ready" if _check(page, editor, route, "probe") else "editor_busy"
            finally:
                editor.dispose()

        result = since = None
        def resolved():
            nonlocal result, since
            observed = loaded()
            if observed != result:
                since = time.monotonic()
                result = observed
            # MAX may briefly paint a login form or an inactive editor while
            # restoring its state. Watch only, never dismiss it or clear drafts.
            if result == "editor_busy":
                return time.monotonic() - since >= 2
            return result == "ready"

        if not _poll_page_condition(page, resolved, timeout_seconds=CHAT_READY_TIMEOUT_SECONDS):
            return result or "chat_unavailable"
        return "editor_found" if result == "ready" else result
    except Exception:
        return "chat_unavailable"


def deliver(page, attempted, chat, text, authorize=None):
    result = inspect_chat(page, chat)
    if result != "editor_found":
        return result
    return send(page, attempted, chat, text, authorize)


def _driver():
    from playwright.sync_api import sync_playwright
    return sync_playwright()


def _navigation(route):
    request = route.request
    if request.is_navigation_request() and not request.url.startswith(HOME):
        return route.abort()
    return route.continue_()


def run(argv, inp, out, vault=None, delivery=False, inspect=False):
    opened = False
    try:
        if (sys.platform not in ("win32", "darwin") or argv != ["--interactive"] or inp.isatty() or out.isatty()
                or delivery and inspect
                or any(os.environ.get(k) for k in ("PWDEBUG", "DEBUG", "PLAYWRIGHT_NODEJS_PATH",
                       "NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS", "SSLKEYLOGFILE"))):
            raise ValueError
        try:
            if sys.platform == "darwin":
                from project_tracker.infrastructure.macos_max import mac_options
                options = mac_options(headless=delivery or inspect)
            else:
                options = protect(dict(channel="msedge", chromium_sandbox=True, headless=delivery or inspect, timeout=15000))
        except FileNotFoundError:
            _reply(out, "browser_missing" if sys.platform == "darwin" else "guard_failed")
            return 1
        except Exception:
            _reply(out, "guard_failed")
            return 1
        settings = {}
        if vault:
            try:
                state = vault.load()
                if state:
                    settings["storage_state"] = state
            except PermissionError:
                _reply(out, "vault_locked" if sys.platform == "darwin" else "unreadable")
                return 1
            except Exception:
                _reply(out, "unreadable")
                return 1
        if (delivery or inspect) and not settings:
            _reply(out, "unreadable")
            return 1
        if sys.platform == "darwin":
            settings["service_workers"] = "block"
        with _driver() as pw:
            browser = pw.chromium.launch(**options)
            try:
                context = browser.new_context(locale="ru-RU", timezone_id="Europe/Moscow",
                                              viewport={"width": 1400, "height": 920}, accept_downloads=False,
                                              **settings)
                try:
                    context.set_default_timeout(3000)
                    if sys.platform == "darwin":
                        context.route("**/*", _navigation)
                    page = context.new_page()
                    if not (delivery or inspect):
                        page.goto(HOME, wait_until="domcontentloaded", timeout=15000)
                        if not page.url.startswith(HOME):
                            raise ValueError
                    opened = True
                    flags = [] if inspect else None
                    result = serve(page, inp, out, vault, delivery, inspect, flags)
                finally:
                    with suppress(Exception):
                        context.close()
            finally:
                with suppress(Exception):
                    browser.close()
        if result:
            _reply(out, result, flags)
        return 0
    except Exception:
        if not opened:
            with suppress(Exception):
                _reply(out, "closed")
        return 1


def main(argv):
    profile = os.environ.get("PT_MAX_PROFILE")
    mode = os.environ.get("PT_MAX_MODE")
    if mode not in ("login", "delivery", "inspect"):
        return 1
    if sys.platform == "darwin":
        from project_tracker.infrastructure.macos_max import mac_profile
        from project_tracker.infrastructure.macos_vault import MaxVault
        import stat
        if (profile != "ProjectTracker" or not all(stat.S_ISFIFO(os.fstat(i).st_mode) for i in (0, 1))):
            return 1
        vault = MaxVault(mac_profile(), interactive=mode == "login")
    elif sys.platform == "win32":
        from windows_profiles import windows_profile
        from windows_vault import MaxVault
        try:
            vault = MaxVault(windows_profile(profile))
        except (ValueError, KeyError, OSError):
            return 1
    else:
        return 1
    return run(argv, sys.stdin.buffer, sys.stdout.buffer, vault, delivery=mode == "delivery", inspect=mode == "inspect")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

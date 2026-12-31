"""Entry point for the macOS build. No path for loading the stock Cocoa backend."""
import sys

# pywebview's generic client builds functions dynamically. The application needs
# exactly one request method, ordinary JSON and a callback table for the reply.
CLIENT = """
(() => {
    let count = 0
    const replies = Object.create(null)
    const request = dto => new Promise((resolve, reject) => {
        const id = String(++count)
        const message = JSON.stringify({funcName:'request', params:[dto], id})
        if (message.length > 4000000) throw new Error('Слишком большой запрос')
        replies[id] = result => {
            delete replies[id]
            if (result.isError) reject(new Error('Ошибка команды'))
            else resolve(JSON.parse(result.value))
        }
        try {
            window.webkit.messageHandlers.jsBridge.postMessage(message)
        } catch (error) {
            delete replies[id]
            reject(error)
        }
    })
    window.pywebview = Object.freeze({
        api: Object.freeze({request}), _returnValuesCallbacks: {request: replies}
    })
})()
"""
READY = """window.dispatchEvent(new CustomEvent('pywebviewready'))"""


def local_client(window, platform):
    if platform != "cocoa" or set(window._functions) != {"request"}:
        raise RuntimeError("Unexpected bridge")
    # pywebview 6.2.1 js_bridge_call sends a validated callback invocation.
    # Use WKWebView directly without the generic eval() result wrapper.
    window.evaluate_js = window.run_js
    return CLIENT, READY


def activate(source=None):
    if sys.platform != "darwin" or "webview.platforms.cocoa" in sys.modules:
        raise RuntimeError("Expected an isolated macOS process")
    if not getattr(sys, "frozen", False):
        from hashlib import sha256
        from importlib.util import find_spec
        if (source is None or find_spec("tracker_cocoa").origin != str(source)
                or sha256(source.read_bytes()).hexdigest() !=
                "fc6f570d02044372296e6b0448ebcecb6098138910ca1264ac438256af62f392"):
            raise RuntimeError("Run the checked scripts/macos.py smoke command")
    import webview.platforms
    import webview.util
    import tracker_cocoa

    if tracker_cocoa.renderer != "wkwebview" or "webview.platforms.cocoa" in sys.modules:
        raise RuntimeError("Unexpected Cocoa binding")
    webview.util.load_js_files = local_client
    sys.modules["webview.platforms.cocoa"] = tracker_cocoa
    webview.platforms.cocoa = tracker_cocoa
    webview._tracker_cocoa_hardened = True


def isolated_helper(args):
    """Run in the parent's private pipes, without importing the WKWebView host."""
    import os
    import stat
    if not getattr(sys, "frozen", False) or not all(stat.S_ISFIFO(os.fstat(i).st_mode) for i in (0, 1)):
        return 1
    if args == ["--verify"]:
        # Offline packaging check. No profile, saved state or browser access.
        from project_tracker.infrastructure.macos_max import checked_playwright
        checked_playwright()
        from project_tracker.infrastructure.yandex_dav import _tls
        import ssl
        tls = _tls()
        if not (tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED and tls.cert_store_stats()["x509_ca"]):
            return 1
        from playwright.sync_api import sync_playwright
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import Security
        import max_personal
        if not (callable(sync_playwright) and callable(max_personal.main)
                and Security.SecItemCopyMatching and AESGCM):
            return 1
        sys.stdout.buffer.write(b'{"status":"verified"}\n')
        return 0
    if args != ["--interactive"]:
        return 1
    from max_personal import main
    return main(args)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--max-personal"]:
        try:
            result = isolated_helper(sys.argv[2:])
        except Exception:
            result = 1
        raise SystemExit(result)
    activate()
    from project_tracker.desktop.main import main
    main()

"""Build-time edits for the exact audited pywebview module. Never import it here."""
import ast
from hashlib import sha256

UPSTREAM = "27a5e95be0816f0bba7bed910eeda11b92de4598419a275f9346023e24ba27af"

# Retain the selector signatures of the pinned implementation. Only allow bridge
# messages from the initial main frame after the navigation delegate has loaded.
MESSAGE = """            try:
                view = message.webView()
                instance = BrowserView.get_instance('webview', view)
                if (not instance or instance.js_bridge is not self
                        or not getattr(self, '_tracker_ready', False)
                        or not message.frameInfo().isMainFrame()
                        or str(message.name()) != 'jsBridge'
                        or str(view.URL().absoluteString()) != 'about:blank'):
                    return
                raw = message.body()
                if not isinstance(raw, str) or len(raw) > 4000000:
                    return
                body = json.loads(raw)
                if not isinstance(body, dict) or set(body) != {'funcName', 'id', 'params'}:
                    return
                js_bridge_call(self.window, body['funcName'], body['params'], body['id'])
            except (TypeError, ValueError, RecursionError, AttributeError):
                return

"""

DELEGATE = """        def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(
            self, webview, param, frame, handler
        ):
            handler(nil)

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
            self, webview, config, action, features
        ):
            return nil

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, webview, action, handler):
            # The desktop host overrides this for the single initial document.
            handler(WebKit.WKNavigationActionPolicyCancel)

        def webView_decidePolicyForNavigationResponse_decisionHandler_(
            self, webview, navigationResponse, decisionHandler
        ):
            url = navigationResponse.response().URL()
            local = (url and str(url.absoluteString()) == 'about:blank'
                     and navigationResponse.isForMainFrame() and navigationResponse.canShowMIMEType())
            decisionHandler(WebKit.WKNavigationResponsePolicyAllow if local
                            else WebKit.WKNavigationResponsePolicyCancel)

        def webView_didFinishNavigation_(self, webview, nav):
            i = BrowserView.get_instance('webview', webview)
            if (not i or str(webview.URL().absoluteString()) != 'about:blank'
                    or getattr(i.js_bridge, '_tracker_ready', False)):
                return
            if not webview.window():
                i.window.setContentView_(webview)
                i.window.makeFirstResponder_(webview)
            i.js_bridge._tracker_ready = True
            inject_pywebview('cocoa', i.js_bridge.window)

"""

STORE = """        if not _state['private_mode'] or _state['debug']:
            raise RuntimeError('Expected private WKWebView without DevTools')
        self.datastore = WebKit.WKWebsiteDataStore.nonPersistentDataStore()
        config.setWebsiteDataStore_(self.datastore)
        self.js_bridge = BrowserView.JSBridge.alloc().initWithObject_(window)
        config.userContentController().addScriptMessageHandler_name_(self.js_bridge, 'jsBridge')
        self.webview = BrowserView.WebKitHost.alloc().initWithFrame_configuration_(rect, config)
        if self.webview.configuration().websiteDataStore().isPersistent():
            raise RuntimeError('Persistent WebKit data store refused')
"""


def harden(raw):
    if sha256(raw).hexdigest() != UPSTREAM:
        raise ValueError("Review changed pywebview Cocoa backend before proceeding")
    source = raw.decode("utf-8")

    def between(start, end, block):
        nonlocal source
        i = source.index(start)
        j = source.index(end, i)
        source = source[:i] + block + source[j:]

    # The native application menu still needs the bundle name. Keep only the
    # read, without mutating transport security or system appearance settings.
    between("# This lines allow", "# Fallbacks,",
            "bundle = AppKit.NSBundle.mainBundle()\n"
            "info = bundle.localizedInfoDictionary() or bundle.infoDictionary() or {}\n\n")
    between("            body = json.loads(message.body())", "    class BrowserDelegate", MESSAGE)
    between("        # Display a JavaScript alert", "    class FileFilterChooser", DELEGATE)
    between("        self.webview = BrowserView.WebKitHost.alloc()", "        self.webview.pywebview_window", STORE)
    between("        config.userContentController().addScriptMessageHandler_name_(\n"
            "            self._browserDelegate", "        user_agent = webview_settings", "")
    between("            if sender.draggingSource()", "        def addSubview_", "            return False\n\n")
    between("        def load(url):", "    def evaluate_js(",
            """        raise RuntimeError('URL navigation is disabled')

    def load_html(self, content, base_uri):
        if base_uri:
            raise RuntimeError('External base URL refused')
        AppHelper.callAfter(self.webview.loadHTMLString_baseURL_, content, nil)

""")
    source = source.replace("logger.exception('Failed to parse JSON: ' + result)",
                            "logger.error('Invalid JSON response')")
    if (source.count("addScriptMessageHandler_name_(") != 1
            or any(t in source for t in ("NSAllowsArbitraryLoads", "defaultDataStore()",
                                         "webbrowser.open(", "downloadTaskWithURL_", "loadRequest_("))):
        raise ValueError("Unexpected WebKit backend")
    ast.parse(source)
    return source

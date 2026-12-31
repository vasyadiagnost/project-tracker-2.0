"""Windows-only Playwright QA guard, isolated from the app and WebView2.

Port of the supplied chromium_guard.protect for the reviewed 1.66.1 driver.
Playwright removes defaults by string equality, including order and case.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from typing import Any

SWITCH = "--disable-features="
LOCKOUT_FEATURES = ("AutofillAiWalletPrivatePasses", "AutofillAmbientAutofill")
VERSION = "1.66.1"
# playwright/driver/package/lib/coreBundle.js from the Windows wheel.
BUNDLE_SHA256 = "25ccfd330316c795011c727fbdf4b1ebef6d63eb1f2fa02759c7e45eff94f873"
DEFAULTS = (
    "AvoidUnnecessaryBeforeUnloadCheckSync", "DestroyProfileOnBrowserClose",
    "HttpsUpgrades", "HttpsFirstBalancedModeAutoEnable", "LensOverlay", "MediaRouter",
    "PaintHolding", "SuppressFullscreenFromUnfocusedView", "ThirdPartyStoragePartitioning",
    "AvoidCorsURLLoaderRestartOnRedirect", "TcpPortRandomizationWin", "OptimizationHints",
    "NetworkTimeServiceQuerying", "AimEnabled", "PreconnectToSearch",
    "msForceBrowserSignIn", "msEdgeUpdateLaunchServicesPreferredVersion",
)
DEFAULT_SWITCH = SWITCH + ",".join(DEFAULTS)


def _version() -> str:
    from playwright._repo_version import __version__
    return __version__


def driver_bundle() -> Path:
    import playwright
    return Path(playwright.__file__).parent / "driver/package/lib/coreBundle.js"


def protect(options: dict[str, Any]) -> dict[str, Any]:
    """Fail closed on driver drift. Do not edit the wheel, caller's kwargs or environment."""
    if sys.platform != "win32":
        return options
    if _version() != VERSION or hashlib.sha256(driver_bundle().read_bytes()).hexdigest() != BUNDLE_SHA256:
        raise RuntimeError("Защита Windows требует повторной проверки версии и аргументов Playwright.")
    ignored = options.get("ignore_default_args")
    if ignored and (not isinstance(ignored, (list, tuple)) or any(arg != DEFAULT_SWITCH for arg in ignored)):
        raise ValueError("Можно заменить только проверенный параметр --disable-features Playwright.")
    args = []
    features = dict.fromkeys(DEFAULTS)
    for arg in options.get("args") or ():
        if arg.startswith(SWITCH):
            features.update(dict.fromkeys(x for x in arg[len(SWITCH):].split(",") if x))
        elif arg.lower().startswith(("--disable-features", "/disable-features", "-disable-features")):
            raise ValueError("Ожидался один параметр --disable-features= со списком функций.")
        else:
            args.append(arg)
    features.update(dict.fromkeys(LOCKOUT_FEATURES))
    args.append(SWITCH + ",".join(features))
    return dict(options, args=args, ignore_default_args=[DEFAULT_SWITCH])

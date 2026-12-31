"""Apple Silicon launcher and integrity policy for the isolated MAX process."""
from hashlib import file_digest, sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys


VERSION = "1.66.1"
# playwright-1.66.1-py3-none-macosx_11_0_arm64.whl, not the universal2 wheel.
PACKAGE_SHA = "13402dce86c797836f3578715907c58c23da51d99df3a818788e1b0ef4e2db05"
NODE_SHA = "7bc30ef77e903a8c55b5a37593066215598f18069d0f054d4b90db5011749470"
DATA_SHA = "71c278faf2eb326a7a6ffa09dff0c60aba2c314b4d5d3f2f5a0fa2fdf79053f0"
DRIVER_DATA = (
    "LICENSE", "package/cli.js", "package/package.json", "package/browsers.json",
    "package/index.js", "package/index.mjs", "package/LICENSE", "package/NOTICE",
    "package/ThirdPartyNotices.txt", "package/lib/bootstrap.js", "package/lib/package.js",
    "package/lib/coreBundle.js", "package/lib/utilsBundle.js", "package/lib/utilsBundle.js.LICENSE",
    "package/lib/serverRegistry.js", "package/lib/serverRegistry.js.LICENSE",
    "package/lib/webp_codec.wasm", "package/lib/webp_codec.LICENSE",
    "package/lib/tools/cli-client/help.json",
)
_CHROME = Path("/Applications/Google Chrome.app")
_CHROME_REQUIREMENT = ('anchor apple generic and identifier "com.google.Chrome" '
                       'and certificate leaf[subject.OU] = "EQHXZ8M8AV"')
_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_ERROR = "Не удалось проверить компоненты MAX Sender для macOS."


def _require(valid):
    if not valid:
        raise ValueError(_ERROR)


def _native():
    _require(sys.platform == "darwin" and platform.machine() == "arm64" and os.geteuid() != 0)


def mac_profile():
    _native()
    import pwd
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    _require(home.is_absolute() and home == Path.home())
    return home / "Library/Application Support/ProjectTracker"


def mac_environment(root, mode):
    """No inheritance of driver, Node, proxy, injected library or log overrides."""
    root = Path(root)
    _require(root == mac_profile() and root.resolve(strict=True) == root and root.is_dir()
             and root.stat().st_uid == os.getuid() and mode in ("login", "delivery", "inspect"))
    return dict(PATH=_PATH, HOME=str(Path.home()), LANG="en_US.UTF-8",
                PT_MAX_MODE=mode, PT_MAX_PROFILE=root.name, PYINSTALLER_RESET_ENVIRONMENT="1")


def _hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _manifest(files):
    return sha256(json.dumps(files, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _plain(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.resolve(strict=True) == path)


def _signature(app, *, chrome=False):
    flags = ["-R=" + _CHROME_REQUIREMENT] if chrome else ["--deep"]
    try:
        result = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", *flags, str(app)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={"PATH": _PATH}, timeout=20)
    except (OSError, subprocess.SubprocessError):
        raise ValueError(_ERROR) from None
    _require(result.returncode == 0)


def verify_driver(package, app=None):
    """Verify all source files or the exact retained data in the signed .app."""
    package = Path(package)
    driver = package / "driver"
    node = driver / "node"
    _plain(node)
    _require(os.access(node, os.X_OK))
    if app is None:
        files = {}
        for path in package.rglob("*"):
            _require(not path.is_symlink())
            if not path.is_dir() and path.suffix != ".pyc":
                _plain(path)
                files[path.relative_to(package).as_posix()] = _hash(path)
        _require(files.get("driver/node") == NODE_SHA and _manifest(files) == PACKAGE_SHA)
    else:
        # PyInstaller signs Mach-O binaries again. The original Node hash is
        # checked before building. The bundle signature covers its final form.
        _require(package == app / "Contents/Frameworks/playwright")
        _signature(app)
        _require(node.resolve(strict=True).is_relative_to(app))
    data = {}
    for relative in DRIVER_DATA:
        path = driver / relative
        if app:
            _require(path.resolve(strict=True) == app / "Contents/Resources/playwright/driver" / relative)
        data[relative] = _hash(path)
    _require(_manifest(data) == DATA_SHA)


def _app():
    exe = Path(sys.executable)
    _plain(exe)
    bundle = exe.parents[2]
    _require(bundle.suffix == ".app" and exe == bundle / "Contents/MacOS/ProjectTracker")
    return bundle


def mac_command(pins):
    """The signed app re-enters just the helper before loading Cocoa or a profile."""
    _native()
    if getattr(sys, "frozen", False):
        app = _app()
        _signature(app)
        return [sys.executable, "--max-personal", "--interactive"], app / "Contents/MacOS"
    root = Path(__file__).resolve().parents[3]
    _require(sys.flags.isolated and Path(sys.prefix).resolve() == root / ".venv")
    _require({"scripts/max_personal.py", "tests/chromium_guard.py",
              "src/project_tracker/infrastructure/windows_vault.py",
              "src/project_tracker/infrastructure/macos_vault.py",
              "src/project_tracker/infrastructure/macos_max.py"} <= set(pins))
    for name, digest in pins.items():
        path = root / name
        _plain(path)
        _require(sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == digest)
    script = root / "scripts/max_personal.py"
    return [sys.executable, "-I", "-B", "-X", "utf8", str(script), "--interactive"], script.parent


def checked_playwright():
    _native()
    app = _app() if getattr(sys, "frozen", False) else None
    spec = find_spec("playwright")
    _require(spec is not None and spec.origin)
    package = Path(spec.origin).parent
    if app is None:
        _require(sys.flags.isolated and package.is_relative_to(Path(sys.prefix).resolve()))
    verify_driver(package, app)
    from playwright._repo_version import __version__
    _require(__version__ == VERSION)


def mac_options(*, headless):
    checked_playwright()
    browser = _CHROME / "Contents/MacOS/Google Chrome"
    if not browser.is_file() or not os.access(browser, os.X_OK):
        raise FileNotFoundError("Chrome")
    _plain(browser)
    _signature(_CHROME, chrome=True)
    return dict(channel="chrome", executable_path=str(browser), chromium_sandbox=True,
                headless=headless, timeout=15000)

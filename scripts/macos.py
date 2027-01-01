"""Native G9.2 preparation and execution. No cross-build, sdist setup or upload."""
import argparse
from base64 import urlsafe_b64encode
from hashlib import sha256
from importlib import metadata
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist/macos-arm64"
PROXY_ARCHIVE = "ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010"
PROXY_CODE = "d1539d95e1a713c068ca81d42e047b2c76568964cf277596d4e19efb22f476be"
COCOA = "fc6f570d02044372296e6b0448ebcecb6098138910ca1264ac438256af62f392"
PYOBJC_NOTICE = "0ca04b07928d4872b9d9bb22187ca0426dd8bfab08f26eada0999a71dc81aaff"
MACHOLIB_NOTICE = "47082ab2bc0184123ec9f10fdf80c70723ee68f07d44382e17615c2a6ba70b09"
PILLOW_NOTICE = "dda12a98c1979cf3d94df1cff45d27a4cb3f04a60c76f76902ac54cac03ec0ce"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def native():
    if sys.platform != "darwin" or platform.machine() != "arm64":
        sys.exit("BLOCKED: native Apple Silicon macOS runner required")
    require(sys.flags.isolated and __debug__ and sys.version_info[:2] == (3, 12),
            "Use the project's isolated CPython 3.12 with -I -B")
    require(sys.prefix != sys.base_prefix and Path(sys.prefix).resolve() == ROOT / ".venv"
            and os.geteuid() != 0, "A fresh local project .venv and a non-root session are required")
    require(not any(k in os.environ for k in ("PYWEBVIEW_GUI", "DYLD_INSERT_LIBRARIES")),
            "Unexpected process override")
    print("macOS", platform.mac_ver()[0], "arm64", platform.python_version())


def make_proxy_wheel(raw, target):
    """Use only the previously audited pure Python file. No archive extraction."""
    require(sha256(raw).hexdigest() == PROXY_ARCHIVE, "Unexpected proxy_tools archive")
    package = "proxy_tools/__init__.py"
    info = "proxy_tools-0.1.0.dist-info"
    with tarfile.open(fileobj=BytesIO(raw), mode="r:gz") as src:
        entry = src.getmember("proxy_tools-0.1.0/" + package)
        require(entry.isfile(), "Expected plain source")
        code = src.extractfile(entry).read()
    require(sha256(code).hexdigest() == PROXY_CODE, "Unexpected proxy_tools source")
    files = {
        package: code,
        info + "/METADATA": b"Metadata-Version: 2.1\nName: proxy-tools\nVersion: 0.1.0\n\n",
        info + "/WHEEL": b"Wheel-Version: 1.0\nGenerator: tracker\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        info + "/LICENSE": (ROOT / "docs/licenses/proxy_tools-0.1.0.txt").read_bytes(),
    }
    record = []
    with ZipFile(target, "x") as wheel:
        for name, data in files.items():
            checksum = urlsafe_b64encode(sha256(data).digest()).decode().rstrip("=")
            wheel.writestr(name, data)
            record.append(f"{name},sha256={checksum},{len(data)}\n")
        wheel.writestr(info + "/RECORD", "".join(record) + info + "/RECORD,,\n")


def pip(*args):
    subprocess.run([sys.executable, "-I", "-B", "-m", "pip", "--isolated",
                    "--disable-pip-version-check", *args], cwd=ROOT, check=True)


def proxy(work):
    archive = ROOT / ".tools/proxy_tools-0.1.0.tar.gz"
    require(archive.resolve(strict=True) == archive and archive.stat().st_size < 1_000_000,
            "Expected the reviewed local archive")
    wheel = work / "proxy_tools-0.1.0-py3-none-any.whl"
    make_proxy_wheel(archive.read_bytes(), wheel)
    pip("install", "--no-index", "--no-deps", "--only-binary=:all:", "--no-compile", str(wheel))
    pip("check")


def pillow_notice():
    # The arm64 wheel ships its own dependency notices, including XAU and XCB.
    dist = metadata.distribution("pillow")
    path = dist.locate_file(f"pillow-{dist.version}.dist-info/licenses/LICENSE")
    text = path.read_text("utf-8")
    require(sha256(text.encode("utf-8")).hexdigest() == PILLOW_NOTICE,
            "Review changed Pillow macOS notices")
    return text


def prepare(work):
    from macos_cocoa import harden
    from project_tracker.desktop.max_session import SOURCE_SHA
    from project_tracker.infrastructure.macos_max import mac_command, checked_playwright

    pip("check")
    pins = {"proxy-tools": "0.1.0"}
    for lock in ("requirements-bootstrap.lock", "requirements-macos.lock"):
        for line in (ROOT / lock).read_text("utf-8").splitlines():
            if line and not line.startswith("#"):
                match = re.fullmatch(r"([\w.-]+)==([0-9.]+) --hash=sha256:[0-9a-f]{64}", line)
                require(match, "Unexpected lock entry")
                pins[match[1].lower().replace("_", "-")] = match[2]
    require(len(pins) == 29, "Review the macOS inventory")
    added = {"playwright", "cryptography", "cffi", "pycparser"}
    credits = []
    for name, version in sorted(pins.items()):
        dist = metadata.distribution(name)
        require(dist.version == version, f"Unexpected version of {name}")
        print(name, version)
        if name.startswith("pyobjc") or name == "macholib" or name in added:
            if name not in added:
                require(dist.metadata.get("License") == "MIT", f"Review license for {name}")
            for item in dist.files or []:
                license_file = ".dist-info/licenses/" in item.as_posix()
                if not license_file and item.suffix not in (".so", ".dylib", ".py"):
                    continue
                actual = urlsafe_b64encode(sha256(item.locate().read_bytes()).digest()).decode().rstrip("=")
                require(item.hash and item.hash.mode == "sha256" and item.hash.value == actual,
                        f"RECORD mismatch for {item}")
                if name in added and license_file:
                    credits.append(f"===== {item} =====\n{item.locate().read_text('utf-8-sig')}\n")

    require(len(credits) == 6, "Review MAX dependency notices")
    credits.append("===== Pillow macOS arm64 =====\n" + pillow_notice())
    mac_command(SOURCE_SHA)
    checked_playwright()
    from build_max import extra_notices
    runtime_licenses = metadata.distribution("playwright").locate_file(
        "playwright/driver/package/lib/utilsBundle.js.LICENSE")
    credits.append(extra_notices(runtime_licenses.read_text("utf-8")))
    print("MAX source, Playwright arm64 driver and selected runtime files checked")

    def resource(name, path, expected):
        item = metadata.distribution(name).locate_file(path)
        require(digest(item) == expected, f"Review changed component {path}")
        return item

    resource("proxy-tools", "proxy_tools/__init__.py", PROXY_CODE)
    objc = resource("pyobjc-framework-Cocoa", "pyobjc_framework_cocoa-13.1.dist-info/licenses/LICENSE.txt",
                    PYOBJC_NOTICE)
    mach = resource("macholib", "macholib-1.16.4.dist-info/LICENSE", MACHOLIB_NOTICE)
    cp = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    require(cp.is_file(), "Locate and review the native CPython license")
    notices = work / "macOS-NOTICES.txt"
    notices.write_text(
        f"CPython {platform.python_version()}\n{cp.read_text('utf-8')}\n\n"
        f"PyObjC 13.1, core, Cocoa, Quartz, Security, UniformTypeIdentifiers, WebKit\n"
        f"{objc.read_text('utf-8')}\n\nmacholib 1.16.4 (build tool)\n{mach.read_text('utf-8')}\n"
        "The pywebview 6.2.1 Cocoa module is modified for offline local documents only.\n"
        "MAX Sender credits are in docs/licenses/MAX-Sender-1.0.0.txt.\n"
        "Playwright driver, Node.js and third-party notices are in playwright/driver/.\n"
        "The cryptography wheel includes OpenSSL. See docs/licenses/OpenSSL-3.0.16.txt "
        "for the Apache License 2.0 text.\n\n" + "\n".join(credits),
        encoding="utf-8")
    print("PyObjC MIT SHA256", digest(objc), "macholib MIT SHA256", digest(mach))
    source = metadata.distribution("pywebview").locate_file("webview/platforms/cocoa.py")
    backend = work / "tracker_cocoa.py"
    backend.write_text(harden(source.read_bytes()), encoding="utf-8", newline="\n")
    require(digest(backend) == COCOA, "Unexpected build-time Cocoa transformation")
    print("Cocoa SHA256", digest(source), "->", COCOA)
    for asset in ("app.js", "app.css"):
        path = ROOT / "frontend/dist" / asset
        require(path.resolve(strict=True) == path and path.stat().st_size > 0, "Build frontend first")
        print(asset, digest(path))
    return backend


def verify(app):
    from PyInstaller.archive.readers import CArchiveReader
    from project_tracker.infrastructure.macos_max import DRIVER_DATA, verify_driver

    require(app.is_dir() and not app.is_symlink(), "Missing application")
    exe = app / "Contents/MacOS/ProjectTracker"
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", app], check=True)
    subprocess.run(["/usr/bin/codesign", "-d", "--verbose=4", app], check=True)
    arches = subprocess.check_output(["/usr/bin/lipo", "-archs", exe], text=True)
    require(arches.strip() == "arm64", "Unexpected executable architecture")
    modules = CArchiveReader(str(exe)).open_embedded_archive("PYZ.pyz").toc
    require("tracker_cocoa" in modules and "webview.platforms.cocoa" not in modules
            and "PIL.ImageMath" not in modules, "Unexpected embedded modules")
    require({"max_personal", "chromium_guard", "project_tracker.infrastructure.macos_vault",
             "project_tracker.infrastructure.macos_max", "Security", "cryptography.hazmat.primitives.ciphers.aead",
             "playwright.sync_api", "playwright._impl._driver", "playwright._repo_version"} <= set(modules),
            "Missing MAX modules")
    require({"project_tracker.infrastructure.yandex_calendar", "project_tracker.infrastructure.yandex_dav",
             "project_tracker.infrastructure.macos_yandex", "project_tracker.desktop.calendar_sync"} <= set(modules)
            and "project_tracker.infrastructure.google_calendar" not in modules,
            "Unexpected calendar modules")
    print("Yandex and macOS vault included, Google Calendar module absent")
    for path in app.rglob("*"):
        require(path.resolve(strict=True).is_relative_to(app), "External bundle link")
        name = path.as_posix().lower()
        require(not name.endswith((".dll", ".jar", ".pfb", "polyfill.js", ".sqlite", ".ptbackup", ".sqlite3", ".db", ".dpapi", ".sealed", ".pem", ".session"))
                and "reportlab/fonts/" not in name, "Review bundled assets")
    resources = app / "Contents/Resources"
    for path in (ROOT / "THIRD_PARTY_NOTICES.md", *(ROOT / "docs/licenses").glob("*.txt"),
                 ROOT / "frontend/dist/app.js", ROOT / "frontend/dist/app.css"):
        require(digest(resources / path.relative_to(ROOT)) == digest(path), "Unexpected resource")
    require(pillow_notice() in (resources / "macOS-NOTICES.txt").read_text("utf-8"),
            "Missing Pillow macOS notices")
    driver = resources / "playwright/driver"
    require({f.relative_to(driver).as_posix() for f in driver.rglob("*") if f.is_file()}
            == {"node", *DRIVER_DATA}, "Unexpected Playwright resources")
    verify_driver(app / "Contents/Frameworks/playwright", app)
    node = app / "Contents/Frameworks/playwright/driver/node"
    require(subprocess.check_output(["/usr/bin/lipo", "-archs", node], text=True).strip() == "arm64",
            "Unexpected Node architecture")
    probe = subprocess.run([exe, "--max-personal", "--verify"], input=b"", stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=60, env={
                               "HOME": str(Path.home()), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                               "LANG": "en_US.UTF-8", "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    require(probe.returncode == 0 and probe.stdout.strip() == b'{"status":"verified"}',
            "Isolated MAX helper failed offline verification")
    print("Packaged CalDAV client verified system CA trust, hostname and certificate validation offline")
    print("MAX helper and private pipes verified. Signed Node SHA256", digest(node))
    print("Native arm64 executable SHA256", digest(exe))


def build(work):
    target = ROOT / "dist"
    require(not target.is_symlink() and not os.path.lexists(OUT), "Use a clean new output location")
    target.mkdir(exist_ok=True)
    # The windowed spec uses PyInstaller's ad-hoc signing. No identity or upload.
    spec = work / "ProjectTracker.spec"
    spec.write_text(SPEC, encoding="utf-8")
    with tempfile.TemporaryDirectory(dir=target, prefix=".pt-mac-") as folder:
        stage = Path(folder)
        subprocess.run(
            [sys.executable, "-I", "-B", "-m", "PyInstaller", "--workpath", work / "build",
             "--distpath", stage, spec], cwd=ROOT, check=True,
            env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work / "cache")))
        artifacts = stage / "artifacts"
        artifacts.mkdir()
        app = artifacts / "ProjectTracker.app"
        (stage / app.name).rename(app)
        verify(app)
        dmg = stage / "ProjectTracker.dmg"
        subprocess.run(["/usr/bin/hdiutil", "create", "-volname", "ProjectTracker",
                        "-srcfolder", artifacts, "-format", "UDZO", dmg], check=True)
        subprocess.run(["/usr/bin/hdiutil", "verify", dmg], check=True)
        print("DMG SHA256", digest(dmg))
        dmg.rename(artifacts / dmg.name)
        artifacts.rename(OUT)


SPEC = """
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files

root, work = Path.cwd(), Path(SPECPATH)
sys.path.insert(0, str(root / 'src'))
from project_tracker.infrastructure.macos_max import DRIVER_DATA
assets = [(str(root / 'frontend/dist' / name), 'frontend/dist') for name in ('app.js', 'app.css')]
assets += [(str(root / 'src/project_tracker/domain/templates.json'), 'project_tracker/domain'),
           (str(root / 'THIRD_PARTY_NOTICES.md'), '.'), (str(work / 'macOS-NOTICES.txt'), '.')]
assets += [(str(f), 'docs/licenses') for f in (root / 'docs/licenses').glob('*.txt')]
assets += [(str(f), 'docs/user') for f in (root / 'docs/user').glob('*.md')]
assets += [(str(root / 'docs/engineering' / f), 'docs/engineering') for f in ('MACOS.md','WINDOWS.md')]
assets += collect_data_files('tzdata')
excluded = ['webview.platforms.' + item for item in
            ('android','cocoa','winforms','edgechromium','mshtml','qt','gtk','cef')]
excluded += ['tkinter','pip','PyInstaller','pytest','PIL.ImageMath','PIL.ImageTk',
             'PIL.ImageGrab','PIL.ImageShow','project_tracker.infrastructure.migration',
             'project_tracker.infrastructure.google_calendar']
a = Analysis([str(root / 'scripts/macos_runtime.py')], pathex=[str(work), str(root / 'src'),
             str(root / 'tests'), str(root / 'scripts')],
             datas=assets, hiddenimports=['tracker_cocoa', 'sqlalchemy.dialects.sqlite.pysqlite',
             'max_personal', 'chromium_guard', 'playwright.sync_api', 'playwright._repo_version',
             'playwright._impl._driver', 'Security', 'cryptography.hazmat.primitives.ciphers.aead',
             'tzdata', 'WebKit', 'Foundation', 'AppKit', 'objc', 'PyObjCTools.AppHelper'],
             excludes=excluded, binaries=[], runtime_hooks=[], hookspath=[], optimize=0)
# The upstream Playwright hook collects dashboards, browser installers, fonts
# and examples. Package the reviewed driver subset, with Node as signed code.
a.datas = [row for row in a.datas if not row[0].lower().startswith(('webview/js/', 'reportlab/fonts/', 'playwright/'))]
a.binaries = [row for row in a.binaries if not row[0].lower().startswith('playwright/')]
from importlib.metadata import distribution
driver = distribution('playwright').locate_file('playwright/driver')
a.datas.extend(('playwright/driver/'+name, str(driver/name), 'DATA') for name in DRIVER_DATA)
a.binaries.append(('playwright/driver/node', str(driver/'node'), 'BINARY'))
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='ProjectTracker', debug=False,
          strip=False, upx=False, console=False, disable_windowed_traceback=True, target_arch='arm64')
coll = COLLECT(exe, a.binaries, a.datas, name='ProjectTracker', strip=False, upx=False)
app = BUNDLE(coll, name='ProjectTracker.app', bundle_identifier='local.projecttracker.desktop',
             info_plist={'NSHighResolutionCapable': True, 'CFBundleDisplayName': 'Project Tracker 2.0'})
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("proxy", "check", "smoke", "keychain", "preflight", "run", "build", "verify"))
    args = parser.parse_args()
    native()
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]
    with tempfile.TemporaryDirectory(prefix="tracker-mac-") as folder:
        work = Path(folder).resolve()
        if args.stage == "proxy":
            proxy(work)
            return
        backend = prepare(work)
        if args.stage == "preflight":
            from project_tracker.infrastructure.db import profile
            from project_tracker.infrastructure.macos_max import mac_options, mac_profile
            from macos_smoke import keychain
            require(profile() == mac_profile(), "Profile and MAX home directories disagree")
            try:
                options = mac_options(headless=True)
            except FileNotFoundError:
                sys.exit("MAX requires Google Chrome Stable in /Applications")
            require(options["headless"] and options["chromium_sandbox"], "Invalid MAX browser options")
            print("MAX Chrome signature and launch options verified without starting Chrome")
            keychain(work / "Синтетический сеанс")
        if args.stage in ("smoke", "preflight"):
            sys.path.insert(0, str(work))
            from macos_smoke import smoke
            smoke(backend, work / "Проверка пользователя")
            if args.stage == "preflight":
                print("PASS: macOS source preflight. No real MAX login or submission attempted.")
        elif args.stage == "keychain":
            from macos_smoke import keychain
            keychain(work / "Синтетический сеанс")
        elif args.stage == "run":
            sys.path.insert(0, str(work))
            from macos_runtime import activate
            activate(backend)
            from project_tracker.desktop.main import main as start
            start()
        elif args.stage == "build":
            build(work)
        elif args.stage == "verify":
            verify(OUT / "ProjectTracker.app")
            subprocess.run(["/usr/bin/hdiutil", "verify", OUT / "ProjectTracker.dmg"], check=True)


if __name__ == "__main__":
    main()

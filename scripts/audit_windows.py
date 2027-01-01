"""Offline inventory of the local Windows release built with scripts/build_windows.py.

Run with the build venv before packaging. Both executables are checked against
this checkout, frontend/dist and the installed distributions. PyInstaller's
readers deserialize bytecode. Only inspect a trusted local build.
"""
from collections import Counter
import argparse
import importlib.metadata as md
import importlib.util
import json
import marshal
from pathlib import Path
import platform
import re
import sys
from textwrap import dedent
from zipfile import ZipFile

import pefile
from packaging.utils import canonicalize_name
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_max
import licenses

PYTHON = Path(sys.base_prefix)
LIB = PYTHON / "Lib"
APP = "project_tracker"
PROVIDERS = {
    "PIL": "pillow", "bottle": "bottle", "cffi": "cffi", "charset_normalizer": "charset-normalizer",
    "clr": "pythonnet", "clr_loader": "clr-loader", "et_xmlfile": "et-xmlfile", "greenlet": "greenlet",
    "openpyxl": "openpyxl", "proxy_tools": "proxy-tools", "pycparser": "pycparser", "pythonnet": "pythonnet",
    "reportlab": "reportlab", "sqlalchemy": "sqlalchemy", "typing_extensions": "typing-extensions",
    "tzdata": "tzdata", "webview": "pywebview",
}
MAX_PROVIDERS = {name: PROVIDERS[name] for name in ("greenlet", "typing_extensions")}
MAX_PROVIDERS["playwright"] = "playwright"
MAX_SOURCES = {
    "windows_profiles": ROOT / "src/project_tracker/infrastructure/windows_profiles.py",
    "windows_vault": ROOT / "src/project_tracker/infrastructure/windows_vault.py",
    "chromium_guard": ROOT / "tests/chromium_guard.py",
}
PIN_MODULE = "pt_max_manifest"
EXCLUDED_APP = tuple(f"project_tracker.infrastructure.{name}" for name in
                     ("migration", "google_calendar", "macos_max", "macos_yandex", "macos_vault"))
EXCLUDED = (*EXCLUDED_APP, "webview.platforms.mshtml", "webview.platforms.cef",
            "webview.platforms.cocoa", "webview.platforms.qt", "webview.platforms.gtk", "PIL.ImageMath",
            "PIL.ImageShow", "PIL.ImageGrab", "PIL.ImageTk", "unittest.mock", "tkinter")
RUNTIME_HOOKS = {"pyi_rth_multiprocessing", "pyi_rth_pkgutil", "pyi_rth_inspect"}
LOADER = {"pyimod01_archive", "pyimod02_importers", "pyimod03_ctypes", "pyimod04_pywin32",
          "pyiboot01_bootstrap"}
NATIVE = {".dll", ".pyd"}
NO_ASSETS = {".exe", ".jar", ".wasm", ".map", ".pdb", ".ttf", ".otf", ".woff", ".woff2", ".pfb",
             ".afm", ".ttc", ".db", ".sqlite", ".ptbackup", ".xlsx", ".pdf", ".pem", ".key"}


def check(condition, label):
    if not condition:
        raise ValueError(label)


def application_sources():
    return {p.relative_to(ROOT / "src").as_posix(): p.read_bytes() for p in
            (ROOT / "src" / APP).rglob("*") if p.suffix in {".py", ".json"}}


def recorded_packages():
    packages = {canonicalize_name(dist.name): dist for dist in md.distributions()}
    active = licenses.runtime_deps(packages)
    check(active == set(PROVIDERS.values()), f"Review changed runtime dependencies {sorted(active)}")
    files = {}
    for key in sorted(active | {"pyinstaller", "playwright"}):
        for f in packages[key].files or ():
            if ".." in f.parts:
                continue
            files[f.as_posix()] = (key, f)
    return packages, files


def recorded_file(records, key, owner):
    check(key in records and records[key][0] == owner, f"Unexpected RECORD owner for {key}")
    entry = records[key][1]
    licenses.record_hash(entry)
    return entry.locate()


def same_code(name, code, source):
    # Compilation checks instructions, constants and nested code without executing the target modules.
    expected = compile(source, code.co_filename, "exec", dont_inherit=True, optimize=0)
    check(expected == code, f"Compiled module differs from source: {name}")


def bootstrap(exe, records, entry, script, *, console):
    loader = "run.exe" if console else "runw.exe"
    boot = recorded_file(records, f"PyInstaller/bootloader/Windows-64bit-intel/{loader}", "pyinstaller")

    def machine_code(path):
        with pefile.PE(str(path), fast_load=True) as image:
            check(image.FILE_HEADER.Machine == 0x8664 and image.OPTIONAL_HEADER.Subsystem == (3 if console else 2),
                  f"Wrong x64 executable or subsystem: {path.name}")
            return next(section.get_data() for section in image.sections if section.Name.rstrip(b"\0") == b".text")

    check(machine_code(exe) == machine_code(boot), f"PyInstaller bootloader .text differs from installed {loader}")
    ca = CArchiveReader(str(exe))
    # The helper may need fewer runtime hooks. Never accept a hook outside the audited set.
    hooks = (RUNTIME_HOOKS & ca.toc.keys()) if console else RUNTIME_HOOKS
    check(set(ca.toc) == LOADER | hooks | {"struct", entry, "PYZ.pyz"},
          f"Unexpected bootstrap archive entries {sorted(ca.toc)}")
    for name in sorted(ca.toc.keys() - {"PYZ.pyz"}):
        if name == entry:
            source = script
        elif name == "struct":
            source = (LIB / "struct.py").read_bytes()
        else:
            folder = "hooks/rthooks" if name in RUNTIME_HOOKS else "loader"
            source = recorded_file(records, f"PyInstaller/{folder}/{name}.py", "pyinstaller").read_bytes()
        same_code(name, marshal.loads(ca.extract(name)), source)
    print(exe.name, "x64, PyInstaller", loader, ".text matched RECORD-backed loader, CArchive entries verified",
          len(ca.toc) - 1)
    return ca.open_embedded_archive("PYZ.pyz")


def archive(exe, records, sources, manifest_sha, *, helper=False):
    if helper:
        pyz = bootstrap(exe, records, "max_personal", (ROOT / "scripts/max_personal.py").read_bytes(),
                        console=True)
        providers = MAX_PROVIDERS
        required = {*MAX_SOURCES, "playwright", "playwright._repo_version", "playwright.sync_api",
                    "playwright._impl._driver", "greenlet"}
        check(required <= pyz.toc.keys(), f"Missing MAX modules {required - pyz.toc.keys()}")
    else:
        pyz = bootstrap(exe, records, "__main__", sources["project_tracker/__main__.py"], console=False)
        providers = PROVIDERS
        check(PIN_MODULE in pyz.toc, "Missing embedded MAX manifest digest")
    totals, app, namespaces = Counter(), set(), set()
    for name, value in sorted(pyz.toc.items()):
        root = name.partition(".")[0]
        check(not any(name == p or name.startswith(p + ".") for p in EXCLUDED), f"Excluded import {name}")
        check(not ({"tests", "test", "qa", "testing", "benchmarks"} & set(name.lower().split("."))),
              f"QA module {name}")
        key = name.replace(".", "/") + ("/__init__.py" if value[0] else ".py")
        if value[0] == 3:
            check(not helper and root == APP and any(path.startswith(name.replace(".", "/") + "/") for path in sources),
                  f"Unrecognized namespace {name}")
            namespaces.add(name)
            continue
        check(value[0] in (0, 1), f"Unexpected PYZ entry type for {name}")
        if helper and name in MAX_SOURCES:
            check(value[0] == 0, f"Expected a single module for {name}")
            source = MAX_SOURCES[name].read_bytes()
        elif not helper and name == PIN_MODULE:
            check(value[0] == 0, "Expected a standalone MAX manifest module")
            source = f'MANIFEST_SHA = "{manifest_sha}"\n'.encode("ascii")
        elif not helper and root == APP:
            source = sources[key]
            app.add(key)
        elif root in sys.stdlib_module_names:
            source = (LIB / key).read_bytes()
        else:
            check(root in providers, f"Unexpected PYZ package {root}")
            source = recorded_file(records, key, providers[root]).read_bytes()
        same_code(name, pyz.extract(name), source)
        totals["stdlib" if root in sys.stdlib_module_names else root] += 1
    print("PYZ modules", len(pyz.toc), "namespaces", len(namespaces), "recompiled matches", sum(totals.values()))
    if helper:
        print("MAX entry point, guard, Windows profile and vault, Playwright and dependency code verified.")
        return
    required = {key for key in sources if key.endswith(".py")} - {
        "project_tracker/__main__.py", *(name.replace(".", "/") + ".py" for name in EXCLUDED_APP)}
    check(app == required, f"Unexpected application code set {app ^ required}")
    print("Embedded MAX manifest SHA-256 verified", manifest_sha)
    print("PYZ project and standard library", totals[APP], totals["stdlib"])
    print("Upstream library helpers included", ", ".join(name for name in
          ("doctest", "unittest", "reportlab.graphics.testshapes") if name in pyz.toc))
    for top, owner in sorted(PROVIDERS.items()):
        print("Approved import", top, "modules", totals[top], "provider", owner, md.version(owner))
    print("No project test modules, QA entry point, migration CLI, Playwright, pytest or build tools in PYZ.")


def stdlib_zip(path):
    with ZipFile(path) as z:
        check(len(z.namelist()) == len(set(z.namelist())), "Duplicate base_library entry")
        for name in z.namelist():
            check(re.fullmatch(r"(?:\w+/)*\w+\.pyc", name) and name.split("/")[0].split(".")[0]
                  in sys.stdlib_module_names, f"Non-library zip member {name}")
            data = z.read(name)
            check(data[:4] == importlib.util.MAGIC_NUMBER, f"Wrong Python format {name}")
            same_code(name, marshal.loads(data[16:]), (LIB / name[:-1]).read_bytes())
        print("base_library.zip standard library code matches", len(z.namelist()))


def release_files(bundle):
    # Walk with lstat before opening a PE, notice, manifest or ZIP. Reject reparse
    # points, hard links and non-regular files in either onedir distribution.
    files = build_max.tree(bundle)
    docs = [ROOT / "THIRD_PARTY_NOTICES.md", *(ROOT / "docs/licenses").glob("*.txt"),
            *(ROOT / "docs/user").glob("*.md"), ROOT / "docs/engineering/MACOS.md",
            ROOT / "docs/engineering/WINDOWS.md"]
    expected = {p.relative_to(ROOT).as_posix(): licenses.digest(p) for p in docs}
    actual = {key: sha for key, sha in files.items()
              if key != "ProjectTracker.exe" and not key.startswith(("_internal/", "MAX/"))}
    check(actual == expected, "Missing, changed or unexpected release files outside the runtime directories")
    check("ProjectTracker.exe" in files and "_internal/python312.dll" in files, "Incomplete GUI package")
    return files


def helper_manifest(bundle, files):
    table = {key.removeprefix("MAX/"): sha for key, sha in files.items()
             if key.startswith("MAX/") and key != "MAX/manifest.json"}
    check("ProjectTrackerMax.exe" in table and "MAX/manifest.json" in files, "Incomplete MAX package")
    # Reconstruct the exact representation written by build_max. This also
    # rejects duplicate JSON keys, an extra manifest member or a different schema.
    expected = json.dumps({"schema": 1, "files": table}, sort_keys=True, indent=2) + "\n"
    check((bundle / "MAX/manifest.json").read_bytes() == expected.encode(), "MAX file inventory mismatch")
    print("MAX manifest verified", len(table), "files. ProjectTrackerMax.exe SHA-256", table["ProjectTrackerMax.exe"])
    return files["MAX/manifest.json"], table


def helper_notices(folder, packages):
    docs = folder / "docs/licenses"
    original = ROOT / "docs/licenses"
    for name in ("MAX-Sender-1.0.0.txt", "OpenSSL-3.0.16.txt"):
        check((docs / name).read_bytes() == (original / name).read_bytes(), f"Changed MAX notice {name}")
    check((docs / "CPython.txt").read_bytes() == (PYTHON / "LICENSE.txt").read_bytes(), "MAX CPython license")
    embedded = (original / "Embedded-Windows.txt").read_text("utf-8")
    start = embedded.index("===== PyInstaller " + md.version("pyinstaller"))
    check((docs / "Embedded.txt").read_text("utf-8") == embedded[start:], "MAX embedded notices")
    driver = folder / build_max.DRIVER
    npm = (driver / "package/lib/utilsBundle.js.LICENSE").read_text("utf-8")
    check((docs / "Core.txt").read_text("utf-8") == build_max.extra_notices(npm), "MAX Playwright notices")
    for name in ("Tooling", "Runtime"):
        parts = [f"===== {key} =====\n\n{path.read_text('utf-8-sig')}\n"
                 for key, (path, _) in sorted(packages.items())
                 if ".dist-info/licenses/" in key and key.startswith("pyinstaller") == (name == "Tooling")]
        check(parts and (docs / f"{name}.txt").read_text("utf-8") == "\n".join(parts), f"MAX {name} notices")
    summary = (folder / "THIRD_PARTY_NOTICES.md").read_text("utf-8")
    links = set(re.findall(r"\]\(([^)]+)\)", summary))
    expected = {p.relative_to(folder).as_posix() for p in docs.glob("*.txt")}
    expected.update(build_max.DRIVER + "/" + name for name in build_max.FILES
                    if name.endswith(("LICENSE", "NOTICE", "ThirdPartyNotices.txt")))
    check(links == expected, "MAX attribution links do not match the supplied license files")


def helper_inventory(folder, files):
    # dependencies() validates wheel versions, RECORD, pinned Node and the
    # Chromium guard's exact Playwright/coreBundle revision without starting it.
    packages = build_max.dependencies()
    driver = {f"{build_max.DRIVER}/{name}": packages[f"playwright/driver/{name}"][1]
              for name in build_max.FILES}
    check({key: sha for key, sha in files.items() if key.startswith(build_max.DRIVER + "/")} == driver,
          "Changed MAX driver distribution")
    fixed = {"ProjectTrackerMax.exe", "_internal/base_library.zip", "THIRD_PARTY_NOTICES.md",
             *("docs/licenses/" + name for name in ("MAX-Sender-1.0.0.txt", "OpenSSL-3.0.16.txt",
                "CPython.txt", "Embedded.txt", "Core.txt", "Runtime.txt", "Tooling.txt"))}
    check(fixed <= files.keys(), "Missing MAX runtime or license file")
    native = files.keys() - fixed - driver.keys()
    check("_internal/python312.dll" in native and any(key.startswith("_internal/greenlet/") for key in native),
          "Missing MAX Python or greenlet binary")
    for key in sorted(native):
        path = Path(key)
        check(key.startswith("_internal/") and path.suffix.lower() in NATIVE
              and not re.search(r"vcruntime|msvcp\d+", key, re.I), f"Unexpected MAX file {key}")
        if key.startswith("_internal/greenlet/"):
            check(path.suffix == ".pyd" and packages[key.removeprefix("_internal/")][1] == files[key],
                  f"Changed MAX greenlet binary {key}")
        else:
            original = PYTHON / path.name if path.name in ("python3.dll", "python312.dll") else PYTHON / "DLLs" / path.name
            check(path.parent == Path("_internal") and original.is_file()
                  and licenses.digest(original) == files[key], f"Unexpected MAX binary {key}")
    stdlib_zip(folder / "_internal/base_library.zip")
    helper_notices(folder, packages)
    print("Verified MAX driver files", len(driver), "native files", len(native), "and helper licenses")


def inventory(bundle, records, sources):
    internal = bundle / "_internal"
    allowed = {
        "base_library.zip", "frontend/dist/app.css", "frontend/dist/app.js", "project_tracker/domain/templates.json",
        "pythonnet/runtime/Python.Runtime.xml", "pythonnet/runtime/Python.Runtime.deps.json",
        "webview/js/api.js", "webview/js/customize.js", "webview/js/finish.js", "webview/js/state.js",
        "webview/js/lib/dom_json.js",
        *{f"webview/lib/runtimes/{platform}/native/README.txt" for platform in ("win-arm64", "win-x86")},
    }
    native, assets, matched = Counter(), Counter(), set()
    for path in sorted(internal.rglob("*")):
        key, ext = path.relative_to(internal).as_posix(), path.suffix.lower()
        check(not (path.is_symlink() or path.is_junction()), f"Unexpected link {key}")
        if path.is_dir():
            continue
        check(ext not in NO_ASSETS and not re.search(
            r"vcruntime|msvcp\d+|darkgarden|reportlab/fonts/|webbrowserinterop|polyfill\.js|"
            r"(^|/)(tests?|qa|examples|node_modules)/", key, re.I), f"Excluded runtime file {key}")
        if ext in NATIVE:
            check(not re.search(r"/(?:win-arm64|win-x86|dlls/x86)/", key, re.I),
                  f"Non-x64 runtime file {key}")
            if key in records:
                provider = records[key][0]
                check(provider in PROVIDERS.values(), f"Build-only DLL supplied {key}")
                original = recorded_file(records, key, provider)
            else:
                provider = "CPython"
                original = PYTHON / key if key == "python312.dll" else PYTHON / "DLLs" / key
            sha = licenses.digest(path)
            check(original.is_file() and licenses.digest(original) == sha, f"Changed binary {key}")
            native[provider] += 1
            print("Native", sha, provider, key)
            continue
        if key.startswith("tzdata/"):
            check(key in records and ext not in {".py", ".pyc"}, f"Unexpected tzdata {key}")
            owner = "tzdata"
        else:
            check(key in allowed, f"Unexpected secondary payload {key}")
            matched.add(key)
            if key == "base_library.zip":
                stdlib_zip(path)
                continue
            if key.startswith("frontend/"):
                expected = licenses.digest(ROOT / key)
                check(licenses.digest(path) == expected, f"Changed UI bundle {key}")
                print("Local UI", key, expected)
                continue
            if key.startswith("project_tracker/"):
                check(path.read_bytes() == sources[key], "Changed project templates")
                continue
            if key.endswith("/README.txt"):
                check(path.read_text("utf-8") ==
                      "Directory lookup required by pywebview 6.2.1. Only the x64 loader is supplied.", key)
                continue
            owner = "pywebview" if key.startswith("webview/") else "pythonnet"
        original = recorded_file(records, key, owner)
        check(path.read_bytes() == original.read_bytes(), f"Changed runtime data {key}")
        assets[owner] += 1
    check(allowed == matched, f"Missing runtime files {allowed - matched}")
    loader = internal / "webview/lib/runtimes/win-x64/native/WebView2Loader.dll"
    check(native["pywebview"] == 3 and loader.is_file(),
          "Expected only Core, WinForms and Windows x64 WebView2 binaries")
    print("Verified native files", sum(native.values()), dict(native))
    print("Verified additional RECORD data files", dict(assets))
    print("No VCRUNTIME/MSVCP DLLs, extra executables, SDK loaders for other CPUs, font files or unknown assets.")


def notices(bundle, packages, records):
    licenses.verify_bundle(bundle)
    folder = bundle / "docs/licenses"
    notices_file = ROOT / "THIRD_PARTY_NOTICES.md"
    check(notices_file.read_bytes() == (bundle / notices_file.name).read_bytes(), "Notice differs")
    for path in sorted((ROOT / "docs/licenses").glob("*.txt")):
        check((folder / path.name).read_bytes() == path.read_bytes(), f"Missing or changed notice {path.name}")
        print("Notice", path.name, licenses.digest(path))
    runtime = (folder / "Runtime.txt").read_text("utf-8")
    tools = (folder / "Tooling.txt").read_text("utf-8")
    embedded = (folder / "Embedded-Windows.txt").read_text("utf-8")
    check((PYTHON / "LICENSE.txt").read_text("utf-8").strip() in runtime, "CPython license differs")
    for owner in sorted(set(PROVIDERS.values()) | {"pyinstaller"}):
        dist = packages[owner]
        if owner == "proxy-tools":
            check((folder / "proxy_tools-0.1.0.txt").is_file(), owner)
            continue
        texts = tools if owner == "pyinstaller" else runtime
        paths = [f for f in dist.files if licenses.NOTICE.search(f.name) and f.suffix not in {".py", ".pyc"}]
        check(paths, f"Missing license for {owner}")
        for f in paths:
            original = recorded_file(records, f.as_posix(), owner)
            check(original.read_text("utf-8-sig").strip() in texts, f"Incomplete package notice {owner} {f}")
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text("utf-8"))["packages"]
    for pkg in ("react", "react-dom", "scheduler", "lucide-react", "tailwindcss"):
        version = lock[f"node_modules/{pkg}"]["version"]
        check(f"===== {pkg} {version} /" in runtime, f"Missing UI notice {pkg}")
    for filename, first, last in [
        ("reportlab/pdfbase/_glyphlist.py", 3, 34), ("reportlab/lib/PyFontify.py", 29, 33),
        ("sqlalchemy/engine/processors.py", 2, 7), ("PIL/IcoImagePlugin.py", 16, 32),
        ("PIL/ImageCms.py", 5, 16), ("et_xmlfile/incremental_tree.py", 1, 39),
        ("Lib/logging/__init__.py", 1, 15), ("Lib/http/cookies.py", 2, 22), ("Lib/platform.py", 94, 110),
        ("Lib/tarfile.py", 5, 27), ("Lib/xml/etree/ElementTree.py", 46, 70),
        ("Lib/xml/etree/ElementPath.py", 23, 47), ("Lib/xmlrpc/client.py", 61, 86),
    ]:
        path = PYTHON / filename if filename.startswith("Lib/") else records[filename][1].locate()
        lines = path.read_text("utf-8").splitlines()[first - 1:last]
        notice = dedent("\n".join(re.sub("^# ?", "", line) for line in lines)).strip()
        check(notice in embedded, f"Missing embedded attribution {filename}")
    for term in ("Expat 2.7.1", "libmpdec", "Unicode data", "Mersenne Twister", "uvloop"):
        check(term in embedded, f"Missing CPython component notice {term}")
    print("Checked runtime package license texts, UI version labels, PyInstaller license and source attributions.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/ProjectTracker")
    opts = parser.parse_args()
    bundle = opts.bundle.absolute()
    check(bundle.is_relative_to(ROOT / "dist") and bundle.resolve(strict=True) == bundle,
          "Expected a local release in dist/ without directory links")
    check(sys.platform == "win32" and platform.machine() == "AMD64" and sys.maxsize > 2**32
          and platform.python_version() == "3.12.10" and Path(sys.prefix).resolve() == ROOT / ".venv",
          "Use the reviewed Windows x64 project environment.")
    files = release_files(bundle)
    manifest_sha, helper_files = helper_manifest(bundle, files)
    exe = bundle / "ProjectTracker.exe"
    print("Offline Windows x64 inventory", bundle.relative_to(ROOT).as_posix())
    print("CPython", platform.python_version(), "PyInstaller", md.version("pyinstaller"))
    print("ProjectTracker.exe SHA-256", licenses.digest(exe))
    print("Source, documentation, notices and frontend/dist compared with the current checkout.")
    packages, records = recorded_packages()
    sources = application_sources()
    archive(exe, records, sources, manifest_sha)
    inventory(bundle, records, sources)
    notices(bundle, packages, records)
    helper = bundle / "MAX"
    helper_inventory(helper, helper_files)
    archive(helper / "ProjectTrackerMax.exe", records, sources, manifest_sha, helper=True)
    check(build_max.tree(bundle) == files, "Distribution changed during audit")
    print("PASS Windows inventory against local CPython, installed RECORDs and release sources.")
    print("Scope excludes OS prerequisites, runtime behavior and independent upstream signature verification.")


if __name__ == "__main__":
    main()

"""PyInstaller 6.22.3 Windows x64, one folder. QA uses a separate entry point."""
from pathlib import Path
import os
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
qa = os.environ.get("PROJECT_TRACKER_QA_BUILD") == "1"
name = "ProjectTrackerQA" if qa else "ProjectTracker"
entry = root / ("scripts/g9_native.py" if qa else "src/project_tracker/__main__.py")
assets = [
    (str(root / "frontend/dist" / file), "frontend/dist") for file in ("app.js","app.css")
] + [(str(root / "src/project_tracker/domain/templates.json"), "project_tracker/domain")]
assets += collect_data_files("tzdata")
assets += collect_data_files("webview", subdir="js")
assets += collect_data_files("pythonnet", includes=["runtime/*.json"])
analysis = Analysis(
    [str(entry)], pathex=[str(root / "src")] + ([] if qa else [os.environ["PT_BUILD_MANIFEST_DIR"]]),
    datas=assets, binaries=[],
    hiddenimports=["sqlalchemy.dialects.sqlite.pysqlite", "webview.platforms.winforms",
                   "webview.platforms.edgechromium", "pythonnet", "clr", "tzdata"] + ([] if qa else ["pt_max_manifest"]),
    hookspath=[], runtime_hooks=[], excludes=[
        "webview.platforms.mshtml","webview.platforms.cocoa","webview.platforms.cef",
        "webview.platforms.qt","webview.platforms.gtk","tkinter","unittest.mock",
        "pytest","playwright","pip","setuptools","PyInstaller","IPython","numpy","pandas",
        "PIL.ImageMath","PIL.ImageTk","PIL.ImageShow","PIL.ImageGrab",
        *([] if qa else ["pypdf","project_tracker.infrastructure.migration",
                          "project_tracker.infrastructure.google_calendar","project_tracker.infrastructure.macos_max",
                          "project_tracker.infrastructure.macos_yandex","project_tracker.infrastructure.macos_vault"])
    ], noarchive=False, optimize=0
)

def allowed(row):
    filename = row[0].lower().replace(chr(92), "/")
    # Windows provides API sets and the UCRT. Hosted runner PATHs may expose extra SDK copies.
    leaf = filename.rsplit("/", 1)[-1]
    if leaf == "ucrtbase.dll" or leaf.startswith(("api-ms-win-", "ext-ms-win-")) and leaf.endswith(".dll"):
        return False
    return not (any(part in filename for part in (
        "reportlab/fonts/", "webbrowserinterop", "win-arm64/", "win-x86/",
        "ffi/dlls/x86/", "darkgarden", "webview/js/lib/polyfill.js"))
        or filename.endswith((".jar",".pfb",".pdb","vcruntime140.dll","vcruntime140_1.dll")))

analysis.datas = [item for item in analysis.datas if allowed(item)]
analysis.binaries = [item for item in analysis.binaries if allowed(item)]
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name,
          debug=False, strip=False, upx=False, console=qa, disable_windowed_traceback=True,
          uac_admin=False, icon="NONE")
collection = COLLECT(exe, analysis.binaries, analysis.datas, name=name, strip=False, upx=False)

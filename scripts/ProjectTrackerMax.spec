"""Isolated stdin/stdout helper for the optional Windows MAX integration."""
from pathlib import Path

root = Path(SPECPATH).parent
name = "ProjectTrackerMax"
analysis = Analysis(
    [str(root / "scripts/max_personal.py")], pathex=[str(root / "tests"), str(root / "src/project_tracker/infrastructure")],
    datas=[], binaries=[], hookspath=[], runtime_hooks=[],
    hiddenimports=["playwright._repo_version", "playwright.sync_api", "playwright._impl._driver"],
    excludes=["tkinter", "unittest.mock", "pytest", "pip", "setuptools", "PyInstaller",
              "webview", "project_tracker", "sqlalchemy", "PIL", "reportlab", "openpyxl"],
    noarchive=False, optimize=0,
)


def included(item):
    path = item[0].lower().replace(chr(92), "/")
    # Exclude SDK forwarders from the host. These APIs belong to Windows.
    leaf = path.rsplit("/", 1)[-1]
    if leaf == "ucrtbase.dll" or leaf.startswith(("api-ms-win-", "ext-ms-win-")) and leaf.endswith(".dll"):
        return False
    # The upstream hook collects all data, including install scripts and UIs.
    # build_max.py supplies a verified runtime subset after collection.
    return not path.startswith("playwright/") and not path.endswith(("vcruntime140.dll", "vcruntime140_1.dll"))


analysis.datas = [item for item in analysis.datas if included(item)]
analysis.binaries = [item for item in analysis.binaries if included(item)]
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, icon="NONE",
          debug=False, strip=False, upx=False, console=True, uac_admin=False)
collection = COLLECT(exe, analysis.binaries, analysis.datas, name=name, strip=False, upx=False)

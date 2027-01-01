"""Build locally with audited tools. A previous build is never removed."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qa",action="store_true",help="separate QA-only executable under .tools")
    parser.add_argument("--directory",type=Path,help="new output parent within dist or .tools")
    args = parser.parse_args()
    if sys.platform!="win32" or platform.machine()!="AMD64" or sys.maxsize<2**32:
        sys.exit("A native Windows x64 environment is required.")
    parent = ROOT / (".tools" if args.qa else "dist")
    if parent.is_symlink() or parent.is_junction():
        sys.exit("Unexpected destination link.")
    destination = (args.directory or parent).resolve()
    if not destination.is_relative_to(parent):
        sys.exit("Select a directory under the designated output root.")
    destination.mkdir(parents=True,exist_ok=True)
    name = "ProjectTrackerQA" if args.qa else "ProjectTracker"
    final = destination / name
    if os.path.lexists(final):
        sys.exit("Output exists. Use --directory with a new parent under the output root.")
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1",
               PROJECT_TRACKER_QA_BUILD="1" if args.qa else "0")
    env.pop("PYTHONPATH", None)
    def run(*cmd):
        subprocess.run(cmd, check=True, env=env, cwd=ROOT)
    run(sys.executable,"-m","pip","check")
    if not args.qa:
        run("npm.cmd","--prefix","frontend","run","build")
    run(sys.executable,"scripts/licenses.py")
    with tempfile.TemporaryDirectory(dir=destination, prefix=".pt-build-") as work:
        temp = Path(work)
        env["PYINSTALLER_CONFIG_DIR"] = str(temp/"cache")
        if not args.qa:
            sys.path[:0] = [str(ROOT/"scripts"), str(ROOT/"src")]
            import build_max
            from project_tracker.desktop.max_session import SOURCE_SHA
            for key, pin in SOURCE_SHA.items():
                if sha256((ROOT/key).read_bytes().replace(b"\r\n", b"\n")).hexdigest() != pin:
                    raise ValueError(f"Unreviewed helper source {key}")
            build_max.main(temp/"max-build")
            helper = temp/"max-build"/build_max.NAME
            digest = build_max.digest(helper/"manifest.json")
            (temp/"pt_max_manifest.py").write_text(f'MANIFEST_SHA = "{digest}"\n', encoding="ascii", newline="\n")
            env["PT_BUILD_MANIFEST_DIR"] = str(temp)
        run(sys.executable,"-m","PyInstaller","--log-level","WARN",
            "--distpath",str(temp/"outputs"),"--workpath",str(temp/"work"),
            "scripts/ProjectTracker.spec")
        bundle = temp/"outputs"/name
        # interop_dll_path looks up all three directories, even with a single x64 loader.
        for arch in ("win-arm64","win-x86"):
            folder = bundle/"_internal"/"webview"/"lib"/"runtimes"/arch/"native"
            folder.mkdir(parents=True,exist_ok=True)
            (folder/"README.txt").write_text(
                "Directory lookup required by pywebview 6.2.1. Only the x64 loader is supplied.",encoding="utf-8")
        shutil.copy2(ROOT/"THIRD_PARTY_NOTICES.md",bundle)
        for folder in ("licenses","user"):
            shutil.copytree(ROOT/"docs"/folder,bundle/"docs"/folder)
        if not args.qa:
            shutil.copytree(helper, bundle/"MAX", copy_function=shutil.copyfile)
            (bundle/"docs/engineering").mkdir()
            for doc in ("MACOS.md", "WINDOWS.md"):
                shutil.copyfile(ROOT/"docs/engineering"/doc, bundle/"docs/engineering"/doc)
        run(sys.executable,"scripts/licenses.py","--bundle",str(bundle))
        exe = bundle/(name+".exe")
        print(name, "EXE sha256",sha256(exe.read_bytes()).hexdigest())
        if not args.qa:
            from PyInstaller.archive.readers import CArchiveReader
            archive=CArchiveReader(str(exe))
            pyz=archive.open_embedded_archive("PYZ.pyz")
            blocked = ("playwright","pytest","PIL.ImageMath","project_tracker.infrastructure.migration","PyInstaller")
            if any(k==prefix or k.startswith(prefix+".") for prefix in blocked for k in pyz.toc):
                sys.exit("Unexpected QA, build or unused migration module.")
            omitted = {"__init__.py", "__main__.py", "migration.py", "google_calendar.py",
                       "macos_max.py", "macos_yandex.py", "macos_vault.py"}
            expected = {"project_tracker."+path.relative_to(ROOT/"src"/"project_tracker").with_suffix("").as_posix().replace("/",".")
                        for path in (ROOT/"src"/"project_tracker").rglob("*.py")
                        if path.name not in omitted}
            missing = expected.difference(pyz.toc)
            if missing:
                raise RuntimeError(f"Unbundled modules {sorted(missing)}")
            print("Bundled modules checked",len(pyz.toc),"application modules",len(expected))
        # A Windows 0700 temp directory inherits an owner-only ACL when renamed.
        # Publish freshly created files inheriting the final parent's permissions.
        shutil.copytree(bundle,final,copy_function=shutil.copyfile)
        for src in bundle.rglob("*"):
            if src.is_file() and sha256(src.read_bytes()).digest()!=sha256((final/src.relative_to(bundle)).read_bytes()).digest():
                sys.exit("Published file verification failed.")
    print("Built",final)


if __name__=="__main__":
    main()

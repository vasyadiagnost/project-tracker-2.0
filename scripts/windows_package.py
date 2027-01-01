"""Package an audited Windows folder, with the same portable payload for ZIP and EXE."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_max
from windows_setup import PACKAGE, PREFIX, MANIFEST, inspect_zip, require, plain


def package(directory):
    dest = directory.absolute()
    dist = ROOT / "dist"
    require(dest.is_relative_to(dist) and dest.resolve(strict=True) == dest, "Choose an existing folder in dist/")
    plain(dist, folder=True)
    for folder in dest.relative_to(dist).parts:
        dist /= folder
        plain(dist, folder=True)
    bundle = dest / "ProjectTracker"
    final = dest / PACKAGE
    sidecar = final.with_suffix(".zip.sha256")
    require(not any(os.path.lexists(f) for f in (final, sidecar)), "Output exists")
    before = build_max.tree(bundle)
    subprocess.run([sys.executable, "-I", "-B", "scripts/audit_windows.py", "--bundle", bundle],
                   check=True, cwd=ROOT)
    with tempfile.TemporaryDirectory(dir=dest, prefix=".pt-portable-") as work:
        path = Path(work) / PACKAGE
        with ZipFile(path, "x", ZIP_DEFLATED, compresslevel=7) as pack:
            ledger = {}
            for name in sorted(before):
                data = (bundle / name).read_bytes()
                require(hashlib.sha256(data).hexdigest() == before[name], "Input changed during packaging")
                ledger[name] = before[name]
                pack.writestr(PREFIX + name, data)
            start = ("# Project Tracker 2.0 · Windows x64\n\n"
                     "Распакуйте папку ProjectTracker целиком. Запустите ProjectTracker.exe от обычного пользователя.\n"
                     "Сохраните рядом с ним папки MAX, _internal и docs.\n\n"
                     "[Установка и обновление](docs/engineering/WINDOWS.md) · [Руководство](docs/user/README.md)\n").encode()
            ledger["README.md"] = hashlib.sha256(start).hexdigest()
            pack.writestr(PREFIX + "README.md", start)
            manifest = "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items()))
            pack.writestr(PREFIX + MANIFEST, manifest.encode("utf-8"))
        count, total = inspect_zip(path)
        require(build_max.tree(bundle) == before, "Bundle changed")
        digest = build_max.digest(path)
        with final.open("xb") as target, path.open("rb") as source:
            shutil.copyfileobj(source, target)
        require(build_max.digest(final) == digest, "Published ZIP mismatch")
        with sidecar.open("x", encoding="ascii", newline="\n") as record:
            record.write(f"{digest}  {PACKAGE}\n")
        print("Verified portable Windows package", count, "files", total, "bytes", digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    package(parser.parse_args().directory)

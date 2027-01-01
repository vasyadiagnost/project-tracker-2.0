"""Wrap the accepted Windows portable archive in a local, non-elevating extractor."""
import argparse
from hashlib import file_digest, sha256
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "ProjectTracker-2.0.0.dev1-windows-x64.zip"
SETUP = "ProjectTracker-Setup-x64.exe"
PREFIX = "ProjectTracker/"
MANIFEST = "MANIFEST.sha256"
EXECUTABLES = {"ProjectTracker.exe", "MAX/ProjectTrackerMax.exe", "MAX/_internal/playwright/driver/node.exe"}
REQUIRED = EXECUTABLES | {MANIFEST, "MAX/manifest.json", "_internal/frontend/dist/app.js",
                          "_internal/frontend/dist/app.css"}
MAX_SIZE = 512 * 1024**2
DEVICE = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|(?:COM|LPT)[0-9¹²³])")
BAD = {".bat", ".cmd", ".ps1", ".reg", ".com", ".vbs", ".scr", ".msi", ".hta", ".lnk",
       ".url", ".psm1", ".env", ".db", ".sqlite", ".sqlite3", ".ptbackup", ".log",
       ".key", ".pfx", ".p12", ".pem", ".dpapi", ".sealed", ".py", ".pyc"}
APP_MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity name="ProjectTracker.Extract" version="2.0.0.1" processorArchitecture="amd64" type="win32"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges>
      <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
    </requestedPrivileges></security>
  </trustInfo>
</assembly>
"""


def require(ok, message="Unexpected portable package contents"):
    if not ok:
        raise ValueError(message)


def plain(path, *, folder=False):
    s = path.lstat()
    require(not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(s.st_mode) if folder else stat.S_ISREG(s.st_mode) and s.st_nlink == 1),
            "Expected an ordinary local directory or file")


def digest(path):
    plain(path)
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def check_name(name):
    require(0 < len(name) < 240 and not re.search(r'[\\:*?"<>|\x00-\x1f\x7f]', name))
    require(name.startswith(("_internal/", "MAX/", "docs/")) or name in EXECUTABLES
            or name == MANIFEST or "/" not in name and name.endswith((".md", ".txt")))
    for part in name.split("/"):
        require(part and part == part.strip() and not part.endswith(".")
                and not DEVICE.fullmatch(part.split(".")[0].rstrip()))
    leaf = name.rsplit("/", 1)[-1].lower()
    require(not leaf.endswith(tuple(BAD)) and (not leaf.endswith(".exe") or name in EXECUTABLES))


def inspect_zip(path):
    """Validate metadata, member bodies and both ledgers before embedding a byte."""
    plain(path)
    require(0 < path.stat().st_size <= MAX_SIZE)
    files, names, folders = {}, set(), set()
    total = 0
    with ZipFile(path) as archive:
        require(not archive.comment and 0 < len(archive.filelist) <= 10000)
        for item in archive.infolist():
            require(item.orig_filename == item.filename and item.filename.startswith(PREFIX)
                    and not item.is_dir() and not item.flag_bits & ~0x800
                    and item.compress_type == ZIP_DEFLATED and not item.extra and not item.comment
                    and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                    and not item.external_attr & 0x410)  # directory or reparse point
            name = item.filename[len(PREFIX):]
            check_name(name)
            key = name.casefold()
            require(key not in names and key not in folders)
            names.add(key)
            for m in re.finditer("/", key):
                parent = key[:m.start()]
                require(parent not in names)
                folders.add(parent)
            total += item.file_size
            require(item.file_size <= MAX_SIZE and total <= 2 * 1024**3)
            if name in {MANIFEST, "MAX/manifest.json"}:
                require(item.file_size <= 4 * 1024**2)
            if name in EXECUTABLES:
                require(item.file_size > 0)
            with archive.open(item) as source:
                files[name] = file_digest(source, "sha256").hexdigest()
        require(REQUIRED <= files.keys(), "Portable package lacks required runtime files")
        expected = {key: value for key, value in files.items() if key != MANIFEST}
        lines = archive.read(PREFIX + MANIFEST).decode("utf-8").split("\n")
        require(lines.pop() == "" and len(lines) == len(expected))
        for line in lines:
            require(len(line) > 66 and line[64:66] == "  " and expected.pop(line[66:], None) == line[:64],
                    "Portable file manifest mismatch")
        helper = json.loads(archive.read(PREFIX + "MAX/manifest.json"))
        require(helper == {"schema": 1, "files": {
            key[4:]: value for key, value in files.items()
            if key.startswith("MAX/") and key != "MAX/manifest.json"
        }}, "MAX file manifest mismatch")
    return len(files), total


def check_image(exe, checksum, size):
    """Inspect the emitted PE and rehash the actual resource, without running it."""
    plain(exe)
    with exe.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as pe:
        header, = struct.unpack_from("<I", pe, 60)
        require(pe[:2] == b"MZ" and pe[header:header+6] == b"PE\0\0\x64\x86"
                and struct.unpack_from("<H", pe, header+24)[0] == 0x20B
                and struct.unpack_from("<H", pe, header+24+68)[0] == 2, "Expected x64 GUI executable")
        require(pe.find(b'level="asInvoker"') >= 0 and pe.find(checksum.encode("utf-16-le")) >= 0,
                "Missing permission manifest or checksum")
        marker = struct.pack("<I", size) + b"PK\x03\x04"
        offset = pe.find(marker)
        require(offset > 0, "Missing embedded archive")
        with memoryview(pe)[offset+4:offset+4+size] as payload:
            require(sha256(payload).hexdigest() == checksum, "Embedded archive mismatch")


def compile_setup(work, source_zip):
    plain(source_zip)
    require(0 < source_zip.stat().st_size <= MAX_SIZE, "Unexpected archive size")
    archive = work / "portable.zip"
    shutil.copyfile(source_zip, archive)
    checksum = digest(archive)
    size = archive.stat().st_size
    require(digest(source_zip) == checksum, "Archive changed")
    sidecar = source_zip.with_suffix(".zip.sha256")
    if os.path.lexists(sidecar):
        plain(sidecar)
        require(sidecar.read_text("ascii") == f"{checksum}  {source_zip.name}\n", "Archive checksum mismatch")
    count, total = inspect_zip(archive)
    print("Verified portable and MAX manifests:", count, "files,", total, "bytes. ZIP SHA256", checksum)
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    compiler = framework / "csc.exe"
    source = ROOT / "scripts/WindowsSetup.cs"
    plain(source)
    shutil.copyfile(source, work / "WindowsSetup.cs")
    (work / "app.manifest").write_text(APP_MANIFEST, encoding="ascii")
    (work / "Payload.cs").write_text(
        'internal static class Payload {\n'
        f'    internal const string SHA256 = "{checksum}";\n'
        f'    internal const long Length = {size}L, Expanded = {total}L;\n'
        f'    internal const int Count = {count};\n'
        '}\n', encoding="ascii")
    refs = ("mscorlib", "System", "System.Core", "System.Drawing", "System.Windows.Forms", "System.IO.Compression")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    env.update(TEMP=str(work), TMP=str(work), PATH=str(Path(env["SystemRoot"]) / "System32"))
    subprocess.run([compiler, "/noconfig", "/nostdlib+", "/nologo", "/target:winexe", "/platform:x64",
                    "/optimize+", "/warnaserror+", "/codepage:65001", "/win32manifest:app.manifest",
                    "/resource:portable.zip,Portable.zip,private", "/out:" + SETUP,
                    *["/reference:" + str(framework / (ref + ".dll")) for ref in refs],
                    "WindowsSetup.cs", "Payload.cs"], cwd=work, env=env, check=True, timeout=180)
    result = work / SETUP
    check_image(result, checksum, size)
    return result


def publish(source, destination):
    # A rename out of TemporaryDirectory would keep its restricted Windows ACL.
    # Create an exclusive sibling with inherited permissions before publication.
    pending = NamedTemporaryFile(dir=destination.parent, prefix=".pt-", suffix=".tmp", delete=False)
    path = Path(pending.name)
    try:
        with pending, source.open("rb") as stream:
            shutil.copyfileobj(stream, pending)
        require(digest(source) == digest(path), "Output copy mismatch")
        # On Windows rename must fail if a new destination appeared.
        path.rename(destination)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def build(directory):
    require(sys.platform == "win32" and sys.maxsize > 2**32, "Use native Windows x64")
    target = directory.absolute()
    dist = ROOT / "dist"
    require(target.is_relative_to(dist) and ".." not in target.parts, "Choose an existing folder inside dist")
    folder = dist
    plain(folder, folder=True)
    for part in target.relative_to(dist).parts:
        folder /= part
        plain(folder, folder=True)
    require(target.resolve(strict=True) == target, "Unexpected output path")
    exe = target / SETUP
    checksum_file = exe.with_suffix(".exe.sha256")
    require(not any(os.path.lexists(f) for f in (exe, checksum_file)), "Output exists")
    with TemporaryDirectory(prefix=".pt-setup-", dir=target) as folder:
        work = Path(folder)
        compiled = compile_setup(work, target / PACKAGE)
        sha = digest(compiled)
        (work / checksum_file.name).write_text(f"{sha}  {SETUP}\n", encoding="ascii", newline="\n")
        publish(compiled, exe)
        publish(work / checksum_file.name, checksum_file)
    require(digest(exe) == sha, "Published setup checksum mismatch")
    print("Statically checked Windows x64 setup:", SETUP, "SHA256", sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    build(parser.parse_args().directory)

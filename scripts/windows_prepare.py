"""Prepare the clean Windows build venv. Never execute an sdist or resolve unpinned dependencies."""
from http.client import HTTPSConnection
from importlib import metadata
import os
from pathlib import Path
import platform
import re
import ssl
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from macos import PROXY_ARCHIVE, make_proxy_wheel, require

HOST = "files.pythonhosted.org"
PROXY = ("/packages/f2/cf/77d3e19b7fabd03895caca7857ef51e4c409e0ca6b37ee6e9f7daa50b642/"
         "proxy_tools-0.1.0.tar.gz")


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def locked():
    bootstrap = ROOT / "requirements-bootstrap.lock"
    pip = re.fullmatch(r"pip==([0-9.]+) --hash=sha256:[0-9a-f]{64}", bootstrap.read_text("ascii").strip())
    require(pip, "Review bootstrap lock")
    pins = {"pip": pip[1]}
    wheels = []
    for line in (ROOT / "requirements-win.lock").read_text("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        if line == f"proxy_tools @ https://{HOST}{PROXY}#sha256={PROXY_ARCHIVE}":
            name, version = "proxy-tools", "0.1.0"
        else:
            pin = re.fullmatch(r"([a-zA-Z0-9][a-zA-Z0-9_.-]*)==([0-9]+(?:\.[0-9]+)*)", line)
            require(pin, "Expected exact Windows package versions")
            name, version = canonical(pin[1]), pin[2]
            require(name != "proxy-tools", "Expected the reviewed proxy_tools source")
            wheels.append(line)
        require(name not in pins, "Duplicate package in Windows lock")
        pins[name] = version
    require("proxy-tools" in pins and wheels, "Incomplete Windows lock")
    return bootstrap, wheels, pins


def proxy_wheel(work):
    # A single fixed origin, no redirects, no on-disk sdist. The shared wheel
    # builder checks both SHA-256 pins before including the pure Python module.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    conn = HTTPSConnection(HOST, timeout=30, context=context)
    try:
        conn.request("GET", PROXY)
        with conn.getresponse() as response:
            require(response.status == 200, "Could not retrieve the reviewed proxy_tools archive")
            raw = response.read(1_000_000)
            require(len(raw) < 1_000_000, "Unexpected proxy_tools archive size")
    finally:
        conn.close()
    wheel = work / "proxy_tools-0.1.0-py3-none-any.whl"
    make_proxy_wheel(raw, wheel)
    return wheel


def main():
    require(sys.platform == "win32" and platform.machine() == "AMD64" and sys.maxsize > 2**32
            and platform.python_version() == "3.12.10" and sys.implementation.name == "cpython",
            "Use Windows x64 with CPython 3.12.10")
    require(sys.flags.isolated and sys.prefix != sys.base_prefix and Path(sys.prefix).resolve() == ROOT / ".venv",
            "Run the project .venv Python with -I -B")
    bootstrap, wheels, pins = locked()
    with tempfile.TemporaryDirectory(prefix="pt-win-deps-") as folder:
        work = Path(folder)
        env = dict(os.environ, PIP_CONFIG_FILE=os.devnull, TMP=folder, TEMP=folder)
        pip = [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check",
               "--no-input", "--no-cache-dir"]
        install = [*pip, "install", "--only-binary=:all:", "--no-deps", "--no-compile"]
        public = [*install, "--index-url", "https://pypi.org/simple"]
        subprocess.run([*public, "--require-hashes", "-r", bootstrap], cwd=ROOT, env=env, check=True)
        subprocess.run([*public, *wheels], cwd=ROOT, env=env, check=True)
        subprocess.run([*install, "--no-index", proxy_wheel(work)], cwd=ROOT, env=env, check=True)
        subprocess.run([*pip, "check"], cwd=ROOT, env=env, check=True)
    installed = [(canonical(d.name), d.version) for d in metadata.distributions()]
    require(sorted(installed) == sorted(pins.items()), "Unexpected Windows package inventory")
    print("Windows x64 build environment verified", len(pins), "exact package versions")


if __name__ == "__main__":
    main()

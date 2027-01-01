"""Offline Windows x64 MAX helper build and static audit. Never run the helper or browser."""
import ast
import base64
from hashlib import file_digest
import importlib.metadata as md
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from PyInstaller.archive.readers import CArchiveReader


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist/max-build"
NAME = "ProjectTrackerMax"
DRIVER = "_internal/playwright/driver"
LICENSES = ROOT / "docs/licenses"
PYTHON = Path(sys.base_prefix)
NODE_SHA = "b1ace379282a421fdd144e7b4b6870bec23daba268f8919e3405b307d7c5500e"
VERSIONS = {"playwright": "1.66.1", "greenlet": "3.5.6", "typing-extensions": "4.16.0", "pyinstaller": "6.22.3",
            "pyinstaller-hooks-contrib": "2026.11"}
FILES = (
    "node.exe", "LICENSE", "package/cli.js", "package/package.json", "package/browsers.json",
    "package/index.js", "package/index.mjs", "package/LICENSE", "package/NOTICE",
    "package/ThirdPartyNotices.txt", "package/lib/bootstrap.js", "package/lib/package.js",
    "package/lib/coreBundle.js", "package/lib/utilsBundle.js", "package/lib/utilsBundle.js.LICENSE",
    "package/lib/serverRegistry.js", "package/lib/serverRegistry.js.LICENSE",
    "package/lib/webp_codec.wasm", "package/lib/webp_codec.LICENSE",
    "package/lib/tools/cli-client/help.json",
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def safe(path):
    info = path.lstat()
    check(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, f"Unexpected link {path.name}")
    check(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
          f"Unexpected file {path.name}")


def digest(path):
    safe(path)
    with path.open("rb") as fp:
        return file_digest(fp, "sha256").hexdigest()


def tree(folder):
    safe(folder)
    entries, pending = {}, [folder]
    while pending:
        for path in pending.pop().iterdir():
            safe(path)
            if path.is_dir():
                pending.append(path)
            else:
                entries[path.relative_to(folder).as_posix()] = digest(path)
    return entries


def dependencies():
    result = {}
    for name, version in VERSIONS.items():
        dist = md.distribution(name)
        check(dist.version == version, f"Review changed package {name}")
        for entry in dist.files or ():
            if ".." in entry.parts or entry.suffix == ".pyc" or entry.name == "RECORD":
                continue
            key = entry.as_posix()
            if name.startswith("pyinstaller") and ".dist-info/licenses/" not in key:
                continue
            path = Path(entry.locate())
            check(path.resolve().is_relative_to(ROOT / ".venv"), key)
            sha = digest(path)
            value = base64.urlsafe_b64encode(bytes.fromhex(sha)).decode().rstrip("=")
            check(entry.hash and entry.hash.mode == "sha256" and entry.hash.value == value, f"RECORD {key}")
            result[key] = path, sha
    constants = {node.targets[0].id: node.value.value
                 for node in ast.parse((ROOT / "tests/chromium_guard.py").read_text("utf-8")).body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)}
    check(constants["VERSION"] == VERSIONS["playwright"], "Guard Playwright version")
    check(result["playwright/driver/package/lib/coreBundle.js"][1] == constants["BUNDLE_SHA256"],
          "Guard coreBundle.js")
    check(result["playwright/driver/node.exe"][1] == NODE_SHA, "Review changed Node binary")
    return result


def write(path, text):
    with path.open("x", encoding="utf-8", newline="\n") as fp:
        fp.write(text)


def extra_notices(license_text):
    # The bundled coreBundle.js retains the upstream filenames but omits three
    # source headers. Use the corresponding unmodified local license templates.
    url = "https://github.com/microsoft/playwright/blob/main/packages/utils/third_party/"
    parts = ["Additional credits for packages/utils/third_party in coreBundle.js"]
    for module, package, marker, attribution in (
        ("pixelmatch.js", "yaml@2.9.0", "Permission to use, copy", "ISC\nCopyright (c) 2019, Mapbox"),
        ("extractZip.ts", "dotenv@17.4.2", "Redistribution and use",
         "BSD-2-Clause\nCopyright (c) 2014 Max Ogden and other contributors\nAll rights reserved."),
        ("lockfile.ts", "yauzl@3.4.0", "Permission is hereby granted",
         "MIT\nCopyright (c) 2018 Made With MOXY Lda <hello@moxy.studio>\nModifications copyright (c) Microsoft Corporation."),
    ):
        section = license_text.split(f"%% {package} NOTICES AND INFORMATION BEGIN HERE\n")[1]
        body = section[section.index(marker):].split("\n========", 1)[0]
        check(500 < len(body) < 1700, f"Review {module} credits")
        parts.append(f"{url}{module}\n{attribution}\n\n{body}")
    return "\n\n".join(parts) + "\n"


def notices(bundle, packages):
    folder = bundle / "docs/licenses"
    folder.mkdir(parents=True)
    for item in ("MAX-Sender-1.0.0.txt", "OpenSSL-3.0.16.txt"):
        shutil.copyfile(LICENSES / item, folder / item)
    shutil.copyfile(PYTHON / "LICENSE.txt", folder / "CPython.txt")
    embedded = (LICENSES / "Embedded-Windows.txt").read_text("utf-8")
    write(folder / "Embedded.txt", embedded[embedded.index("===== PyInstaller 6.22.3"):])
    runtime, tooling = [], []
    for key, (src, _) in sorted(packages.items()):
        if ".dist-info/licenses/" in key:
            group = tooling if key.startswith("pyinstaller") else runtime
            group.append(f"===== {key} =====\n\n{src.read_text('utf-8-sig')}\n")
    check(len(runtime) >= 4 and len(tooling) >= 2, "Missing wheel notices")
    write(folder / "Runtime.txt", "\n".join(runtime))
    write(folder / "Tooling.txt", "\n".join(tooling))
    base = bundle / DRIVER
    npm = (base / "package/lib/utilsBundle.js.LICENSE").read_text("utf-8")
    write(folder / "Core.txt", extra_notices(npm))
    modules = sorted(set(re.findall(r"^%% (\S+) NOTICES AND INFORMATION BEGIN HERE",
                                    npm + "\n" + (base / "package/lib/serverRegistry.js.LICENSE").read_text("utf-8"), re.M)))
    node = re.findall(r"^- (.+?), located at ", (base / "LICENSE").read_text("utf-8"), re.M)
    check(len(modules) >= 80 and len(node) >= 40, "Review nested component notices")
    summary = f"""# Project Tracker MAX · Windows x64

Сохраните документы вместе с приложением. Тексты лицензий относятся к указанным компонентам.

* [MAX Sender 1.0.0](docs/licenses/MAX-Sender-1.0.0.txt) · MIT, Copyright (c) 2026 vasyadiagnost. Включена адаптация отдельных фрагментов.
* [CPython 3.12.10](docs/licenses/CPython.txt), [дополнительные уведомления](docs/licenses/Embedded.txt) и [OpenSSL 3.0.16](docs/licenses/OpenSSL-3.0.16.txt).
* [Playwright Python 1.66.1, greenlet 3.5.6 и typing-extensions 4.16.0](docs/licenses/Runtime.txt) · Apache-2.0, MIT и PSF-2.0.
* [PyInstaller 6.22.3 и hooks 2026.11](docs/licenses/Tooling.txt) · используется штатный загрузчик с Bootloader Exception и runtime hooks под Apache-2.0.
* [Node.js 26.15.1 и встроенные компоненты]({DRIVER}/LICENSE). Двоичный файл поставляется в составе Windows wheel Playwright.
* Playwright Core 1.66.1 · [LICENSE]({DRIVER}/package/LICENSE), [NOTICE]({DRIVER}/package/NOTICE), [третьи стороны]({DRIVER}/package/ThirdPartyNotices.txt), [дополнительные уведомления](docs/licenses/Core.txt). Включены только выбранные файлы среды выполнения.
* [utilsBundle]({DRIVER}/package/lib/utilsBundle.js.LICENSE), [serverRegistry]({DRIVER}/package/lib/serverRegistry.js.LICENSE), [WebP и Emscripten]({DRIVER}/package/lib/webp_codec.LICENSE).
* Microsoft Edge и системная среда MSVC x64 устанавливаются отдельно.

## Пакеты npm в уведомлениях Playwright

{", ".join(modules)}

## Компоненты в уведомлении Node.js

{", ".join(node)}
"""
    write(bundle / "THIRD_PARTY_NOTICES.md", summary)
    print("Notices, npm package versions", len(modules), "Node.js components", len(node))


def verify_archive(bundle, packages):
    archive = CArchiveReader(str(bundle / (NAME + ".exe")))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    expected = {"chromium_guard", "windows_vault", "windows_profiles", "playwright", "playwright._repo_version", "playwright.sync_api",
                "playwright._impl._driver", "greenlet"}
    check(expected.issubset(pyz.toc) and "max_personal" in archive.toc, "Missing guard, helper or runtime")
    required = {"chromium_guard", "windows_vault", "windows_profiles", "playwright", "greenlet", "typing_extensions"}
    unknown = {m.split(".", 1)[0] for m in pyz.toc} - sys.stdlib_module_names - required
    check(not unknown, f"Review unexpected modules {sorted(unknown)}")
    for key, sha in tree(bundle).items():
        path = Path(key)
        if key in (NAME + ".exe", "_internal/base_library.zip"):
            continue
        if key.startswith("_internal/greenlet/") and path.suffix == ".pyd":
            check(sha == packages[key.removeprefix("_internal/")][1], key)
        else:
            check(path.suffix.lower() in (".pyd", ".dll") and "vcruntime" not in path.name.lower(), key)
            originals = [p / path.name for p in (PYTHON, PYTHON / "DLLs")]
            check(any(src.is_file() and digest(src) == sha for src in originals), key)
    print("Static archive check, PYZ modules", len(pyz.toc))


def main(output=OUT):
    check(sys.platform == "win32" and platform.machine() == "AMD64" and sys.maxsize > 2**32
          and platform.python_version() == "3.12.10" and Path(sys.prefix).resolve() == ROOT / ".venv",
          "Use the reviewed Windows x64 project environment.")
    for path in (output.parent, output):
        path.mkdir(exist_ok=True)
        safe(path)
    final = output / NAME
    check(not os.path.lexists(final), "Existing MAX build. Preserve it before rebuilding.")
    packages = dependencies()
    inputs = [ROOT / "scripts/max_personal.py", ROOT / "tests/chromium_guard.py",
              ROOT / "src/project_tracker/infrastructure/windows_vault.py",
              ROOT / "src/project_tracker/infrastructure/windows_profiles.py", ROOT / "scripts/ProjectTrackerMax.spec"]
    sources = [digest(src) for src in inputs]
    with TemporaryDirectory(dir=output, prefix=".pt-max-") as work:
        temp = Path(work)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0",
                   TEMP=work, TMP=work, PYINSTALLER_CONFIG_DIR=str(temp / "cache"))
        subprocess.run([sys.executable, "-B", "-m", "PyInstaller", "--log-level", "WARN",
                        "--distpath", str(temp / "out"), "--workpath", str(temp / "work"), str(inputs[-1])],
                       cwd=ROOT, env=env, check=True)
        check(sources == [digest(src) for src in inputs], "Source changed during the build")
        bundle = temp / "out" / NAME
        verify_archive(bundle, packages)
        for key in FILES:
            src, expected = packages["playwright/driver/" + key]
            target = bundle / DRIVER / key
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            check(digest(target) == expected, key)
        notices(bundle, packages)
        checks = tree(bundle)
        manifest = bundle / "manifest.json"
        write(manifest, json.dumps({"schema": 1, "files": checks}, sort_keys=True, indent=2) + "\n")
        checks["manifest.json"] = digest(manifest)
        # Ordinary inherited ACLs for the published tree. Never replace a previous output.
        shutil.copytree(bundle, final, copy_function=shutil.copyfile)
        check(tree(final) == checks, "Published folder changed")
    print(NAME + ".exe SHA256", checks[NAME + ".exe"])
    print("manifest.json SHA256", checks["manifest.json"])
    print("Verified", len(checks), "files in", final)


if __name__ == "__main__":
    main()

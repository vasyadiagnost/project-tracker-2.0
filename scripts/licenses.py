"""Reproduce the Windows dependency inventory from installed packages, offline."""

import argparse
import base64
import hashlib
import importlib.metadata as md
import json
import platform
import re
import sys
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT / "docs/licenses"
FRONT = ROOT / "frontend"
PY_ROOTS = {"sqlalchemy", "pywebview", "openpyxl", "reportlab", "tzdata", "greenlet"}
SPECIAL = {
    ("clr-loader", "0.3.1"): "MIT",
    ("proxy-tools", "0.1.0"): "MIT + BSD-3-Clause (Werkzeug)",
    ("colorama", "0.4.6"): "BSD-3-Clause",
    ("reportlab", "5.2.0"): "BSD-3-Clause",
    ("pywebview", "6.2.1"): "BSD-3-Clause",
    ("pyinstaller", "6.22.3"): "GPL-2.0-or-later + Bootloader Exception, Apache-2.0",
    ("pyinstaller-hooks-contrib", "2026.11"): "GPL-2.0-or-later, runtime hooks Apache-2.0",
}
PERMISSIVE = {
    "MIT", "MIT-CMU", "ISC", "0BSD", "MIT-0", "BlueOak-1.0.0", "Apache-2.0",
    "BSD-2-Clause", "BSD-3-Clause", "PSF-2.0", "Apache-2.0 OR BSD-2-Clause",
    "MIT AND PSF-2.0",
}
SDK = {
    "0937030efc718f3da77c5e0978fb5046e381d0bb7b01acaad31a535a1b588a33",
    "eb5335edeaa6f2122c044e82aab2351dc8c9b4e0fe5e578c71922fb61be285e7",
    "04814b2c59314c6452d61b821a4a3a5c5f8e8577b55b985f6a7a4b59f8907ec5",
    "8219a3135436c147f8eb02fb831e99596103eebc18b6d7b794ca93f4c67018a2",
    "c48f8d729dc531288d2c53a6241effe7922ed1b947850b2442008a945c098c48",
}
NOTICE = re.compile(r"^(licen[cs]e|copying|copyright|notice|thirdpartynotices)|\.license$", re.I)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runtime_deps(packages):
    todo, required = list(PY_ROOTS), set()
    while todo:
        key = todo.pop()
        if key in required:
            continue
        required.add(key)
        for item in packages[key].requires or ():
            req = Requirement(item)
            if not req.marker or req.marker.evaluate():
                name = canonicalize_name(req.name)
                if packages[name].version not in req.specifier:
                    raise ValueError(f"{key} requires {req}")
                todo.append(name)
    return required


def record_hash(file):
    sha = digest(file.locate())
    encoded = base64.urlsafe_b64encode(bytes.fromhex(sha)).decode().rstrip("=")
    if not file.hash or file.hash.mode != "sha256" or file.hash.value != encoded:
        raise ValueError(f"RECORD mismatch: {file}")
    return sha


def inventory():
    if sys.prefix == sys.base_prefix or sys.platform != "win32":
        raise SystemExit("Use the Windows project virtual environment")
    packages = {canonicalize_name(p.name): p for p in md.distributions()}
    runtime = runtime_deps(packages)
    lock = FRONT / "package-lock.json"
    nodes = json.loads(lock.read_text(encoding="utf-8"))["packages"]
    table, native, issues = [], [], []
    texts = {"Runtime": [], "Tooling": []}

    def add(group, package, text):
        texts[group].append(f"===== {package} =====\n\n{text.strip()}\n")

    py = platform.python_version()
    add("Runtime", f"CPython {py}", (Path(sys.base_prefix) / "LICENSE.txt").read_text("utf-8"))
    sdk_hashes = set()
    for key, dist in sorted(packages.items()):
        group = "Runtime" if key in runtime else "Tooling"
        name, version = dist.name, dist.version
        override = SPECIAL.get((key, version))
        license_id = override or dist.metadata.get("License-Expression") or dist.metadata.get("License", "?")
        if not override and license_id not in PERMISSIVE:
            issues.append(f"{name} {version} · проверить лицензию")
        count = 0
        for f in sorted(dist.files or (), key=str):
            if ".." in f.parts:
                continue
            if group == "Runtime" and f.suffix.lower() in {".dll", ".pyd", ".jar"}:
                sha = record_hash(f)
                native.append(f"| {name} | `{f}` | `{sha}` |")
                if "webview2" in f.name.lower():
                    sdk_hashes.add(sha)
            if NOTICE.search(f.name) and not f.name.endswith((".py", ".pyc")):
                record_hash(f)
                add(group, f"{name} {version} / {f}", f.locate().read_text("utf-8-sig"))
                count += 1
            if str(f) == "proxy_tools/__init__.py":
                if record_hash(f) != "d1539d95e1a713c068ca81d42e047b2c76568964cf277596d4e19efb22f476be":
                    issues.append("proxy_tools · изменился исходник")
                count += 1
        if count == 0:
            issues.append(f"{name} · отсутствует текст лицензии")
        table.append(f"| PyPI | {name} | {version} | {license_id} | {group} | {count} |")
    if sdk_hashes != SDK:
        issues.append("Microsoft.Web.WebView2 · DLL отличаются от 1.0.3856.49")

    installed = 0
    for key, pkg in sorted(nodes.items()):
        if not key:
            continue
        name = key.split("node_modules/")[-1]
        group = "Tooling" if pkg.get("dev") or name.startswith("@types/") or name == "csstype" else "Runtime"
        if name == "tailwindcss":  # CSS base rules in the built UI
            group = "Runtime"
        version, license_id = pkg["version"], pkg.get("license", "?")
        if license_id not in PERMISSIVE and not (
            name.startswith("lightningcss") and license_id == "MPL-2.0" and group == "Tooling"
        ):
            issues.append(f"{name} {version} · проверить лицензию")
        path = (FRONT / key).resolve()
        if not path.is_relative_to(FRONT / "node_modules"):
            raise ValueError(f"Invalid lock path {key}")
        count = 0
        meta = path / "package.json"
        if meta.is_file():
            installed += 1
            info = json.loads(meta.read_text(encoding="utf-8"))
            if info["name"] != name or info["version"] != version or info.get("license") != license_id:
                issues.append(f"{name} · метаданные не совпали с lock")
            for f in sorted(path.iterdir()):
                if f.is_file() and NOTICE.search(f.name):
                    if not f.resolve().is_relative_to(path):
                        raise ValueError(f"External notice {f}")
                    add(group, f"{name} {version} / {f.name}", f.read_text("utf-8-sig"))
                    count += 1
            if not count and group == "Runtime":
                issues.append(f"{name} · отсутствует текст лицензии")
        else:
            if not pkg.get("optional"):
                issues.append(f"{name} · обязательный пакет не установлен")
            group = "Lock"
        table.append(f"| npm | {name} | {version} | {license_id} | {group} | {count} |")

    for name in ("Runtime", "Tooling"):
        (DEPS / f"{name}.txt").write_text("\n".join(texts[name]), encoding="utf-8", newline="\n")
    report = ROOT / "docs/engineering/DEPENDENCY_LICENSES.md"
    overview = f"Python {py} · {len(packages)} пакетов, из них {len(runtime)} зависимостей приложения. npm · {installed} установлено, {len(nodes)-1} в lock."
    report.write_text(
        "# Лицензии зависимостей · Windows x64\n\n" + overview +
        f"\n\nSHA256 `frontend/package-lock.json` · `{digest(lock)}`\n\n" +
        REVIEW + "\n\n## Отклонения автоматической проверки\n\n" +
        ("\n".join("- " + i for i in issues) or "Не выявлены. Ограничения ручной проверки указаны выше.") +
        "\n\n## Зависимости\n\n| Источник | Имя | Версия | Лицензия | Группа | Текстов |\n"
        "|---|---|---|---|---|---|\n" + "\n".join(table) +
        "\n\n## Вложенные двоичные файлы установленных библиотек\n\n"
        "| Пакет | Файл | SHA256 |\n|---|---|---|\n" + "\n".join(native) + "\n",
        encoding="utf-8", newline="\n",
    )
    print(overview)
    for issue in issues:
        print(issue)
    return bool(issues)


def verify_bundle(path):
    if not path.is_dir():
        raise SystemExit("Provide an unpacked Windows distribution directory")
    files = [p for p in path.rglob("*") if p.is_file()]
    for source in [ROOT / "THIRD_PARTY_NOTICES.md", *DEPS.glob("*.txt")]:
        if not any(f.name == source.name and digest(f) == digest(source) for f in files):
            raise SystemExit(f"Missing or modified notice: {source.name}")
    found = set()
    for f in files:
        name = f.name.lower()
        if "webview2" in name and name.endswith(".dll"):
            found.add(digest(f))
        if ("reportlab/fonts/" in f.as_posix().lower() or name.startswith(("darkgarden", "webbrowserinterop"))
                or name.endswith((".pfb", ".jar")) or name == "polyfill.js"):
            raise SystemExit(f"Excluded asset present: {f.relative_to(path)}")
    if len(found) < 3 or not found.issubset(SDK):
        raise SystemExit("Missing or unexpected WebView2 SDK binaries")
    print(f"Checked notices, excluded asset names and WebView2 DLLs among {len(files)} files.")


REVIEW = """## Методика и границы

Из корня после установки фиксированных версий выполнить `.venv\\Scripts\\python scripts/licenses.py`. Для проверки распакованной сборки повторить с `--bundle dist/ProjectTracker`. Эта проверка сверяет внешние файлы, без распаковки исполняемых модулей.

Runtime охватывает транзитивное замыкание активных требований Python для приложения, фактически включённый в сборку greenlet, а также React, его зависимости, иконки и Tailwind CSS. Tooling включает среду разработки, тесты, типы и сборку. Lock учитывает опциональные пакеты других платформ только по метаданным. Тексты из дистрибутивов сохранены в [docs/licenses](../licenses). Для Python проверены SHA256 лицензий и перечисленных двоичных файлов по RECORD. Для npm сверены имя, версия и лицензия с lock. Это проверка согласованности, отдельная от проверки происхождения скачанных архивов.

## Решения для текущих версий

- React и Tailwind используют MIT. Lucide включает значки Feather под MIT наряду с ISC. Оба уведомления сохранены. Файлы чужих приложений, PRO и наборы демо не нужны.
- Сборка использует Lightning CSS (MPL-2.0) как локальный инструмент преобразования CSS. Не включать сам инструмент или его код в приложение. Для трёх сборочных пакетов WASM (@tailwindcss/oxide-wasm32-wasi, @napi-rs/wasm-runtime, @tybys/wasm-util) декларация MIT в package.json и lock, отдельного LICENSE в архиве нет.
- [PyInstaller](https://pyinstaller.org/en/stable/license.html) и обычные hooks остаются в среде разработки. Проверены COPYING.txt и LICENSE пакетов. Для неизменённого загрузчика в составе программы действует Bootloader Exception. Runtime hooks имеют Apache-2.0. Не поставлять изменённый сборщик или отдельный загрузчик.
- [SDK WebView2 1.0.3856.49](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49) имеет BSD-3-Clause. SHA256 официального nupkg `bc0f76eb911b569838dc4aa8f8d325269b966bedb592863d26211aef3a099f1a`. Пять встроенных в pywebview DLL сверены с net462 и тремя native loaders из NuGet. Сохранены LICENSE и NOTICE. В Windows x64 нужны Core, WinForms и x64 loader. [Evergreen Runtime](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) устанавливается отдельно. Из сборки исключить Android JAR, старые WebBrowserInterop и polyfill для MSHTML.
- [proxy_tools](https://github.com/jtushman/proxy_tools/blob/master/proxy_tools/__init__.py) 0.1.0 · SHA256 sdist `ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010`. Заголовок модуля указывает BSD и происхождение из Werkzeug, metadata указывает MIT. Установленный файл совпал с blob `ea266c8f49da949ec6199a616609637c9aab3fb8`. Отдельного LICENSE пакет не содержит. Сохранены обе атрибуции и текст [BSD из Werkzeug 0.9.4](https://github.com/pallets/werkzeug/blob/0.9.4/LICENSE) (blob `8ced02b25e18e4109806779242c0492928ae65b8`). Точный исходный релиз Werkzeug автор не указал.
- ReportLab имеет BSD-3-Clause. Вложенные шрифты с собственными условиями, включая GPL DarkGarden, исключать целиком. В Pillow выбрана FTL для FreeType, liblzma имеет 0BSD. Уведомления для кодеков сохранены в Runtime.txt. Упомянутые в лицензии xz инструменты командной строки не входят в используемый модуль.
- Для поставки нужны [уведомления](../../THIRD_PARTY_NOTICES.md) и тексты. Состав готовой сборки проверять отдельно, включая системные DLL, CRT и выбранный PDF-шрифт. Для macOS повторить проверку на нативной среде с PyObjC. Условия исходного проекта остаются за владельцем."""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    if args.bundle:
        verify_bundle(args.bundle)
    else:
        raise SystemExit(inventory())

"""Publish local reports without overwriting an existing file or exposing a partial one."""
import csv
from datetime import date
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile
from threading import Lock
from unicodedata import category, normalize
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet._writer import WorksheetWriter
from openpyxl.writer.excel import ExcelWriter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont, TTFontParser

from .pdf_report import render


def _directory(root):
    if (not root.is_absolute() or ".." in root.parts or root.anchor.startswith(("//", "\\\\"))
            or ":" in str(root)[len(root.anchor):]):
        raise ValueError("Нужна локальная папка отчётов без перехода к родительской папке")
    for folder in (*reversed(root.parents), root):
        if folder.is_symlink() or folder.is_junction():
            raise ValueError("В пути отчёта недопустимы ссылки и соединения каталогов")
        if not folder.exists():
            folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Проверьте папку отчётов")
    return root.lstat()


def _publish(root, info, name, content):
    if not os.path.samestat(info, _directory(root)):
        raise ValueError("Папка отчётов изменилась во время экспорта")
    target = root / name
    with NamedTemporaryFile(dir=root, prefix=".pt-", suffix=".part", delete=False) as out:
        stage = Path(out.name)
        identity = os.fstat(out.fileno())
        try:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            if not os.path.samestat(info, _directory(root)) or not os.path.samestat(identity, stage.lstat()):
                raise ValueError("Путь к отчёту изменился во время записи")
            # Windows rename and POSIX hard-link creation both fail on an existing destination.
            if os.name == "nt":
                os.rename(stage, target)
            else:
                os.link(stage, target, follow_symlinks=False)
        finally:
            out.close()
            try:
                if os.path.samestat(info, root.lstat()) and os.path.samestat(identity, stage.lstat()):
                    stage.unlink()
            except FileNotFoundError:
                pass
    return target


class _MemoryWriter(ExcelWriter):
    """Keep sheet XML in memory, including on failure. Only plain sheets, no drawings."""

    def write_worksheet(self, ws):
        with BytesIO() as data:
            writer = WorksheetWriter(ws, out=data)
            writer.write()
            ws._rels = writer._rels
            self._archive.writestr(ws.path[1:], data.getvalue())
            self.manifest.append(ws)


def _parts(value):
    """Do not let openpyxl silently truncate long fields at Excel's cell limits."""
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]",
                   lambda match: ascii(match.group())[1:-1], value)
    if len(value) <= 16383 and value.count("\n") <= 253:
        yield value
        return
    start = units = lines = 0
    for index, char in enumerate(value):
        size = 1 if ord(char) <= 0xFFFF else 2
        if units + size > 32767 or (char == "\n" and lines == 253):
            yield value[start:index]
            start = index
            units = lines = 0
        units += size
        lines += char == "\n"
    yield value[start:]


def _formula_prefix(value):
    """Some spreadsheet importers skip whitespace, BOM and invisible controls."""
    for char in value:
        if char in "\t\r\n":
            return True
        if char.isspace() or category(char) in ("Cf", "Cc"):
            continue
        return normalize("NFKC", char).startswith(("=", "+", "-", "@", "−"))
    return False


def _csv(report):
    # UTF-8 signature and semicolon delimiter for Russian spreadsheet locales.
    # Quoting alone does not prevent spreadsheet formulas after CSV parsing.
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    columns = report["columns"]
    if not columns:
        raise ValueError("Нет заголовков отчёта")

    def write(row):
        if len(row) != len(columns):
            raise ValueError("Число полей не совпадает с заголовками отчёта")
        writer.writerow("'" + field if _formula_prefix(field) else field for field in row)

    write(columns)
    for row in report["rows"]:
        write(row)
    return stream.getvalue().encode("utf-8-sig")


def _json(report):
    # Preserve the literal strings in structured data. Exclude bridge metadata.
    fields = ("title", "as_of", "columns", "rows", "kpi", "summary")
    data = {field: report[field] for field in fields}
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


def _text(cell, value):
    cell.value = value
    # Force inline strings even for formulas, Excel error tokens and URLs.
    cell.data_type = "s"
    if _formula_prefix(value):
        cell.quotePrefix = True


def _xlsx(report):
    # v1 ReportExporter: title, metadata, headings on row four, wrapping, frozen filter.
    book = Workbook()
    sheet = book.active
    sheet.title = "Задачи"
    columns = report["columns"]
    if not 1 <= len(columns) <= 16384:
        raise ValueError("Проверьте число колонок отчёта")
    summary = book.create_sheet("Сводка")
    continuation = None
    heading = PatternFill("solid", fgColor="12685F")
    bold = Font(bold=True, color="FFFFFF")
    wrapped = Alignment(vertical="top", wrap_text=True)
    stripe = PatternFill("solid", fgColor="EFF6F5")

    def write(ws, i, j, value):
        nonlocal continuation
        cell = ws.cell(i, j)
        cell.alignment = wrapped
        parts = _parts(value)
        _text(cell, next(parts))
        for index, part in enumerate(parts, 2):
            if continuation is None:
                continuation = book.create_sheet("Продолжения")
                continuation.append(["Ячейка", "Часть", "Продолжение текста"])
                continuation.column_dimensions["A"].width = 28
                continuation.column_dimensions["C"].width = 110
                continuation.freeze_panes = "A2"
            n = continuation.max_row + 1
            continuation.cell(n, 1, f"{ws.title}!{cell.coordinate}")
            continuation.cell(n, 2, index)
            _text(continuation.cell(n, 3), part)
        return cell

    title = write(sheet, 1, 1, report["title"])
    title.font = Font(size=15, bold=True, color="12685F")
    sheet.row_dimensions[1].height = 28
    last = get_column_letter(len(columns))
    if len(columns) > 1:
        sheet.merge_cells(f"A1:{last}1")
    write(sheet, 2, 1, f"Срез на {report['as_of']}")
    write(sheet, 2, 2, f"Строк в отчёте — {len(report['rows'])}")
    sheet.freeze_panes = "A5"
    sheet.auto_filter.ref = f"A4:{last}{len(report['rows'])+4}"
    sheet.row_dimensions[4].height = 35
    for j, key in enumerate(columns, 1):
        label = write(sheet, 4, j, key)
        label.fill, label.font = heading, bold
        sheet.column_dimensions[get_column_letter(j)].width = 38 if j in (1, 2, 10, 13, 39) else max(18, min(32, len(key)+5))
    for i, row in enumerate(report["rows"], 5):
        if len(row) != len(columns):
            raise ValueError("Число полей не совпадает с заголовками отчёта")
        for j, value in enumerate(row, 1):
            cell = write(sheet, i, j, value)
            if i % 2 == 0:
                cell.fill = stripe
    summary.column_dimensions["A"].width = 115
    for i, line in enumerate(report["summary"].split("\n"), 1):
        cell = write(summary, i, 1, line)
        if i == 1 or line.startswith("- ["):
            cell.fill, cell.font = heading, bold
    if continuation:
        write(sheet, 3, 1, "Длинные поля дополнены на листе «Продолжения».")
        if len(columns) > 1:
            sheet.merge_cells(f"A3:{last}3")
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        _MemoryWriter(book, archive).write_data()
    return buffer.getvalue()


_PDF_LOCK = Lock()


def _fonts(*, bold=False):
    if sys.platform == "win32":
        from ctypes import create_unicode_buffer, windll
        folder = create_unicode_buffer(260)
        if windll.shell32.SHGetFolderPathW(None, 0x14, None, 0, folder) == 0:  # CSIDL_FONTS
            for name in (("arialbd.ttf", "calibrib.ttf", "tahomabd.ttf") if bold else
                         ("arial.ttf", "calibri.ttf", "tahoma.ttf")):
                yield Path(folder.value) / name
    elif sys.platform == "darwin":
        for name in (("Arial Bold.ttf", "Tahoma Bold.ttf") if bold else ("Arial.ttf", "Tahoma.ttf")):
            yield Path("/System/Library/Fonts/Supplemental") / name
    else:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        yield Path("/usr/share/fonts/truetype/dejavu") / name
        yield Path("/usr/share/fonts/dejavu") / name


def _embeddable(os2):
    # OpenType OS/2 fsType. Only installable/editable, subsettable outlines.
    return len(os2) >= 10 and int.from_bytes(os2[8:10], "big") in (0, 8)


def _font(*, fallback=None):
    for path in (_fonts(bold=True) if fallback else _fonts()):
        if (not path.is_file() or path.is_symlink()
                or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            continue
        try:
            raw = path.read_bytes()
            if not _embeddable(TTFontParser(BytesIO(raw), validate=1).get_table("OS/2")):
                continue
            font = TTFont("ProjectTrackerReportBold" if fallback else "ProjectTrackerReport", BytesIO(raw))
            if not all(font.face.charWidths.get(cp) for cp in [*range(0x410, 0x450), 0x401, 0x451]):
                continue
            pdfmetrics.registerFont(font)
            return font
        except (TTFError, KeyError, OSError, ValueError):
            continue
    if fallback:
        return fallback
    raise ValueError("Нет системного шрифта с кириллицей и разрешением на встраивание в PDF")


def _pdf(report):
    with _PDF_LOCK:
        font = _font()
        return render(report, font, _font(fallback=font))


def export(root: Path, report: dict, format: str) -> Path:
    if format not in ("txt", "xlsx", "pdf", "csv", "json"):
        raise ValueError("Выберите формат TXT, XLSX, PDF, CSV или JSON")
    as_of = date.fromisoformat(report["as_of"]).isoformat()
    root = Path(root)
    info = _directory(root)
    if format == "txt":
        content = report["summary"].encode("utf-8")
    else:
        content = {"xlsx": _xlsx, "pdf": _pdf, "csv": _csv, "json": _json}[format](report)
    # No project or contact names in the file name or path.
    return _publish(root, info, f"Отчёт-{as_of}-{uuid4().hex[:10]}.{format}", content)

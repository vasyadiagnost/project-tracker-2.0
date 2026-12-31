"""Offline, vector A4 report. All values come from the filtered report snapshot."""
from datetime import date
from io import BytesIO
from unicodedata import category

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from project_tracker.domain.report_view import visual_report


WIDTH, HEIGHT = A4
LEFT, RIGHT = 34, WIDTH - 34
SPAN = RIGHT - LEFT
INK, MUTED, TEAL = "#162D42", "#435D70", "#07685F"
RED, AMBER = "#A0322B", "#93500B"
LINE, PALE, PAPER = "#D5E1E5", "#F0F6F7", "#FFFFFF"


def _safe(text, font):
    """Render literal text. Escape controls and glyphs absent from the approved subset."""
    widths = font.face.charWidths
    return "".join(c if ord(c) <= 65535 and ord(c) in widths and category(c) not in ("Cf", "Cc")
                   else ascii(c)[1:-1] for c in text.expandtabs(4))


def _wrap(value, font, size, width):
    widths = font.face.charWidths
    for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        text = _safe(line, font)
        if not text:
            yield ""
        start = 0
        while start < len(text):
            end = split = start
            used = 0
            while end < len(text):
                used += widths.get(ord(text[end]), 1000) * size / 1000
                if used > width:
                    break
                if text[end].isspace():
                    split = end + 1
                end += 1
            if end < len(text) and split > start:
                end = split
            end = max(start + 1, end)
            yield text[start:end]
            start = end


def _short(value, font, size, width):
    # Only short labels on the overview are elided. Each has a full entry below.
    text = _safe(" ".join(value.split()), font)
    if font.stringWidth(text, size) <= width:
        return text
    keep = next(_wrap(text, font, size, width - font.stringWidth("…", size)))
    return keep.rstrip() + "…"


class _Pages:
    """Coordinates are in print points from the top left, text is on its baseline."""

    def __init__(self, buffer, report, regular, bold):
        self.normal, self.bold = regular, bold
        self.sheet = Canvas(buffer, pagesize=A4, initialFontName=regular.fontName,
                            lang="ru-RU", pageCompression=1)
        self.sheet.setTitle(report["title"])
        self.sheet.setAuthor("Project Tracker 2.0")
        self.sheet.setCreator("Project Tracker 2.0")
        self.day = date.fromisoformat(report["as_of"]).strftime("%d.%m.%Y")
        self.title = report["title"]
        self.sections = set()

    def text(self, x, y, value, size=10, color=INK, *, bold=False, right=False, limit=None):
        font = self.bold if bold else self.normal
        label = str(value)
        if limit:
            label = _short(label, font, size, limit)
        self.sheet.setFillColor(HexColor(color))
        self.sheet.setFont(font.fontName, size)
        draw = self.sheet.drawRightString if right else self.sheet.drawString
        draw(x, HEIGHT - y, label)

    def box(self, x, y, width, height, color):
        self.sheet.setFillColor(HexColor(color))
        self.sheet.rect(x, HEIGHT - y - height, width, height, stroke=0, fill=1)

    def page(self, section, *, first=False):
        if not first:
            self.sheet.showPage()
        for i, h in enumerate((6, 10, 14)):
            self.box(LEFT + 6*i, 32 - h, 4, h, TEAL)
        self.text(LEFT + 24, 31, "Project Tracker 2.0", 11, bold=True)
        self.text(RIGHT, 31, f"Срез на {self.day}", 10, TEAL, bold=True, right=True)
        self.box(LEFT, 43, SPAN, .8, LINE)
        self.box(LEFT, 797, SPAN, .8, LINE)
        self.text(LEFT, 816, section, 9, TEAL, bold=True)
        self.text(RIGHT, 816, f"Стр. {self.sheet.getPageNumber()}", 9, MUTED, right=True)
        if section not in self.sections:
            self.sections.add(section)
            self.sheet.bookmarkPage(section)
            self.sheet.addOutlineEntry(section, section)

    def chart(self, x, title, data, total, color):
        self.text(x, 207, title, 13, bold=True)
        for i, (label, value) in enumerate(data):
            y = 231 + i*20
            self.text(x, y, label, 9.5)
            self.box(x+110, y-7, 105, 7, LINE)
            if value:
                self.box(x+110, y-7, 105*value/total, 7, color)
            self.text(x+247, y, value, 10, bold=True, right=True)

    def overview(self, visual, total):
        self.page("Обзор", first=True)
        self.text(LEFT, 75, self.title, 21, bold=True, limit=SPAN)
        self.text(LEFT, 95, visual["subtitle"], 10, MUTED, limit=SPAN)
        if not total:
            self.box(LEFT, 120, SPAN, 78, PALE)
            self.text(LEFT+15, 151, "Данных нет.", 16, bold=True)
            self.text(LEFT+15, 177, "На дату среза выбранным фильтрам не соответствует ни одна задача.", 11)
            return
        self.box(LEFT, 111, SPAN, 66, INK)
        for i, (label, value) in enumerate(visual["metrics"]):
            x = LEFT + i*SPAN/5
            if i:
                self.box(x, 123, .7, 42, "#496174")
            self.text(x+13, 132, label, 9.5, PAPER)
            tint = ("#FFAFA1" if i == 3 else "#FFDC93" if i == 4 else PAPER) if value else PAPER
            self.text(x+13, 161, value, 22, tint, bold=True, limit=SPAN/5-20)
        for x, chart, color in zip((LEFT, RIGHT-247), visual["charts"], (TEAL, AMBER), strict=True):
            self.chart(x, chart["title"], chart["rows"], total, color)
        self.box(LEFT+SPAN/2, 197, .7, 139, LINE)
        self.text(LEFT, 354, visual["scale"], 9.5, MUTED)
        self.box(LEFT, 366, SPAN, 28, PALE)
        self.text(LEFT+10, 384, visual["upcoming"], 10, TEAL, bold=True, limit=SPAN-20)
        self.issues(visual["attention"])
        self.schedule(visual["schedule"])

    def heading(self, section, y):
        self.text(LEFT, y, section["title"], 14, bold=True)
        if section["count"]:
            count = f"Показано {len(section['items'])} из {section['count']}"
            self.text(RIGHT, y, count, 9.5, MUTED, right=True)
        else:
            self.text(LEFT, y+31, section["empty"], 10, MUTED)

    def issues(self, section):
        self.heading(section, 425)
        for i, issue in enumerate(section["items"]):
            y = 438 + i*49
            color = RED if issue["overdue"] else AMBER
            self.box(LEFT, y, 3, 37, color)
            self.text(LEFT+12, y+13, f"№ {issue['number']}   {issue['title']}", 11, bold=True, limit=304)
            self.text(RIGHT, y+13, issue["reason"], 10, color, bold=True, right=True, limit=SPAN-328)
            self.text(LEFT+12, y+30, issue["owner"], 9.5, MUTED, limit=111)
            self.text(LEFT+132, y+30, issue["due"], 9.5, MUTED)
            self.text(LEFT+228, y+30, issue["action"], 9.5, limit=SPAN-228)

    def schedule(self, section):
        self.heading(section, 611)
        if not section["count"]:
            return
        bounds = (LEFT+9, RIGHT-333, RIGHT-273, RIGHT-194, RIGHT-133, RIGHT-58, RIGHT-8)
        for i, data in enumerate([section["labels"], *section["items"]]):
            y = 624 + i*26
            self.box(LEFT, y, SPAN, 26, INK if not i else PALE if i % 2 else PAPER)
            for j, (x, text) in enumerate(zip(bounds, data, strict=True)):
                color = PAPER if not i else INK
                if i and j >= 5 and text:
                    color = RED if int(text) > 0 else TEAL
                self.text(x, y+17, text or "—", 9, color, bold=not i or j >= 5,
                          right=j > 0, limit=(SPAN-408, 60, 56, 75, 57, 71, 46)[j])
        for i, line in enumerate(section["note"]):
            self.text(LEFT, 752 + 15*i, line, 9.5, MUTED)


def _details(rows, details):
    for card in details["cards"]:
        row = rows[card["index"]]
        kind = card["kind"]
        if card["reference"]:
            row = dict(row, Проект=card["reference"] + "   ·   " + row["Проект"])
        values = []
        for group in details["groups"][kind]:
            keys = [key for key in group if row[key]]
            if keys:
                value = "   ·   ".join([row[keys[0]], *(f"{k} — {row[k]}" for k in keys[1:])])
                values.append((keys[0], value))
        yield card["tag"], kind, row[kind], values + card["extra"]


def _detail_lines(pages, fields):
    for key, value in fields:
        labels = list(_wrap(key, pages.bold, 9, 143))
        values = list(_wrap(value, pages.normal, 10, SPAN-165))
        color = AMBER if key == "Сигнал" else TEAL if key == "Следующий шаг" else MUTED
        for i in range(max(len(labels), len(values))):
            yield labels[i] if i < len(labels) else "", values[i] if i < len(values) else "", color


def _appendix(pages, rows, details):
    section = "Детализация задач" if rows else "Фильтры отчёта"
    pages.page(section)
    y = 65
    for title_line in _wrap(pages.title, pages.bold, 12, SPAN):
        if y > 779:
            pages.page(section)
            y = 65
        pages.text(LEFT, y, title_line, 12, bold=True)
        y += 16
    for tag, kind, title, fields in _details(rows, details):
        short = _short(title, pages.bold, 11, SPAN-177)
        lines = list(_detail_lines(pages, fields))
        if short != title:
            lines[:0] = _detail_lines(pages, [(kind, title)])
        # Keep each normal-sized task together and repeat its identifier for long fields.
        if y + min(700, 42 + len(lines)*13.5) > 788:
            pages.page(section)
            y = 57
        for index, (label, value, color) in enumerate(lines):
            new_page = y > 784
            if new_page:
                pages.page(section)
                y = 57
            if not index or new_page:
                pages.box(LEFT, y, SPAN, 26, PALE)
                pages.box(LEFT, y, 3, 26, TEAL)
                pages.text(LEFT+10, y+17, tag + ("   /   Продолжение" if index else ""), 10, TEAL, bold=True)
                pages.text(RIGHT-9, y+17, short, 11, bold=True, right=True)
                y += 42
            pages.text(LEFT+9, y, label, 9, color, bold=True)
            pages.text(LEFT+160, y, value, 10)
            y += 13.5
        y += 13


def render(report, regular, bold):
    """Build a searchable PDF without interpreting any user field as markup."""
    buffer = BytesIO()
    pages = _Pages(buffer, report, regular, bold)
    if "Прогноз финиша проекта" in report["columns"]:
        rows = [dict(zip(report["columns"], row, strict=True)) for row in report["rows"]]
        if report["kpi"]["total"] != len(rows):
            raise ValueError("Число задач не совпадает со сводкой отчёта")
        visual = report.get("visual") or visual_report(report)
        pages.overview(visual, len(rows))
        if rows or _short(pages.title, bold, 21, SPAN) != pages.title:
            _appendix(pages, rows, visual["details"])
    else:
        # Compact/custom reports may only supply a free-form summary.
        pages.page("Сводка", first=True)
        y = 69
        for text in _wrap(report["summary"], regular, 10.5, SPAN):
            if y > 782:
                pages.page("Сводка")
                y = 69
            pages.text(LEFT, y, text, 10.5)
            y += 15
    pages.sheet.save()
    return buffer.getvalue()

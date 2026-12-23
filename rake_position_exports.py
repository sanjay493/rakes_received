"""Excel and PDF of the rake position, laid out like the workbook's Rake_Position sheet."""
import io
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepInFrame, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from inbound_exports import pdf_styles, put_text

HEADING_FILL = "DDEBF7"
PENDING_FILL = "FFF2CC"
TOTAL_TEXT = "B7410E"


def title(position):
    return ("Indent & Allotment Position Destination Wise as on "
            f"{position['fetched_at'].strftime('%d-%m-%Y %H:%M')} Hrs")


def lines(position):
    """The table's rows as (station, label, cells, total), two for each station."""
    for row in position["rows"]:
        yield row["station"], "Indents", row["indents"], row["indents_total"]
        yield row["station"], "Pending Allotment", row["pending"], row["pending_total"]


def build_excel(position):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Rake_Position"
    last = 3 + len(position["columns"])
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    middle = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def boxed(row, column, value, bold=False, fill=None):
        made = put_text(sheet, row, column, value)
        made.font, made.border, made.alignment = Font(bold=bold), box, middle
        if fill:
            made.fill = PatternFill("solid", fgColor=fill)
        return made

    put_text(sheet, 1, 1, title(position)).font = Font(bold=True, size=13)
    sheet.cell(row=1, column=1).alignment = middle
    sheet.merge_cells(start_row=1, end_row=1, start_column=1, end_column=last)
    for column, text in enumerate(["Station", "", *position["columns"], "Total"], 1):
        boxed(2, column, text, bold=True, fill=HEADING_FILL)

    row = 3
    for number, (station, label, cells, total) in enumerate(lines(position)):
        fill = PENDING_FILL if number % 2 else None
        whole = station == "Total"
        boxed(row, 1, None if number % 2 else station, bold=True)
        boxed(row, 2, label, bold=whole, fill=fill)
        for column, item in enumerate(cells, 3):
            made = boxed(row, column, item["text"] or None, bold=whole, fill=fill)
            if item["mixed"]:
                made.value = CellRichText(
                    TextBlock(InlineFont(b=whole), item["text"] + "\n"),
                    TextBlock(InlineFont(b=True, color=TOTAL_TEXT), f"Total: {item['count']}"),
                )
        boxed(row, last, total, bold=True, fill=fill)
        longest = max((len(item["text"]) // 15 + 1 + item["mixed"] for item in cells), default=1)
        sheet.row_dimensions[row].height = 15 * max(longest, 2 if number % 2 else 1)
        if number % 2:
            sheet.merge_cells(start_row=row - 1, end_row=row, start_column=1, end_column=1)
        row += 1

    row += 1
    for label, values in [("", ["SAIL", "Others", "Total"]), *position["summary"]]:
        boxed(row, 1, label, bold=True)
        boxed(row, 2, None)
        sheet.merge_cells(start_row=row, end_row=row, start_column=1, end_column=2)
        for column, value in enumerate(values, 3):
            boxed(row, column, value, bold=not label)
        row += 1
    for text in (position["legend"], position["note"]):
        row += 1
        put_text(sheet, row, 1, text).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.merge_cells(start_row=row, end_row=row, start_column=1, end_column=max(last, 5))
        sheet.row_dimensions[row].height = 30

    for column in range(1, max(last, 5) + 1):
        sheet.column_dimensions[get_column_letter(column)].width = {1: 10, 2: 12}.get(column, 17)
    sheet.freeze_panes = "C3"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_pdf(position):
    styles = pdf_styles()
    plain = ParagraphStyle("position", parent=styles["cell"], alignment=TA_CENTER)
    bold = ParagraphStyle("position_bold", parent=plain, fontName="Helvetica-Bold")

    def text(value, style=plain):
        return Paragraph(escape(str(value)), style)

    body = [[text(value, bold) for value in ["Station", "", *position["columns"], "Total"]]]
    style = [
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{HEADING_FILL}")),
    ]
    for number, (station, label, cells, total) in enumerate(lines(position), 1):
        look = bold if station == "Total" else plain
        made = [
            Paragraph(
                escape(item["text"])
                + (f'<br/><font color="#{TOTAL_TEXT}"><b>Total: {item["count"]}</b></font>' if item["mixed"] else ""),
                look,
            )
            for item in cells
        ]
        body.append([text(station, bold), text(label, look), *made, text(total, bold)])
        if number % 2:
            style.append(("SPAN", (0, number), (0, number + 1)))
        else:
            style.append(("BACKGROUND", (1, number), (-1, number), colors.HexColor(f"#{PENDING_FILL}")))
    first_total = len(body) - 2
    style.append(("LINEABOVE", (0, first_total), (-1, first_total), 1.2, colors.black))

    page_width = landscape(A4)[0] - 24 * mm
    each = min(32 * mm, (page_width - 52 * mm) / len(position["columns"]))
    table = Table(body, colWidths=[16 * mm, 20 * mm, *[each] * len(position["columns"]), 16 * mm], repeatRows=1)
    table.setStyle(TableStyle(style))

    summary = Table(
        [[text(value, bold) for value in ["", "SAIL", "Others", "Total"]]]
        + [[text(label, bold), *map(text, values)] for label, values in position["summary"]],
        colWidths=[36 * mm, 20 * mm, 20 * mm, 20 * mm], hAlign="LEFT",
    )
    summary.setStyle(TableStyle(style[:4]))

    story = [
        Paragraph(escape(title(position)), ParagraphStyle("position_title", parent=styles["heading"], alignment=TA_CENTER)),
        table, Spacer(1, 6), summary, Spacer(1, 4),
        Paragraph(escape(position["legend"]), styles["note"]), Paragraph(escape(position["note"]), styles["note"]),
    ]
    output = io.BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), title="Indent & Allotment Position", author="Rakes Received",
        leftMargin=12 * mm, rightMargin=12 * mm, topMargin=8 * mm, bottomMargin=8 * mm,
    )
    # Always one page, as in the workbook. The frame has 6 points of padding on each side.
    document.build([KeepInFrame(document.width - 12, document.height - 12, story, mode="shrink")])
    return output.getvalue()

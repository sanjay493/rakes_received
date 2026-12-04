"""Excel and PDF reports of the Received by Sub-commodity page, built from received_sub_commodity_data():
the daily totals by sub-commodity and the received rakes, for the page's plant and days."""
import io
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from inbound_exports import LIGHT, pdf_styles, put_text, style_row, text_cell
from raw_material_exports import MISSING_TEXT, TOTAL_FILL, base_style, header_row, missing_cell, put_values
from raw_materials import NOT_ENTERED

TITLE = "Received Rakes by Sub-commodity"
WAGON_SHARE_NOTE = "Rakes are counted by wagon share: 24 wagons of a 58-wagon rake is 0.41 rake."

TOTAL_HEADINGS = ["Day", "Commodity", "Sub-commodity", "Rakes", "Wagons", "Tonnage (T)"]
TOTAL_WIDTHS = [28, 35, 70, 25, 25, 30]  # mm in the PDF; Excel takes half

RAKE_HEADINGS = ["Day", "Commodity", "Received", "Dispatched", "Plant", "Source", "Sub-commodity", "Wagons",
                 "Transit (hrs)", "Rake ID"]
RAKE_EXCEL_WIDTHS = [12, 14, 17, 17, 12, 34, 30, 9, 11, 20]

RAKE_PDF_HEADINGS = ["Received", "Dispatched", "Plant", "Source", "Sub-commodity", "Wagons", "Transit (hrs)", "Rake ID"]
RAKE_PDF_WIDTHS = [27, 27, 22, 62, 58, 15, 18, 34]
NUMERIC = {5, 6}  # Columns of RAKE_PDF_HEADINGS aligned right


def period(data):
    days = f"{data['start'].strftime('%d-%m-%Y')} to {data['end'].strftime('%d-%m-%Y')}"
    return f"Received {days}; plant: {data['plant'] or 'All plants'}."


def when(value):
    return value.strftime("%d-%m-%Y %H:%M") if value else ""


def plant(rake):
    return f"{rake.plant} ({rake.station})" if rake.station else rake.plant


def sub_commodity(rake):
    """The rake's sub-commodity as the page writes it, or why it has none."""
    if not rake.parts:
        return rake.reason
    if len(rake.parts) == 1:
        return rake.parts[0][0]
    return " + ".join(f"{name} {count}" for name, count in rake.parts)


def total_rows(data):
    """(values, kind) for each daily total line, kind being "line", "missing" or "total"."""
    rows = []
    for block in data["totals"]:
        for line in block["lines"]:
            kind = "missing" if line["name"] == NOT_ENTERED else "line"
            rows.append(([block["day"], block["section"], line["name"], round(line["rakes"], 2), line["wagons"],
                          line["tonnes"]], kind))
        rows.append(([block["day"], block["section"], "Total", block["rakes"], block["wagons"], block["tonnes"]], "total"))
    return rows


# ------------------ EXCEL ------------------

def sheet_heading(sheet, heading, data):
    put_text(sheet, 1, 1, f"{TITLE}: {heading}").font = Font(bold=True, size=14)
    put_text(sheet, 2, 1, period(data))


def add_totals_sheet(workbook, data):
    sheet = workbook.create_sheet("Daily totals")
    sheet_heading(sheet, "Daily totals", data)
    put_text(sheet, 3, 1, f"{WAGON_SHARE_NOTE} Tonnage is wagons x {data['tonnes_per_wagon']} T."
             ).font = Font(italic=True, color="52606D")
    header = 5
    header_row(sheet, header, TOTAL_HEADINGS)
    for number, (values, kind) in enumerate(total_rows(data)):
        row = header + 1 + number
        put_values(sheet, row, values)
        sheet.cell(row=row, column=4).number_format = "0.00"
        if kind == "total":
            style_row(sheet, row, len(values), bold=True, fill=TOTAL_FILL)
        elif kind == "missing":
            sheet.cell(row=row, column=3).font = Font(bold=True, color=MISSING_TEXT)
    for column, width in enumerate(TOTAL_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width / 2


def add_rakes_sheet(workbook, data):
    sheet = workbook.create_sheet("Received rakes")
    sheet_heading(sheet, "Received rakes", data)
    header = 4
    header_row(sheet, header, RAKE_HEADINGS)
    rakes = data["rakes"]
    for number, rake in enumerate(rakes):
        row = header + 1 + number
        put_values(sheet, row, [rake.day, rake.section, when(rake.received), when(rake.dispatched), plant(rake),
                                rake.source, sub_commodity(rake), rake.wagons, rake.transit_hrs, rake.rake_id or ""])
        if not rake.parts:
            sheet.cell(row=row, column=7).font = Font(bold=True, color=MISSING_TEXT)
    if rakes:
        sheet.auto_filter.ref = f"A{header}:{get_column_letter(len(RAKE_HEADINGS))}{header + len(rakes)}"
    for column, width in enumerate(RAKE_EXCEL_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width


def build_excel(data):
    workbook = Workbook()
    workbook.remove(workbook.active)
    add_totals_sheet(workbook, data)
    add_rakes_sheet(workbook, data)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


# ------------------ PDF ------------------

def totals_table(data, styles):
    body = [[text_cell(text, styles["cell_heading"]) for text in TOTAL_HEADINGS]]
    style = base_style()
    for number, (values, kind) in enumerate(total_rows(data), 1):
        cell = styles["cell_bold"] if kind == "total" else styles["cell"]
        values = [*values[:3], values[3] if kind == "total" else f"{values[3]:.2f}", *values[4:]]
        line = [text_cell(value, cell) for value in values]
        if kind == "missing":
            line[2] = missing_cell(values[2], styles)
        body.append(line)
        if kind == "total":
            style.append(("BACKGROUND", (0, number), (-1, number), colors.HexColor(f"#{TOTAL_FILL}")))
    table = Table(body, colWidths=[width * mm for width in TOTAL_WIDTHS], repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


def rakes_table(data, styles):
    right = styles["cell"].clone("cell_right", alignment=2)
    body = [[text_cell(text, styles["cell_heading"]) for text in RAKE_PDF_HEADINGS]]
    style = base_style()
    previous = None
    for rake in data["rakes"]:
        if (rake.day, rake.section) != previous:
            previous = (rake.day, rake.section)
            body.append([text_cell(f"{rake.day} · {rake.section}", styles["cell_bold"])] +
                        [""] * (len(RAKE_PDF_HEADINGS) - 1))
            row = len(body) - 1
            style += [("SPAN", (0, row), (-1, row)), ("BACKGROUND", (0, row), (-1, row), colors.HexColor(f"#{LIGHT}"))]
        values = [when(rake.received), when(rake.dispatched), plant(rake), rake.source, sub_commodity(rake),
                  "—" if rake.wagons is None else rake.wagons, "—" if rake.transit_hrs is None else rake.transit_hrs,
                  rake.rake_id or "—"]
        line = [text_cell(value, right if column in NUMERIC else styles["cell"]) for column, value in enumerate(values)]
        if not rake.parts:
            line[4] = missing_cell(values[4], styles)
        body.append(line)
    table = Table(body, colWidths=[width * mm for width in RAKE_PDF_WIDTHS], repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


def build_pdf(data):
    styles = pdf_styles()

    def page_number(canvas, doc):
        canvas.setFont("Helvetica", 7.5)
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, f"Page {doc.page}")

    story = [
        Paragraph(escape(TITLE), styles["title"]),
        Paragraph(escape(period(data)), styles["body"]),
        Spacer(1, 8),
        Paragraph("Daily totals by Sub-commodity", styles["heading"]),
    ]
    if data["rakes"]:
        story += [totals_table(data, styles),
                  Paragraph(escape(f"{WAGON_SHARE_NOTE} Tonnage is wagons x {data['tonnes_per_wagon']} T."), styles["note"]),
                  Spacer(1, 8), Paragraph("Received rakes", styles["heading"]), rakes_table(data, styles),
                  Paragraph("Each received rake is matched to its trip in the In-Bound lists by source, plant and "
                            "departure time, which gives its Rake ID and the sub-commodity entered on the way.",
                            styles["note"])]
    else:
        story.append(Paragraph("No ore or coal rakes received in these days.", styles["body"]))

    output = io.BytesIO()
    SimpleDocTemplate(
        output, pagesize=landscape(A4), title=TITLE, author="Rakes Received",
        leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
    ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return output.getvalue()

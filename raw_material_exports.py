"""Excel and PDF reports of the Raw Material Status page, built from raw_material_data(): the summary by
sub-commodity and the rake list, following the page's filters."""
import io
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from inbound_exports import LIGHT, NAVY, STABLED_FILL, pdf_styles, put_text, style_row, text_cell
from raw_materials import NOT_ENTERED

TITLE = "Raw Material Status"
TOTAL_FILL = "F5F8FB"
MISSING_TEXT = "B54708"

SUMMARY_HEADINGS = ["Commodity", "Plant", "Sub-commodity", "Rakes", "Wagons", "Tonnage (T)"]
SUMMARY_WIDTHS = [40, 25, 70, 25, 25, 30]  # mm in the PDF


def as_on(data):
    return f"In-Bound list of {data['imported_at'].strftime('%d-%m-%Y %H:%M')} IST"


def filters_line(data):
    parts = [f"Plant: {data['plant'] or 'All plants'}"]
    if data["missing_only"]:
        parts.append("rakes without sub-commodity only")
    return "; ".join(parts) + "."


def sub_commodity(rake):
    """The rake's sub-commodity as the page writes it."""
    if not rake.parts:
        text = NOT_ENTERED
    elif len(rake.parts) == 1 and rake.parts[0][1] == rake.wagons:
        text = rake.parts[0][0]
    else:
        text = " + ".join(f"{name} {count}" for name, count in rake.parts)
    return text + (" (check wagons)" if rake.check_wagons else "")


def source(rake):
    return f"{rake.source} → {rake.siding}" if rake.siding else rake.source


def now_at(rake):
    division = getattr(rake, "division", None)
    return f"{rake.location}, {division}" if division else rake.location


def km_left(rake):
    return None if rake.distance_km is None else round(rake.distance_km)


def status(rake):
    return ((rake.stts_code or "").strip() + (" (stabled)" if rake.stabled else "")).strip()


def slot(rake, kind):
    """(average hours, rakes) of the rake's route for "best" or "current", or (None, None)."""
    value = rake.transit[kind]
    return (value["avg"], value["count"]) if value else (None, None)


def summary_rows(data):
    """(values, kind) for each summary line, kind being "line", "missing" or "total"."""
    rows = []
    for block in data["summary"]:
        for line in block["lines"]:
            kind = "missing" if line["name"] == NOT_ENTERED else "line"
            rows.append(([block["section"], block["plant"], line["name"], round(line["rakes"], 2), line["wagons"],
                          line["tonnes"]], kind))
        rows.append(([block["section"], block["plant"], "Total", round(block["rakes"], 2), block["wagons"],
                      block["tonnes"]], "total"))
    return rows


# ------------------ EXCEL ------------------

RAKE_HEADINGS = ["Plant", "Commodity", "Loaded", "Source", "Sub-commodity", "Wagons & type", "Now at",
                 "Best month transit (hrs)", "Best month rakes", "Last 30 days transit (hrs)", "Last 30 days rakes",
                 "Time lapsed (hrs)", "Km left", "Status", "Rake ID"]
RAKE_EXCEL_WIDTHS = [8, 14, 17, 34, 26, 16, 30, 12, 10, 12, 10, 11, 9, 14, 20]


def sheet_heading(sheet, heading, data):
    put_text(sheet, 1, 1, f"{TITLE}: {heading}").font = Font(bold=True, size=14)
    put_text(sheet, 2, 1, as_on(data))
    put_text(sheet, 3, 1, filters_line(data))


def header_row(sheet, row, headings):
    for column, text in enumerate(headings, 1):
        put_text(sheet, row, column, text).alignment = Alignment(wrap_text=True, vertical="center")
    style_row(sheet, row, len(headings), bold=True, fill=NAVY, color="FFFFFF")
    sheet.row_dimensions[row].height = 32
    sheet.freeze_panes = sheet.cell(row=row + 1, column=1)


def put_values(sheet, row, values):
    for column, value in enumerate(values, 1):
        if isinstance(value, str):
            put_text(sheet, row, column, value)
        else:
            sheet.cell(row=row, column=column, value=value)


def add_summary_sheet(workbook, data):
    sheet = workbook.create_sheet("Summary")
    sheet_heading(sheet, "Summary by Sub-commodity", data)
    put_text(sheet, 4, 1, f"Rakes are counted by wagon share. Tonnage is wagons x {data['tonnes_per_wagon']} T."
             ).font = Font(italic=True, color="52606D")
    header = 6
    header_row(sheet, header, SUMMARY_HEADINGS)
    for number, (values, kind) in enumerate(summary_rows(data)):
        row = header + 1 + number
        put_values(sheet, row, values)
        sheet.cell(row=row, column=4).number_format = "0.00"
        if kind == "total":
            style_row(sheet, row, len(values), bold=True, fill=TOTAL_FILL)
        elif kind == "missing":
            sheet.cell(row=row, column=3).font = Font(bold=True, color=MISSING_TEXT)
    for column, width in enumerate(SUMMARY_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width / 2


def add_rakes_sheet(workbook, data):
    sheet = workbook.create_sheet("Rakes")
    sheet_heading(sheet, "Rakes", data)
    header = 5
    header_row(sheet, header, RAKE_HEADINGS)
    rakes = data["rakes"]
    for number, rake in enumerate(rakes):
        row = header + 1 + number
        put_values(sheet, row, [
            rake.plant, rake.section, rake.loaded, source(rake), sub_commodity(rake), rake.wagon_type, now_at(rake),
            *slot(rake, "best"), *slot(rake, "current"), rake.lapsed_hrs, km_left(rake), status(rake),
            rake.rake_id or "",
        ])
        if not rake.parts:
            sheet.cell(row=row, column=5).font = Font(bold=True, color=MISSING_TEXT)
        if rake.stabled:
            for column in range(1, len(RAKE_HEADINGS) + 1):
                sheet.cell(row=row, column=column).fill = PatternFill("solid", fgColor=STABLED_FILL)
    if rakes:
        sheet.auto_filter.ref = f"A{header}:{get_column_letter(len(RAKE_HEADINGS))}{header + len(rakes)}"
    for column, width in enumerate(RAKE_EXCEL_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width


def build_excel(data):
    workbook = Workbook()
    workbook.remove(workbook.active)
    add_summary_sheet(workbook, data)
    add_rakes_sheet(workbook, data)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


# ------------------ PDF ------------------

# The PDF's rake list puts each route's transit time and its rake count in one cell.
RAKE_PDF_HEADINGS = ["Loaded", "Source", "Sub-commodity", "Wagons & type", "Now at", "Best month (hrs)",
                     "Last 30 days (hrs)", "Time lapsed (hrs)", "Km left", "Status", "Rake ID"]
RAKE_PDF_WIDTHS = [22, 46, 32, 20, 40, 19, 19, 16, 13, 20, 26]
NUMERIC = {5, 6, 7, 8}  # Columns of RAKE_PDF_HEADINGS aligned right


def transit_text(rake, kind):
    avg, count = slot(rake, kind)
    return "—" if avg is None else f"{avg} ({count})"


def base_style():
    return [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{NAVY}")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C5CDD6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]


def missing_cell(text, styles):
    return Paragraph(f'<font color="#{MISSING_TEXT}"><b>{escape(text)}</b></font>', styles["cell"])


def summary_table(data, styles):
    body = [[text_cell(text, styles["cell_heading"]) for text in SUMMARY_HEADINGS]]
    style = base_style()
    for number, (values, kind) in enumerate(summary_rows(data), 1):
        cell = styles["cell_bold"] if kind == "total" else styles["cell"]
        values = [*values[:3], f"{values[3]:.2f}", *values[4:]]
        line = [text_cell(value, cell) for value in values]
        if kind == "missing":
            line[2] = missing_cell(values[2], styles)
        body.append(line)
        if kind == "total":
            style.append(("BACKGROUND", (0, number), (-1, number), colors.HexColor(f"#{TOTAL_FILL}")))
    table = Table(body, colWidths=[width * mm for width in SUMMARY_WIDTHS], repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


def rakes_table(data, styles):
    right = styles["cell"].clone("cell_right", alignment=2)
    body = [[text_cell(text, styles["cell_heading"]) for text in RAKE_PDF_HEADINGS]]
    style = base_style()
    previous = None
    for rake in data["rakes"]:
        if (rake.plant, rake.section) != previous:
            previous = (rake.plant, rake.section)
            body.append([text_cell(f"{rake.plant} · {rake.section}", styles["cell_bold"])] +
                        [""] * (len(RAKE_PDF_HEADINGS) - 1))
            row = len(body) - 1
            style += [("SPAN", (0, row), (-1, row)),
                      ("BACKGROUND", (0, row), (-1, row), colors.HexColor(f"#{LIGHT}"))]
        values = [rake.loaded, source(rake), sub_commodity(rake),
                  rake.wagon_type, now_at(rake), transit_text(rake, "best"), transit_text(rake, "current"),
                  "—" if rake.lapsed_hrs is None else rake.lapsed_hrs,
                  "—" if km_left(rake) is None else km_left(rake), status(rake), rake.rake_id or "—"]
        line = [text_cell(value, right if column in NUMERIC else styles["cell"]) for column, value in enumerate(values)]
        if not rake.parts:
            line[2] = missing_cell(values[2], styles)
        body.append(line)
        if rake.stabled:
            row = len(body) - 1
            style.append(("BACKGROUND", (0, row), (-1, row), colors.HexColor(f"#{STABLED_FILL}")))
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
        Paragraph(escape(as_on(data)), styles["body"]),
        Paragraph(escape(filters_line(data)), styles["body"]),
        Spacer(1, 8),
        Paragraph("Summary by Sub-commodity", styles["heading"]),
    ]
    if data["summary"]:
        story += [summary_table(data, styles),
                  Paragraph(escape(f"Rakes are counted by wagon share: 24 wagons of a 58-wagon rake is 0.41 rake. "
                                   f"Tonnage is wagons x {data['tonnes_per_wagon']} T."), styles["note"])]
    else:
        story.append(Paragraph("No loaded ore or coal rakes in this list.", styles["body"]))
    story += [Spacer(1, 8), Paragraph("Rakes", styles["heading"])]
    if data["rakes"]:
        story += [rakes_table(data, styles),
                  Paragraph("Best month is the lowest monthly average transit time of the route (commodity, source "
                            "and plant) in the last year; last 30 days is the average of the rakes received in the last 30 days. The rake count is in "
                            "brackets. Time lapsed is hours since loading. Shaded rows are stabled.", styles["note"])]
    else:
        story.append(Paragraph("No rakes to show.", styles["body"]))

    output = io.BytesIO()
    SimpleDocTemplate(
        output, pagesize=landscape(A4), title=TITLE, author="Rakes Received",
        leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
    ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return output.getvalue()

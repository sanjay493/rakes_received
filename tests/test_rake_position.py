"""The rake position: reading the FOIS pages, the counting rules, and the card on the Pending Indents page."""
import io
import os
import urllib.error
from datetime import date

import pytest
from openpyxl import load_workbook

import app as rakes_app
import fois_reports as fois
import rake_position as rules

LISTS = rules.load_lists(os.path.join(os.path.dirname(rules.__file__), "rake_position_lists.json"))
TODAY = date(2026, 12, 20)


def odr(source="FOS", number="1", to="BSCS", wagon="BOY", indented=59, left=59, supplied=0, day="15-12-26", at="09:05"):
    return ["1", "CKP", source, number, day, at, "15-12-2026", "SAIL", "SAIL", "ORES", "GG", "C", "N", "", "IORE",
            to, wagon, str(indented), str(indented), str(left), str(left), str(supplied), ""]


def gpwis(source="FOS", number="1", to="BSCS", code="GWIS", at="15-12-2026 09:05"):
    return ["ROC", source, "C", "C", code, "N", "15-12-2026 00:00", at, number, "SAIL", "SAIL", to]


def allot(source="FOS", number="1", to="BSCS", day="15-12-2026"):
    return ["1", "16-12-2026", "ROC", source, "SAIL", "M/S SAIL", to, number, day, "C", "C+", "", "N",
            "15-12-2026 00:00", "R1", "01-12-2026", "01-01-2027"]


def build(odr_rows, gpwis_rows=(), allot_rows=()):
    return rules.build_position({"odr": odr_rows, "gpwis": list(gpwis_rows), "allot": list(allot_rows)}, LISTS)


def html(rows):
    body = "".join("<tr>" + "".join(f"<td> {value} </td>" for value in row) + "</tr>" for row in rows)
    return f"<table><tr><td><table><tr><th>S.No.</th></tr>{body}</table></td></tr></table>"


PAGES = {
    "FWP_RakeOtsg": html([odr(), odr(number="2", to="NGRM", wagon="BOXN")]),
    "FWP_RASIOSttnWiseOtsgDmndN": html([gpwis(number="9")]),
    "FWP_RASIORakeAlotmentN": html([allot()]),
}
BUSY = '<div id="ErrMsg">Unable to process. Please <b>try after some time</b></div>'


# ------------------ THE RULES ------------------

def test_counts_indents_and_those_without_an_allotment():
    made = build([odr(), odr(number="2"), odr(number="3", wagon="BOXNHL")], allot_rows=[allot(number="1*")])
    row = next(row for row in made["rows"] if row["station"] == "FOS")
    assert made["columns"] == ["BSCS"]
    assert row["indents"] == [{"text": "2 BOY + 1 BOXN", "count": 3, "mixed": True}]
    assert row["pending"][0]["text"] == "1 BOY + 1 BOXN" and row["pending_total"] == 2
    assert dict(made["summary"]) == {
        "Indents": [3, 0, 3], "Allotment Available": [1, 0, 1], "Allotment Pending": [2, 0, 2]}


def test_starred_allotment_number_matches_as_downloaded():
    page = html([allot(number="3 <font>*</font>")])
    rows = fois.fetch_report("allot", TODAY, lambda name, form: page)
    assert build([odr(number="3")], allot_rows=rows)["rows"][-1]["pending_total"] == 0


def test_allotment_must_match_the_indent_date_and_destination():
    assert build([odr()], allot_rows=[allot(day="14-12-2026"), allot(to="DSEY")])["rows"][-1]["pending_total"] == 1


def test_gpwis_indents_are_shown_apart_when_the_lists_have_that_type():
    made = build(
        [odr(wagon="BOXN"), odr(number="2", wagon="BOXN"), odr(number="3", wagon="BOY")],
        [gpwis(at="15-12-2026 9:05"), gpwis(number="2", code=""), gpwis(number="3")],
    )
    assert made["rows"][-1]["indents"][0]["text"] == "1 BOY + 1 BOXN + 1 BOXN GP"


def test_only_listed_stations_with_more_than_25_units_left_count():
    made = build([odr(left=25), odr(number="2", left=26), odr(source="ABBS")])
    assert made["rows"][-1]["indents_total"] == 1


def test_mixed_rake_counts_once_as_its_largest_part():
    made = build([odr(wagon="BOXN", indented=20, left=20), odr(wagon="BOXNHL", indented=39, left=39)])
    assert made["rows"][-1]["indents"][0]["text"] == "1 BOXN"


def test_fully_supplied_indent_is_left_out_even_if_a_row_is_repeated():
    assert build([odr(supplied=59), odr(supplied=59)])["rows"][-1]["indents_total"] == 0
    assert build([odr(supplied=30)])["rows"][-1]["indents_total"] == 1


def test_indent_is_left_out_when_its_rake_came_a_few_wagons_short():
    # 58 wagons supplied for 56 + 3: FOIS keeps showing all 59 outstanding
    rows = [odr(wagon="BOXNHL", indented=56, left=56, supplied=58), odr(wagon="BOXNHL25T", indented=3, left=3)]
    assert build(rows)["rows"][-1]["indents_total"] == 0
    assert build([odr(supplied=34)])["rows"][-1]["indents_total"] == 0  # 25 still to come
    assert build([odr(supplied=33)])["rows"][-1]["indents_total"] == 1  # 26


def test_unlisted_destination_is_sales_and_unlisted_wagon_shows_its_code():
    made = build([odr(to="NGRM", wagon="BRN")])
    assert made["columns"] == ["SALES"] and made["rows"][-1]["indents"][0]["text"] == "1 BRN"
    assert made["summary"][0][1] == [0, 1, 1] and made["legend"].endswith("BRN = BRN")


def test_hspg_counts_as_sail_next_to_the_other_rsp_station():
    made = build([odr(to="IISD"), odr(to="HSPG"), odr(to="NHSB")])
    assert made["columns"] == ["NHSB", "HSPG", "IISD"] and made["summary"][0][1] == [3, 0, 3]


def test_lists_that_cannot_be_read_say_so(tmp_path):
    path = tmp_path / "lists.json"
    path.write_text('{"stations": []}')
    with pytest.raises(ValueError, match="rake_position_lists.json"):
        rules.load_lists(path)


# ------------------ THE DOWNLOAD ------------------

def test_fetch_all_reads_the_inner_table_of_each_page():
    names = []
    reports = fois.fetch_all(TODAY, names.append, lambda page, form: PAGES[page])
    assert [len(reports[key]) for key in ("odr", "gpwis", "allot")] == [2, 1, 1]
    assert reports["odr"][0] == odr() and names == ["Outstanding indents", "GPWIS demand", "Rake allotment"]


def test_allotment_asks_for_today_and_tomorrow():
    form = fois.report_request("allot", date(2026, 12, 31))[1]
    assert (form["Cday"], form["NextScndday"]) == ("31-12-2026", "01-01-2027")


def test_busy_portal_is_tried_again():
    answers, waits = [BUSY, BUSY, PAGES["FWP_RakeOtsg"]], []
    assert len(fois.fetch_report("odr", TODAY, lambda page, form: answers.pop(0), waits.append)) == 2
    assert waits == [5, 10]
    with pytest.raises(fois.PortalBusy):
        fois.fetch_report("odr", TODAY, lambda page, form: BUSY, waits.append)


def test_rejected_odr_points_at_the_captcha():
    with pytest.raises(fois.FoisError, match="Outstanding indents: .*CAPTCHA"):
        fois.fetch_all(TODAY, fetch=lambda page, form: "<html><body>Login</body></html>")


def test_unreachable_portal_is_a_fois_error():
    def down(page, form):
        raise urllib.error.URLError("timed out")
    with pytest.raises(fois.FoisError, match="Could not reach FOIS: timed out"):
        fois.fetch_report("gpwis", TODAY, down)


# ------------------ THE PAGE ------------------

@pytest.fixture
def client():
    session = rakes_app.SessionDB()
    session.query(rakes_app.OdrIndent).delete()
    session.query(rakes_app.RakePositionData).delete()
    session.commit()
    session.close()
    rakes_app.position_refresh.update(running=False, step="", error="")
    return rakes_app.app.test_client()


def refresh(client, monkeypatch, fetch):
    """Click the button and wait for the download."""
    monkeypatch.setattr(fois, "fetch_all", fetch)
    reply = client.post("/indents/refresh")
    for thread in rakes_app.threading.enumerate():
        if thread.name == "rake-position":
            thread.join(10)
    return reply


def good(today, progress):
    progress("Outstanding indents")
    return {"odr": [odr(), odr(number="2", to="NGRM", wagon="BOXN")], "gpwis": [], "allot": [allot()]}


def bad(today, progress):
    raise fois.FoisError("GPWIS demand: FOIS is busy")


def test_page_before_the_first_refresh_has_the_button(client):
    page = client.get("/indents").get_data(as_text=True)
    assert "Refresh from FOIS" in page and "Click Refresh from FOIS to download" in page
    assert client.get("/indents/position.xlsx").status_code == 404


def test_refresh_shows_the_report_and_leaves_the_odr_list_alone(client, monkeypatch):
    assert refresh(client, monkeypatch, good).status_code == 202
    assert client.get("/indents/refresh").get_json() == {"running": False, "step": "", "error": ""}
    page = client.get("/indents").get_data(as_text=True)
    assert "Indent &amp; Allotment Position" in page and "1 BOY" in page and "SALES" in page
    session = rakes_app.SessionDB()
    assert session.query(rakes_app.OdrIndent).count() == 0
    session.close()


def test_second_refresh_replaces_the_first(client, monkeypatch):
    refresh(client, monkeypatch, good)
    refresh(client, monkeypatch, good)
    session = rakes_app.SessionDB()
    assert session.query(rakes_app.RakePositionData).count() == 1
    session.close()


def test_failed_refresh_keeps_the_last_report_and_says_why(client, monkeypatch):
    refresh(client, monkeypatch, good)
    refresh(client, monkeypatch, bad)
    assert client.get("/indents/refresh").get_json()["error"] == "GPWIS demand: FOIS is busy"
    page = client.get("/indents").get_data(as_text=True)
    assert "1 BOY" in page and "GPWIS demand: FOIS is busy" in page


def test_unexpected_failure_does_not_leave_the_refresh_running(client, monkeypatch):
    def broken(today, progress):
        raise RuntimeError("boom")
    refresh(client, monkeypatch, broken)
    state = client.get("/indents/refresh").get_json()
    assert not state["running"] and state["error"]


def test_only_one_refresh_at_a_time(client):
    rakes_app.position_refresh["running"] = True
    assert client.post("/indents/refresh").status_code == 409
    rakes_app.position_refresh["running"] = False


def test_downloads(client, monkeypatch):
    refresh(client, monkeypatch, good)
    excel = client.get("/indents/position.xlsx")
    sheet = load_workbook(io.BytesIO(excel.data))["Rake_Position"]
    values = [cell.value for row in sheet.iter_rows() for cell in row]
    assert "1 BOY" in values and "Allotment Pending" in values
    pdf = client.get("/indents/position.pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"

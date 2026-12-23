"""The Raw Material Status page, against a database in a temporary folder."""
import os
import re
import urllib.parse

import pytest

import app as rakes_app

AUTH = {"Authorization": "Bearer test-token"}
HEADINGS = ["RAKE ID", "STTN FROM", "STTN TO", "CMDT", "L/E", "LDNG TIME", "DEPT TIME", "TOTL UNTS", "CRNT LOCN", "STTS CODE",
            "CNSG"]


@pytest.fixture
def client(monkeypatch):
    assert os.path.dirname(rakes_app.engine.url.database) == os.environ["DATA_DIR"]
    session = rakes_app.SessionDB()
    for model in (rakes_app.RakeSubCommodity, rakes_app.InboundRake, rakes_app.Rake,
                  rakes_app.RailDistance, rakes_app.StationLookup, rakes_app.StationPosition, rakes_app.RailRoute):
        session.query(model).delete()
    session.commit()
    session.close()
    monkeypatch.setattr(rakes_app, "commodity_mappings",
                        {"IOST": "IRON ORE", "STC": "COAL", "IMCL": "IMPORTED COAL", "PIOR": "PELLET"})
    monkeypatch.setattr(rakes_app, "station_mappings", {"BSUA": "BARSUA", "DMTO": "DUMETRA", "HSPG": "ROURKELA SIDING"})
    monkeypatch.setattr(rakes_app, "station_coords", {})
    monkeypatch.setattr(rakes_app, "station_list", {})
    return rakes_app.app.test_client()


def rake(rake_id="R1", dest="HSPG", cmdt="IOST", empty="L", ldng="23-11-2026 10:00", dept="", units="58+1", at="DMTO",
         cnsg="SAIL", src="BSUA"):
    return [rake_id, src, dest, cmdt, empty, ldng, dept, units, at, "DP", cnsg]


def send(client, *rows):
    reply = client.post("/api/inbound", json={"columns": HEADINGS, "rows": list(rows)}, headers=AUTH)
    assert reply.status_code == 200
    return reply.get_json()


def listed(**filters):
    return [r.rake_id for r in rakes_app.raw_material_data(**filters)["rakes"]]


def test_page_before_any_list(client):
    page = client.get("/raw_materials")
    assert page.status_code == 200 and b"No In-Bound list has been received yet" in page.data


def test_only_loaded_ore_and_coal_to_plants(client):
    send(client, rake("KEEP"), rake("EMPTY", empty="E"), rake("PELLET", cmdt="PIOR"), rake("AGENT", dest="PMRN"))
    assert listed() == ["KEEP"]


def test_only_consignee_sail_is_listed(client):
    send(client, rake("KEEP", cnsg=" sail "), rake("NSPL", cnsg="NSPL", at="XXXX"), rake("BLANK", cnsg=""))
    assert listed() == ["KEEP"]
    assert "NSPL" not in client.get("/raw_materials").get_data(as_text=True)
    # A rake that isn't listed takes no entry.
    assert save(client, ["A"], ["58"], rake_id="NSPL").status_code == 409


def test_order_and_filters(client):
    session = rakes_app.SessionDB()
    session.add(rakes_app.RailDistance(from_code="DMTO", to_code="HSPG", km=8, fetched_at=rakes_app.datetime(2026, 11, 1)))
    session.commit()
    session.close()
    send(client, rake("IMP", cmdt="IMCL"), rake("FAR", at="XXXX"), rake("NEAR"),
         rake("COAL", cmdt="STC"), rake("BHILAI", dest="BSPC"))
    assert listed() == ["BHILAI", "NEAR", "FAR", "COAL", "IMP"]
    assert listed(plant="BSP") == ["BHILAI"]


def test_list_by_day_then_commodity_then_source_code(client):
    send(client, rake("ORE-23"), rake("IMP-23", cmdt="IMCL"), rake("C-DMTO-24", cmdt="STC", src="DMTO", ldng="24-11-2026 08:00"),
         rake("C-BSUA-23-LATE", cmdt="STC", ldng="23-11-2026 22:00"), rake("C-DMTO-23", cmdt="STC", src="DMTO", dest="BSPC"),
         rake("C-BSUA-23-EARLY", cmdt="STC", ldng="23-11-2026 01:00"), rake("ORE-NO-DATE", ldng=""))
    data = rakes_app.raw_material_data()
    assert [r.rake_id for r in data["by_date"]] == [
        "C-BSUA-23-EARLY", "C-BSUA-23-LATE", "C-DMTO-23", "IMP-23", "ORE-23", "C-DMTO-24", "ORE-NO-DATE"]
    assert [r.rake_id for r in rakes_app.raw_material_data(plant="BSP")["by_date"]] == ["C-DMTO-23"]
    page = client.get("/raw_materials").get_data(as_text=True)
    assert "Rakes by Commodity and Source" in page
    # One heading per day and per commodity of the day, however many rakes it has.
    assert page.count('rm-day"><th colspan="10">Loaded 23-11-2026<') == 1
    assert page.count(">23-11-2026 · Coal<") == 1 and page.count(">24-11-2026 · Coal<") == 1
    assert page.count(">23-11-2026 · Iron Ore<") == 1 and ">Loaded No date<" in page
    assert page.index(">23-11-2026 · Coal<") < page.index(">23-11-2026 · Imported Coal<") < page.index(">23-11-2026 · Iron Ore<")
    assert "BARSUA (BSUA) &rarr; RSP</td>" in page
    assert 'id="src-rake-C-BSUA-23-EARLY' in page and 'name="table" value="src"' in page


def test_saving_from_the_list_by_source_returns_to_it(client):
    send(client, rake())
    reply = save(client, ["Full Lump"], ["58"], table="src")
    assert reply.status_code == 303 and "#src-rake-R1" in reply.location
    assert "#rake-R1" in save(client, ["Full Lump"], ["58"]).location
    # A failed entry opens the form only in the table it was typed in.
    page = save(client, ["Typed Grade"], ["10"], table="src").get_data(as_text=True)
    assert page.count('value="Typed Grade"') == 1
    assert page.index('value="Typed Grade"') > page.index("Rakes by Commodity and Source")


def test_km_left_shows_the_share_of_the_route_left(client):
    session = rakes_app.SessionDB()
    for start, km in (("BSUA", 200), ("DMTO", 50), ("XXXX", 260)):
        session.add(rakes_app.RailDistance(from_code=start, to_code="HSPG", km=km, fetched_at=rakes_app.datetime(2026, 11, 1)))
    session.commit()
    session.close()
    send(client, rake(), rake("FAR", at="XXXX"), rake("NO-ROUTE", src="ZZZZ"))
    shares = {r.rake_id: (r.distance_km, r.left_pct) for r in rakes_app.raw_material_data()["rakes"]}
    assert shares == {"R1": (50, 25), "FAR": (260, 100), "NO-ROUTE": (50, None)}
    page = client.get("/raw_materials").get_data(as_text=True)
    assert "Km left (% left)" in page and page.count('<span class="rm-pct">(25%)</span>') == 2  # Both tables


def test_inbound_send_asks_for_the_source_distance_of_raw_material_rakes(client):
    result = send(client, rake(), rake("PELLET", cmdt="PIOR", src="ZZZZ"))
    assert {"from": "BSUA", "to": "HSPG"} in result["missing_distances"] and {"from": "ZZZZ", "to": "HSPG"} not in result["missing_distances"]


def test_row_shows_the_listed_values(client):
    send(client, rake(), rake("R2", units=""))
    first, second = rakes_app.raw_material_data()["rakes"]
    assert (first.loaded, first.source, first.location, first.wagons) == (
        "23-11-2026 10:00", "BARSUA (BSUA)", "DUMETRA (DMTO)", 58)
    assert second.wagons is None
    assert ">23-11-2026 10:00</td>" in client.get("/raw_materials").get_data(as_text=True)
    assert "Not entered" in client.get("/raw_materials").get_data(as_text=True)


def test_inbound_send_asks_for_unnamed_current_locations(client):
    result = send(client, rake(at="XXXX"), rake("P", cmdt="PIOR", at="YYYY"))
    assert result["missing_stations"] == ["XXXX"]


def save(client, names, counts, rake_id="R1", ldng="23-11-2026 10:00", action="save", **extra):
    return client.post("/raw_materials", data={"rake_id": rake_id, "sttn_from": "BSUA", "ldng_time": ldng,
                       "sub_commodity": names, "wagons": counts, "action": action, **extra})


def parts():
    return {r.rake_id: r.parts for r in rakes_app.raw_material_data()["rakes"]}


def test_save_edit_and_remove_a_mixed_rake(client):
    send(client, rake())
    reply = save(client, ["Full Lump", "Fines"], ["30", "28"], plant="RSP", missing="1")
    assert reply.status_code == 303 and "plant=RSP" in reply.location and "#" in reply.location
    assert parts() == {"R1": [("Full Lump", 30), ("Fines", 28)]}
    assert listed(missing_only=True) == []
    save(client, ["full lump"], ["58"])
    assert parts() == {"R1": [("Full Lump", 58)]}
    assert rakes_app.raw_material_data()["suggestions"]["Iron Ore"] == ["Full Lump"]
    save(client, [], [], action="remove")
    assert parts() == {"R1": []}


def test_kiriburu_ore_gets_its_sub_commodity_by_source(client):
    send(client, rake("F", src="FOS"), rake("L", src="SOBK"), rake("OTHER"), rake("COAL", src="FOS", cmdt="STC"),
         rake("NO-COUNT", src="FOS", units=""))
    assert parts() == {"F": [("Fines", 58)], "L": [("Lump", 58)], "OTHER": [], "COAL": [], "NO-COUNT": []}
    assert sorted(listed(missing_only=True)) == ["COAL", "NO-COUNT", "OTHER"]
    page = client.get("/raw_materials").get_data(as_text=True)
    assert 'value="Fines"' in page and 'value="Lump"' in page
    assert "Remove entry" not in page  # Nothing is saved, so there is nothing to remove


def test_saved_entry_overrides_the_one_by_source(client):
    send(client, rake("F", src="FOS"))
    save(client, ["Fines", "Lump"], ["30", "28"], rake_id="F", sttn_from="FOS")
    assert parts() == {"F": [("Fines", 30), ("Lump", 28)]}
    assert "Remove entry" in client.get("/raw_materials").get_data(as_text=True)
    save(client, [], [], rake_id="F", sttn_from="FOS", action="remove")
    assert parts() == {"F": [("Fines", 58)]}


def test_invalid_entry_keeps_what_was_typed(client):
    send(client, rake())
    reply = save(client, ["Typed Grade"], ["10"])
    page = reply.get_data(as_text=True)
    assert reply.status_code == 400 and "Wagons add up to 10, but the rake has 58." in page
    assert 'value="Typed Grade"' in page and parts() == {"R1": []}


@pytest.mark.parametrize("rake_id, ldng", [("R1", "01-01-2026 00:00"), ("", "23-11-2026 10:00")])
def test_rake_not_in_the_latest_list_saves_nothing(client, rake_id, ldng):
    send(client, rake(), rake(""))
    reply = save(client, ["A"], ["58"], rake_id=rake_id, ldng=ldng)
    assert reply.status_code == 409 and b"no longer in the latest list" in reply.data
    session = rakes_app.SessionDB()
    assert session.query(rakes_app.RakeSubCommodity).count() == 0
    session.close()


def test_changed_wagon_count_is_flagged(client):
    send(client, rake())
    save(client, ["A"], ["58"])
    send(client, rake(units="57+1"))
    assert rakes_app.raw_material_data()["rakes"][0].check_wagons
    assert "check wagons" in client.get("/raw_materials").get_data(as_text=True)


def test_entry_survives_a_revision_before_departure(client):
    send(client, rake(ldng="23-11-2026 23:55"))
    save(client, ["A"], ["58"], ldng="23-11-2026 23:55")
    send(client, rake(ldng="24-11-2026 04:10", dept="24-11-2026 05:00"))
    assert parts() == {"R1": [("A", 58)]}


def test_entry_does_not_pass_to_a_new_trip(client):
    send(client, rake(dept="23-11-2026 11:00"))
    save(client, ["A"], ["58"])
    send(client, rake(ldng="26-11-2026 09:00"))
    assert parts() == {"R1": []}


def test_entry_returns_after_a_partial_send(client):
    send(client, rake())
    save(client, ["A"], ["58"])
    send(client, rake("OTHER"))
    assert listed() == ["OTHER"]
    send(client, rake())
    assert parts() == {"R1": [("A", 58)]}


def test_inbound_send_accepts_values_that_are_not_text(client):
    send(client, rake())
    save(client, ["A"], ["58"])  # With an entry saved, the next send also compares the two lists.
    numbers = [7, 8, 123, 5, 0, 20261123, 1, 58, 9, 2, 3]
    assert send(client, numbers, rake(cmdt=5), rake(rake_id=7, dest="HSPG", ldng=20261123))["inserted"] == 3


def test_summary_table_shows_rake_shares_wagons_and_tonnage(client):
    send(client, rake())
    save(client, ["A", "B"], ["24", "34"])
    page = " ".join(client.get("/raw_materials").get_data(as_text=True).split())
    assert "Tonnage (T)" in page and "<th>Commodity</th><th>Plant</th>" in page
    assert '<th rowspan="3">Iron Ore</th> <th rowspan="3"><a href="#rakes-RSP-iron-ore"' in page
    assert '<td>A</td> <td class="num">0.41</td> <td class="num">24</td> <td class="num">1680</td>' in page
    assert '<td class="num">1.00</td> <td class="num">58</td> <td class="num">4060</td>' in page


def test_summary_plant_names_link_to_their_rakes(client):
    send(client, rake("ORE"), rake("IMP", cmdt="IMCL"))
    page = client.get("/raw_materials").get_data(as_text=True)
    for anchor in ("rakes-RSP-iron-ore", "rakes-RSP-imported-coal"):
        assert f'href="#{anchor}"' in page and f'id="{anchor}"' in page
    # With only those not entered listed, a fully entered group isn't below: its link shows all rakes.
    save(client, ["A"], ["58"], rake_id="ORE")
    page = client.get("/raw_materials?plant=RSP&missing=1").get_data(as_text=True)
    assert 'href="/raw_materials?plant=RSP#rakes-RSP-iron-ore"' in page and 'id="rakes-RSP-iron-ore"' not in page
    assert 'href="#rakes-RSP-imported-coal"' in page


def test_isp_imported_coal_shows_its_siding_after_the_source(client):
    send(client, rake("BURN", dest="BCME", cmdt="IMCL"), rake("IISCO", dest="IISD", cmdt="IMCL"),
         rake("ORE", dest="IISD"), rake("RSP", dest="HSPG", cmdt="IMCL"))
    sidings = {r.rake_id: r.siding for r in rakes_app.raw_material_data()["rakes"]}
    assert sidings == {"BURN": "BCME", "IISCO": "IISD", "ORE": None, "RSP": None}
    page = " ".join(client.get("/raw_materials").get_data(as_text=True).split())
    assert "BARSUA (BSUA) &rarr; BCME</td>" in page and "BARSUA (BSUA) &rarr; IISD</td>" in page
    # The list by day shows the source, the plant and its siding.
    assert "BARSUA (BSUA) &rarr; ISP (BCME)</td>" in page and "BARSUA (BSUA) &rarr; ISP (IISD)</td>" in page


def test_saved_rake_stays_in_view_under_the_not_entered_filter(client):
    send(client, rake(), rake("R2"))
    reply = save(client, ["A"], ["58"], missing="1")
    page = client.get(reply.location).get_data(as_text=True)
    assert 'id="rake-R1-BSUA-23-11-2026-10-00"' in page and 'id="rake-R2-BSUA-23-11-2026-10-00"' in page


def test_rake_shows_route_transit_times_and_time_lapsed(client, monkeypatch):
    now = rakes_app.datetime.now(rakes_app.IST).replace(tzinfo=None)
    session = rakes_app.SessionDB()
    for received, hours in ((now - rakes_app.timedelta(days=40), 20.0), (now, 30.0), (now, 34.0)):
        session.add(rakes_app.Rake(received_time=received, transit_time_hrs=hours, sttn_from="BSUA",
                                   sttn_to="RSP", sttn_to_code="HSPG", commodity="IRON ORE"))
    session.add(rakes_app.Rake(received_time=now, transit_time_hrs=99.0, sttn_from="BSUA", sttn_to="RSP",
                               sttn_to_code="HSPG", commodity="COAL"))  # Another commodity's route
    session.add(rakes_app.Rake(received_time=now, transit_time_hrs=77.0, sttn_from="BSUA", sttn_to="RSP",
                               sttn_to_code="NHSB", commodity="IRON ORE"))  # The plant's other station
    session.add(rakes_app.Rake(received_time=now, transit_time_hrs=88.0, sttn_from="BSUA", sttn_to="RSP",
                               commodity="IRON ORE", cmdt="X"))  # Arrival station not known
    session.commit()
    session.close()
    loaded = (now - rakes_app.timedelta(hours=10)).strftime("%d-%m-%Y %H:%M")
    send(client, rake(ldng=loaded), rake("NEW", cmdt="IMCL"))
    first, second = rakes_app.raw_material_data()["rakes"]
    assert first.transit["current"] == {"avg": 32.0, "count": 2}
    assert first.transit["best"]["avg"] in (20.0, 32.0)  # 40 days back may share this month
    assert 9.9 <= first.lapsed_hrs <= 10.1
    assert second.transit == {"best": None, "current": None}
    page = client.get("/raw_materials").get_data(as_text=True)
    assert "Transit Time (hrs " in page and 'class="rm-tt-key"' in page and "Time lapsed (hrs)" in page
    assert page.index("Time lapsed (hrs)") < page.index("Km left")
    assert '<div class="rm-tt-avg">32.0</div>' in page


RECEIVED_COLUMNS = ["Sr No", "Received Time", "Dispatched Time", "Transit Time", "Sttn From", "Sttn To", "Cmdt",
                    "Totl Unts", "Rake Type"]


def received(dest, hours, day):
    return ["1", f"{day}-11-2026 10:00", f"{day - 2}-11-2026 10:00", f"{hours}:00", "HDCB", dest, "IMCL", "58", "BOXN"]


def test_received_rakes_keep_their_arrival_station(client):
    rows = [received("BCME", 50, 20), received("IISD", 60, 21), received("IISD", 70, 22)]
    reply = client.post("/api/rakes", json={"columns": RECEIVED_COLUMNS, "rows": rows}, headers=AUTH)
    assert reply.get_json() == {"received": 3, "inserted": 3, "skipped": 0, "stations_filled": 0}
    session = rakes_app.SessionDB()
    saved = sorted((r.sttn_to, r.sttn_to_code) for r in session.query(rakes_app.Rake))
    session.close()
    assert saved == [("ISP", "BCME"), ("ISP", "IISD"), ("ISP", "IISD")]
    inbound = [type("R", (), {"cmdt": "IMCL", "sttn_to": dest, "sttn_from": "HDCB"}) for dest in ("BCME", "IISD")]
    session = rakes_app.SessionDB()
    transit = rakes_app.raw_material_transit(session, inbound, rakes_app.datetime(2026, 11, 29).date())
    session.close()
    assert transit[("IMPORTED COAL", "BCME", "HDCB")]["current"] == {"avg": 50.0, "count": 1}
    assert transit[("IMPORTED COAL", "IISD", "HDCB")]["current"] == {"avg": 65.0, "count": 2}


def test_reupload_fills_the_arrival_station_of_earlier_rakes(client):
    rows = [received("BCME", 50, 20), received("IISD", 60, 21)]
    client.post("/api/rakes", json={"columns": RECEIVED_COLUMNS, "rows": rows}, headers=AUTH)
    session = rakes_app.SessionDB()
    session.query(rakes_app.Rake).update({"sttn_to_code": None})  # As saved before stations were kept
    session.commit()
    reply = client.post("/api/rakes", json={"columns": RECEIVED_COLUMNS, "rows": rows}, headers=AUTH)
    assert reply.get_json() == {"received": 2, "inserted": 0, "skipped": 2, "stations_filled": 2}
    assert sorted(r.sttn_to_code for r in session.query(rakes_app.Rake)) == ["BCME", "IISD"]
    session.close()


def test_startup_fills_the_station_of_one_station_plants(client):
    session = rakes_app.SessionDB()
    session.add(rakes_app.Rake(received_time=rakes_app.datetime(2026, 11, 1), sttn_from="A", sttn_to="BSL", cmdt="X"))
    session.add(rakes_app.Rake(received_time=rakes_app.datetime(2026, 11, 1), sttn_from="A", sttn_to="ISP", cmdt="X"))
    session.commit()
    rakes_app.add_destination_station(rakes_app.engine)
    assert sorted((r.sttn_to, r.sttn_to_code) for r in session.query(rakes_app.Rake)) == [("BSL", "BSCS"), ("ISP", None)]
    session.close()


def test_rakes_are_listed_oldest_loading_first(client):
    send(client, rake("LATE", ldng="24-11-2026 09:00"), rake("NODATE", ldng=""),
         rake("EARLY", ldng="22-11-2026 23:30"), rake("MID", ldng="23-11-2026 10:00"))
    assert listed() == ["EARLY", "MID", "LATE", "NODATE"]


def test_downloads_before_any_list(client):
    assert client.get("/raw_materials/report.xlsx").status_code == 404
    assert client.get("/raw_materials/report.pdf").status_code == 404


def test_excel_report_has_summary_and_rakes_following_the_filters(client):
    import io
    from openpyxl import load_workbook
    send(client, rake("R1"), rake("COAL1", cmdt="STC"), rake("BHILAI", dest="BSPC"))
    save(client, ["Lumps"], ["58"])
    page = client.get("/raw_materials").get_data(as_text=True)
    assert "/raw_materials/report.xlsx" in page and "/raw_materials/report.pdf" in page

    reply = client.get("/raw_materials/report.xlsx?plant=RSP")
    assert reply.status_code == 200 and "raw_material_status_RSP_" in reply.headers["Content-Disposition"]
    book = load_workbook(io.BytesIO(reply.data))
    assert book.sheetnames == ["Summary", "Rakes"]
    summary = [row for row in book["Summary"].iter_rows(min_row=7, values_only=True)]
    assert ("Iron Ore", "RSP", "Lumps", 1, 58, 58 * 70) in summary
    assert not any(row[0] == "Coal" for row in summary)  # Coal shows only PCC and MCC
    rakes = [row[14] for row in book["Rakes"].iter_rows(min_row=6, values_only=True)]
    assert rakes == ["R1", "COAL1"]  # BHILAI is at BSP

    book = load_workbook(io.BytesIO(client.get("/raw_materials/report.xlsx?missing=1").data))
    assert [row[14] for row in book["Rakes"].iter_rows(min_row=6, values_only=True)] == ["BHILAI", "COAL1"]


def test_pdf_report(client):
    send(client, rake("R1"), rake("ST", ldng="", units=""))
    reply = client.get("/raw_materials/report.pdf")
    assert reply.status_code == 200 and reply.data.startswith(b"%PDF")


# ------------------ RECEIVED RAKES BY SUB-COMMODITY ------------------

def add_received(**fields):
    values = {"sr_no": "1", "received_time": rakes_app.datetime(2026, 12, 3, 9, 0),
              "dispatched_time": rakes_app.datetime(2026, 12, 1, 10, 0), "transit_time_hrs": 47.0,
              "sttn_from": "BSUA", "sttn_to": "RSP", "sttn_to_code": "HSPG", "cmdt": "IOST", "commodity": "IRON ORE",
              "rake_type": "BOXN", "totl_unts": 58, **fields}
    session = rakes_app.SessionDB()
    session.add(rakes_app.Rake(**values))
    session.commit()
    session.close()


@pytest.fixture
def received_client(client):
    """A trip in the In-Bound list with its sub-commodity, received two days later, and two other received
    rakes: one of no trip in the lists, and a pellet rake, which the page leaves out."""
    send(client, rake(ldng="30-11-2026 20:00", dept="01-12-2026 10:00"))
    assert save(client, ["Lump", "Fines"], ["30", "28"], ldng="30-11-2026 20:00").status_code == 303
    add_received()
    add_received(sttn_from="DMTO", received_time=rakes_app.datetime(2026, 12, 2, 9, 0))
    add_received(commodity="PELLET", cmdt="PIOR", sttn_from="ZZZZ")
    return client


def by_sub_commodity(**args):
    return rakes_app.received_sub_commodity_data(**{"start_text": "2026-12-01", "end_text": "2026-12-04", **args})


def test_received_rake_gets_the_sub_commodity_entered_on_the_way(received_client):
    data = by_sub_commodity()
    assert [(r.day, r.source_code, r.rake_id, r.parts, r.reason) for r in data["rakes"]] == [
        ("02-12-2026", "DMTO", None, [], "Not found in In-Bound lists"),
        ("03-12-2026", "BSUA", "R1", [("Lump", 30), ("Fines", 28)], "Not entered")]
    assert data["entered"] == 1
    assert [(b["day"], [(line["name"], line["rakes"]) for line in b["lines"]]) for b in data["totals"]] == [
        ("02-12-2026", [("Not entered", 1)]), ("03-12-2026", [("Fines", 28 / 58), ("Lump", 30 / 58)])]
    assert by_sub_commodity(plant="BSP")["rakes"] == [] and len(by_sub_commodity(plant="RSP")["rakes"]) == 2
    assert by_sub_commodity(start_text="2026-12-03", end_text="2026-12-03")["entered"] == 1


@pytest.mark.parametrize("start, end, error", [("2026-12-04", "2026-12-01", "after"), ("2026-12-01", "", "both"),
                                               ("2026-01-01", "2026-12-01", "at most")])
def test_received_dates_that_cant_be_used_show_the_last_7_days(client, start, end, error):
    data = by_sub_commodity(start_text=start, end_text=end)
    assert error in data["error"] and (data["end"] - data["start"]).days == 6


def test_received_rake_gets_its_sub_commodity_by_source(client):
    send(client, rake(src="SOBK", ldng="30-11-2026 20:00", dept="01-12-2026 10:00"))
    add_received(sttn_from="SOBK")
    assert [(r.rake_id, r.parts) for r in by_sub_commodity()["rakes"]] == [("R1", [("Lump", 58)])]


def test_received_page_and_downloads(received_client):
    page = received_client.get("/received_sub_commodities?start=2026-12-01&end=2026-12-04").get_data(as_text=True)
    assert "Daily Totals by Sub-commodity" in page and "Lump 30 + Fines 28" in page and ">R1<" in page
    assert "Not found in In-Bound lists" in page and "PELLET" not in page and "ZZZZ" not in page
    assert page.count('class="rs-day"') == 2
    excel = received_client.get("/received_sub_commodities/report.xlsx?plant=RSP&start=2026-12-01&end=2026-12-04")
    assert excel.status_code == 200 and "received_by_sub_commodity_RSP_20261201_20261204.xlsx" in excel.headers["Content-Disposition"]
    workbook = __import__("openpyxl").load_workbook(__import__("io").BytesIO(excel.data))
    assert workbook.sheetnames == ["Daily totals", "Received rakes"]
    assert "Lump 30 + Fines 28" in [cell.value for cell in workbook["Received rakes"]["G"]]
    pdf = received_client.get("/received_sub_commodities/report.pdf?start=2026-12-01&end=2026-12-04")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")



PLACES = {"BARSUA": (22.0, 84.0), "DUMETRA": (22.02, 84.5), "ROURKELA+SIDING": (22.0, 85.0)}


def brouter_ends(url):
    """((lon, lat), (lon, lat)) a fake BRouter call asks for."""
    lonlats = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["lonlats"][0]
    return tuple(tuple(float(n) for n in point.split(",")) for point in lonlats.split("|"))


def fake_fetch(url, data=None, timeout=10):
    if "brouter" in url:  # A track along latitude 22 from the start's longitude to the end's
        (lon1, _), (lon2, _) = brouter_ends(url)
        return {"features": [{"geometry": {"coordinates": [[lon1, 22.0], [lon2, 22.0]]}}]}
    if "overpass" in url:
        return {"elements": []}
    for name, (lat, lon) in PLACES.items():
        if name in url:
            return [{"category": "railway", "type": "station", "name": name.replace("+", " ").title(),
                     "lat": str(lat), "lon": str(lon), "extratags": {}}]
    return []


def route_of_first(client):
    return client.get(f"/raw_materials/route?rake={rakes_app.raw_material_data()['rakes'][0].anchor}")


def test_route_json_for_listed_rake(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "route_fetch", fake_fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["rake_id"] == "R1" and data["split"] == 1 and data["approximate"] is False
    assert data["stations"]["current"]["label"] == "DUMETRA (DMTO)" and data["missing"] == []
    assert data["km_done"] == pytest.approx(51.6, abs=1) and data["rake_pos"] == [22.0, 84.5]


def test_route_unknown_rake_404(client):
    reply = client.get("/raw_materials/route?rake=rake-nope")
    assert reply.status_code == 404 and reply.get_json() == {"error": "Rake not found in the latest list."}


def test_route_falls_back_to_straight_line_and_lists_missing(client, monkeypatch):
    def fetch(url, data=None, timeout=10):
        if "brouter" in url:
            raise rakes_app.rail_routes.LookupFailed("down")
        if "DUMETRA" in url:
            return []
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["approximate"] is True and data["missing"] == ["DMTO"] and len(data["line"]) == 2
    assert data["rake_pos"] is None and "Approximate line — track route not found" in data["notes"]


def test_route_at_destination_needs_no_router(client, monkeypatch):
    def fetch(url, data=None, timeout=10):
        assert "brouter" not in url
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1", src="HSPG", at="HSPG"))
    data = route_of_first(client).get_json()
    assert data["km_left"] == 0 and data["line"] == [[22.0, 85.0]]


def test_rake_id_opens_route_map(client):
    send(client, rake("R1"))
    page = client.get("/raw_materials").get_data(as_text=True)
    anchor = rakes_app.raw_material_data()["rakes"][0].anchor
    assert f'class="rm-route" data-rake="{anchor}">R1</button>' in page
    assert 'id="rm-map-dialog"' in page
    assert '<script src="https://unpkg.com/leaflet' not in page and '<link rel="stylesheet" href="https://unpkg.com/leaflet' not in page


def test_route_with_only_current_station_has_no_km(client, monkeypatch):
    def fetch(url, data=None, timeout=10):
        if "BARSUA" in url or "ROURKELA" in url:
            return []
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["rake_pos"] == [22.02, 84.5] and data["km_left"] is None and data["km_done"] is None
    assert data["split"] is None and data["missing"] == ["BSUA", "HSPG"]


def test_route_from_current_station_when_source_not_found(client, monkeypatch):
    asked = []
    def fetch(url, data=None, timeout=10):
        if "brouter" in url:
            asked.append(url)
            return {"features": [{"geometry": {"coordinates": [[84.5, 22.0], [85.0, 22.0]]}}]}
        if "BARSUA" in url:
            return []
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["approximate"] is False and asked and "84.500000,22.020000" in asked[0]
    assert data["split"] == 0 and data["km_done"] is None and data["km_left"] == pytest.approx(51.6, abs=1)


def test_route_map_dialog_comes_before_its_script(client):
    send(client, rake("R1"))
    page = client.get("/raw_materials").get_data(as_text=True)
    assert page.index('id="rm-map-dialog"') < page.index('getElementById("rm-map-dialog")')


def test_route_map_has_a_legend_for_km_covered_and_left_in_two_colours(client):
    send(client, rake("R1"))
    page = client.get("/raw_materials").get_data(as_text=True)
    assert '<span class="rm-key rm-key-done"></span> Covered <b id="rm-km-done">' in page
    assert '<span class="rm-key rm-key-left"></span> Left <b id="rm-km-left">' in page
    colours = {name: re.search(rf"--rm-{name}: (#[0-9a-f]{{6}})", page).group(1) for name in ("done", "left")}
    assert colours["done"] != colours["left"]


def test_route_runs_through_where_the_rake_is_now(client, monkeypatch):
    """Source to current station and current station to destination, so a rake that took a longer way
    than the shortest track is drawn on the track it took."""
    asked = []

    def fetch(url, data=None, timeout=10):
        if "brouter" in url:
            ends = brouter_ends(url)
            asked.append(ends)
            if ends == ((84.0, 22.0), (84.5, 22.02)):  # Barsua to Dumetra: a way round by the north
                return {"features": [{"geometry": {"coordinates": [[84.0, 22.0], [84.25, 22.5], [84.5, 22.0]]}}]}
            if ends == ((84.5, 22.02), (85.0, 22.0)):  # Dumetra to Rourkela
                return {"features": [{"geometry": {"coordinates": [[84.5, 22.0], [85.0, 22.0]]}}]}
            pytest.fail(f"asked for the direct route {ends}")
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["line"] == [[22.0, 84.0], [22.5, 84.25], [22.0, 84.5], [22.0, 85.0]] and data["split"] == 2
    north = rakes_app.rail_routes.line_km([(22.0, 84.0), (22.5, 84.25), (22.0, 84.5)])
    assert data["km_done"] == pytest.approx(north, abs=0.1) and data["km_left"] == pytest.approx(51.6, abs=1)
    assert data["rake_pos"] == [22.0, 84.5] and len(asked) == 2
    assert data["notes"] == ["RBS route not looked up yet \u2014 showing the map's track route."]


def test_route_goes_direct_when_a_part_through_the_current_station_is_not_found(client, monkeypatch):
    def fetch(url, data=None, timeout=10):
        if "brouter" in url and brouter_ends(url) == ((84.0, 22.0), (84.5, 22.02)):
            raise rakes_app.rail_routes.LookupFailed("no track found", status=400)
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["line"] == [[22.0, 84.0], [22.0, 85.0]] and data["approximate"] is False
    assert data["split"] == 0 and data["km_left"] == pytest.approx(103.2, abs=1)


# ------------------ RBS route ------------------

def save_rbs(start, end, path):
    """An RBS lookup as the extension saves it: path is [(station, cumulative km), ...]."""
    reply = rakes_app.app.test_client().post("/api/distances", headers=AUTH, json={"distances": [
        {"from": start, "to": end, "km": path[-1][1], "path": [{"code": c, "km": km} for c, km in path]}]})
    assert reply.status_code == 200


def pairs(*codes):
    return [{"from": pair[:4], "to": pair[5:]} for pair in codes]


def still_missing(client):
    reply = client.get("/api/missing_distances", headers=AUTH)
    assert reply.status_code == 200
    return reply.get_json()["missing_distances"]


ON_ROUTE = [("BSUA", 0), ("XMID", 21.3), ("DMTO", 41.7), ("HSPG", 96.9)]
OFF_ROUTE = [("BSUA", 0), ("XMID", 21.3), ("HSPG", 80.0)]


def test_inbound_send_asks_for_the_source_to_plant_route_first(client):
    assert send(client, rake())["missing_distances"] == pairs("BSUA-HSPG")


def test_rake_on_the_saved_route_needs_no_more_lookups(client):
    send(client, rake())
    save_rbs("BSUA", "HSPG", ON_ROUTE)
    assert still_missing(client) == []
    assert send(client, rake(at="XMID"))["missing_distances"] == []  # Nor when it moves along it
    listed_rake, = rakes_app.raw_material_data()["rakes"]
    assert (listed_rake.distance_km, listed_rake.left_pct) == (75.6, 78)


def test_rake_off_the_saved_route_needs_both_parts(client):
    send(client, rake())
    save_rbs("BSUA", "HSPG", OFF_ROUTE)
    assert still_missing(client) == pairs("BSUA-DMTO", "DMTO-HSPG")
    assert send(client, rake())["missing_distances"] == pairs("BSUA-DMTO", "DMTO-HSPG")
    assert rakes_app.raw_material_data()["rakes"][0].distance_km is None  # Not guessed


def test_both_parts_are_asked_when_the_source_to_plant_lookup_failed_or_is_unknown(client):
    send(client, rake())
    assert still_missing(client) == pairs("BSUA-DMTO", "DMTO-HSPG")  # The failed one waits for the next send
    client.post("/api/distances", headers=AUTH, json={"distances": [{"from": "BSUA", "to": "HSPG", "km": None}]})
    assert send(client, rake())["missing_distances"] == pairs("BSUA-DMTO", "DMTO-HSPG")


def test_a_saved_route_serves_only_its_own_siding(client):
    save_rbs("BSUA", "HSPG", ON_ROUTE)
    assert send(client, rake(dest="NHSB"))["missing_distances"] == pairs("BSUA-NHSB")


def test_a_route_from_another_source_answers_current_to_plant(client):
    save_rbs("ZZZZ", "HSPG", [("ZZZZ", 0), ("DMTO", 10), ("HSPG", 65.2)])
    save_rbs("BSUA", "HSPG", OFF_ROUTE)
    result = send(client, rake(), rake("FIN", cmdt="FINISHED"))  # FIN isn't a raw material rake
    assert result["missing_distances"] == pairs("BSUA-DMTO")
    assert rakes_app.raw_material_data()["rakes"][0].distance_km == 55.2


def test_a_saved_lookup_wins_over_the_km_from_a_route(client):
    save_rbs("BSUA", "HSPG", ON_ROUTE)
    save_rbs("DMTO", "HSPG", [("DMTO", 0), ("HSPG", 60)])
    send(client, rake())
    assert rakes_app.raw_material_data()["rakes"][0].distance_km == 60


def test_missing_distances_needs_the_token_and_works_before_any_list(client):
    assert client.get("/api/missing_distances").status_code == 401
    assert still_missing(client) == []


def test_route_map_is_cut_from_the_source_to_plant_route(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", RBS_PLACES)
    monkeypatch.setattr(rakes_app, "route_fetch", waypoint_fetch([]))
    save_rbs("BSUA", "HSPG", ON_ROUTE)
    send(client, rake())
    data = route_of_first(client).get_json()
    assert data["rbs"] is True and data["approximate"] is False and data["notes"] == []
    assert data["line"] == [[22.0, 84.0], [22.3, 84.2], [22.0, 84.5], [22.0, 85.0]] and data["split"] == 2
    assert (data["km_done"], data["km_left"], data["route_km"], data["rbs_km_left"]) == (41.7, 55.2, 96.9, 55.2)
    assert [stop["km"] for stop in data["stops"]] == [0, 21.3, 41.7, 96.9]


def test_distances_saved_before_routes_were_kept_are_asked_again_for_raw_material_rakes(client):
    session = rakes_app.SessionDB()
    for start, end in (("BSUA", "DMTO"), ("DMTO", "HSPG"), ("BSUA", "HSPG"), ("KKKK", "HSPG")):
        session.add(rakes_app.RailDistance(from_code=start, to_code=end, km=50, fetched_at=rakes_app.datetime(2026, 11, 1)))
    session.commit()
    session.close()
    result = send(client, rake(), rake("FIN", cmdt="FINISHED", at="KKKK"))  # Not a raw material rake
    assert result["missing_distances"] == pairs("BSUA-HSPG")
    save_rbs("BSUA", "HSPG", OFF_ROUTE)
    assert still_missing(client) == pairs("BSUA-DMTO", "DMTO-HSPG")


def test_distance_import_keeps_the_rbs_route(client):
    save_rbs("BSUA", "HSPG", [("BSUA", 0), ("XMID", 20.5), ("HSPG", 60.25)])
    row = rakes_app.SessionDB().get(rakes_app.RailDistance, ("BSUA", "HSPG"))
    assert row.km == 60.25 and rakes_app.json.loads(row.path) == [["BSUA", 0], ["XMID", 20.5], ["HSPG", 60.25]]


def test_distance_import_drops_an_unreadable_route_but_keeps_the_km(client):
    reply = client.post("/api/distances", headers=AUTH, json={"distances": [
        {"from": "BSUA", "to": "HSPG", "km": 60, "path": [{"code": "BSUA"}, "x"]}]})
    assert reply.get_json() == {"saved": 1}
    row = rakes_app.SessionDB().get(rakes_app.RailDistance, ("BSUA", "HSPG"))
    assert row.km == 60 and row.path is None


RBS_PLACES = {"BSUA": (22.0, 84.0), "XMID": (22.3, 84.2), "DMTO": (22.0, 84.5), "HSPG": (22.0, 85.0)}


def waypoint_fetch(asked):
    """BRouter that runs straight through the points it is asked for."""
    def fetch(url, data=None, timeout=10):
        if "brouter" in url:
            ends = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["lonlats"][0].split("|")
            asked.append(len(ends))
            return {"features": [{"geometry": {"coordinates": [[float(n) for n in p.split(",")] for p in ends]}}]}
        return fake_fetch(url, data=data, timeout=timeout)
    return fetch


def test_route_follows_rbs_and_uses_its_km(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", RBS_PLACES)
    asked = []
    monkeypatch.setattr(rakes_app, "route_fetch", waypoint_fetch(asked))
    save_rbs("BSUA", "DMTO", [("BSUA", 0), ("XMID", 21.3), ("NOWHERE", 30), ("DMTO", 41.7)])
    save_rbs("DMTO", "HSPG", [("DMTO", 0), ("HSPG", 55.2)])
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["rbs"] is True and data["approximate"] is False and data["notes"] == []
    assert data["line"] == [[22.0, 84.0], [22.3, 84.2], [22.0, 84.5], [22.0, 85.0]] and data["split"] == 2
    assert (data["km_done"], data["km_left"], data["route_km"]) == (41.7, 55.2, 96.9)
    assert data["rake_pos"] == [22.0, 84.5] and asked == [3, 2]
    assert {"label": "XMID", "pos": [22.3, 84.2], "km": 21.3} in data["stops"]


def test_rbs_route_at_the_source_is_all_left(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", RBS_PLACES)
    monkeypatch.setattr(rakes_app, "route_fetch", waypoint_fetch([]))
    save_rbs("BSUA", "HSPG", [("BSUA", 0), ("XMID", 21.3), ("HSPG", 80.0)])
    send(client, rake("R1", at="BSUA"))
    data = route_of_first(client).get_json()
    assert data["rbs"] is True and data["split"] == 0 and (data["km_done"], data["km_left"]) == (0, 80.0)


def test_rbs_route_at_the_destination_is_all_covered(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", RBS_PLACES)
    monkeypatch.setattr(rakes_app, "route_fetch", waypoint_fetch([]))
    save_rbs("BSUA", "HSPG", [("BSUA", 0), ("XMID", 21.3), ("HSPG", 80.0)])
    send(client, rake("R1", at="HSPG"))
    data = route_of_first(client).get_json()
    assert data["rbs"] is True and data["split"] == len(data["line"]) - 1 and (data["km_done"], data["km_left"]) == (80.0, 0)


def test_rbs_route_drawn_station_to_station_when_the_track_is_not_found(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", RBS_PLACES)

    def fetch(url, data=None, timeout=10):
        if "brouter" in url:
            raise rakes_app.rail_routes.LookupFailed("down")
        return fake_fetch(url, data=data, timeout=timeout)
    monkeypatch.setattr(rakes_app, "route_fetch", fetch)
    save_rbs("BSUA", "DMTO", [("BSUA", 0), ("XMID", 21.3), ("DMTO", 41.7)])
    save_rbs("DMTO", "HSPG", [("DMTO", 0), ("HSPG", 55.2)])
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["rbs"] is True and data["approximate"] is True
    assert data["line"] == [[22.0, 84.0], [22.3, 84.2], [22.0, 84.5], [22.0, 85.0]] and data["split"] == 2
    assert (data["km_done"], data["km_left"]) == (41.7, 55.2)


def test_without_rbs_route_the_map_route_is_shown_with_a_note(client, monkeypatch):
    monkeypatch.setattr(rakes_app, "route_fetch", fake_fetch)
    send(client, rake("R1"))
    data = route_of_first(client).get_json()
    assert data["rbs"] is False and data["split"] == 1
    assert "RBS route not looked up yet \u2014 showing the map's track route." in data["notes"]

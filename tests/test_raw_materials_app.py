"""The Raw Material Status page, against a database in a temporary folder."""
import os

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
                  rakes_app.RailDistance, rakes_app.StationLookup):
        session.query(model).delete()
    session.commit()
    session.close()
    monkeypatch.setattr(rakes_app, "commodity_mappings",
                        {"IOST": "IRON ORE", "STC": "COAL", "IMCL": "IMPORTED COAL", "PIOR": "PELLET"})
    monkeypatch.setattr(rakes_app, "station_mappings", {"BSUA": "BARSUA", "DMTO": "DUMETRA", "HSPG": "ROURKELA SIDING"})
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


def test_list_by_commodity_then_source_then_loading(client):
    send(client, rake("ORE"), rake("IMP", cmdt="IMCL"), rake("C-DMTO-LATE", cmdt="STC", src="DMTO", ldng="24-11-2026 10:00"),
         rake("C-BSUA", cmdt="STC"), rake("C-DMTO-EARLY", cmdt="STC", src="DMTO", dest="BSPC"))
    data = rakes_app.raw_material_data()
    assert [r.rake_id for r in data["by_source"]] == ["C-BSUA", "C-DMTO-EARLY", "C-DMTO-LATE", "IMP", "ORE"]
    assert [r.rake_id for r in rakes_app.raw_material_data(plant="BSP")["by_source"]] == ["C-DMTO-EARLY"]
    page = client.get("/raw_materials").get_data(as_text=True)
    assert "Rakes by Commodity and Source" in page
    # One heading per commodity and per source, however many rakes it has.
    assert page.count('rm-commodity"><th colspan="10">Coal<') == 1
    assert page.count(">Coal · BARSUA (BSUA)<") == 1 and page.count(">Coal · DUMETRA (DMTO)<") == 1
    assert 'id="src-rake-C-BSUA' in page and 'name="table" value="src"' in page


def test_saving_from_the_list_by_source_returns_to_it(client):
    send(client, rake())
    reply = save(client, ["Full Lump"], ["58"], table="src")
    assert reply.status_code == 303 and "#src-rake-R1" in reply.location
    assert "#rake-R1" in save(client, ["Full Lump"], ["58"]).location
    # A failed entry opens the form only in the table it was typed in.
    page = save(client, ["Typed Grade"], ["10"], table="src").get_data(as_text=True)
    assert page.count('value="Typed Grade"') == 1
    assert page.index('value="Typed Grade"') > page.index("Rakes by Commodity and Source")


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
    # The list by commodity and source shows the plant and its siding in place of the source.
    assert "ISP &rarr; BCME</td>" in page and "ISP &rarr; IISD</td>" in page
    assert page.count("&rarr;") == 4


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

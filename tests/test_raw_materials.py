"""Rules of the Raw Material Status page."""
from types import SimpleNamespace as Rake

import pytest

import raw_materials as rules


def test_sections():
    assert rules.section_of("NON PROGRAMMED COAL") == "Coal"
    assert rules.section_of("IMPORTED COAL") == "Imported Coal"
    assert rules.section_of("PELLET") is None


def test_wagon_count():
    assert rules.wagon_count("58+1") == 58
    assert rules.wagon_count("") is None and rules.wagon_count(None) is None and rules.wagon_count("x") is None


def test_good_lines_are_tidied_and_reuse_known_spelling():
    assert rules.check_lines(["  full   lump ", ""], ["58", ""], 58, ["Full Lump"]) == ([("Full Lump", 58)], [])


@pytest.mark.parametrize("names, counts, error", [
    ([""], [""], "Enter at least one sub-commodity."),
    ([""], ["58"], "Enter a sub-commodity on every line."),
    (["A"], ["29.5"], "Wagons must be a whole number above 0."),
    (["A"], ["abc"], "Wagons must be a whole number above 0."),
    (["A"], ["0"], "Wagons must be a whole number above 0."),
    (["A"], [""], "Wagons must be a whole number above 0."),
    (["A", "a"], ["30", "28"], "a is entered twice."),
    (["A", "B"], ["30", "20"], "Wagons add up to 50, but the rake has 58."),
])
def test_bad_lines(names, counts, error):
    assert error in rules.check_lines(names, counts, 58, [])[1]


def test_total_is_not_checked_without_a_wagon_count():
    assert rules.check_lines(["A"], ["12"], None, []) == ([("A", 12)], [])


def ore(wagons, *parts):
    return Rake(plant="BSP", section="Iron Ore", wagons=wagons, parts=list(parts))


def test_summary_counts_each_part_as_its_share_of_the_rake():
    rakes = [ore(58, ("PCC", 24), ("B", 34)), ore(58, ("PCC", 58)), ore(38, ("PCC", 38)),
             ore(58, ("PCC", 37), ("B", 21)), ore(None)]
    [block] = rules.summary(rakes, ["BSP", "RSP"])
    assert (block["rakes"], block["wagons"], block["tonnes"]) == (5, 212, 212 * 70)
    pcc, b, not_entered = block["lines"]
    # 24/58 + 58/58 + 38/38 + 37/58
    assert (pcc["name"], round(pcc["rakes"], 2), pcc["wagons"], pcc["tonnes"]) == ("PCC", 3.05, 157, 10990)
    assert (b["name"], round(b["rakes"], 2), b["wagons"], b["tonnes"]) == ("B", 0.95, 55, 3850)
    assert not_entered == {"name": "Not entered", "rakes": 1, "wagons": 0, "tonnes": 0}


def test_summary_coal_shows_only_pcc_and_mcc_with_totals_of_those():
    def one(plant, *parts):
        return Rake(plant=plant, section="Coal", wagons=58, parts=list(parts))

    blocks = rules.summary([one("BSP", ("mcc", 29), ("Midling", 29)), one("BSP", ("PCC", 58)), one("BSP"),
                            one("DSP", ("Washery", 58))], ["BSP", "DSP"])
    [block] = blocks  # DSP has no PCC or MCC
    assert [line["name"] for line in block["lines"]] == ["PCC", "mcc"]
    assert (block["rakes"], block["wagons"], block["tonnes"]) == (1.5, 87, 87 * 70)
    assert block["section_rows"] == 3


def test_summary_runs_coal_first_then_plants_with_pcc_mcc_midling_in_order():
    def one(plant, section, *names):
        return Rake(plant=plant, section=section, wagons=len(names) or 58, parts=[(name, 1) for name in names])

    blocks = rules.summary([
        one("BSP", "Iron Ore", "Fines"), one("BSP", "Imported Coal", "Soft"), one("DSP", "Coal", "PCC"),
        one("BSP", "Coal", "midling", "IPT-Coke", "MCC", "PCC"), one("BSP", "Coal"),
    ], ["BSP", "DSP"])
    assert [(block["section"], block["plant"]) for block in blocks] == [
        ("Coal", "BSP"), ("Coal", "DSP"), ("Imported Coal", "BSP"), ("Iron Ore", "BSP")]
    assert [line["name"] for line in blocks[0]["lines"]] == ["PCC", "MCC"]
    assert [line["name"] for line in blocks[2]["lines"]] == ["Soft"]
    # Rows the commodity's cell spans (each plant's lines and total), on its first plant only.
    assert [block["section_rows"] for block in blocks] == [5, 0, 2, 2]


def test_summary_shares_add_up_to_one_rake_when_wagons_have_changed():
    # FOIS now shows 57 wagons for a rake entered with 58.
    [block] = rules.summary([ore(57, ("A", 29), ("B", 29))], ["BSP"])
    assert [line["rakes"] for line in block["lines"]] == [0.5, 0.5]


def row(ldng, dept="", dest="BSPC", rake_id="R1"):
    return Rake(rake_id=rake_id, sttn_from="RSDG", sttn_to=dest, ldng_time=ldng, dept_time=dept)


TRIP = {("R1", "RSDG", "BSPC", "T1")}


def test_entry_follows_a_revised_loading_time_before_departure():
    assert rules.moved_entries(TRIP, [row("T1")], [row("T2", "D")]) == {("R1", "RSDG", "T1"): "T2"}


@pytest.mark.parametrize("previous, latest", [
    ([row("T1", "D")], [row("T2")]),              # had departed: a new trip
    ([], [row("T2")]),                            # not in the list before
    ([row("T0")], [row("T2")]),                   # list before had another loading time
    ([row("T1")], [row("T2", dest="HSPG")]),      # destination differs
    ([row("T1")], [row("T1")]),                   # nothing changed
    ([row("T1")], [row("")]),                     # new loading time blank
    ([row("T1")], [row("T2"), row("T1")]),        # old trip still listed
])
def test_entry_stays_where_it_is(previous, latest):
    assert rules.moved_entries(TRIP, previous, latest) == {}


def test_monthly_transit_best_month_and_last_30_days():
    from datetime import date, datetime
    key, other = ("COAL", "BSL", "CCSP"), ("COAL", "BSL", "XX")
    rows = [
        (key, datetime(2026, 9, 3), 40.0), (key, datetime(2026, 9, 20), 30.0),  # Sep: 35
        (key, datetime(2026, 10, 5), 10.0), (key, datetime(2026, 10, 30), 50.0), # Oct: 30, the best
        (key, datetime(2026, 11, 2), 50.0), (key, datetime(2026, 11, 28), 30.0), # Nov: 40
        (key, datetime(2025, 10, 1), 1.0),                                       # Over a year ago
        (key, None, 5.0), (key, datetime(2026, 11, 1), None),
        (other, datetime(2026, 10, 1), 60.0),
    ]
    # Last 30 days from 29 Nov start on 30 Oct: 50, 50 and 30
    result = rules.monthly_transit(rows, date(2026, 11, 29))
    assert result[key] == {"best": {"avg": 30.0, "count": 2}, "current": {"avg": 43.33, "count": 3}}
    assert result[other] == {"best": {"avg": 60.0, "count": 1}, "current": None}


def test_hours_since_loading():
    from datetime import datetime
    now = datetime(2026, 11, 25, 16, 30)
    assert rules.hours_since("23-11-2026 10:00", now) == 54.5
    assert rules.hours_since("", now) is None
    assert rules.hours_since("No date", now) is None
    assert rules.hours_since("31-02-2026 10:00", now) is None


# ------------------ RECEIVED RAKES BY SUB-COMMODITY ------------------

DEP = rules.datetime(2026, 12, 1, 10, 0)


def trip(key, source="BSUA", plant="RSP", station="HSPG", cmdt="IOST", wagons=58, departure=DEP):
    return key, source, plant, station, cmdt, wagons, departure


def received(rake_id, source="BSUA", plant="RSP", station="HSPG", cmdt="IOST", wagons=58, departure=DEP):
    return rake_id, source, plant, station, cmdt, wagons, departure


def test_received_rake_links_to_the_trip_that_left_with_it():
    links = rules.link_received(
        [received(1), received(2, source="DMTO"), received(3, departure=DEP.replace(minute=1)), received(4, departure=None)],
        [trip("T1"), trip("T-OTHER-PLANT", plant="BSP")])
    assert links == {1: "T1", 2: rules.NOT_LINKED, 3: rules.NOT_LINKED, 4: rules.NOT_LINKED}


@pytest.mark.parametrize("field, value", [("station", "NHSB"), ("cmdt", "IOFN"), ("wagons", 40)])
def test_station_commodity_or_wagons_pick_between_trips(field, value):
    other = trip("T2", **{field: value})
    assert rules.link_received([received(1)], [trip("T1"), other]) == {1: "T1"}
    # A received rake's station isn't always known: then it doesn't narrow.
    assert rules.link_received([received(1, station=None)], [trip("T1"), trip("T2", station="NHSB")]) == {1: rules.UNCLEAR}


def test_two_rakes_that_fit_one_trip_are_unclear():
    assert rules.link_received([received(1), received(2)], [trip("T1")]) == {1: rules.UNCLEAR, 2: rules.UNCLEAR}
    assert rules.link_received([received(1)], [trip("T1"), trip("T2")]) == {1: rules.UNCLEAR}


def test_received_summary_by_day_and_commodity():
    rakes = [Rake(day="01-12-2026", section="Iron Ore", parts=[("Lump", 29), ("Fines", 29)], wagons=58),
             Rake(day="01-12-2026", section="Coal", parts=[], wagons=58),
             Rake(day="01-12-2026", section="Coal", parts=[("PCC", 58)], wagons=58),
             Rake(day="02-12-2026", section="Iron Ore", parts=[("Lump", 58)], wagons=58)]
    blocks = rules.received_summary(rakes)
    assert [(b["day"], b["section"], b["rakes"], b["wagons"]) for b in blocks] == [
        ("01-12-2026", "Coal", 2, 116), ("01-12-2026", "Iron Ore", 1, 58), ("02-12-2026", "Iron Ore", 1, 58)]
    assert [(line["name"], line["rakes"]) for line in blocks[0]["lines"]] == [("PCC", 1), ("Not entered", 1)]
    assert [(line["name"], line["rakes"], line["tonnes"]) for line in blocks[1]["lines"]] == [
        ("Fines", 0.5, 2030), ("Lump", 0.5, 2030)]
    assert [b["section_rows"] for b in blocks] == [3 + 3, 0, 2]

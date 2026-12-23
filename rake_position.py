"""The rake position: indents and pending allotments by loading station and destination, from the three
reports of fois_reports.py. The rules are those of the Rake_Position sheet of 1INDENT_STATUS_MAIN.xlsm.
Nothing here knows about Flask or the database."""
import json
from collections import Counter
from datetime import datetime

from indents import demand_date, whole_number

OTHERS = "SALES"  # The column of every destination that isn't in the lists
MIN_UNITS = 25  # An indent counts when more units than this are outstanding
GPWIS_SCHEME = "GWIS"

# Places of the cells used, in a row of each report
ODR_FROM, ODR_NO, ODR_DATE, ODR_TIME, ODR_CNSR, ODR_TO = 2, 3, 4, 5, 7, 15
ODR_TYPE, ODR_INDENTED, ODR_OUTSTANDING, ODR_SUPPLIED = 16, 17, 19, 21
GPWIS_FROM, GPWIS_CODE, GPWIS_TIME, GPWIS_NO, GPWIS_TO = 1, 4, 7, 8, 11
ALLOT_FROM, ALLOT_TO, ALLOT_NO, ALLOT_DATE = 3, 6, 7, 8


def load_lists(path):
    """The stations, destinations and wagon types of the report. Raises ValueError if they can't be read."""
    try:
        with open(path, encoding="utf-8-sig") as file:
            data = json.load(file)
        return {
            "stations": [str(code) for code in data["stations"]],
            "destinations": {item["code"]: bool(item["sail"]) for item in data["destinations"]},
            "wagon_types": {item["name"]: bool(item["pending"]) for item in data["wagon_types"]},
            "wagon_codes": {item["name"]: list(item["codes"]) for item in data["wagon_types"]},
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"rake_position_lists.json could not be read: {error!r}") from error


def clock(text):
    """"9:32" or "09:32" as a time, or None."""
    try:
        return datetime.strptime(text, "%H:%M").time()
    except ValueError:
        return None


def main_lines(rows):
    """One row per indent. FOIS lists a mixed rake on several rows, one per wagon type: the one with the
    most outstanding units stands for the indent. An indent whose rake has come is left out, even if the
    rake is up to MIN_UNITS wagons short: FOIS can go on showing all its units as outstanding."""
    best, indented, supplied, seen = {}, Counter(), Counter(), set()
    for row in rows:
        key = tuple(row[1:ODR_TYPE])
        line = (key, row[ODR_TYPE], row[ODR_INDENTED], row[ODR_OUTSTANDING])
        if line not in seen:  # An exact repeat must not count its units twice
            seen.add(line)
            indented[key] += whole_number(row[ODR_INDENTED])
        supplied[key] = max(supplied[key], whole_number(row[ODR_SUPPLIED]))
        if key not in best or whole_number(row[ODR_OUTSTANDING]) > whole_number(best[key][ODR_OUTSTANDING]):
            best[key] = row
    return [
        row for key, row in best.items()
        if not (supplied[key] > 0 and indented[key] - supplied[key] <= MIN_UNITS)
    ]


def gpwis_indents(rows):
    """The indents under the GPWIS scheme, as (from, to, number, date, time). The first row of an indent
    decides, as in the workbook."""
    schemes = {}
    for row in rows:
        date_text, _, time_text = row[GPWIS_TIME].partition(" ")
        key = (row[GPWIS_FROM], row[GPWIS_TO], row[GPWIS_NO], demand_date(date_text), clock(time_text))
        schemes.setdefault(key, row[GPWIS_CODE])
    return {key for key, scheme in schemes.items() if scheme == GPWIS_SCHEME}


def allotted_indents(rows):
    """The indents with a rake allotment, as (from, to, number, date). FOIS marks some numbers with a *."""
    return {
        (row[ALLOT_FROM], row[ALLOT_TO], row[ALLOT_NO].replace("*", "").strip(), demand_date(row[ALLOT_DATE]))
        for row in rows
    }


def cell(counts, stations, column, types):
    """One cell: "5 BOXN + 1 BOXN GP", and the sum when it holds more than one wagon type."""
    found = [(sum(counts[station, column, name] for station in stations), name) for name in types]
    found = [(count, name) for count, name in found if count]
    return {
        "text": " + ".join(f"{count} {name}" for count, name in found),
        "count": sum(count for count, _ in found),
        "mixed": len(found) > 1,
    }


def build_position(reports, lists):
    """The report's columns, station rows (with a Total row last), SAIL / Others summary and legend."""
    stations = lists["stations"]
    destinations = lists["destinations"]
    types = dict(lists["wagon_types"])  # A wagon type not in the lists joins at the end
    type_of = {code: name for name, codes in lists["wagon_codes"].items() for code in codes}
    gpwis = gpwis_indents(reports["gpwis"])
    allotted = allotted_indents(reports["allot"])

    indents, pending = Counter(), Counter()
    for row in main_lines([row for row in reports["odr"] if row[ODR_CNSR]]):
        source, to, number = row[ODR_FROM], row[ODR_TO], row[ODR_NO]
        if source not in stations or whole_number(row[ODR_OUTSTANDING]) <= MIN_UNITS:
            continue
        name = type_of.get(row[ODR_TYPE], row[ODR_TYPE])
        if not name:
            continue
        key = (source, to, number, demand_date(row[ODR_DATE]))
        if (*key, clock(row[ODR_TIME])) in gpwis and f"{name} GP" in types:
            name = f"{name} GP"
        types.setdefault(name, True)
        place = (source, to if to in destinations else OTHERS, name)
        indents[place] += 1
        if key not in allotted and types[name]:
            pending[place] += 1

    used = {column for _, column, _ in indents}
    columns = [code for code in destinations if code in used]
    if OTHERS in used or not columns:
        columns.append(OTHERS)

    def line(name, group):
        made = {"station": name}
        for kind, counts in (("indents", indents), ("pending", pending)):
            made[kind] = [cell(counts, group, column, types) for column in columns]
            made[f"{kind}_total"] = sum(item["count"] for item in made[kind])
        return made

    rows = [line(station, [station]) for station in stations] + [line("Total", stations)]

    def split(kind):
        sail = sum(item["count"] for column, item in zip(columns, rows[-1][kind]) if destinations.get(column))
        return [sail, rows[-1][f"{kind}_total"] - sail, rows[-1][f"{kind}_total"]]

    all_indents, all_pending = split("indents"), split("pending")
    return {
        "columns": columns,
        "rows": rows,
        "summary": [
            ("Indents", all_indents),
            ("Allotment Available", [have - wait for have, wait in zip(all_indents, all_pending)]),
            ("Allotment Pending", all_pending),
        ],
        "legend": "Wagon types: " + "; ".join(
            f"{name} = {', '.join(lists['wagon_codes'].get(name) or [name])}"
            for name in types if not name.endswith(" GP")
        ),
        "note": "Note: '<type> GP' = SAIL GPWIS indents of that type. Blank cells under \"Pending Allotment\" "
                "mean no allotment is pending against the placed indents.",
    }

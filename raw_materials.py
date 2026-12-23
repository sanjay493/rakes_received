"""Rules of the Raw Material Status page: which rakes it shows, what a sub-commodity entry may hold, its
summary, and which rake an entry belongs to after a new In-Bound list."""
import re
from datetime import datetime, timedelta
from itertools import zip_longest

BEST_MONTH_DAYS = 365  # Best monthly transit looks back this far from yesterday, as Commodity Analysis does
RECENT_DAYS = 30  # The recent transit time averages the rakes received in this many last days

# (section, the commodity names it takes in), in page order
SECTIONS = (
    ("Iron Ore", ("IRON ORE",)),
    ("Coal", ("COAL", "NON PROGRAMMED COAL")),
    ("Imported Coal", ("IMPORTED COAL",)),
)
SUMMARY_SECTIONS = ("Coal", "Imported Coal", "Iron Ore")  # Order of the summary table
# These sub-commodities lead their plant's rows in the summary, in this order; others follow by name.
SUB_COMMODITY_ORDER = ("PCC", "MCC", "MIDLING", "MIDDLING")
# Sections whose summary shows only these sub-commodities; their totals are of the lines shown.
SECTION_SUB_COMMODITIES = {"Coal": ("PCC", "MCC")}
# (plant, section) whose rake list shows each rake's siding: ISP takes imported coal at both IISD and BCME.
SIDING_SHOWN = {("ISP", "Imported Coal")}
# (section, source station) whose rakes all carry one sub-commodity: used until another is entered.
SOURCE_SUB_COMMODITIES = {("Iron Ore", "FOS"): "Fines", ("Iron Ore", "SOBK"): "Lump"}
NOT_ENTERED = "Not entered"
MAX_NAME = 80
TONNES_PER_WAGON = 70


def section_of(commodity):
    """The section a commodity name belongs to, or None."""
    wanted = (commodity or "").strip().upper()
    return next((section for section, names in SECTIONS if wanted in names), None)


def wagon_count(units):
    """The wagons in a TOTL UNTS value ("58+1" is 58 wagons), or None if it can't be read."""
    match = re.match(r"\s*([0-9]{1,4})\b", units or "")
    return int(match[1]) if match else None


def _text(value):
    """A rake field as trimmed text. A list being imported may hold values that aren't text yet."""
    return str(value or "").strip()


def trip_key(rake):
    """What identifies one loaded trip: Rake ID, source and loading time."""
    return _text(rake.rake_id), _text(rake.sttn_from).upper(), _text(rake.ldng_time)


def default_parts(section, source, wagons):
    """The sub-commodity lines of a rake with none entered, where its source decides them; else none.
    Needs the rake's wagons, as every line has a count."""
    name = SOURCE_SUB_COMMODITIES.get((section, _text(source).upper()))
    return [(name, wagons)] if name and wagons else []


def check_lines(names, counts, wagons, known):
    """Check the form's sub-commodity and wagon lines against the rake's wagons (None if unknown).
    known are the names already used, whose spelling is reused. Returns (lines, errors)."""
    spellings = {name.casefold(): name for name in known}
    lines, errors, seen = [], [], set()
    for name, count in zip_longest(names, counts, fillvalue=""):
        name = " ".join(name.split())[:MAX_NAME].strip()
        count = count.strip()
        if not name and not count:
            continue
        number = int(count) if re.fullmatch(r"[0-9]{1,4}", count) else 0
        if not name:
            errors.append("Enter a sub-commodity on every line.")
        elif name.casefold() in seen:
            errors.append(f"{name} is entered twice.")
        if number <= 0:
            errors.append("Wagons must be a whole number above 0.")
        seen.add(name.casefold())
        lines.append((spellings.get(name.casefold(), name), number))

    if not lines:
        errors.append("Enter at least one sub-commodity.")
    elif not errors and wagons is not None:
        total = sum(number for _, number in lines)
        if total != wagons:
            errors.append(f"Wagons add up to {total}, but the rake has {wagons}.")
    return lines, list(dict.fromkeys(errors))


def _line_order(line):
    name = line["name"].upper()
    rank = SUB_COMMODITY_ORDER.index(name) if name in SUB_COMMODITY_ORDER else len(SUB_COMMODITY_ORDER)
    return line["name"] == NOT_ENTERED, rank, line["name"].casefold()


def summary(rakes, plants):
    """Rakes, wagons and tonnes of each sub-commodity, by section and then plant. A rake counts under each
    of its sub-commodities as that part's share of its wagons (24 of 58 wagons is 24/58 of a rake), so it
    adds up to one rake in its section's totals. Tonnes are wagons x TONNES_PER_WAGON. section_rows on a
    section's first block is how many table rows the section takes (lines and totals), 0 on the rest."""
    blocks = []
    for section in SUMMARY_SECTIONS:
        first = len(blocks)
        for plant in plants:
            group = [rake for rake in rakes if rake.plant == plant and rake.section == section]
            if not group:
                continue
            lines = {}
            total = 0
            for rake in group:
                entered = sum(count for _, count in rake.parts)
                total += rake.wagons if rake.wagons is not None else entered
                for name, count in rake.parts or [(NOT_ENTERED, rake.wagons or 0)]:
                    line = lines.setdefault(name.casefold(), {"name": name, "rakes": 0, "wagons": 0})
                    # Of the wagons entered, so the shares make one rake even if FOIS has since changed its count.
                    line["rakes"] += count / entered if rake.parts else 1
                    line["wagons"] += count
            ordered = sorted(lines.values(), key=_line_order)
            rake_count = len(group)
            shown = SECTION_SUB_COMMODITIES.get(section)
            if shown:
                ordered = [line for line in ordered if line["name"].upper() in shown]
                if not ordered:
                    continue
                rake_count = sum(line["rakes"] for line in ordered)
                total = sum(line["wagons"] for line in ordered)
            for line in ordered:
                line["tonnes"] = line["wagons"] * TONNES_PER_WAGON
            blocks.append({"plant": plant, "section": section, "rakes": rake_count, "wagons": total,
                           "tonnes": total * TONNES_PER_WAGON, "lines": ordered, "section_rows": 0})
        if len(blocks) > first:
            blocks[first]["section_rows"] = sum(len(block["lines"]) + 1 for block in blocks[first:])
    return blocks


def _route(rake_id, source, destination):
    return _text(rake_id), _text(source).upper(), _text(destination).upper()


def moved_entries(trips, previous, latest):
    """FOIS can revise a rake's loading time while it is still at loading. trips are the saved entries'
    (rake_id, source, destination, loading time); previous and latest are the rakes of the list before
    and the new list. Returns {(rake_id, source, old loading time): new loading time} for the entries
    whose rake had not departed in the list before and now shows another loading time."""
    waiting = {
        (*_route(rake.rake_id, rake.sttn_from, rake.sttn_to), _text(rake.ldng_time))
        for rake in previous if not _text(rake.dept_time)
    }
    listed = {}
    for rake in latest:
        listed.setdefault(_route(rake.rake_id, rake.sttn_from, rake.sttn_to), set()).add(_text(rake.ldng_time))

    moves = {}
    for rake_id, source, destination, loaded in trips:
        times = listed.get((rake_id, source, destination), set())
        if rake_id and (rake_id, source, destination, loaded) in waiting and loaded not in times:
            new_times = sorted(filter(None, times))
            if new_times:
                moves[(rake_id, source, loaded)] = new_times[-1]
    return moves


def _average(hours):
    return {"avg": round(sum(hours) / len(hours), 2), "count": len(hours)}


def monthly_transit(rows, today):
    """{key: {"best": {"avg", "count"} or None, "current": ... or None}} from (key, received time, transit
    hours) rows: the lowest monthly average transit time of the last year (counted from yesterday, as on
    Commodity Analysis) and the average of the last 30 days (from the start of the day 30 days back), each
    with its rake count."""
    since = datetime.combine(today - timedelta(days=1 + BEST_MONTH_DAYS), datetime.min.time())
    recent_since = datetime.combine(today - timedelta(days=RECENT_DAYS), datetime.min.time())
    months, recent = {}, {}
    for key, received, hours in rows:
        if received is None or hours is None or received < since:
            continue
        months.setdefault(key, {}).setdefault((received.year, received.month), []).append(hours)
        if received >= recent_since:
            recent.setdefault(key, []).append(hours)
    result = {}
    for key, by_month in months.items():
        averages = {month: _average(hours) for month, hours in by_month.items()}
        result[key] = {
            "best": min(averages.values(), key=lambda a: a["avg"]),
            "current": _average(recent[key]) if key in recent else None,
        }
    return result


def loading_time(ldng_time):
    """The datetime of an LDNG TIME ("23-11-2026 10:00", day first), or None if it can't be read."""
    match = re.match(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s+(\d{1,2}):(\d{2})", _text(ldng_time))
    if not match:
        return None
    try:
        return datetime(*(int(match[i]) for i in (3, 2, 1, 4, 5)))
    except ValueError:
        return None


def hours_since(ldng_time, now):
    """Hours from an LDNG TIME to now, or None if it can't be read."""
    loaded = loading_time(ldng_time)
    return None if loaded is None else round((now - loaded).total_seconds() / 3600, 1)


# ------------------ RECEIVED RAKES BY SUB-COMMODITY ------------------

NOT_LINKED = "Not in In-Bound lists"
UNCLEAR = "Unclear"


def link_received(received, trips):
    """Find the In-Bound trip of each received rake. Received rakes carry no Rake ID, so a trip is the one
    that left the same source for the same plant at the same minute. received and trips are tuples of
    (id or trip key, source, plant, station, commodity code, wagons, departure); a received rake's station
    may be None (not kept before), a trip's wagons None (unreadable). When several trips fit, those of
    another arrival station, commodity code or wagon count are dropped. Returns {received id: trip key,
    NOT_LINKED or UNCLEAR}: UNCLEAR when more than one trip still fits, or another received rake fits the
    same trip, as two rakes from one source at one minute can't be told apart."""
    by_departure = {}
    for trip in trips:
        key, source, plant, _, _, _, departure = trip
        if departure is not None:
            by_departure.setdefault((source, plant, departure), []).append(trip)

    candidates = {}
    for rake_id, source, plant, station, cmdt, wagons, departure in received:
        found = by_departure.get((source, plant, departure), []) if departure is not None else []
        for position, value in ((3, station), (4, cmdt), (5, wagons)):
            if len(found) > 1 and value is not None:
                narrowed = [trip for trip in found if trip[position] in (value, None)]
                found = narrowed or found
        candidates[rake_id] = [trip[0] for trip in found]

    claims = {}
    for keys in candidates.values():
        if len(keys) == 1:
            claims[keys[0]] = claims.get(keys[0], 0) + 1
    return {rake_id: NOT_LINKED if not keys else keys[0] if len(keys) == 1 and claims[keys[0]] == 1 else UNCLEAR
            for rake_id, keys in candidates.items()}


def received_summary(rakes):
    """Rakes, wagons and tonnes of each sub-commodity, day by day and then by section, of rakes with .day,
    .section, .parts and .wagons, in the order given for days. A rake counts under each sub-commodity as its
    share of the wagons, as in summary(); one without parts counts under NOT_ENTERED. section_rows on a day's
    first block is how many table rows the day takes."""
    blocks = []
    days = list(dict.fromkeys(rake.day for rake in rakes))
    for day in days:
        first = len(blocks)
        for section in SUMMARY_SECTIONS:
            group = [rake for rake in rakes if rake.day == day and rake.section == section]
            if not group:
                continue
            lines, total = {}, 0
            for rake in group:
                entered = sum(count for _, count in rake.parts)
                total += entered if rake.parts else rake.wagons or 0
                for name, count in rake.parts or [(NOT_ENTERED, rake.wagons or 0)]:
                    line = lines.setdefault(name.casefold(), {"name": name, "rakes": 0, "wagons": 0})
                    line["rakes"] += count / entered if rake.parts else 1
                    line["wagons"] += count
            ordered = sorted(lines.values(), key=_line_order)
            for line in ordered:
                line["tonnes"] = line["wagons"] * TONNES_PER_WAGON
            blocks.append({"day": day, "section": section, "rakes": len(group), "wagons": total,
                           "tonnes": total * TONNES_PER_WAGON, "lines": ordered, "section_rows": 0})
        if len(blocks) > first:
            blocks[first]["section_rows"] = sum(len(block["lines"]) + 1 for block in blocks[first:])
    return blocks

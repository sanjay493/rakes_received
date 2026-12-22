"""Where stations are and how the track runs between them, for the rake route map.

Station positions come from OpenStreetMap: Overpass by station code when it answers, else Nominatim by
station name. Track routes come from BRouter's rail profile, which follows OpenStreetMap railway lines.
Every outside call goes through a fetcher called as fetch(url, data=None, timeout=...), so tests can
pass a fake one. Points are (lat, lon)."""
import csv
import io
import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "rakes-received-route-map/1.0"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search?"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
BROUTER_URL = "https://brouter.de/brouter?"
STATION_TYPES = ("station", "halt")

_last_nominatim = 0.0  # Nominatim allows one request a second, across all of the app's threads
_nominatim_lock = threading.Lock()
# After a service fails it is left alone this many seconds, so clicks don't each wait for it to time out.
# Overpass's public servers are often busy, and it is only a first try.
REST_SECONDS = {"overpass": 600, "nominatim": 60, "brouter": 60}
_resting = {}  # service -> time.monotonic() until which it is left alone
BROUTER_TIMEOUT = 60  # A route of 1000 km or more can take BRouter half a minute
# BRouter answers HTTP 400 "operation killed by thread-priority-watchdog" when it is busy: that is not "no route"
BUSY_WORDS = ("watchdog", "killed")
BUSY_WAIT_SECONDS = 3


class LookupFailed(Exception):
    """An outside service could not be asked or gave no usable answer (as opposed to "not found").
    status is the HTTP status when the service answered with an error."""

    def __init__(self, message, status=None, timed_out=False):
        super().__init__(message)
        self.status = status
        self.timed_out = timed_out


def _resting_now(service):
    return time.monotonic() < _resting.get(service, 0.0)


def _rest(service):
    _resting[service] = time.monotonic() + REST_SECONDS[service]


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def line_km(line):
    return sum(haversine_km(line[i], line[i + 1]) for i in range(len(line) - 1))


def parse_coords(text):
    """{CODE: (lat, lon)} from "CODE = lat, lon" lines; comments and unreadable lines are skipped."""
    coords = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        code, value = (part.strip() for part in line.split("=", 1))
        try:
            lat, lon = (float(part) for part in value.split(","))
        except ValueError:
            continue
        if code:
            coords[code.upper()] = (lat, lon)
    return coords


def parse_station_list(text):
    """{CODE: (lat, lon)} from "code,lat,lon,name" CSV lines (the bundled list of stations).
    The header and unreadable lines are skipped."""
    stations = {}
    for row in csv.reader(io.StringIO(text or "")):
        if len(row) < 3 or not row[0].strip():
            continue
        try:
            lat, lon = float(row[1]), float(row[2])
        except ValueError:
            continue
        stations[row[0].strip().upper()] = (lat, lon)
    return stations


def snap(line, point):
    """Where point sits on line: the nearest vertex, how far off the line it is, and km on each side."""
    index = min(range(len(line)), key=lambda i: haversine_km(line[i], point))
    return {"index": index, "point": line[index], "off_km": haversine_km(line[index], point),
            "km_before": line_km(line[:index + 1]), "km_after": line_km(line[index:])}


def pick_station(code, name, results):
    """The best railway station or halt among Nominatim results: matching station code first, then the
    same name, then the first one. None if no result is a station."""
    stations = [r for r in results or [] if r.get("category") == "railway" and r.get("type") in STATION_TYPES]
    if not stations:
        return None
    by_ref = [r for r in stations if ((r.get("extratags") or {}).get("ref") or "").upper() == code.upper()]
    by_name = [r for r in stations if (r.get("name") or "").strip().upper() == (name or "").strip().upper()]
    best = (by_ref or by_name or stations)[0]
    return float(best["lat"]), float(best["lon"])


def fetch_json(url, data=None, timeout=10):
    request = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            if getattr(reply, "status", 200) != 200:
                raise LookupFailed(f"HTTP {reply.status}")
            body = reply.read()
    except urllib.error.HTTPError as error:
        try:
            text = error.read(300).decode("utf-8", "replace").strip()
        except (OSError, ValueError, AttributeError):
            text = ""
        raise LookupFailed(f"HTTP {error.code}: {text}" if text else f"HTTP {error.code}",
                           status=error.code) from error
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise LookupFailed(str(error), timed_out=isinstance(reason, TimeoutError)) from error
    try:
        return json.loads(body)
    except ValueError as error:
        raise LookupFailed("Reply is not JSON") from error


def _overpass_station(code, fetch):
    query = f'[out:json][timeout:8];nwr["railway"~"station|halt"]["ref"="{code}"](6,68,37,98);out center 1;'
    answer = fetch(OVERPASS_URL, data=urllib.parse.urlencode({"data": query}).encode(), timeout=5)
    for element in (answer or {}).get("elements", []) if isinstance(answer, dict) else []:
        where = element.get("center") or element
        if "lat" in where and "lon" in where:
            return float(where["lat"]), float(where["lon"])
    return None


def _nominatim_wait():
    """Wait until a second after the last Nominatim request. The lock is held while waiting, so threads
    asking at once go one after another."""
    global _last_nominatim
    with _nominatim_lock:
        wait = 1.0 - (time.monotonic() - _last_nominatim)
        if wait > 0:
            time.sleep(wait)
        _last_nominatim = time.monotonic()


def find_station(code, name, fetch=fetch_json):
    """(lat, lon) of a station, or None if OpenStreetMap doesn't have it. Raises LookupFailed when
    Nominatim couldn't be asked, so the caller knows not to remember it as missing."""
    code = code.strip().upper()
    if code.isalnum() and not _resting_now("overpass"):  # Only plain codes go into the query
        try:
            found = _overpass_station(code, fetch)
            if found:
                return found
        except LookupFailed:
            _rest("overpass")  # Nominatim is the main lookup
    if _resting_now("nominatim"):
        raise LookupFailed("Nominatim failed a moment ago")
    name = name or code
    for search in dict.fromkeys([name, spelled_out(name)]):  # The name as FOIS writes it, then spelled out
        _nominatim_wait()
        query = urllib.parse.urlencode({"q": f"{search} railway station", "countrycodes": "in",
                                        "format": "jsonv2", "extratags": 1, "limit": 5})
        try:
            answer = fetch(NOMINATIM_URL + query, data=None, timeout=10)
        except LookupFailed:
            _rest("nominatim")
            raise
        found = pick_station(code, search, answer if isinstance(answer, list) else [])
        if found:
            return found
    return None


# Short forms in FOIS station names, as OpenStreetMap writes them
SHORT_FORMS = {"JN": "JUNCTION", "RD": "ROAD", "HLT": "HALT", "NGR": "NAGAR", "CANT": "CANTONMENT"}


def spelled_out(name):
    return " ".join(SHORT_FORMS.get(word, word) for word in name.upper().replace(".", " ").split())


def find_route(start, end, fetch=fetch_json, via=()):
    """The track from start to end, through the points in via on the way, as [(lat, lon), ...],
    or None when BRouter finds no route."""
    lonlats = "|".join(f"{lon:.6f},{lat:.6f}" for lat, lon in (start, *via, end))
    query = urllib.parse.urlencode({"lonlats": lonlats, "profile": "rail", "alternativeidx": 0,
                                    "format": "geojson"}, safe=",|")
    if _resting_now("brouter"):
        raise LookupFailed("BRouter failed a moment ago")
    for attempt in range(2):
        try:
            answer = fetch(BROUTER_URL + query, data=None, timeout=BROUTER_TIMEOUT)
            break
        except LookupFailed as error:
            busy = any(word in str(error).lower() for word in BUSY_WORDS)
            if busy and attempt == 0:
                time.sleep(BUSY_WAIT_SECONDS)  # BRouter cuts off a request that comes too soon after another
                continue
            if error.status and 400 <= error.status < 500 and not busy:
                return None  # BRouter's way of saying there is no route (e.g. "no track found")
            if not error.timed_out:  # A long route can take a while; that doesn't mean BRouter is down
                _rest("brouter")
            raise
    features = answer.get("features") if isinstance(answer, dict) else None
    if not features:
        return None
    coordinates = (features[0].get("geometry") or {}).get("coordinates") or []
    return [(float(c[1]), float(c[0])) for c in coordinates] or None

# Rake Route Map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clicking a Rake ID on `/raw_materials` opens a map of the real-track route from source to plant yard, with the rake shown at its current station.

**Architecture:**
- A new module `rail_routes.py` holds the pure logic (coordinate parsing, choosing a station match,
  snapping onto a route, distances) and the outside calls (Nominatim, Overpass, BRouter).
  - The outside calls go through one injectable `fetch_json` so tests never touch the network.
- `app.py` adds two cache tables and a JSON endpoint `GET /raw_materials/route?rake=<anchor>`, which
  joins the cache, `rail_routes` and the rake row.
- `templates/raw_materials.html` turns Rake ID into a button that opens a Leaflet map in a modal.

**Tech Stack:** Flask 3, SQLAlchemy 2 (SQLite), Python stdlib `urllib`/`json`/`math`, Leaflet 1.9.4 from unpkg CDN, pytest.

**Spec:** `docs/superpowers/specs/2026-12-22-rake-route-map-design.md`

## Global Constraints

- No new Python dependencies: outside calls use `urllib.request` only.
- Every fetcher, real or fake, is called as `fetch(url, data=None, timeout=<s>)`: `url` positional, the rest keywords.
- User-Agent on every outside call: `rakes-received-route-map/1.0` (generic, no personal details).
- Nominatim: at most 1 request per second (sleep between calls in one process); timeout 10 s. Overpass timeout 10 s. BRouter timeout 20 s.
- BRouter: `https://brouter.de/brouter?lonlats=<lon>,<lat>|<lon>,<lat>&profile=rail&alternativeidx=0&format=geojson`.
- Nominatim: `https://nominatim.openstreetmap.org/search?` plus `urllib.parse.urlencode({"q": f"{name} railway station", "countrycodes": "in", "format": "jsonv2", "extratags": 1, "limit": 5})` (spaces become `+`).
  - Keep only results with `category == "railway"` and `type in ("station", "halt")`.
- Overpass (optional first try, failures ignored): POST to `https://overpass-api.de/api/interpreter`, with body `data=` + query `[out:json][timeout:8];nwr["railway"~"station|halt"]["ref"="<CODE>"](6,68,37,98);out center 1;`.
- Not-found stations and routes are cached too, and retried only after 7 days. A failed call (`LookupFailed`) is never cached.
- Mismatch note when route km left differs from RBS km left by more than 15%. Off-route note when the current station is more than 25 km from the route.
- Fallback line when BRouter fails or finds nothing: straight segments source → current → destination, skipping missing points, with `"approximate": true` and the note "Approximate line — track route not found".
- Overrides file `station_coords.txt` in DATA_DIR (via `data_path`), lines `CODE = lat, lon`, `#` comments; it wins over any lookup.
- The page itself makes no outside calls on load; only the endpoint (on click) and the map (once opened) do.

## Review Focus

1. Station code with no name in the mappings: lookup searches by the code text; nothing crashes → test in Task 2.
2. An outside service times out or returns HTML instead of JSON: `fetch_json` raises `LookupFailed`; it is treated as not found for this click and not cached → tests in Tasks 1 and 2.
3. Source equals destination, or current station equals destination: no BRouter call with identical points; km left 0 → test in Task 3.
4. Unknown or stale anchor (rake no longer in the latest list): 404 JSON `{"error": "Rake not found in the latest list."}` → test in Task 3.
5. Malformed override line (`ROU = abc`): ignored, others still load → test in Task 1.

---

### Task 1: `rail_routes.py` — pure helpers and outside lookups

**Files:**
- Create: `rail_routes.py`
- Test: `tests/test_rail_routes.py`

**Interfaces:**
- Produces:
  - `class LookupFailed(Exception)`.
  - `haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float` — points are `(lat, lon)`.
  - `line_km(line: list[tuple[float, float]]) -> float`.
  - `parse_coords(text: str) -> dict[str, tuple[float, float]]` — override file text → `{CODE: (lat, lon)}`; codes upper-cased; bad lines skipped.
  - `snap(line, point) -> dict` with keys `index` (vertex index nearest the point), `point` (that vertex), `off_km`, `km_before`, `km_after`. Snap to the nearest vertex; BRouter lines are dense, so no segment projection is needed.
  - `pick_station(code: str, name: str, results: list[dict]) -> tuple[float, float] | None` — from Nominatim results:
    1. prefer `extratags.ref == code`;
    2. then an exact (case-insensitive) name;
    3. then the first railway station/halt;
    4. `None` if none qualify.
  - `fetch_json(url: str, data: bytes | None = None, timeout: float = 10) -> object` — urllib with the Global UA; raises `LookupFailed` on network error, timeout, non-200 or a body that isn't JSON.
  - `find_station(code: str, name: str, fetch=fetch_json) -> tuple[float, float] | None`:
    - Overpass first, ignoring any `LookupFailed`; then Nominatim by `name or code`.
    - Raises `LookupFailed` only when Nominatim itself failed.
  - `find_route(start, end, fetch=fetch_json) -> list[tuple[float, float]] | None` — BRouter, timeout 20.
    - GeoJSON coordinates are `[lon, lat, ele?]`; it returns `(lat, lon)`.
    - `None` when the answer has no feature; raises `LookupFailed` on failure.

- [ ] **Step 1: Write the failing tests**

```python
import io
import urllib.request
import pytest
import rail_routes as rr

def test_haversine_known_distance():
    assert rr.haversine_km((22.25, 84.88), (21.21, 81.38)) == pytest.approx(379, abs=5)

def test_parse_coords_skips_bad_lines():
    assert rr.parse_coords("# c\nrou = 22.25, 84.88\nBAD = abc\nKETI=20.2,81.1\n") == {"ROU": (22.25, 84.88), "KETI": (20.2, 81.1)}

def test_snap_reports_split_and_offset():
    line = [(20.0, 81.0), (20.0, 81.5), (20.0, 82.0)]
    s = rr.snap(line, (20.1, 81.5))
    assert s["index"] == 1 and s["point"] == (20.0, 81.5)
    assert s["off_km"] == pytest.approx(11.1, abs=0.3)
    assert s["km_before"] == pytest.approx(52.3, abs=1) and s["km_after"] == pytest.approx(52.3, abs=1)

def test_pick_station_prefers_ref_then_name():
    results = [
        {"category": "railway", "type": "station", "name": "Keoti Halt", "lat": "1", "lon": "1", "extratags": {}},
        {"category": "railway", "type": "station", "name": "Other", "lat": "2", "lon": "2", "extratags": {"ref": "KETI"}},
        {"category": "highway", "type": "bus_stop", "name": "Keoti", "lat": "3", "lon": "3"},
    ]
    assert rr.pick_station("KETI", "KEOTI", results) == (2.0, 2.0)
    assert rr.pick_station("XX", "KEOTI HALT", results) == (1.0, 1.0)
    assert rr.pick_station("XX", "X", results[2:]) is None

def test_fetch_json_raises_on_html(monkeypatch):
    class Reply(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Reply(b"<html>busy</html>"))
    with pytest.raises(rr.LookupFailed):
        rr.fetch_json("https://example.invalid/x")

def test_find_route_reads_brouter_geojson():
    fake = lambda url, data=None, timeout=10: {"features": [{"geometry": {"coordinates": [[81.0, 20.0, 300], [82.0, 21.0, 310]]}}]}
    assert rr.find_route((20.0, 81.0), (21.0, 82.0), fetch=fake) == [(20.0, 81.0), (21.0, 82.0)]

def test_find_station_falls_back_to_nominatim_when_overpass_fails():
    def fake(url, data=None, timeout=10):
        if "overpass" in url:
            raise rr.LookupFailed("busy")
        return [{"category": "railway", "type": "station", "name": "Keoti", "lat": "20.2", "lon": "81.08", "extratags": {}}]
    assert rr.find_station("KETI", "KEOTI", fetch=fake) == (20.2, 81.08)

def test_find_station_raises_when_nominatim_fails():
    def fake(url, data=None, timeout=10):
        raise rr.LookupFailed("down")
    with pytest.raises(rr.LookupFailed):
        rr.find_station("KETI", "KEOTI", fetch=fake)
```

- [ ] **Step 2: Run to verify they fail**

Run: `venv/Scripts/python.exe -m pytest tests/test_rail_routes.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'rail_routes'`

- [ ] **Step 3: Implement `rail_routes.py`** with the Interfaces above and the Global Constraints' URLs, timeouts and UA. The Nominatim 1 request/second limit is a module-level last-call timestamp, with `time.sleep` for the remainder.

- [ ] **Step 4: Run to verify they pass**

Run: `venv/Scripts/python.exe -m pytest tests/test_rail_routes.py -q`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add -- rail_routes.py tests/test_rail_routes.py
git commit -m "Add rail route and station lookup helpers" -- rail_routes.py tests/test_rail_routes.py
```

---

### Task 2: Cache tables and cached lookups in `app.py`

**Files:**
- Modify: `app.py` (models next to `StationLookup`; helpers near `distance_left_km`; reload in the reload-config view around line 3231)
- Test: `tests/test_rail_cache.py`

**Interfaces:**
- Consumes: `rail_routes.find_station`, `find_route`, `parse_coords`, `line_km`, `LookupFailed`, `fetch_json`.
- Produces:
  - Model `StationPosition` (`station_positions`): `code` String PK, `lat` Float nullable, `lon` Float nullable, `fetched_at` DateTime not null.
  - Model `RailRoute` (`rail_routes`): `from_code` + `to_code` String composite PK, `line` Text nullable (JSON list of `[lat, lon]`), `km` Float nullable, `fetched_at` DateTime not null.
  - `STATION_COORDS_FILE = data_path("station_coords.txt")`.
  - Module global `station_coords = rail_routes.parse_coords(<file text, or "" if missing>)`, reloaded with the other mappings.
  - `station_position(session, code: str, fetch=None) -> tuple[float, float] | None`:
    - Code is upper-cased and stripped first.
    - Lookup order: `station_coords` → a cache row younger than 7 days (a `None` lat means "not found") → `rail_routes.find_station(code, name)`.
    - `name` is `get_station_display_name(code)` when that differs from the code, else `""`.
    - The lookup result is saved, including `None`; on `LookupFailed` it returns `None` and saves nothing.
  - `cached_route(session, from_code: str, to_code: str, start, end, fetch=None) -> list[tuple[float, float]] | None` — same caching rules, keyed by the two codes; stores `km = line_km(line)`.
  - `fetch=None` means `rail_routes.fetch_json`.

- [ ] **Step 1: Write the failing tests.** A `db` fixture yields `rakes_app.SessionDB()`, after deleting all `StationPosition` and `RailRoute` rows, and monkeypatches `rakes_app.station_coords = {}` and `rakes_app.station_mappings = {"KETI": "KEOTI"}`. It closes the session after.

```python
def test_station_position_cached_after_first_lookup(db):
    calls = []
    def fake(url, data=None, timeout=10):
        calls.append(url)
        return [{"category": "railway", "type": "station", "name": "Keoti", "lat": "20.2", "lon": "81.08", "extratags": {}}]
    assert rakes_app.station_position(db, "KETI", fetch=fake) == (20.2, 81.08)
    assert rakes_app.station_position(db, "KETI", fetch=fake) == (20.2, 81.08)
    assert len([u for u in calls if "nominatim" in u]) == 1 and "KEOTI" in calls[-1]

def test_code_without_name_searches_by_code(db):
    seen = []
    def fake(url, data=None, timeout=10):
        seen.append(url)
        return [] if "nominatim" in url else {"elements": []}
    assert rakes_app.station_position(db, "ZZQ", fetch=fake) is None
    assert any("ZZQ+railway+station" in u for u in seen)

def test_not_found_cached_but_failure_not_cached(db):
    empty = lambda url, data=None, timeout=10: [] if "nominatim" in url else {"elements": []}
    assert rakes_app.station_position(db, "NONE", fetch=empty) is None
    assert db.get(rakes_app.StationPosition, "NONE").lat is None
    def down(url, data=None, timeout=10): raise rail_routes.LookupFailed("x")
    assert rakes_app.station_position(db, "DOWN", fetch=down) is None
    assert db.get(rakes_app.StationPosition, "DOWN") is None

def test_override_file_wins(db, monkeypatch):
    monkeypatch.setattr(rakes_app, "station_coords", {"KETI": (1.0, 2.0)})
    assert rakes_app.station_position(db, "keti", fetch=lambda *a, **k: pytest.fail("no lookup")) == (1.0, 2.0)

def test_cached_route_saves_line_and_km(db):
    fake = lambda url, data=None, timeout=10: {"features": [{"geometry": {"coordinates": [[81.0, 20.0], [81.0, 21.0]]}}]}
    line = rakes_app.cached_route(db, "AAA", "BBB", (20.0, 81.0), (21.0, 81.0), fetch=fake)
    assert line == [(20.0, 81.0), (21.0, 81.0)]
    assert db.get(rakes_app.RailRoute, ("AAA", "BBB")).km == pytest.approx(111.2, abs=0.5)
```

- [ ] **Step 2: Run to verify they fail**

Run: `venv/Scripts/python.exe -m pytest tests/test_rail_cache.py -q`
Expected: FAIL with `AttributeError: module 'app' has no attribute 'station_position'`

- [ ] **Step 3: Implement** the models, `STATION_COORDS_FILE`, `station_coords` (plus its reload), `station_position` and `cached_route`. Tables are created by the existing `Base.metadata.create_all(engine)`.

- [ ] **Step 4: Run to verify they pass**

Run: `venv/Scripts/python.exe -m pytest tests/test_rail_cache.py tests/test_rail_routes.py -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add -- tests/test_rail_cache.py
git commit -m "Cache station positions and rail routes" -- app.py tests/test_rail_cache.py
```

---

### Task 3: Endpoint `GET /raw_materials/route`

**Files:**
- Modify: `app.py` (view next to `/raw_materials/report.pdf`)
- Test: `tests/test_raw_materials_app.py` (append; add `StationPosition` and `RailRoute` to the rows the `client` fixture deletes, and set `rakes_app.station_coords = {}` there)

**Interfaces:**
- Consumes:
  - `raw_material_data()`: rakes carry `.anchor`, `.rake_id`, `.source`, `.location`, `.division`, `.wagon_type`, `.distance_km`, `.sttn_from`, `.sttn_to`, `.crnt_locn`.
  - `station_label`, `station_position`, `cached_route`, `rail_routes.snap`, `rail_routes.line_km`.
- Produces: module global `route_fetch = None` (tests monkeypatch it; the view passes `fetch=route_fetch`), and JSON read by Task 4:

```json
{
  "rake_id": "R1",
  "info": "DUMETRA (DMTO), <division> · 58 <load type>",
  "stations": {
    "source":      {"code": "BSUA", "label": "BARSUA (BSUA)", "pos": [22.0, 84.0]},
    "current":     {"code": "DMTO", "label": "DUMETRA (DMTO)", "pos": [22.02, 84.5]},
    "destination": {"code": "HSPG", "label": "ROURKELA SIDING (HSPG)", "pos": [22.0, 85.0]}
  },
  "line": [[22.0, 84.0], [22.0, 84.5], [22.0, 85.0]],
  "split": 1,
  "rake_pos": [22.0, 84.5],
  "approximate": false,
  "route_km": 103.1, "km_done": 51.6, "km_left": 51.6, "rbs_km_left": null,
  "notes": [],
  "missing": []
}
```

Rules:
- `pos` is `null` for a station not found, and its code goes in `missing` (order: source, current, destination; each code once).
- Source position == destination position (or same code): `line` is `[pos]`, `split` 0, all km 0, no router call.
- Source or destination position missing: `line` uses the straight fallback over the known points (it may have 0 or 1 points). `approximate: true`, with the fallback note.
- The rake's position:
  - Current position known and the line has 2 or more points: snap it. `split` is the snap index, `rake_pos` the snapped point, `km_done`/`km_left` the snap's before/after.
  - `off_km > 25`: `rake_pos` is the station's own position instead, and the note "Rake may be on a different route (more than 25 km from the track route)." is added.
  - Current position missing: `split` and `rake_pos` are `null`, and km done/left are `null`.
  - Current code == destination code: `km_left` is 0, `split` is the last index, `rake_pos` the last point.
- `rbs_km_left` is the rake's `distance_km` (may be `null`). The note `"Track route is N km left; RBS says M km left — the rake may take another route."` (rounded integers) is added when both are known and differ by more than 15% of the RBS km.

- [ ] **Step 1: Write the failing tests** (reuse `send`, `rake`; anchor from `rakes_app.raw_material_data()["rakes"][0].anchor`)

```python
PLACES = {"BARSUA": (22.0, 84.0), "DUMETRA": (22.02, 84.5), "ROURKELA+SIDING": (22.0, 85.0)}

def fake_fetch(url, data=None, timeout=10):
    if "brouter" in url:
        return {"features": [{"geometry": {"coordinates": [[84.0, 22.0], [84.5, 22.0], [85.0, 22.0]]}}]}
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `venv/Scripts/python.exe -m pytest tests/test_raw_materials_app.py -q -k route`
Expected: FAIL (404 for every request)

- [ ] **Step 3: Implement `raw_material_route()`** at `@app.route("/raw_materials/route")`, following the rules above. Find the rake by `request.args["rake"]` among `raw_material_data()["rakes"]`; return `jsonify(...)`; close the session in `finally`, as the other views do.

- [ ] **Step 4: Run all tests**

Run: `venv/Scripts/python.exe -m pytest tests -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git commit -m "Add route JSON endpoint for a listed rake" -- app.py tests/test_raw_materials_app.py
```

---

### Task 4: Map modal on the page

**Files:**
- Modify: `templates/raw_materials.html` (Rake ID cell at line ~238, styles block, script block at line ~194)
- Test: `tests/test_raw_materials_app.py` (append)

**Interfaces:**
- Consumes: Task 3's JSON at `/raw_materials/route?rake=<anchor>`.
- Produces: in the Rake ID cell, `<button type="button" class="rm-route" data-rake="{{ rake.anchor }}">{{ rake.rake_id }}</button>` when `rake.rake_id`; plain `—` otherwise.

Behaviour:
- Leaflet 1.9.4 CSS/JS from `https://unpkg.com/leaflet@1.9.4/dist/` are added to the page on the first click, by inserting `<link>`/`<script>` then. So the page makes no outside calls on load.
- A `<dialog id="rm-map-dialog">` holds:
  - a header: the rake id plus `info`, and a ✕ close button;
  - the notes list;
  - a map 70vh high.
  - Escape closes it (native `<dialog>`).
- Base layer: OSM tiles `https://tile.openstreetmap.org/{z}/{x}/{y}.png`, attribution "© OpenStreetMap contributors".
- Overlay: OpenRailwayMap `https://{s}.tiles.openrailwaymap.org/standard/{z}/{x}/{y}.png`, attribution "OpenRailwayMap". It is on by default, in a layers control so it can be turned off.
- Lines:
  - travelled `line[0..split]`: solid `#1f3a5f`, weight 4;
  - remaining `line[split..]`: dashed (`dashArray: "6 6"`), same colour;
  - with no split, the whole line is dashed;
  - when `approximate`, the lines are grey `#8a8a8a`, dashed.
- Markers:
  - source and destination: small circle markers, with their labels as tooltips;
  - rake: a larger red circle marker at `rake_pos`, with a permanent tooltip of `stations.current.label` and "<km_left> km left" when known.
- Fit bounds to the line, or to the known points. Show "Finding route…" while fetching, and the reply's `error` text on a non-200 reply.
- Missing stations are listed as "Not found on the map: CODE, CODE".
- Reuse one Leaflet map per dialog: clear its layers on each open.

- [ ] **Step 1: Write the failing test**

```python
def test_rake_id_opens_route_map(client):
    send(client, rake("R1"))
    page = client.get("/raw_materials").get_data(as_text=True)
    anchor = rakes_app.raw_material_data()["rakes"][0].anchor
    assert f'class="rm-route" data-rake="{anchor}">R1</button>' in page
    assert 'id="rm-map-dialog"' in page
    assert '<script src="https://unpkg.com/leaflet' not in page and '<link rel="stylesheet" href="https://unpkg.com/leaflet' not in page
```

- [ ] **Step 2: Run to verify it fails**

Run: `venv/Scripts/python.exe -m pytest tests/test_raw_materials_app.py -q -k opens_route_map`
Expected: FAIL (assertion on the button)

- [ ] **Step 3: Implement** the button, the dialog, the styles (consistent with the existing `.rm-*` styles) and the script, as described above.

- [ ] **Step 4: Run all tests**

Run: `venv/Scripts/python.exe -m pytest tests -q`
Expected: all pass

- [ ] **Step 5: Check in a real browser.** Start the app with `venv/Scripts/python.exe app.py` on port 5000, open `/raw_materials`, click a Rake ID, and check:
  - the track route draws along the rails, with the rake marker on it and the travelled part solid;
  - the railway layer can be turned off;
  - Escape closes the dialog;
  - reopening the same rake is instant (cached).

- [ ] **Step 6: Commit**

```bash
git commit -m "Show rake route map from Rake ID on Raw Material Status" -- templates/raw_materials.html tests/test_raw_materials_app.py
```

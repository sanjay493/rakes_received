# Rake route map on Raw Material Status — design

## Intent

On `/raw_materials`, clicking a rake's Rake ID opens a map that shows the route along real Indian
Railways track from the rake's source station to its destination, and where the rake is now. This lets
the user see at a glance how far along a rake is and which section it is in, without working that out
from station codes.

## Goals

- Click a Rake ID: a map panel opens on the same page (no page change). It shows:
  - the track route drawn as a line, with markers at the source and the destination;
  - a rake marker at the current location (`crnt_locn`), labelled with station name and code,
    division, wagons & type and km left;
  - the part already travelled drawn solid, the part still to go dotted;
  - an OpenStreetMap base map, with the OpenRailwayMap track layer on top (can be turned off).
- The route follows real track (OpenStreetMap railway lines), not straight lines.
- After the first lookup the map opens instantly: station positions and routes are saved in the database.

## Non-goals

- The exact path the rake took. FOIS gives only source, destination and current station, so the map
  shows the shortest path along the track. It shows a note when that path's length differs a lot
  (more than 15%) from the RBS distance already stored.
- Live train tracking between stations: the rake is shown at its last FOIS station.
- Maps on other pages, and in the Excel and PDF downloads.

## Anti-goals

- The Raw Material Status page must not get slower or break when the outside services are slow or down.
  All lookups happen only when a map is opened, and the panel still works with partial data.
- Never show a straight line as if it were the real route: a fallback line is clearly marked "approximate".

## Constraints

- External services are approved by the user (2026-12-22):
  - Station positions:
    - Nominatim (OpenStreetMap search) by station name from the station mappings, keeping only
      `railway=station|halt` results in India. A result whose `ref` matches the code wins.
    - Optional: Overpass, by `ref` = station code, tried first when it answers. The public servers were
      overloaded when this was checked.
  - Track route: BRouter public server, `profile=rail`, `format=geojson`. Tested working for India:
    Dalli Rajhara → Rourkela area, 523 km.
  - Map tiles: OpenStreetMap tiles plus OpenRailwayMap overlay, drawn with Leaflet from a CDN.
- Outside calls are made by the Flask server, using only the Python standard library (`urllib`), so no
  new dependencies. They respect Nominatim's limit of 1 request per second and send a generic
  User-Agent with no personal details.
- Same app runs locally and on fly.io; both may call the services.
- Results are saved in the existing SQLite database: new tables created by `Base.metadata.create_all`.
  A station or route that was not found is also saved, so it isn't asked again on every click. It can be
  retried after 7 days.
- A manual override file `station_coords.txt` (`CODE = lat, lon`) fixes any station that OSM places
  wrongly or lacks. It is read like the station mappings and takes precedence.

## Approaches

1. **Public OSM services, results saved (chosen).** Nominatim/Overpass for stations, BRouter rail for
   track, Leaflet in the browser. Real track, no installs, small code. Depends on free public servers,
   which is acceptable because results are saved and the user approved outside services.
2. **Own route finder on downloaded India track data** (OpenRailRouting or BRouter with an India data
   extract, 1–2 GB). Fully offline and not rate limited, but heavy to set up and to host on fly.io.
   Not needed since outside services are fine.
3. **Station-to-station straight lines.** Simple, but not real track: rejected by the user's requirement.
   Kept only as the marked "approximate" fallback.

## How it works (decided)

- New JSON endpoint `GET /raw_materials/route?rake=<anchor>`. It returns, for one listed rake:
  - source, destination and current station: code, name, lat/lon, or `null` when not found;
  - the route line as GeoJSON coordinates;
  - the travelled/remaining split: the point on the route closest to the current station, and the
    route km on each side;
  - the RBS km left, the mismatch note and the list of stations not found.
- Route cached per (source code, destination code). Destination is the plant yard (`sttn_to`).
- The current station is snapped to the nearest point on the route. If it is more than 25 km off the
  route, the rake is shown at its own position with a note "may be on a different route".
- Front end: clicking the Rake ID cell (made a button/link) opens a panel/modal with a Leaflet map. It
  shows "Finding route…" while loading and a short message listing anything missing. Escape or ✕ closes.

## Left to the builder

- Exact panel layout and styling, consistent with the page's existing look.
- Table names and columns for the saved station positions and routes.
- How to pick among several Nominatim matches (prefer exact name, IR network, `ref` match).
- Timeouts (about 20 s for BRouter, 10 s for Nominatim) and error wording.
- Tests: endpoint behaviour with the outside calls faked; caching; override file; snapping maths.

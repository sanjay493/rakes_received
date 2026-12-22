"""Station lookup, track route and snapping helpers for the rake route map. No network: fakes only."""
import io
import urllib.request

import pytest

import rail_routes as rr


def test_haversine_known_distance():
    assert rr.haversine_km((22.25, 84.88), (21.21, 81.38)) == pytest.approx(379, abs=5)


def test_parse_coords_skips_bad_lines():
    assert rr.parse_coords("# c\nrou = 22.25, 84.88\nBAD = abc\nKETI=20.2,81.1\n") == {
        "ROU": (22.25, 84.88), "KETI": (20.2, 81.1)}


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

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Reply(b"<html>busy</html>"))
    with pytest.raises(rr.LookupFailed):
        rr.fetch_json("https://example.invalid/x")


def test_find_route_reads_brouter_geojson():
    fake = lambda url, data=None, timeout=10: {
        "features": [{"geometry": {"coordinates": [[81.0, 20.0, 300], [82.0, 21.0, 310]]}}]}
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


def test_find_station_retries_with_short_forms_spelled_out():
    asked = []

    def fake(url, data=None, timeout=10):
        if "overpass" in url:
            return {"elements": []}
        asked.append(url)
        if "BOBBILI+JUNCTION" in url:
            return [{"category": "railway", "type": "station", "name": "Bobbili Junction", "lat": "18.57", "lon": "83.34"}]
        return []
    assert rr.find_station("VBL", "BOBBILI JN", fetch=fake) == (18.57, 83.34)
    assert len(asked) == 2 and "BOBBILI+JN+railway" in asked[0]


def test_overpass_skipped_for_a_while_after_it_fails():
    overpass_calls = []

    def fake(url, data=None, timeout=10):
        if "overpass" in url:
            overpass_calls.append(url)
            raise rr.LookupFailed("busy")
        return [{"category": "railway", "type": "station", "name": "Keoti", "lat": "20.2", "lon": "81.08"}]
    rr.find_station("KETI", "KEOTI", fetch=fake)
    rr.find_station("ROU", "ROURKELA", fetch=fake)
    assert len(overpass_calls) == 1


def test_fetch_json_keeps_the_http_status(monkeypatch):
    import urllib.error

    def refuse(*a, **k):
        raise urllib.error.HTTPError("https://x", 400, "Bad Request", {}, io.BytesIO(b"no track found"))
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(rr.LookupFailed) as failure:
        rr.fetch_json("https://example.invalid/x")
    assert failure.value.status == 400


def test_find_route_treats_a_refused_route_as_not_found():
    def fake(url, data=None, timeout=10):
        raise rr.LookupFailed("datafile not found", status=400)
    assert rr.find_route((20.0, 81.0), (15.0, 88.0), fetch=fake) is None


def test_nominatim_and_brouter_rest_after_a_failure():
    calls = []

    def down(url, data=None, timeout=10):
        calls.append(url)
        raise rr.LookupFailed("timed out")
    for _ in range(2):
        with pytest.raises(rr.LookupFailed):
            rr.find_station("ROU", "ROURKELA", fetch=down)
        with pytest.raises(rr.LookupFailed):
            rr.find_route((20.0, 81.0), (21.0, 82.0), fetch=down)
    assert len([u for u in calls if "nominatim" in u]) == 1 and len([u for u in calls if "brouter" in u]) == 1


def test_nominatim_calls_spaced_across_threads():
    import threading
    import time
    times = []

    def ask():
        rr._nominatim_wait()
        times.append(time.monotonic())
    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert abs(times[0] - times[1]) >= 0.95

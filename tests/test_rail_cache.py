"""Station positions and track routes are looked up once and remembered in the database."""
import pytest

import app as rakes_app
import rail_routes


@pytest.fixture
def db(monkeypatch):
    session = rakes_app.SessionDB()
    for model in (rakes_app.StationPosition, rakes_app.RailRoute):
        session.query(model).delete()
    session.commit()
    monkeypatch.setattr(rakes_app, "station_coords", {})
    monkeypatch.setattr(rakes_app, "station_mappings", {"KETI": "KEOTI"})
    yield session
    session.close()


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

    def down(url, data=None, timeout=10):
        raise rail_routes.LookupFailed("x")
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
    assert rakes_app.cached_route(db, "AAA", "BBB", (20.0, 81.0), (21.0, 81.0),
                                  fetch=lambda *a, **k: pytest.fail("cached")) == line

"""The app opens its database when it is imported, so point it at a temporary folder before any test
module imports it."""
import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["API_TOKEN"] = "test-token"
os.environ.pop("APP_PASSWORD", None)


import pytest


@pytest.fixture(autouse=True)
def fresh_outside_services():
    """Each test starts with no outside service resting, so one test's failures don't skip another's calls."""
    import rail_routes
    rail_routes._resting.clear()
    rail_routes._last_nominatim = 0.0
    yield
    rail_routes._resting.clear()

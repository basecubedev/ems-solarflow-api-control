# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin's place search for the forecast: behind the session, sending only the typed name.

The search itself is replaced by a fake, so nothing reaches Open-Meteo; what
is checked is the route's gate, what it passes on and what it answers.
"""

import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from admin.server import ScanRegistry, create_server
from ems.forecast import weather
from tests.admin_auth_helpers import auth_headers, authenticate
from tests.helpers.system_alignment import SetupReadySystemAlignment
from tests.test_admin_server import _FakeReleaseManager, _fake_gateway_prober, _fake_scan

pytestmark = [pytest.mark.admin, pytest.mark.integration, pytest.mark.simulation]

PATH = "/api/admin/forecast/places"


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


@pytest.fixture
def admin_base(tmp_path, isolated_install_root):
    config_dir = isolated_install_root / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({"devices": [], "grid_meter": {"type": "shelly", "ip": "192.168.1.50"}}), encoding="utf-8")
    server = create_server(
        "127.0.0.1",
        0,
        registry=ScanRegistry(scan_runner=_fake_scan),
        gateway_prober=_fake_gateway_prober,
        release_manager=_FakeReleaseManager(tmp_path),
        system_alignment=SetupReadySystemAlignment(),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _post(url, body, headers=None):
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def test_the_search_answers_places_and_passes_on_only_the_name_and_language(admin_base, monkeypatch):
    asked = []

    def fake_search(name, *, count=5, language="en", **kwargs):
        asked.append((name, count, language, kwargs))
        return [weather.Place(name="Berlin", latitude=52.52437, longitude=13.41053, country_code="DE", region="Land Berlin")]

    monkeypatch.setattr(weather, "search_places", fake_search)
    authenticate(admin_base)
    url = admin_base + PATH

    status, payload = _post(url, {"name": "Berlin", "language": "de"}, dict(auth_headers(url, "POST")))

    assert status == 200
    assert payload["places"] == [{"name": "Berlin", "region": "Land Berlin", "country_code": "DE", "latitude": 52.5244, "longitude": 13.4105}]
    assert [(name, count, language, kwargs["country"], kwargs["nominatim_url"]) for name, count, language, kwargs in asked] == [("Berlin", 5, "de", "", "https://nominatim.openstreetmap.org/search")]
    assert isinstance(asked[0][3]["cache"], weather.PlaceCache)
    assert payload["attribution"] == "Place search by Open-Meteo.com, location data by GeoNames, CC BY 4.0"
    assert payload["attribution_url"] == "https://open-meteo.com/"


def test_a_country_chosen_is_passed_on_and_openstreetmap_s_places_carry_its_attribution(admin_base, monkeypatch):
    asked = []

    def fake_search(name, *, count=5, language="en", country="", **kwargs):
        asked.append((name, country))
        return [weather.Place(name="34117 Kassel", latitude=51.3155, longitude=9.4916, country_code="DE", region="Hessen", source=weather.SOURCE_OPENSTREETMAP)]

    monkeypatch.setattr(weather, "search_places", fake_search)
    authenticate(admin_base)
    url = admin_base + PATH

    status, payload = _post(url, {"name": "34117", "language": "de", "country": "DE"}, dict(auth_headers(url, "POST")))

    assert status == 200
    assert asked == [("34117", "DE")]
    assert payload["attribution"] == "© OpenStreetMap contributors, ODbL"
    assert payload["attribution_url"] == "https://www.openstreetmap.org/copyright"


def test_the_search_asks_the_nominatim_server_of_the_config_and_keeps_one_cache(admin_base, isolated_install_root, monkeypatch):
    config = isolated_install_root / "config" / "config.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    asked = []
    monkeypatch.setattr(weather, "search_places", lambda name, **kwargs: asked.append(kwargs) or [])
    authenticate(admin_base)
    url = admin_base + PATH

    for forecast in ({"nominatim_url": "https://nominatim.example.org/search"}, {"nominatim_url": ""}, {"nominatim_enabled": False}):
        config.write_text(json.dumps({**data, "forecast": forecast}), encoding="utf-8")
        _post(url, {"name": "34117"}, dict(auth_headers(url, "POST")))

    from ems.runtime_state import runtime_state_path_for_config

    runtime = runtime_state_path_for_config(str(config), json.loads(config.read_text(encoding="utf-8")))
    os.makedirs(os.path.dirname(runtime), exist_ok=True)
    with open(runtime, "w", encoding="utf-8") as handle:
        json.dump({"forecast": {"nominatim_enabled": True, "nominatim_url": "https://Held.Example.org/Search"}}, handle)
    _post(url, {"name": "34117"}, dict(auth_headers(url, "POST")))

    assert [kwargs["nominatim_url"] for kwargs in asked] == ["https://nominatim.example.org/search", "https://nominatim.openstreetmap.org/search", "", "https://Held.Example.org/Search"]
    assert asked[0]["cache"] is asked[2]["cache"] and asked[0]["gate"] is asked[2]["gate"]
    assert isinstance(asked[0]["gate"], weather.RequestGate)


def test_a_failed_search_says_why(admin_base, monkeypatch):
    def failing(name, **kwargs):
        raise weather.WeatherError("weather_timeout")

    monkeypatch.setattr(weather, "search_places", failing)
    authenticate(admin_base)
    url = admin_base + PATH

    assert _post(url, {"name": "Berlin"}, dict(auth_headers(url, "POST"))) == (502, {"error": "weather_timeout"})


def test_the_search_needs_a_signed_in_session(admin_base, monkeypatch):
    called = []
    monkeypatch.setattr(weather, "search_places", lambda *args, **kwargs: called.append(1) or [])

    status, _payload = _post(admin_base + PATH, {"name": "Berlin"})

    assert status in (401, 403)
    assert called == []

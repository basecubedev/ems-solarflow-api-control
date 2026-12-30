# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Weather from Open-Meteo, read from answers recorded from the service.

The fixtures are real answers for the documentation's example place (Berlin),
cut short. Nothing here reaches the network: a fake session answers and
records what was asked, so the tests can say what leaves the installation.
"""

import json
from datetime import date
from pathlib import Path

import pytest
import requests

from ems.config import FORECAST_DEFAULTS, normalize_forecast_config
from ems.forecast import weather

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).parent / "fixtures" / "forecast"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Session:
    def __init__(self, payload=None, status=200, error=None):
        self.payload = payload
        self.status = status
        self.error = error
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append({"url": url, "params": dict(params or {}), "timeout": timeout, "headers": dict(headers or {})})
        if self.error is not None:
            raise self.error
        return _Response(self.payload, self.status)


def test_only_coordinates_rounded_to_the_model_grid_leave_the_installation():
    session = _Session(_fixture("forecast_quarter_hours.json"))
    client = weather.OpenMeteoClient(52.51734, 13.38886, session=session)

    client.forecast_quarter_hours()

    call = session.calls[0]
    assert call["params"]["latitude"] == "52.52"
    assert call["params"]["longitude"] == "13.38"
    assert call["headers"]["User-Agent"] == "ems-solarflow-api-control (+https://github.com/basecubedev/ems-solarflow-api-control)"
    assert set(call["params"]) == {"latitude", "longitude", "minutely_15", "models", "past_days", "forecast_days", "timeformat", "timezone"}
    assert call["url"] == weather.FORECAST_URL
    assert call["params"]["models"] == ",".join((*weather.ANY_REGION_MODELS, weather.FALLBACK_MODEL))
    assert call["timeout"] == weather.FORECAST_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("place_name", "country"),
    [
        ("La Rochelle, Nouvelle-Aquitaine, FR", "FR"),
        ("Berlin, DE", "DE"),
        ("Kassel", ""),
        ("Somewhere, Region, fr", ""),
        ("Somewhere, Region, FRA", ""),
        (None, ""),
        ("", ""),
    ],
)
def test_the_country_is_the_code_the_place_search_wrote_after_the_name(place_name, country):
    assert weather.place_country(place_name) == country


@pytest.mark.parametrize(
    ("country", "asked"),
    [
        ("FR", "meteofrance_arome_france,dwd_icon_d2,best_match"),
        ("ES", "meteofrance_arome_france,best_match"),
        ("IT", "italia_meteo_arpae_icon_2i,dwd_icon_d2,best_match"),
        ("DE", "dwd_icon_d2,best_match"),
        ("NL", "knmi_harmonie_arome_netherlands,dwd_icon_d2,best_match"),
        ("BE", "knmi_harmonie_arome_netherlands,dwd_icon_d2,meteofrance_arome_france,best_match"),
        ("PL", "dwd_icon_d2,dmi_harmonie_arome_europe,best_match"),
        ("AT", "dwd_icon_d2,best_match"),
        ("GB", "ukmo_uk_deterministic_2km,best_match"),
        ("IE", "ukmo_uk_deterministic_2km,best_match"),
        ("CH", "meteoswiss_icon_ch1,meteoswiss_icon_ch2,best_match"),
        ("LI", "meteoswiss_icon_ch1,meteoswiss_icon_ch2,best_match"),
        ("DK", "dmi_harmonie_arome_europe,metno_nordic,best_match"),
        ("NO", "metno_nordic,dmi_harmonie_arome_europe,best_match"),
        ("SE", "metno_nordic,dmi_harmonie_arome_europe,best_match"),
        ("FI", "metno_nordic,dmi_harmonie_arome_europe,best_match"),
        ("PT", ",".join((*weather.ANY_REGION_MODELS, "best_match"))),
        ("", ",".join((*weather.ANY_REGION_MODELS, "best_match"))),
    ],
)
def test_a_place_asks_its_country_s_models_first_and_best_match_last(country, asked):
    session = _Session(_fixture("forecast_quarter_hours.json"))

    weather.OpenMeteoClient(46.16, -1.15, country=country, session=session).forecast_quarter_hours()

    assert session.calls[0]["params"]["models"] == asked


def test_every_model_asked_is_one_the_table_names():
    asked = {model for models in weather.COUNTRY_MODELS.values() for model in models} | set(weather.ANY_REGION_MODELS)

    assert asked <= set(weather.WEATHER_MODELS)
    assert weather.FALLBACK_MODEL in weather.WEATHER_MODELS
    assert set(weather.ANY_REGION_MODELS) == set(weather.WEATHER_MODELS) - {weather.FALLBACK_MODEL}


def _two_models(block, variables, step, regional, fallback, model="meteofrance_arome_france"):
    times = [1_800_000_000 + (index + 1) * step for index in range(len(regional))]
    data = {"time": times}
    for variable in variables:
        data[f"{variable}_{model}"] = [None if value is None else value.get(variable) for value in regional]
        data[f"{variable}_best_match"] = [value.get(variable) for value in fallback]
    return {block: data}


def test_a_step_takes_the_country_s_model_and_best_match_beyond_its_reach():
    regional = [{"shortwave_radiation": 400.0, "direct_radiation": 300.0, "diffuse_radiation": 100.0}, None, None]
    fallback = [{"shortwave_radiation": 380.0, "direct_radiation": 270.0, "diffuse_radiation": 110.0}] * 3
    session = _Session(_two_models("minutely_15", weather.RADIATION, 900, regional, fallback))

    samples = weather.OpenMeteoClient(46.16, -1.15, country="FR", session=session).forecast_quarter_hours()

    assert [(sample.model, sample.ghi, sample.direct) for sample in samples] == [
        ("meteofrance_arome_france", 400.0, 300.0),
        ("best_match", 380.0, 270.0),
        ("best_match", 380.0, 270.0),
    ]


def test_a_value_the_country_s_model_lacks_comes_from_best_match_in_the_same_step():
    regional = [{"shortwave_radiation": 400.0, "temperature_2m": 12.0, "snow_depth": None}] * 3
    fallback = [{"shortwave_radiation": 380.0, "temperature_2m": 11.0, "snow_depth": 0.1}] * 3
    payload = _two_models("hourly", ("shortwave_radiation", "temperature_2m", "snow_depth"), 3600, regional, fallback)

    samples = weather.OpenMeteoClient(46.16, -1.15, country="FR", session=_Session(payload)).forecast_hours()

    assert (samples[0].model, samples[0].ghi, samples[0].temperature, samples[0].snow_depth) == (
        "meteofrance_arome_france",
        400.0,
        12.0,
        0.1,
    )


def test_a_place_no_regional_model_covers_is_answered_by_best_match_alone():
    """Open-Meteo leaves out a model whose grid misses the place, and with one model left drops the suffix (#480)."""

    payload = _fixture("forecast_quarter_hours.json")

    samples = weather.OpenMeteoClient(37.39, -5.98, country="ES", session=_Session(payload)).forecast_quarter_hours()

    assert samples
    assert {sample.model for sample in samples} == {"best_match"}
    assert samples[0].ghi == payload["minutely_15"]["shortwave_radiation"][0]


def test_a_quarter_hour_value_is_keyed_by_the_start_of_the_quarter_it_averages():
    payload = _fixture("forecast_quarter_hours.json")
    session = _Session(payload)

    samples = weather.OpenMeteoClient(52.52, 13.41, session=session).forecast_quarter_hours()

    first_end = payload["minutely_15"]["time"][0]
    assert samples[0].start == first_end - 900
    assert samples[0].seconds == 900
    assert samples[0].ghi == payload["minutely_15"]["shortwave_radiation"][0]
    assert samples[0].direct == payload["minutely_15"]["direct_radiation"][0]
    assert len(samples) == len(payload["minutely_15"]["time"])


def test_hours_carry_the_conditions_beside_the_irradiance():
    payload = _fixture("forecast_hours.json")

    samples = weather.OpenMeteoClient(52.52, 13.41, session=_Session(payload)).forecast_hours()

    assert all(sample.seconds == 3600 for sample in samples)
    assert samples[0].temperature == payload["hourly"]["temperature_2m"][0]
    assert samples[0].cloud_cover == payload["hourly"]["cloud_cover"][0]
    assert samples[0].snowfall == payload["hourly"]["snowfall"][0]


def test_the_satellite_answers_at_its_native_step_which_is_read_from_the_times():
    payload = _fixture("satellite_native.json")
    session = _Session(payload)

    samples = weather.OpenMeteoClient(52.52, 13.41, session=session).satellite(date(2026, 11, 28), date(2026, 11, 30))

    assert {sample.seconds for sample in samples} == {600}
    assert samples[0].ghi == payload["hourly"]["shortwave_radiation"][0]
    params = session.calls[0]["params"]
    assert params["models"] == weather.HISTORY_MODEL
    assert params["temporal_resolution"] == "native"
    assert (params["start_date"], params["end_date"]) == ("2026-11-28", "2026-11-30")
    assert session.calls[0]["timeout"] == weather.ARCHIVE_TIMEOUT_SECONDS


def test_a_missing_value_is_none_and_an_interval_with_nothing_is_left_out():
    payload = {
        "minutely_15": {
            "time": [1000, 1900, 2800, 3700],
            "shortwave_radiation": [10.0, None, None, "x"],
            "direct_radiation": [1.0, 2.0, None, None],
        }
    }

    samples = weather.parse_block(payload, "minutely_15")

    assert [(sample.start, sample.ghi, sample.direct) for sample in samples] == [(100, 10.0, 1.0), (1000, None, 2.0)]


@pytest.mark.parametrize(
    ("status", "payload", "error", "reason"),
    [
        (429, {"error": True}, None, "weather_rate_limited"),
        (400, {"error": True, "reason": "Invalid model"}, None, "weather_refused"),
        (200, ValueError("not json"), None, "weather_answer_malformed"),
        (200, None, requests.Timeout("slow"), "weather_timeout"),
        (200, None, requests.ConnectionError("down"), "weather_unreachable"),
    ],
)
def test_a_failed_request_is_a_weather_error_with_a_reason(status, payload, error, reason):
    client = weather.OpenMeteoClient(52.52, 13.41, session=_Session(payload, status=status, error=error))

    with pytest.raises(weather.WeatherError) as caught:
        client.forecast_quarter_hours()

    assert caught.value.reason == reason


def test_a_commercial_key_switches_to_the_customer_host_and_never_shows_in_an_error():
    session = _Session({"error": True, "reason": "bad key"}, status=401)
    client = weather.OpenMeteoClient(52.52, 13.41, api_key="secret-key-123", session=session)

    with pytest.raises(weather.WeatherError) as caught:
        client.forecast_hours()

    assert session.calls[0]["url"] == "https://customer-api.open-meteo.com/v1/forecast"
    assert session.calls[0]["params"]["apikey"] == "secret-key-123"
    assert "secret-key-123" not in str(caught.value)


@pytest.mark.parametrize(("latitude", "longitude"), [(None, 13.4), (91, 0), (0, 181), ("north", 3), (float("nan"), 1)])
def test_a_place_off_the_globe_is_refused_before_anything_is_sent(latitude, longitude):
    with pytest.raises(weather.WeatherError) as caught:
        weather.OpenMeteoClient(latitude, longitude, session=_Session({}))

    assert caught.value.reason == "forecast_location_invalid"


def test_the_place_search_sends_only_the_text_and_reads_name_region_and_coordinates():
    session = _Session(_fixture("geocoding.json"))

    places = weather.search_places(" Berlin ", count=3, language="de", session=session)

    assert places[0] == weather.Place(name="Berlin", latitude=52.52437, longitude=13.41053, country_code="DE", region="Land Berlin")
    assert len(places) == 3
    assert session.calls[0]["url"] == weather.GEOCODING_URL
    assert session.calls[0]["params"] == {"name": "Berlin", "count": 3, "language": "de", "format": "json"}


class _FlakySession(_Session):
    """Fails the first ``failures`` requests with ``error``, then answers."""

    def __init__(self, payload, error, failures):
        super().__init__(payload)
        self.flaky_error = error
        self.failures = failures

    def get(self, url, params=None, timeout=None, headers=None):
        if len(self.calls) < self.failures:
            self.calls.append({"url": url, "params": dict(params or {}), "timeout": timeout})
            raise self.flaky_error
        return super().get(url, params=params, timeout=timeout, headers=headers)


@pytest.mark.parametrize("error", [requests.ConnectTimeout("no answer"), requests.ReadTimeout("handshake stalled"), requests.ConnectionError("reset")])
def test_a_place_search_the_server_leaves_unanswered_is_asked_again(error):
    session = _FlakySession(_fixture("geocoding.json"), error, failures=weather.GEOCODING_ATTEMPTS - 1)

    places = weather.search_places("Berlin", session=session)

    assert places and places[0].name == "Berlin"
    assert len(session.calls) == weather.GEOCODING_ATTEMPTS
    assert session.calls[0]["timeout"] == (weather.GEOCODING_CONNECT_SECONDS, weather.GEOCODING_TIMEOUT_SECONDS)


def test_a_place_search_unanswered_every_time_gives_up_after_its_attempts():
    session = _FlakySession(_fixture("geocoding.json"), requests.ReadTimeout("stalled"), failures=99)

    with pytest.raises(weather.WeatherError) as caught:
        weather.search_places("Berlin", session=session)

    assert caught.value.reason == "weather_timeout"
    assert len(session.calls) == weather.GEOCODING_ATTEMPTS


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("34117 Kassel", ("Kassel", ["34117"], [])),
        ("Kassel 34117", ("Kassel", ["34117"], [])),
        ("Kassel, 34117", ("Kassel", ["34117"], [])),
        ("34117, Kassel", ("Kassel", ["34117"], [])),
        ("Kassel, Hessen", ("Kassel", [], ["Hessen"])),
        ("1012 AB Amsterdam", ("Amsterdam", ["1012"], [])),
        ("34117 DE", ("DE", ["34117"], [])),
        ("Kassel DE", ("Kassel", [], ["DE"])),
        ("Kassel, Hessen DE", ("Kassel", [], ["Hessen", "DE"])),
        ("34117", ("34117", [], [])),
        ("Frankfurt am Main", ("Frankfurt am Main", [], [])),
    ],
)
def test_a_postal_code_or_a_region_beside_a_name_is_kept_out_of_what_open_meteo_is_asked(text, parts):
    assert weather.place_query(text) == parts


def test_a_place_carrying_the_postal_code_or_named_region_comes_first():
    payload = {
        "results": [
            {"name": "Kassel", "latitude": -28.0, "longitude": 27.0, "country_code": "ZA", "admin1": "Free State", "postcodes": ["9999"]},
            {"name": "Kassel", "latitude": 51.3, "longitude": 9.5, "country_code": "DE", "admin1": "Hessen", "postcodes": ["34117", "34119"]},
        ]
    }

    by_code = weather.search_places("34117 Kassel", session=_Session(payload))
    by_region = weather.search_places("Kassel, hessen", session=_Session(payload))
    session = _Session(payload)
    weather.search_places("34117 Kassel", session=session)

    assert [place.country_code for place in by_code] == ["DE", "ZA"]
    assert [place.country_code for place in by_region] == ["DE", "ZA"]
    assert session.calls[0]["params"]["name"] == "Kassel"


class _Answers(_Session):
    """Answers each request with the next payload of a list."""

    def __init__(self, payloads):
        super().__init__(None)
        self.payloads = list(payloads)

    def get(self, url, params=None, timeout=None, headers=None):
        self.payload = self.payloads.pop(0)
        return super().get(url, params=params, timeout=timeout, headers=headers)


KASSEL = {"lat": "51.3155", "lon": "9.4916", "address": {"postcode": "34117", "city": "Kassel", "state": "Hessen", "country_code": "de"}}
NAPLES = {"lat": "26.18", "lon": "-81.58", "address": {"postcode": "34117", "county": "Collier County", "state": "Florida", "country_code": "us"}}


def test_a_chosen_country_narrows_a_name_search_and_a_code_that_is_none_is_left_out():
    chosen = _Session(_fixture("geocoding.json"))
    bogus = _Session(_fixture("geocoding.json"))

    weather.search_places("Berlin", country="de", session=chosen)
    weather.search_places("Berlin", country="Germany", session=bogus)

    assert chosen.calls[0]["params"]["countryCode"] == "DE"
    assert "countryCode" not in bogus.calls[0]["params"]


def test_a_postal_code_alone_is_looked_up_in_openstreetmap_in_the_chosen_country():
    session = _Session([KASSEL])

    places = weather.search_places("34117", language="de", country="DE", session=session, pause=lambda seconds: None)

    assert places == [weather.Place(name="34117 Kassel", latitude=51.3155, longitude=9.4916, country_code="DE", region="Hessen", source=weather.SOURCE_OPENSTREETMAP)]
    assert session.calls[0]["url"] == weather.NOMINATIM_URL
    assert session.calls[0]["params"] == {"postalcode": "34117", "format": "jsonv2", "addressdetails": 1, "limit": 5, "accept-language": "de", "countrycodes": "de"}


def test_a_postal_code_goes_to_the_nominatim_server_configured_or_to_open_meteo_without_one():
    other = _Session([KASSEL])
    weather.search_places("34117", country="DE", session=other, pause=lambda seconds: None, nominatim_url="https://nominatim.example.org/search")
    assert other.calls[0]["url"] == "https://nominatim.example.org/search"

    without = _Session(_fixture("geocoding.json"))
    weather.search_places("34117", country="DE", session=without, nominatim_url="")
    weather.search_places("34117 DE", session=without, nominatim_url="")
    assert [call["url"] for call in without.calls] == [weather.GEOCODING_URL, weather.GEOCODING_URL]
    assert without.calls[0]["params"]["name"] == "34117"


def test_the_place_search_s_default_server_is_the_config_s_default():
    assert weather.NOMINATIM_URL == FORECAST_DEFAULTS["nominatim_url"]


def test_a_search_answered_within_a_day_is_not_sent_again():
    now = [1000.0]
    cache = weather.PlaceCache(clock=lambda: now[0])
    session = _Session([KASSEL])

    def search(text, **kwargs):
        return weather.search_places(text, country="DE", session=session, pause=lambda seconds: None, cache=cache, **kwargs)


    first = search("34117")
    assert search(" 34117 ") == first
    assert len(session.calls) == 1
    search("34117", language="de")
    search("34117", nominatim_url="https://nominatim.example.org/search")
    assert len(session.calls) == 3

    now[0] += weather.PLACE_CACHE_SECONDS + 1
    search("34117")
    assert len(session.calls) == 4


def test_a_search_written_in_other_letters_is_a_search_of_its_own():
    cache = weather.PlaceCache()
    session = _Session(_fixture("geocoding.json"))

    weather.search_places("kassel de", session=session, cache=cache)
    weather.search_places("Kassel DE", session=session, cache=cache)

    assert [call["params"]["name"] for call in session.calls] == ["kassel de", "Kassel"]


def test_nominatim_requests_of_separate_searches_start_a_second_apart():
    now = [100.0]
    slept = []

    def sleep(seconds):
        slept.append(round(seconds, 3))
        now[0] += seconds

    gate = weather.RequestGate(clock=lambda: now[0], sleep=sleep)
    session = _Session([KASSEL])
    for code in ("34117", "34119"):
        weather.search_places(code, country="DE", session=session, pause=lambda seconds: None, gate=gate)
        now[0] += 0.25

    assert len(session.calls) == 2
    assert slept == [0.75]


def test_a_failed_search_is_asked_again_and_the_cache_keeps_a_bounded_number():
    cache = weather.PlaceCache(size=2)
    failing = _Session(status=503, payload=[])
    with pytest.raises(weather.WeatherError):
        weather.search_places("34117", country="DE", session=failing, pause=lambda seconds: None, cache=cache)
    with pytest.raises(weather.WeatherError):
        weather.search_places("34117", country="DE", session=failing, pause=lambda seconds: None, cache=cache)
    assert len(failing.calls) == 2

    for key in ("a", "b", "c"):
        cache.put(key, [])
    assert cache.get("a") is None and cache.get("c") == []


def test_without_a_country_a_postal_code_is_asked_in_the_language_s_countries_first_then_worldwide_a_second_later():
    session = _Answers([[], [NAPLES]])
    pauses = []

    places = weather.search_places("34117", language="de", session=session, pause=pauses.append)

    assert [call["params"].get("countrycodes") for call in session.calls] == ["de,at,ch", None]
    assert pauses == [weather.NOMINATIM_PAUSE_SECONDS]
    assert [place.country_code for place in places] == ["US"]


def test_a_postal_code_in_the_language_s_countries_needs_no_second_request():
    session = _Answers([[KASSEL]])
    pauses = []

    places = weather.search_places("34117", language="de", session=session, pause=pauses.append)

    assert len(session.calls) == 1 and pauses == []
    assert places[0].name == "34117 Kassel"


def test_a_country_typed_beside_the_postal_code_wins_over_the_one_chosen():
    session = _Session([KASSEL])

    weather.search_places("34117 DE", country="FR", session=session, pause=lambda seconds: None)

    assert session.calls[0]["params"]["countrycodes"] == "de"


AMSTERDAM = {"lat": "52.37", "lon": "4.89", "address": {"postcode": "1012 AB", "city": "Amsterdam", "state": "Noord-Holland", "country_code": "nl"}}


def test_two_letters_beside_a_four_digit_code_are_tried_as_a_country_then_as_a_dutch_postal_code():
    session = _Answers([[], [AMSTERDAM]])
    pauses = []

    places = weather.search_places("1012 AB", language="en", session=session, pause=pauses.append)

    assert [(call["params"]["postalcode"], call["params"].get("countrycodes")) for call in session.calls] == [("1012", "ab"), ("1012 AB", "nl")]
    assert pauses == [weather.NOMINATIM_PAUSE_SECONDS]
    assert places[0].country_code == "NL"


def test_in_dutch_or_with_the_netherlands_chosen_the_dutch_reading_comes_first():
    dutch = _Answers([[AMSTERDAM]])
    chosen = _Answers([[AMSTERDAM]])

    weather.search_places("1011 AT", language="nl", session=dutch, pause=lambda seconds: None)
    weather.search_places("1011 AT", language="de", country="NL", session=chosen, pause=lambda seconds: None)

    assert dutch.calls[0]["params"]["postalcode"] == "1011 AT" and dutch.calls[0]["params"]["countrycodes"] == "nl"
    assert chosen.calls[0]["params"]["postalcode"] == "1011 AT"


def test_every_nominatim_retry_waits_a_second():
    session = _FlakySession([KASSEL], requests.ConnectionError("reset"), failures=2)
    pauses = []

    weather.search_places("34117", country="DE", session=session, pause=pauses.append)

    assert len(session.calls) == 3
    assert pauses == [weather.NOMINATIM_PAUSE_SECONDS] * 2


def test_two_letters_after_a_name_only_rank_while_the_country_chosen_narrows():
    payload = {
        "results": [
            {"name": "München", "latitude": 53.9, "longitude": 27.5, "country_code": "BY", "admin1": "Minsk"},
            {"name": "München", "latitude": 48.14, "longitude": 11.58, "country_code": "DE", "admin1": "Bayern"},
        ]
    }
    typed = _Session(payload)
    chosen = _Session(payload)

    region = weather.search_places("München, BY", session=_Session(payload))
    country = weather.search_places("Kassel DE", session=typed)
    weather.search_places("Kassel, DE", country="AT", session=chosen)

    assert "countryCode" not in typed.calls[0]["params"] and typed.calls[0]["params"]["name"] == "Kassel"
    assert [place.country_code for place in region] == ["BY", "DE"]
    assert country[0].country_code == "DE"
    assert chosen.calls[0]["params"]["countryCode"] == "AT"


def test_openstreetmap_answering_something_else_than_a_list_is_refused():
    with pytest.raises(weather.WeatherError) as caught:
        weather.search_places("34117", country="DE", session=_Session({"error": "busy"}), pause=lambda seconds: None)

    assert caught.value.reason == "weather_refused"


@pytest.mark.parametrize("text", ["", "   ", "x" * 101, None])
def test_an_empty_or_overlong_place_search_is_refused(text):
    with pytest.raises(weather.WeatherError):
        weather.search_places(text, session=_Session({}))


def test_the_section_reads_with_its_defaults_when_missing():
    assert normalize_forecast_config(None) == {**FORECAST_DEFAULTS, "publish": dict(FORECAST_DEFAULTS["publish"])}


@pytest.mark.parametrize(("written", "read"), [
    (None, "https://nominatim.openstreetmap.org/search"),
    ("", "https://nominatim.openstreetmap.org/search"),
    (" https://nominatim.example.org/search ", "https://nominatim.example.org/search"),
    ("http://192.168.1.5:8080/search", "http://192.168.1.5:8080/search"),
    ("nominatim.example.org", "https://nominatim.openstreetmap.org/search"),
    (42, "https://nominatim.openstreetmap.org/search"),
])
def test_the_postal_code_search_reads_an_http_address_or_openstreetmap_s(written, read):
    section = {} if written is None else {"nominatim_url": written}

    assert normalize_forecast_config(section)["nominatim_url"] == read


@pytest.mark.parametrize(("written", "read"), [(None, True), (False, False), ("off", False), ("yes", True)])
def test_the_postal_code_search_at_nominatim_is_switched_like_any_switch(written, read):
    section = {} if written is None else {"nominatim_enabled": written}

    assert normalize_forecast_config(section)["nominatim_enabled"] is read


def test_the_section_bounds_its_numbers_and_reads_a_place_off_the_globe_as_missing():
    section = normalize_forecast_config(
        {
            "enabled": "yes",
            "latitude": "52.5",
            "longitude": 200,
            "history_days": 10,
            "surplus_window_w": "lots",
            "level_full_probability": 3,
            "publish": {"enabled": True, "broker": " ems-mqtt ", "interval_seconds": 5},
        }
    )

    assert section["enabled"] is True
    assert section["latitude"] == 52.5
    assert section["longitude"] is None
    assert section["history_days"] == 30
    assert section["surplus_window_w"] == 500
    assert section["level_full_probability"] == 1.0
    assert section["publish"] == {"enabled": True, "broker": "ems-mqtt", "interval_seconds": 30}


@pytest.mark.parametrize(("given", "read"), [(" 75001 Paris, Île-de-France, FR ", "75001 Paris, Île-de-France, FR"), ("  ", None), (52, None), ("x" * 129, None)])
def test_the_place_s_name_reads_trimmed_or_as_missing(given, read):
    assert normalize_forecast_config({"place_name": given})["place_name"] == read


def test_crossed_level_thresholds_fall_back_to_the_defaults():
    section = normalize_forecast_config({"level_full_probability": 0.3, "level_unlikely_probability": 0.5})

    assert section["level_full_probability"] == FORECAST_DEFAULTS["level_full_probability"]
    assert section["level_unlikely_probability"] == FORECAST_DEFAULTS["level_unlikely_probability"]


def test_the_past_years_temperature_comes_hourly_from_the_historical_forecast_with_only_the_rounded_place_and_the_days():
    payload = {"hourly": {"time": [1790000000 + hour * 3600 for hour in range(1, 4)], "temperature_2m": [4.5, None, 6.0]}}
    session = _Session(payload)

    samples = weather.OpenMeteoClient(52.51734, 13.38886, session=session).temperature_history(date(2026, 6, 1), date(2026, 8, 31))

    assert [(sample.seconds, sample.temperature) for sample in samples] == [(3600, 4.5), (3600, 6.0)]
    call = session.calls[0]
    assert call["url"] == weather.HISTORICAL_FORECAST_URL
    assert call["params"] == {
        "latitude": "52.52",
        "longitude": "13.38",
        "hourly": "temperature_2m",
        "start_date": "2026-06-01",
        "end_date": "2026-08-31",
        "timeformat": "unixtime",
        "timezone": "GMT",
    }
    with pytest.raises(weather.WeatherError):
        weather.OpenMeteoClient(52.5, 13.4, session=session).temperature_history(date(2026, 6, 2), date(2026, 6, 1))

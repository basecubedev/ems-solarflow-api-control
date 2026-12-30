# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Weather from Open-Meteo: the irradiance forecast, the irradiance the satellites saw, and a place search.

The forecast asks the high-resolution models of the place's country first
(``COUNTRY_MODELS``; every regional model where the country is unknown or has
no entry) and Open-Meteo's ``best_match`` last, all in one request: each value
comes from the first model that gives it, so ``best_match`` fills what lies
outside a regional model's grid or beyond its reach. The country is the code
the place search writes after the place's name (``place_country``).

Only rounded coordinates leave the installation (``ROUND_DEGREES``, about two
kilometres, the forecast model's own grid), with a User-Agent that names the
program and nothing else. Every request has a timeout; an error is raised as
``WeatherError`` with a reason safe to log, never the key.

Open-Meteo gives a backward-looking mean at the END of its interval ("preceding
15 minutes mean"); every sample here is keyed by the START of the interval it
covers, which is how the slots of the forecast are keyed.

Import-side-effect-free.
"""

import math
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone

import requests

ROUND_DEGREES = 0.02
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SATELLITE_URL = "https://satellite-api.open-meteo.com/v1/archive"
HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
SOURCE_OPEN_METEO = "open-meteo"
SOURCE_OPENSTREETMAP = "openstreetmap"
LANGUAGE_COUNTRIES = {"de": ("DE", "AT", "CH"), "fr": ("FR", "BE", "CH", "LU"), "nl": ("NL", "BE")}
PLACE_NAME_KEYS = ("city", "town", "village", "municipality", "suburb", "county")
NOMINATIM_PAUSE_SECONDS = 1.0
CUSTOMER_HOST_PREFIX = "customer-"

FALLBACK_MODEL = "best_match"
HISTORY_MODEL = "eumetsat_sarah3"
RECENT_MODEL = "eumetsat_lsa_saf_msg"

RADIATION = ("shortwave_radiation", "direct_radiation", "diffuse_radiation")
CONDITIONS = ("cloud_cover", "temperature_2m", "precipitation", "snowfall", "snow_depth")

COUNTRY_CODE = re.compile(r"^[A-Z]{2}$")


@dataclass(frozen=True)
class WeatherModel:
    """A forecast model Open-Meteo serves: the name its weather service gives it and its grid in kilometres."""

    name: str
    km: float | None = None


WEATHER_MODELS = {
    "dwd_icon_d2": WeatherModel("DWD ICON-D2", 2.2),
    "meteofrance_arome_france": WeatherModel("Météo-France AROME", 2.5),
    "italia_meteo_arpae_icon_2i": WeatherModel("ItaliaMeteo ICON-2I", 2.2),
    "knmi_harmonie_arome_netherlands": WeatherModel("KNMI HARMONIE-AROME", 2.0),
    "meteoswiss_icon_ch1": WeatherModel("MeteoSwiss ICON-CH1", 1.0),
    "meteoswiss_icon_ch2": WeatherModel("MeteoSwiss ICON-CH2", 2.1),
    "ukmo_uk_deterministic_2km": WeatherModel("UK Met Office UKV", 2.0),
    "metno_nordic": WeatherModel("MET Nordic", 1.0),
    "dmi_harmonie_arome_europe": WeatherModel("DMI HARMONIE-AROME", 2.0),
    FALLBACK_MODEL: WeatherModel("Open-Meteo best match"),
}
ANY_REGION_MODELS = (
    "dwd_icon_d2",
    "meteofrance_arome_france",
    "italia_meteo_arpae_icon_2i",
    "knmi_harmonie_arome_netherlands",
    "meteoswiss_icon_ch1",
    "meteoswiss_icon_ch2",
    "ukmo_uk_deterministic_2km",
    "metno_nordic",
    "dmi_harmonie_arome_europe",
)
COUNTRY_MODELS = {
    "FR": ("meteofrance_arome_france", "dwd_icon_d2"),
    "ES": ("meteofrance_arome_france",),
    "IT": ("italia_meteo_arpae_icon_2i", "dwd_icon_d2"),
    "DE": ("dwd_icon_d2",),
    "NL": ("knmi_harmonie_arome_netherlands", "dwd_icon_d2"),
    "BE": ("knmi_harmonie_arome_netherlands", "dwd_icon_d2", "meteofrance_arome_france"),
    "PL": ("dwd_icon_d2", "dmi_harmonie_arome_europe"),
    "AT": ("dwd_icon_d2",),
    "CH": ("meteoswiss_icon_ch1", "meteoswiss_icon_ch2"),
    "LI": ("meteoswiss_icon_ch1", "meteoswiss_icon_ch2"),
    "GB": ("ukmo_uk_deterministic_2km",),
    "IE": ("ukmo_uk_deterministic_2km",),
    "DK": ("dmi_harmonie_arome_europe", "metno_nordic"),
    "NO": ("metno_nordic", "dmi_harmonie_arome_europe"),
    "SE": ("metno_nordic", "dmi_harmonie_arome_europe"),
    "FI": ("metno_nordic", "dmi_harmonie_arome_europe"),
}

FORECAST_TIMEOUT_SECONDS = 20.0
ARCHIVE_TIMEOUT_SECONDS = 150.0
GEOCODING_TIMEOUT_SECONDS = 6.0
GEOCODING_CONNECT_SECONDS = 3.0
GEOCODING_ATTEMPTS = 3
POSTCODE = re.compile(r"^\d{4,6}$")
POSTCODE_LETTERS = re.compile(r"^[A-Z]{2}$")
USER_AGENT = "ems-solarflow-api-control (+https://github.com/basecubedev/ems-solarflow-api-control)"
PLACE_CACHE_SECONDS = 24 * 3600
PLACE_CACHE_SIZE = 128


class WeatherError(RuntimeError):
    """A weather request that failed; ``reason`` is a short code safe to log and to show."""

    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True)
class Sample:
    """One interval of weather: ``start`` epoch seconds, ``seconds`` long; ``None`` where not given."""

    start: int
    seconds: int
    ghi: float | None = None
    direct: float | None = None
    diffuse: float | None = None
    cloud_cover: float | None = None
    temperature: float | None = None
    precipitation: float | None = None
    snowfall: float | None = None
    snow_depth: float | None = None
    model: str = ""


@dataclass(frozen=True)
class Place:
    """One answer of the place search."""

    name: str
    latitude: float
    longitude: float
    country_code: str = ""
    region: str = ""
    source: str = SOURCE_OPEN_METEO


def rounded(value):
    """A coordinate on the ``ROUND_DEGREES`` grid, as sent."""

    return round(round(float(value) / ROUND_DEGREES) * ROUND_DEGREES, 2)


def on_grid(settings):
    """``settings`` with the place on the ``ROUND_DEGREES`` grid, the place the forecast is computed for.

    The one it sends to Open-Meteo: nothing the forecast shows or stores
    gives back more of the installation's place. Settings without a valid
    place are returned as they are.
    """

    if not valid_coordinates(settings.get("latitude"), settings.get("longitude")):
        return settings
    return {**settings, "latitude": rounded(settings["latitude"]), "longitude": rounded(settings["longitude"])}


def place_tag(latitude, longitude):
    """The place weather is stored under: both coordinates on the ``ROUND_DEGREES`` grid, the place it was fetched for.

    ``None`` without a place. Weather of another place is never read as this
    one's, so a corrected place fetches and learns its own.
    """

    if not valid_coordinates(latitude, longitude):
        return None
    return f"{rounded(latitude):.2f}_{rounded(longitude):.2f}"


def valid_coordinates(latitude, longitude):
    """Whether both are finite numbers on the globe."""

    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return False
    return math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def place_country(place_name):
    """The two-letter code the place search writes after a place's name and region, or ``""``."""

    if not isinstance(place_name, str) or "," not in place_name:
        return ""
    code = place_name.rsplit(",", 1)[1].strip()
    return code if COUNTRY_CODE.fullmatch(code) else ""


def forecast_models(country):
    """The models a forecast for a place in ``country`` asks, in the order its values are taken."""

    return (*COUNTRY_MODELS.get(country, ANY_REGION_MODELS), FALLBACK_MODEL)


def _customer(url, api_key):
    if not api_key:
        return url
    scheme, rest = url.split("://", 1)
    return f"{scheme}://{CUSTOMER_HOST_PREFIX}{rest}"


def _number(values, index):
    if not isinstance(values, list) or index >= len(values):
        return None
    value = values[index]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


_FIELD_BY_VARIABLE = {
    "shortwave_radiation": "ghi",
    "direct_radiation": "direct",
    "diffuse_radiation": "diffuse",
    "cloud_cover": "cloud_cover",
    "temperature_2m": "temperature",
    "precipitation": "precipitation",
    "snowfall": "snowfall",
    "snow_depth": "snow_depth",
}

_INSTANT = frozenset({"cloud_cover", "temperature_2m", "snow_depth"})


def parse_block(payload, block):
    """``Sample``s of one block of an Open-Meteo answer (``minutely_15`` or ``hourly``), keyed by interval start.

    The step is read from the timestamps, since the satellite archive answers
    at the native step of whichever source covers the period. An instant value
    (temperature, cloud cover, snow depth) is given at its own time and is kept
    for the interval that ends there, like the means beside it.
    """

    data = payload.get(block) if isinstance(payload, dict) else None
    timing = _timing(data)
    if timing is None:
        return []
    stamps, step = timing
    samples = []
    for index, end in enumerate(stamps):
        values = {}
        for variable, field in _FIELD_BY_VARIABLE.items():
            if variable in data:
                values[field] = _number(data[variable], index)
        if not any(value is not None for value in values.values()):
            continue
        samples.append(Sample(start=end - step, seconds=step, **values))
    return samples


def _timing(data):
    """``(interval ends, step)`` of one block, or ``None`` where it holds fewer than two times."""

    if not isinstance(data, dict):
        return None
    times = data.get("time")
    if not isinstance(times, list) or len(times) < 2:
        return None
    stamps = [int(t) for t in times if isinstance(t, (int, float)) and not isinstance(t, bool)]
    if len(stamps) != len(times):
        raise WeatherError("weather_answer_malformed", "time is not unixtime")
    steps = sorted({b - a for a, b in zip(stamps, stamps[1:]) if b > a})
    return (stamps, steps[0]) if steps else None


def parse_models(payload, block, models):
    """``Sample``s of a forecast asked of ``models``, each value from the first of them that gives it.

    Open-Meteo leaves out a model whose grid misses the place, names each
    variable after its model while two or more answer, and drops that suffix
    when one is left. ``FALLBACK_MODEL`` covers every place, so an answer
    without suffixes is its own. A sample is named after the model its
    irradiance came from.
    """

    data = payload.get(block) if isinstance(payload, dict) else None
    answered = [model for model in models if isinstance(data, dict) and any(f"{variable}_{model}" in data for variable in _FIELD_BY_VARIABLE)]
    if not answered:
        return [replace(sample, model=FALLBACK_MODEL) for sample in parse_block(payload, block)]
    timing = _timing(data)
    if timing is None:
        return []
    stamps, step = timing
    samples = []
    for index, end in enumerate(stamps):
        values = {}
        sources = {}
        for variable, field in _FIELD_BY_VARIABLE.items():
            for model in answered:
                value = _number(data.get(f"{variable}_{model}"), index)
                if value is not None:
                    values[field] = value
                    sources[field] = model
                    break
        if not values:
            continue
        model = sources.get("ghi") or next(iter(sources.values()))
        samples.append(Sample(start=end - step, seconds=step, model=model, **values))
    return samples


class OpenMeteoClient:
    """Requests against Open-Meteo for one place; a commercial key switches to the customer hosts.

    ``country`` is the place's two-letter code, which picks the forecast models
    (``forecast_models``); empty asks every regional model.
    """

    def __init__(self, latitude, longitude, *, api_key="", country="", session=None, user_agent=USER_AGENT):
        if not valid_coordinates(latitude, longitude):
            raise WeatherError("forecast_location_invalid")
        self.latitude = rounded(latitude)
        self.longitude = rounded(longitude)
        self.models = forecast_models(country)
        self._api_key = str(api_key or "").strip()
        self._session = session or requests.Session()
        self._user_agent = user_agent

    def _get(self, url, params, timeout):
        query = {"latitude": f"{self.latitude:.2f}", "longitude": f"{self.longitude:.2f}", **params}
        if self._api_key:
            query["apikey"] = self._api_key
        try:
            response = self._session.get(
                _customer(url, self._api_key),
                params=query,
                timeout=timeout,
                headers={"User-Agent": self._user_agent, "Accept": "application/json"},
            )
        except requests.Timeout as exc:
            raise WeatherError("weather_timeout", type(exc).__name__) from None
        except requests.RequestException as exc:
            raise WeatherError("weather_unreachable", type(exc).__name__) from None
        if response.status_code == 429:
            raise WeatherError("weather_rate_limited", "HTTP 429")
        try:
            payload = response.json()
        except ValueError:
            raise WeatherError("weather_answer_malformed", f"HTTP {response.status_code}") from None
        if response.status_code >= 400 or (isinstance(payload, dict) and payload.get("error")):
            reason = payload.get("reason") if isinstance(payload, dict) else ""
            raise WeatherError("weather_refused", f"HTTP {response.status_code} {str(reason)[:120]}")
        if not isinstance(payload, dict):
            raise WeatherError("weather_answer_malformed", "not an object")
        return payload

    def forecast_quarter_hours(self, past_days=1, forecast_days=2):
        """The irradiance forecast in quarter hours, from ``past_days`` ago to ``forecast_days`` ahead.

        A model without a native quarter-hour step is interpolated by Open-Meteo.
        """

        return self._forecast("minutely_15", RADIATION, past_days, forecast_days)

    def forecast_hours(self, past_days=1, forecast_days=7):
        """Hourly irradiance and conditions, up to seven days."""

        return self._forecast("hourly", RADIATION + CONDITIONS, past_days, forecast_days)

    def _forecast(self, block, variables, past_days, forecast_days):
        payload = self._get(
            FORECAST_URL,
            {
                block: ",".join(variables),
                "models": ",".join(self.models),
                "past_days": int(past_days),
                "forecast_days": int(forecast_days),
                "timeformat": "unixtime",
                "timezone": "GMT",
            },
            FORECAST_TIMEOUT_SECONDS,
        )
        return parse_models(payload, block, self.models)

    def satellite(self, start_day, end_day, model=HISTORY_MODEL):
        """What the satellites saw between two UTC days (both included), at the source's native step."""

        if not isinstance(start_day, date) or not isinstance(end_day, date) or end_day < start_day:
            raise WeatherError("weather_range_invalid")
        payload = self._get(
            SATELLITE_URL,
            {
                "hourly": ",".join(RADIATION),
                "models": model,
                "temporal_resolution": "native",
                "start_date": start_day.isoformat(),
                "end_date": end_day.isoformat(),
                "timeformat": "unixtime",
                "timezone": "GMT",
            },
            ARCHIVE_TIMEOUT_SECONDS,
        )
        return parse_block(payload, "hourly")

    def temperature_history(self, start_day, end_day):
        """The hourly air temperature between two UTC days (both included), as the forecast models had it, from Open-Meteo's historical forecast.

        Only the place, rounded as every request rounds it, and the two days go there.
        """

        if not isinstance(start_day, date) or not isinstance(end_day, date) or end_day < start_day:
            raise WeatherError("weather_range_invalid")
        payload = self._get(
            HISTORICAL_FORECAST_URL,
            {
                "hourly": "temperature_2m",
                "start_date": start_day.isoformat(),
                "end_date": end_day.isoformat(),
                "timeformat": "unixtime",
                "timezone": "GMT",
            },
            ARCHIVE_TIMEOUT_SECONDS,
        )
        return [sample for sample in parse_block(payload, "hourly") if sample.temperature is not None]


def _split_codes(words):
    """``(codes, other words, country)``: postal codes, the two capitals that follow a Dutch one dropped, and two capitals ending a name taken as its country."""

    codes, rest = [], []
    for index, word in enumerate(words):
        if POSTCODE.match(word):
            codes.append(word)
        elif POSTCODE_LETTERS.match(word) and 0 < index < len(words) - 1 and POSTCODE.match(words[index - 1]):
            continue
        else:
            rest.append(word)
    country = ""
    if len(rest) > 1 and POSTCODE_LETTERS.match(rest[-1]):
        country = rest.pop()
    return codes, rest, country


def place_query(text):
    """``(name, postal codes, other words)`` of what was typed.

    Open-Meteo searches one name or one postal code and does not answer a
    name with a postal code or a comma beside it. So the first comma-separated
    part with a name in it is what it is asked for; postal codes anywhere, and
    the other parts, only rank the places found: "34117 Kassel", "Kassel,
    34117" and "34117, Kassel" ask for "Kassel" and prefer places carrying
    34117, "Kassel, Hessen" prefers places whose region or country names
    "Hessen", "1012 AB Amsterdam" asks for "Amsterdam", "Kassel DE" asks for
    "Kassel" with "DE" among the other words. A postal code alone is asked
    for as it is.
    """

    parts = [part.strip() for part in text.split(",") if part.strip()]
    if not parts:
        return text, [], []
    codes, named, countries = [], [], []
    for part in parts:
        part_codes, rest, country = _split_codes(part.split())
        codes += part_codes
        named.append(" ".join(rest))
        if country:
            countries.append(country)
    names = [index for index, value in enumerate(named) if value]
    if not names:
        return parts[0], [], parts[1:]
    first = names[0]
    return named[first], codes, [named[index] for index in names[1:]] + countries


def _ranked(items, codes, hints):
    def rank(entry):
        index, item = entry
        postcodes = {str(code) for code in item.get("postcodes") or []}
        named = " ".join(str(item.get(key) or "") for key in ("admin1", "admin2", "country", "country_code")).lower()
        return (0 if codes and postcodes & set(codes) else 1, 0 if any(hint.lower() in named for hint in hints) else 1, index)

    return [item for _index, item in sorted(enumerate(items), key=rank)]


def _place_answer(session, url, params, user_agent, pause=None, gate=None):
    """``(response, payload)`` of a place search, asked again on a new connection when it does not open or answer in time.

    With ``pause``, every attempt after the first waits ``NOMINATIM_PAUSE_SECONDS``;
    with ``gate``, every attempt waits its turn there.
    """

    failure = None
    for attempt in range(GEOCODING_ATTEMPTS):
        if attempt and pause is not None:
            pause(NOMINATIM_PAUSE_SECONDS)
        if gate is not None:
            gate.wait()
        try:
            response = session.get(
                url,
                params=params,
                timeout=(GEOCODING_CONNECT_SECONDS, GEOCODING_TIMEOUT_SECONDS),
                headers={"User-Agent": user_agent, "Accept": "application/json"},
            )
            return response, response.json()
        except (requests.ConnectionError, requests.Timeout) as exc:
            failure = exc
        except (requests.RequestException, ValueError) as exc:
            raise WeatherError("weather_unreachable", type(exc).__name__) from None
    reason = "weather_timeout" if isinstance(failure, requests.Timeout) else "weather_unreachable"
    raise WeatherError(reason, type(failure).__name__)


def _postcode_lookups(code, country, language):
    """``[(postal code, countries)]`` to ask Nominatim in turn for a postal code alone."""

    if country:
        return [(code, country.lower())]
    preferred = LANGUAGE_COUNTRIES.get(str(language or "")[:2].lower(), ())
    return [(code, ",".join(preferred).lower()), (code, "")] if preferred else [(code, "")]


def _typed_country_lookups(code, letters, country, language):
    """``[(postal code, countries)]`` for a postal code with two letters beside it: a country, or the letters of a Dutch postal code."""

    as_country = (code, letters.lower())
    if len(code) != 4:
        return [as_country]
    dutch = (f"{code} {letters.upper()}", "nl")
    dutch_first = str(language or "").lower().startswith("nl") or country == "NL"
    return [dutch, as_country] if dutch_first else [as_country, dutch]


def _postcode_places(lookups, count, language, session, user_agent, pause=time.sleep, url=NOMINATIM_URL, gate=None):
    """Places carrying a postal code, from OpenStreetMap's Nominatim, asking ``lookups`` in turn until one answers.

    Every request after a search's first waits ``NOMINATIM_PAUSE_SECONDS``,
    retries included, as Nominatim's usage policy allows one a second.
    """

    for index, (code, countries) in enumerate(lookups):
        if index:
            pause(NOMINATIM_PAUSE_SECONDS)
        places = _nominatim_places(code, countries, count, language, session, user_agent, pause, url, gate)
        if places:
            return places
    return []


def _nominatim_places(code, countries, count, language, session, user_agent, pause, url=NOMINATIM_URL, gate=None):
    params = {"postalcode": code, "format": "jsonv2", "addressdetails": 1, "limit": count, "accept-language": language}
    if countries:
        params["countrycodes"] = countries
    response, payload = _place_answer(session, url, params, user_agent, pause, gate)
    if response.status_code >= 400 or not isinstance(payload, list):
        raise WeatherError("weather_refused", f"HTTP {response.status_code}")
    places = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            latitude, longitude = float(item.get("lat")), float(item.get("lon"))
        except (TypeError, ValueError):
            continue
        if not valid_coordinates(latitude, longitude):
            continue
        address = item.get("address") if isinstance(item.get("address"), dict) else {}
        town = next((str(address[key]) for key in PLACE_NAME_KEYS if address.get(key)), "")
        places.append(
            Place(
                name=f"{code} {town}".strip(),
                latitude=latitude,
                longitude=longitude,
                country_code=str(address.get("country_code") or "").upper(),
                region=str(address.get("state") or ""),
                source=SOURCE_OPENSTREETMAP,
            )
        )
    return places


class RequestGate:
    """Requests of one process spaced at least ``seconds`` apart at their start, across threads.

    Nominatim allows one request a second from an application; the searches
    of two console tabs, or two quick ones of one, share this gate.
    """

    def __init__(self, seconds=NOMINATIM_PAUSE_SECONDS, clock=time.monotonic, sleep=time.sleep):
        self._seconds = seconds
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last = None

    def wait(self):
        with self._lock:
            if self._last is not None:
                due = self._last + self._seconds - self._clock()
                if due > 0:
                    self._sleep(due)
            self._last = self._clock()


class PlaceCache:
    """Place searches answered within ``seconds``, so the same search is not sent again; thread-safe.

    Nominatim's usage policy asks a server that passes its users' searches
    on to keep their answers; Open-Meteo's are kept the same way. A failed
    search is not kept.
    """

    def __init__(self, seconds=PLACE_CACHE_SECONDS, size=PLACE_CACHE_SIZE, clock=time.monotonic):
        self._seconds = seconds
        self._size = size
        self._clock = clock
        self._lock = threading.Lock()
        self._answers = {}

    def get(self, key):
        with self._lock:
            entry = self._answers.get(key)
            if entry is None:
                return None
            if self._clock() - entry[0] > self._seconds:
                del self._answers[key]
                return None
            return list(entry[1])

    def put(self, key, places):
        with self._lock:
            if key not in self._answers and len(self._answers) >= self._size:
                del self._answers[min(self._answers, key=lambda known: self._answers[known][0])]
            self._answers[key] = (self._clock(), tuple(places))


def search_places(name, *, count=5, language="en", country="", session=None, api_key="", user_agent=USER_AGENT, pause=time.sleep, nominatim_url=NOMINATIM_URL, cache=None, gate=None):
    """Places whose name or postal code matches ``name``, in ``country`` where one is chosen; sends only the text typed.

    A name goes to Open-Meteo, in the country chosen; what is typed after
    it ("Kassel DE", "München, BY") only ranks the places found, since a
    region's abbreviation may read as another country's code. A postal code alone, or
    with two letters beside it, goes to OpenStreetMap's Nominatim instead,
    since Open-Meteo knows the postal codes of few countries: without a
    country, first in the language's countries, then worldwide; two letters
    beside it are a country, or the letters of a Dutch postal code, the Dutch
    reading first in Dutch or with the Netherlands chosen. The geocoding
    servers leave some new connections unanswered, often in the middle of
    the TLS handshake, so a request that does not open within
    ``GEOCODING_CONNECT_SECONDS`` or answer within
    ``GEOCODING_TIMEOUT_SECONDS`` is tried again on a new connection,
    ``GEOCODING_ATTEMPTS`` times in all.

    ``nominatim_url`` is the Nominatim server a postal code goes to; empty,
    a postal code goes to Open-Meteo like a name. With ``cache``
    (``PlaceCache``), a search answered within a day is not sent again; with
    ``gate`` (``RequestGate``), no two Nominatim requests of this process
    start within ``NOMINATIM_PAUSE_SECONDS``, whichever searches they serve.
    """

    text = str(name or "").strip()
    if not text or len(text) > 100:
        raise WeatherError("place_query_invalid")
    search, codes, hints = place_query(text)
    count = max(1, min(int(count), 10))
    language = str(language or "en")[:5]
    country = str(country or "").strip().upper()
    country = country if re.fullmatch(r"[A-Z]{2}", country) else ""
    key = (text, count, language, country, nominatim_url, bool(api_key))
    known = cache.get(key) if cache is not None else None
    if known is not None:
        return known
    places = _search(search, codes, hints, count, language, country, session or requests.Session(), api_key, user_agent, pause, nominatim_url, gate)
    if cache is not None:
        cache.put(key, places)
    return places


def _search(search, codes, hints, count, language, country, session, api_key, user_agent, pause, nominatim_url, gate):
    if nominatim_url and POSTCODE.match(search) and not codes:
        return _postcode_places(_postcode_lookups(search, country, language), count, language, session, user_agent, pause, nominatim_url, gate)
    if nominatim_url and len(codes) == 1 and re.fullmatch(r"[A-Za-z]{2}", search):
        return _postcode_places(_typed_country_lookups(codes[0], search, country, language), count, language, session, user_agent, pause, nominatim_url, gate)
    query = {"name": search, "count": count, "language": language, "format": "json"}
    if country:
        query["countryCode"] = country
    if api_key:
        query["apikey"] = api_key
    response, payload = _place_answer(session, _customer(GEOCODING_URL, api_key), query, user_agent)
    if response.status_code >= 400 or not isinstance(payload, dict):
        raise WeatherError("weather_refused", f"HTTP {response.status_code}")
    places = []
    for item in _ranked([item for item in payload.get("results") or [] if isinstance(item, dict)], codes, hints):
        if not valid_coordinates(item.get("latitude"), item.get("longitude")):
            continue
        places.append(
            Place(
                name=str(item.get("name") or ""),
                latitude=float(item["latitude"]),
                longitude=float(item["longitude"]),
                country_code=str(item.get("country_code") or ""),
                region=str(item.get("admin1") or ""),
            )
        )
    return places


def utc_day(epoch_seconds):
    """The UTC calendar day an instant falls on."""

    return datetime.fromtimestamp(int(epoch_seconds), tz=timezone.utc).date()

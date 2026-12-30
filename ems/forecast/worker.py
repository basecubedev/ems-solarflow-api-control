# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast's background thread: fetch the weather, learn, forecast, keep score, publish.

Started by the entry script when the forecast and InfluxDB are switched on,
outside simulation and replay. It reads only InfluxDB and the configuration
and writes only its own bucket, its status file in the live directory and,
when asked, MQTT; the control loop never waits on it and never reads it.

Each tick (``TICK_SECONDS``) does what is due and nothing else:

- the weather forecast every hour (quarter hours and a week of hours, from the place's regional models and Open-Meteo's best match);
- what the satellites saw over the last two days, every hour;
- the history's weather, one run of missing days (``BACKFILL_CHUNK_DAYS`` at
  most) per tick, for every UTC day of ``history_days`` from the oldest
  half-hour on whose daylight the satellites' values do not cover, and again
  when an hourly look finds such days (half-hours the schema keeper writes
  after an upgrade, a gap after an outage); a day the archive did not answer
  for is asked again a day later;
- the models, once a night and when there is none yet;
- the forecast, every ``SNAPSHOT_SECONDS`` and after new weather, kept as
  issued at the first forecast after 20:00 (for the next days) and after
  half an hour before sunrise (for today) so its accuracy can be scored;
- yesterday's accuracy, once a day: the day's energy and, hour by hour,
  how far the kept curve was from the readings, of the two kept forecasts
  and of the live one, each quarter hour as the forecast last had it before
  it ended; the days of the last ``RESCORE_DAYS`` (within the minute
  bucket's retention) scored before the hours or the live forecast were,
  ``RESCORE_CHUNK_DAYS`` per tick, each scored once per run (a day whose
  scoring failed is tried again after the pause), with the left-out mark it
  was scored with;
- the past year's held-back PV, grid energy and efficiencies, once a night
  after the models, a few days per tick, the days without readings modelled
  at the end (``unused``, ``efficiency``), their weather fetched from the
  satellite archive where the learning's history does not reach.

A failure is logged once per reason and retried later; nothing raises out of
the thread. The status file is written when the forecast or the state
changes, not on every tick, to spare the storage of small boards.

Import-side-effect-free.
"""

import json
import logging
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ems.file_io import atomic_write_bytes
from ems.forecast import assemble, efficiency, load_model, pv_model, scenarios, sun, unused
from ems.forecast import battery as battery_module
from ems.forecast.store import ISSUED_DAYAHEAD, ISSUED_INTRADAY, ISSUED_LATEST, ForecastStore
from ems.forecast.weather import HISTORY_MODEL, RECENT_MODEL, OpenMeteoClient, WeatherError, on_grid, place_country, place_tag
from ems.logging_utils import log_event

STATUS_SCHEMA_VERSION = 1
TICK_SECONDS = 60
WEATHER_SECONDS = 3600
ACTUAL_SECONDS = 3600
SNAPSHOT_SECONDS = 900
BACKFILL_CHUNK_DAYS = 14
SATELLITE_DELAY_DAYS = 3
BACKFILL_RECHECK_SECONDS = 3600
COVERED_DAYLIGHT_SHARE = 0.8
BACKFILL_RETRY_SECONDS = 86400
HISTORY_SOURCE = "sarah3"
TEMPERATURE_SOURCE = "historical_forecast"
TEMPERATURE_CHUNK_DAYS = 92
TEMPERATURE_DAY_HOURS = 20
TEMPERATURE_RECHECK_SECONDS = 6 * 3600
TEMPERATURE_PAUSE_SECONDS = 60
FIT_LOCAL_HOUR = 2
DAYAHEAD_LOCAL_HOUR = 20
ACCURACY_LOCAL_HOUR = 1
HOUR_SECONDS = 3600
CURVE_STEP_SECONDS = 900
RESCORE_DAYS = 60
LATE_CAPTURE_HOURS = 2
RESCORE_CHUNK_DAYS = 7
RESCORE_MARGIN_DAYS = 2
LOAD_TEMPERATURE_DAYS = 56
ERROR_HISTORY_DAYS = 60
RETRY_SECONDS = (60, 300, 900, 1800, 3600)
FIT_CHUNK_DAYS = 30
STORED_MODEL_SECONDS = 36 * 3600
DEFAULT_CHARGE_LIMIT_W = 1000.0
HISTORY_DAYS = 365
HISTORY_CHUNK_DAYS = 7
HISTORY_LOCAL_HOURS = (3, 6)
HISTORY_REDO_DAYS = 2
DEFAULT_DISCHARGE_LIMIT_W = 800.0

STATE_STARTING = "starting"
STATE_LOCATION_MISSING = "location_missing"
STATE_INFLUX_UNAVAILABLE = "influx_unavailable"
STATE_LEARNING = "learning"
STATE_OK = "ok"
STATE_WEATHER_STALE = "weather_stale"


@dataclass(frozen=True)
class ForecastDevice:
    """What the forecast knows of a device from the configuration."""

    name: str
    battery_kwh: float
    pv_kwp: float
    charge_limit_w: float = DEFAULT_CHARGE_LIMIT_W
    discharge_limit_w: float = DEFAULT_DISCHARGE_LIMIT_W


def _positive(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def devices_from_config(config):
    """The enabled devices of ``config.json`` as the forecast needs them."""

    from ems.zendure_mqtt.config_entries import config_entry_enabled

    result = []
    for entry in config.get("devices") or []:
        if not isinstance(entry, dict) or not config_entry_enabled(entry) or not entry.get("name"):
            continue
        result.append(
            ForecastDevice(
                name=str(entry["name"]),
                battery_kwh=_positive(entry.get("battery_kwh")),
                pv_kwp=_positive(entry.get("pv_kwp")),
                charge_limit_w=_positive(entry.get("max_charge_power_w"), DEFAULT_CHARGE_LIMIT_W),
                discharge_limit_w=_positive(entry.get("max_power"), DEFAULT_DISCHARGE_LIMIT_W),
            )
        )
    return result


def _local(epoch, zone):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone)


def _midnight(epoch, zone, days=0):
    local = _local(epoch, zone)
    return int((datetime(local.year, local.month, local.day, tzinfo=zone) + timedelta(days=days)).timestamp())


def _utc_day(epoch):
    return int(epoch) - int(epoch) % 86400


def _chunks(days, size):
    """Days (UTC day starts, newest first) as ``(first, last)`` runs of consecutive days, ``size`` at most."""

    runs = []
    for day in days:
        if runs and runs[-1][0] - 86400 == day and (runs[-1][1] - day) // 86400 < size:
            runs[-1] = (day, runs[-1][1])
        else:
            runs.append((day, day))
    return runs


def half_hour_irradiance(samples):
    """``{half-hour start: mean GHI}`` from weather samples of any step up to half an hour."""

    sums = defaultdict(float)
    weights = defaultdict(float)
    for sample in samples:
        if sample.ghi is None or sample.seconds <= 0 or sample.seconds > 1800:
            continue
        slot = sample.start - sample.start % 1800
        sums[slot] += sample.ghi * sample.seconds
        weights[slot] += sample.seconds
    return {slot: sums[slot] / weights[slot] for slot in sums if weights[slot] >= 1800 * 0.66}


def half_hour_temperature(samples):
    """``{half-hour start: air temperature}`` from hourly samples: both half-hours of an hour take the hour's temperature."""

    temperatures = {}
    for sample in samples:
        if sample.temperature is None or sample.seconds <= 0:
            continue
        for slot in range(sample.start - sample.start % 1800, sample.start + sample.seconds, 1800):
            temperatures[slot] = sample.temperature
    return temperatures


def _error_detail(exc):
    """What went wrong, with the answer of a server that refused the request: InfluxDB names a query's fault only there."""

    response = getattr(exc, "response", None)
    text = getattr(response, "text", "") if response is not None else ""
    return f"{exc} {text}"[:300] if text else str(exc)[:300]


class ForecastWorker:
    """One background thread per EMS; see the module docstring."""

    def __init__(
        self,
        settings,
        influx_config,
        devices,
        zone,
        status_path,
        *,
        client_factory=None,
        weather_factory=None,
        publisher=None,
        clock=time.time,
    ):
        self.settings = on_grid(settings)
        self.place = place_tag(settings.get("latitude"), settings.get("longitude"))
        self.influx_config = influx_config
        self._rescore_tried = set()
        self.devices = list(devices)
        self.zone = zone or timezone.utc
        self.status_path = status_path
        self._client_factory = client_factory
        self._weather_factory = weather_factory
        self.publisher = publisher
        self._clock = clock
        self._stop = threading.Event()
        self._thread = None
        self._store = None
        self._weather = None
        self.pv_model = None
        self.load_model = None
        self.errors = scenarios.ErrorModel()
        self.quarter_weather = []
        self.hourly_weather = []
        self.snapshot = None
        self.state = STATE_STARTING
        self.problems = {}
        self._due = {}
        self._failures = defaultdict(int)
        self._backfill_done = False
        self._backfill_queue = None
        self._backfill_tried = {}
        self._backfill_known = {}
        self._daylight = {}
        self._fitted_day = None
        self._stored_read = False
        self._refit = False
        self._backfill_fetched = False
        self._temperature_tried = {}
        self._temperature_fetched = False
        self._load_day = None
        self._captured = set()
        self._scored_day = None
        self._history_queue = None
        self._history_day = None
        self._history_empty = set()
        self._history_tried = {}
        self._history_weather_until = 0
        self._weather_changed = False
        self._written = None
        self.weather_at = None

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="forecast", daemon=True)
        self._thread.start()
        log_event(logging.INFO, "forecast_started", devices=len(self.devices))

    def stop(self, timeout=2.0):
        """Stop the thread; one still inside a tick after ``timeout`` stays ``alive`` and closes its publisher when it ends."""

        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            if thread.is_alive():
                return
            self._thread = None
        self._close_publisher()

    def alive(self):
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _close_publisher(self):
        if self.publisher is not None:
            self.publisher.close()

    def _run(self):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        except (AttributeError, OSError):
            pass
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                    self._solved("forecast_failed")
                except Exception as exc:
                    self._problem("forecast_failed", type(exc).__name__, _error_detail(exc))
                self._stop.wait(TICK_SECONDS)
        finally:
            self._close_publisher()

    def _problem(self, event, reason, detail=""):
        first = self.problems.get(event) != reason
        self.problems[event] = reason
        if first:
            log_event(logging.WARNING, event, reason=reason, detail=detail)

    def _solved(self, event):
        self.problems.pop(event, None)

    def _is_due(self, key, now):
        return now >= self._due.get(key, 0)

    def _retry(self, key, now):
        self._failures[key] += 1
        delay = RETRY_SECONDS[min(len(RETRY_SECONDS) - 1, self._failures[key] - 1)]
        self._due[key] = now + delay

    def _done(self, key, now, interval):
        self._failures.pop(key, None)
        self._solved(f"forecast_{key}_error")
        self._due[key] = now + interval

    def _store_or_none(self):
        if self._store is None:
            client = self._build_client()
            if client is not None:
                self._store = ForecastStore(client, self.influx_config)
        return self._store

    def _build_client(self):
        if not self.influx_config.get("enabled"):
            return None
        if self._client_factory is not None:
            return self._client_factory()
        from ems.history.influx_client import HistoryInfluxClient
        from ems.influx_setup import runtime_influx_token, runtime_influx_url

        url = runtime_influx_url(self.influx_config)
        token = runtime_influx_token(self.influx_config)
        if not url or not token:
            return None
        return HistoryInfluxClient(url, self.influx_config["org"], token)

    def _weather_client(self):
        if self._weather is None:
            factory = self._weather_factory or (
                lambda: OpenMeteoClient(
                    self.settings["latitude"],
                    self.settings["longitude"],
                    api_key=self.settings.get("apikey", ""),
                    country=place_country(self.settings.get("place_name")),
                )
            )
            self._weather = factory()
        return self._weather

    def tick(self):
        now = int(self._clock())
        if self.place is None:
            self._set_state(STATE_LOCATION_MISSING, now)
            return
        store = self._store_or_none()
        if store is None:
            self._set_state(STATE_INFLUX_UNAVAILABLE, now)
            return
        self._guarded("weather", self._fetch_forecast, store, now)
        self._guarded("actual", self._fetch_actuals, store, now)
        self._guarded("backfill", self._backfill, store, now)
        self._guarded("temperature", self._backfill_temperature, store, now)
        self._fit(store, now)
        self._guarded("score", self._score, store, now)
        self._guarded("rescore", self._rescore, store, now)
        self._guarded("history", self._history, store, now)
        built = bool(self._guarded("snapshot", self._forecast, store, now))
        if self.publisher is not None and self.snapshot is not None:
            self.publisher.publish(self.snapshot, now, changed=built)
        self._write_status(now, force=built)

    def _guarded(self, key, job, store, now):
        """``job(store, now)``, or ``None`` when it raised: logged once, and the job asked again after a pause."""

        try:
            result = job(store, now)
        except Exception as exc:
            self._problem(f"forecast_{key}_error", type(exc).__name__, _error_detail(exc))
            self._retry(key, now)
            return None
        return result

    def _set_state(self, state, now):
        changed = state != self.state
        self.state = state
        if changed:
            self._write_status(now, force=True)

    def _fetch_forecast(self, store, now):
        if not self._is_due("weather", now):
            return
        try:
            client = self._weather_client()
            quarter = client.forecast_quarter_hours(past_days=1, forecast_days=2)
            hourly = client.forecast_hours(past_days=1, forecast_days=assemble.DAYS)
        except WeatherError as exc:
            self._problem("forecast_weather_failed", exc.reason)
            self._retry("weather", now)
            return
        self.quarter_weather = quarter
        self.hourly_weather = hourly
        self.weather_at = now
        self._weather_changed = True
        self._solved("forecast_weather_failed")
        store.write_weather("weather_forecast", quarter, {"series": "fine", "place": self.place})
        store.write_weather("weather_forecast", hourly, {"series": "hourly", "place": self.place})
        models = ",".join(sorted({sample.model for sample in quarter + hourly if sample.model}))
        log_event(logging.INFO, "forecast_weather_fetched", quarter_hours=len(quarter), hours=len(hourly), models=models)
        self._done("weather", now, WEATHER_SECONDS)

    def _fetch_actuals(self, store, now):
        if not self._is_due("actual", now):
            return
        today = _local(now, timezone.utc).date()
        try:
            samples = self._weather_client().satellite(today - timedelta(days=2), today, model=RECENT_MODEL)
        except WeatherError as exc:
            self._problem("forecast_actuals_failed", exc.reason)
            self._retry("actual", now)
            return
        self._solved("forecast_actuals_failed")
        store.write_weather("weather_actual", samples, {"source": "msg", "place": self.place})
        self._done("actual", now, ACTUAL_SECONDS)

    def _backfill_temperature(self, store, now):
        """Fill the history's hourly air temperature from Open-Meteo's historical forecast, newest days first, at most ``TEMPERATURE_CHUNK_DAYS`` per tick.

        A UTC day counts as held with ``TEMPERATURE_DAY_HOURS`` hours; one that
        could not be had is asked again a day later. Once the history is full
        after a fetch and the model holds no bands yet, it is learned again, so
        they need not wait for the night; a later day waits for it.
        """

        if not self._is_due("temperature", now):
            return
        span = int(self.settings["history_days"]) * 86400
        first_day = _utc_day(now - span)
        last_day = _utc_day(now) - 86400
        held = store.temperature_days(first_day, last_day + 86400, self.place) if first_day <= last_day else {}
        missing = [
            day
            for day in range(last_day, first_day - 1, -86400)
            if held.get(day, 0) < TEMPERATURE_DAY_HOURS
            and now - self._temperature_tried.get(day, now - BACKFILL_RETRY_SECONDS) >= BACKFILL_RETRY_SECONDS
        ]
        if not missing:
            if self._temperature_fetched:
                self._temperature_fetched = False
                if self.pv_model is None or not self.pv_model.temperature:
                    self._refit = True
                log_event(logging.INFO, "forecast_temperature_history_done", since=first_day)
            self._done("temperature", now, TEMPERATURE_RECHECK_SECONDS)
            return
        first, last = _chunks(missing, TEMPERATURE_CHUNK_DAYS)[0]
        try:
            samples = self._weather_client().temperature_history(
                datetime.fromtimestamp(first, timezone.utc).date(), datetime.fromtimestamp(last, timezone.utc).date()
            )
        except WeatherError as exc:
            self._problem("forecast_temperature_failed", exc.reason)
            self._retry("temperature", now)
            return
        self._solved("forecast_temperature_failed")
        store.write_weather("weather_temperature", samples, {"source": TEMPERATURE_SOURCE, "place": self.place})
        self._temperature_tried.update((day, now) for day in range(first, last + 1, 86400))
        self._temperature_fetched = self._temperature_fetched or bool(samples)
        self._done("temperature", now, TEMPERATURE_PAUSE_SECONDS)

    def _backfill(self, store, now):
        if not self._is_due("backfill", now):
            return
        span = int(self.settings["history_days"]) * 86400
        oldest_data = store.oldest_half_hour(span)
        if oldest_data is None:
            self._done("backfill", now, BACKFILL_RECHECK_SECONDS)
            return
        first_day = _utc_day(max(now - span, oldest_data))
        if self._backfill_queue is None:
            last_day = _utc_day(now - SATELLITE_DELAY_DAYS * 86400)
            missing = []
            if first_day <= last_day:
                seconds = store.weather_daylight_seconds(first_day, last_day + 86400, self.place)
                missing = [
                    day
                    for day in range(last_day, first_day - 1, -86400)
                    if not self._covered(day, seconds.get(day, {}))
                    and now - self._backfill_tried.get(day, now - BACKFILL_RETRY_SECONDS) >= BACKFILL_RETRY_SECONDS
                ]
                self._backfill_known = {day: seconds.get(day, {}).get(HISTORY_SOURCE, 0) for day in missing}
            self._backfill_queue = _chunks(missing, BACKFILL_CHUNK_DAYS)
        if not self._backfill_queue:
            self._backfill_queue = None
            if not self._backfill_done:
                self._backfill_done = True
                self._refit = self._backfill_fetched
                log_event(logging.INFO, "forecast_backfill_done", since=first_day)
            self._done("backfill", now, BACKFILL_RECHECK_SECONDS)
            return
        first, last = self._backfill_queue[0]
        start_day = datetime.fromtimestamp(first, timezone.utc).date()
        stop_day = datetime.fromtimestamp(last, timezone.utc).date()
        try:
            samples = self._weather_client().satellite(start_day, stop_day, model=HISTORY_MODEL)
        except WeatherError as exc:
            self._problem("forecast_backfill_failed", exc.reason)
            self._retry("backfill", now)
            return
        self._solved("forecast_backfill_failed")
        store.write_weather("weather_actual", samples, {"source": HISTORY_SOURCE, "place": self.place})
        self._backfill_queue.pop(0)
        self._backfill_tried.update((day, now) for day in range(first, last + 1, 86400))
        fetched = defaultdict(int)
        for sample in samples:
            if (sample.ghi or 0.0) > 0.0:
                fetched[_utc_day(sample.start)] += int(sample.seconds)
        if any(seconds > self._backfill_known.get(day, 0) for day, seconds in fetched.items()):
            self._backfill_done = False
            self._backfill_fetched = True
        log_event(logging.INFO, "forecast_backfill", start=start_day.isoformat(), stop=stop_day.isoformat(), samples=len(samples))
        self._done("backfill", now, 0)

    def _covered(self, day, seconds):
        """Whether one source's irradiance above zero covers ``COVERED_DAYLIGHT_SHARE`` of the UTC day's daylight."""

        daylight = self._daylight.get(day)
        if daylight is None:
            latitude, longitude = self.settings["latitude"], self.settings["longitude"]
            daylight = sum(
                1800 for start in range(day, day + 86400, 1800) if sun.solar_position(start + 900, latitude, longitude).elevation > 0
            )
            self._daylight[day] = daylight
        seen = max(seconds.values(), default=0)
        return seen >= COVERED_DAYLIGHT_SHARE * daylight

    def _fit(self, store, now):
        local = _local(now, self.zone)
        today = local.date()
        if self.pv_model is None and not self._stored_read and self._is_due("fit", now):
            try:
                stored = store.read_model()
                self._stored_read = True
                self._failures.pop("fit", None)
                self._solved("forecast_fit_error")
            except Exception as exc:
                self._problem("forecast_fit_error", type(exc).__name__, _error_detail(exc))
                stored = None
            if stored is not None and now - (stored.fitted_at or 0) < STORED_MODEL_SECONDS and place_tag(stored.latitude, stored.longitude) == self.place:
                self.pv_model = stored
                self._fitted_day = _local(stored.fitted_at, self.zone).date()
        due = self.pv_model is None or self._refit or (self._fitted_day != today and local.hour >= FIT_LOCAL_HOUR)
        if due and self._is_due("fit", now) and self._guarded("fit", self._fit_pv, store, now):
            self._fitted_day = today
            self._refit = False
            self._done("fit", now, 600)
        if self.load_model is None or (self._load_day != today and local.hour >= FIT_LOCAL_HOUR):
            if self._is_due("load", now) and self._guarded("load", self._fit_load, store, now):
                self._load_day = today
                self._done("load", now, 600)

    def _fit_pv(self, store, now):
        start = now - int(self.settings["history_days"]) * 86400
        configured = {device.name for device in self.devices}
        slots = []
        samples = []
        hours = []
        cursor = start
        while cursor < now:
            stop = min(now, cursor + FIT_CHUNK_DAYS * 86400)
            slots.extend(slot for slot in store.device_slots(cursor, stop) if slot.device in configured)
            samples.extend(store.weather("weather_actual", cursor, stop, {"place": self.place}))
            hours.extend(store.weather("weather_temperature", cursor, stop, {"place": self.place}))
            cursor = stop
        irradiance = half_hour_irradiance(samples)
        kwp = {device.name: device.pv_kwp for device in self.devices if device.pv_kwp > 0}
        model = pv_model.fit(
            slots, irradiance, latitude=self.settings["latitude"], longitude=self.settings["longitude"], now=now, kwp=kwp,
            temperatures=half_hour_temperature(hours),
        )
        store.write_model(model)
        self.pv_model = model
        excluded = sum(len(days) for days in model.excluded_days.values())
        log_event(logging.INFO, "forecast_model_fitted", samples=model.samples, devices=len(model.devices()), excluded_days=excluded)
        return True

    def _fit_load(self, store, now):
        samples = store.house_load(now - load_model.WINDOW_DAYS * 86400, now)
        temperatures = None
        try:
            hours = self._weather_client().forecast_hours(past_days=LOAD_TEMPERATURE_DAYS, forecast_days=0)
            daily = defaultdict(list)
            for sample in hours:
                if sample.temperature is not None:
                    daily[_local(sample.start + 1800, self.zone).date()].append(sample.temperature)
            temperatures = {day: sum(values) / len(values) for day, values in daily.items() if len(values) >= 20}
        except WeatherError as exc:
            self._problem("forecast_weather_failed", exc.reason)
        self.load_model = load_model.fit(samples, zone=self.zone, now=now, daily_temperatures=temperatures)
        history = {}
        for issued in (ISSUED_DAYAHEAD, ISSUED_INTRADAY):
            try:
                history[issued] = store.accuracy(ERROR_HISTORY_DAYS * 86400, self.place, issued=issued)
            except Exception:
                history[issued] = []
        self.errors = scenarios.ErrorModel.from_history(
            history[ISSUED_DAYAHEAD], load_spread=self.load_model.relative_spread, intraday=history[ISSUED_INTRADAY]
        )
        log_event(
            logging.INFO,
            "forecast_load_fitted",
            days=self.load_model.days,
            follows_temperature=self.load_model.follows_temperature,
        )
        return True

    def _history(self, store, now):
        """Fill the past year's held-back PV, grid energy and efficiency sums, ``HISTORY_CHUNK_DAYS`` per tick.

        Once a night, started within ``HISTORY_LOCAL_HOURS`` once the models
        and the learning's history are in: every local day not yet held and
        the last ``HISTORY_REDO_DAYS`` again; the days without readings are
        modelled at the end, every night anew, as the models change. A day on
        which a device charged its battery while the model knew no charge
        ceiling for it yet (a model stored by an older release, or too few
        charges to learn one) is held as ``provisional`` and read again the
        next night. A chunk holds consecutive days only.
        """

        if self.pv_model is None or not self._backfill_done:
            return False
        local = _local(now, self.zone)
        if self._history_queue is None:
            if self._history_day == local.date() or not HISTORY_LOCAL_HOURS[0] <= local.hour < HISTORY_LOCAL_HOURS[1]:
                return False
            if not self._is_due("history", now):
                return False
            first = _midnight(now, self.zone, -HISTORY_DAYS)
            stop = _midnight(now, self.zone)
            held = store.history_days(first, stop)
            redo_from = _midnight(now, self.zone, -HISTORY_REDO_DAYS)
            days = []
            day = first
            while day < stop:
                days.append(day)
                day = _midnight(day, self.zone, 1)
            todo = [day for day in days if held.get(day) not in ("measured", "empty") or day >= redo_from]
            span = int(self.settings["history_days"]) * 86400
            oldest = store.oldest_half_hour(span)
            self._history_weather_until = _utc_day(max(now - span, oldest)) if oldest is not None else _utc_day(now)
            self._history_empty = {day for day, kind in held.items() if kind == "empty" and day < redo_from}
            self._history_queue = self._runs(todo)
        if self._history_queue:
            self._history_chunk(store, self._history_queue.pop(0))
            self._done("history", now, 0)
            return True
        modelled = self._model_empty_days(store)
        self._history_queue = None
        self._history_day = local.date()
        self._done("history", now, 3600)
        log_event(logging.INFO, "forecast_history_done", empty_days=len(self._history_empty), modelled_half_hours=modelled)
        return True

    def _runs(self, days):
        """Sorted local days cut into runs of consecutive days, at most ``HISTORY_CHUNK_DAYS`` each."""

        runs = []
        for day in sorted(days):
            if runs and day == _midnight(runs[-1][-1], self.zone, 1) and len(runs[-1]) < HISTORY_CHUNK_DAYS:
                runs[-1].append(day)
            else:
                runs.append([day])
        return runs

    def _history_chunk(self, store, days):
        start, stop = days[0], _midnight(days[-1], self.zone, 1)
        configured = {device.name for device in self.devices}
        slots = [slot for slot in store.device_slots(start, stop) if slot.device in configured]
        grid = unused.grid_by_half_hour(store.grid_samples(start, stop))
        irradiance = half_hour_irradiance(store.weather("weather_actual", start, stop, {"place": self.place}))
        unlearned = [day for day in days if _midnight(day, self.zone, 1) <= self._history_weather_until]
        if unlearned and self._lacks_daylight(irradiance, unlearned):
            if self._fetch_history_weather(store, unlearned[0], _midnight(unlearned[-1], self.zone, 1)):
                irradiance = half_hour_irradiance(store.weather("weather_actual", start, stop, {"place": self.place}))
        temperatures = half_hour_temperature(store.weather("weather_temperature", start, stop, {"place": self.place}))
        half_hours = unused.measured(slots, irradiance, self.pv_model, grid, temperatures=temperatures)
        store.write_flows(half_hours.values())
        windows = [window for window in store.efficiency_windows(start, stop) if window.device in configured]
        stats = efficiency.day_stats(windows, lambda epoch: str(_midnight(epoch, self.zone)))
        store.write_efficiency(stats.values(), int)
        ceilings = self.pv_model.charge_ceilings or {}
        uncertain = {_midnight(slot.start, self.zone) for slot in slots if (slot.pack_out or 0.0) > 0 and slot.device not in ceilings}
        kinds = {}
        for day in days:
            day_end = _midnight(day, self.zone, 1)
            if any(day <= start_of < day_end for start_of in half_hours):
                kinds[day] = "provisional" if day in uncertain else "measured"
            else:
                kinds[day] = "empty"
        empty = [day for day in days if kinds[day] == "empty"]
        store.mark_history_days(kinds)
        self._history_empty.update(empty)

    def _lacks_daylight(self, irradiance, days):
        """Whether the irradiance held covers less than ``COVERED_DAYLIGHT_SHARE`` of these local days' daylight half-hours."""

        latitude, longitude = self.settings["latitude"], self.settings["longitude"]
        daylight = 0
        seen = 0
        for day in days:
            for slot in range(day, _midnight(day, self.zone, 1), unused.SLOT_SECONDS):
                if sun.solar_position(slot + unused.SLOT_SECONDS / 2, latitude, longitude).elevation > 0:
                    daylight += 1
                    seen += slot in irradiance
        return seen < COVERED_DAYLIGHT_SHARE * daylight

    def _fetch_history_weather(self, store, start, stop):
        """The satellite's irradiance for days before the learning's history, asked at most once a day per day; whether any came."""

        now = int(self._clock())
        first, last = _utc_day(start), _utc_day(stop - 1)
        days = [day for day in range(first, last + 1, 86400) if now - self._history_tried.get(day, now - BACKFILL_RETRY_SECONDS) >= BACKFILL_RETRY_SECONDS]
        if not days:
            return False
        try:
            samples = self._weather_client().satellite(
                datetime.fromtimestamp(days[0], timezone.utc).date(), datetime.fromtimestamp(days[-1], timezone.utc).date(), model=HISTORY_MODEL
            )
        except WeatherError as exc:
            self._problem("forecast_history_weather_failed", exc.reason)
            return False
        self._solved("forecast_history_weather_failed")
        self._history_tried.update((day, now) for day in days)
        store.write_weather("weather_actual", samples, {"source": HISTORY_SOURCE, "place": self.place})
        return bool(samples)

    def _model_empty_days(self, store):
        """Model the days without readings from the PV and load models; the number of half-hours written."""

        if self.load_model is None or not self._history_empty:
            return 0
        batteries = self._batteries(store)
        devices = [device.name for device in self.devices]
        written = 0
        for chunk in self._runs(self._history_empty):
            start, stop = chunk[0], _midnight(chunk[-1], self.zone, 1)
            irradiance = half_hour_irradiance(store.weather("weather_actual", start, stop, {"place": self.place}))
            starts = [
                slot
                for day in chunk
                for slot in range(day, _midnight(day, self.zone, 1), unused.SLOT_SECONDS)
            ]
            temperatures = half_hour_temperature(store.weather("weather_temperature", start, stop, {"place": self.place}))
            half_hours = unused.modelled(
                starts, self.pv_model, irradiance, lambda slot: self.load_model.power(slot, unused.SLOT_SECONDS), batteries, devices, temperatures
            )
            written += store.write_flows(half_hours.values())
        return written

    def _batteries(self, store):
        states = store.latest_states()
        result = []
        for device in self.devices:
            state = states.get(device.name) or {}
            if device.battery_kwh <= 0 or state.get("soc") is None:
                continue
            result.append(
                battery_module.Battery(
                    name=device.name,
                    soc=state["soc"],
                    capacity_kwh=device.battery_kwh,
                    min_soc=state.get("min_soc") if state.get("min_soc") is not None else 10.0,
                    max_soc=state.get("max_soc") if state.get("max_soc") else 100.0,
                    charge_limit_w=device.charge_limit_w,
                    discharge_limit_w=device.discharge_limit_w,
                )
            )
        return result

    def _forecast(self, store, now):
        if self.pv_model is None or self.load_model is None or not self.hourly_weather:
            if self.state not in (STATE_LEARNING,):
                self._set_state(STATE_LEARNING, now)
            return False
        fresh_weather = self._weather_changed and not self._failures.get("snapshot")
        if not (fresh_weather or self._is_due("snapshot", now)):
            return False
        today_start = _midnight(now, self.zone)
        status = {
            "weather_at": self.weather_at,
            "model_fitted_at": self.pv_model.fitted_at,
            "model_samples": self.pv_model.samples,
            "backfill_done": self._backfill_done,
            "load_days": self.load_model.days,
            "load_follows_temperature": self.load_model.follows_temperature,
            "excluded_days": {device: sorted(days) for device, days in self.pv_model.excluded_days.items()},
        }
        inputs = assemble.Inputs(
            now=now,
            zone=self.zone,
            latitude=self.settings["latitude"],
            longitude=self.settings["longitude"],
            pv_model=self.pv_model,
            load_model=self.load_model,
            quarter_weather=self.quarter_weather,
            hourly_weather=self.hourly_weather,
            batteries=self._batteries(store),
            devices=[device.name for device in self.devices],
            settings=self.settings,
            errors=self.errors,
            today_actual=store.energy_since(today_start, now),
            status=status,
        )
        snapshot = assemble.build(inputs)
        self.snapshot = snapshot
        self._weather_changed = False
        store.write_snapshot(snapshot, ISSUED_LATEST)
        self._capture(store, snapshot, now)
        self._done("snapshot", now, SNAPSHOT_SECONDS)
        stale = self.weather_at is None or now - self.weather_at > 6 * 3600
        self.state = STATE_WEATHER_STALE if stale else STATE_OK
        log_event(logging.INFO, "forecast_snapshot", day_level=snapshot["now"]["level"], days=len(snapshot["days"]))
        return True

    def _capture(self, store, snapshot, now):
        local = _local(now, self.zone)
        today = local.date().isoformat()
        evening = datetime(local.year, local.month, local.day, DAYAHEAD_LOCAL_HOUR, tzinfo=self.zone).timestamp()
        morning = self._morning_forecast_at(local.date())
        if now >= evening and not self._captured_today(store, ISSUED_DAYAHEAD, now, evening, 1):
            dates = {day["date"] for day in snapshot["days"] if day["date"] > today}
            store.write_snapshot(_only_dates(snapshot, dates), ISSUED_DAYAHEAD, self.place)
            self._captured.add((ISSUED_DAYAHEAD, today))
        if now >= morning and not self._captured_today(store, ISSUED_INTRADAY, now, morning, 0):
            store.write_snapshot(_only_dates(snapshot, {today}), ISSUED_INTRADAY, self.place)
            self._captured.add((ISSUED_INTRADAY, today))

    def _morning_forecast_at(self, day):
        return scenarios.morning_forecast_at(day, self.zone, self.settings["latitude"], self.settings["longitude"])

    def _captured_today(self, store, issued, now, since, days):
        """Whether today's ``issued`` capture is written: in this run, or before a restart, as the stored day ``days`` ahead shows by an ``issued_at`` from ``since`` on, made for this place. Today's day starts at the quarter hour it was captured, so the whole local day is searched."""

        local = _local(now, self.zone)
        today = local.date().isoformat()
        if (issued, today) in self._captured:
            return True
        target = (local.date() + timedelta(days=days)).isoformat()
        stored = store.day_forecasts(_midnight(now, self.zone, days), _midnight(now, self.zone, days + 1), issued).get(target) or {}
        if (stored.get("issued_at") or 0) >= since and stored.get("place") == self.place:
            self._captured.add((issued, today))
            return True
        return False

    def _score(self, store, now):
        local = _local(now, self.zone)
        today = local.date()
        if self._scored_day == today or self._fitted_day != today or local.hour < ACCURACY_LOCAL_HOUR or not self._is_due("score", now):
            return
        start = _midnight(now, self.zone, -1)
        stop = _midnight(now, self.zone)
        self._score_day(store, start, stop, (today - timedelta(days=1)).isoformat())
        self._scored_day = today
        self._done("score", now, 3600)

    def _score_day(self, store, start, stop, date, excluded=None):
        """Score one local day: both kept forecasts' energy and their hourly curve against the readings.

        ``excluded`` keeps the left-out mark a day was scored with; without
        it the day is judged by the model that runs now.
        """

        actual = store.energy_since(start, stop)
        hours = store.hourly_energy(start, stop)
        if excluded is None:
            noon = start + 43200
            utc_day = noon - noon % 86400
            excluded = any(utc_day in days for days in (self.pv_model.excluded_days.values() if self.pv_model else []))
        kept = {}
        for issued in (ISSUED_DAYAHEAD, ISSUED_INTRADAY):
            forecasts = store.day_forecasts(start, stop, issued)
            day = forecasts.get(date)
            if not day:
                continue
            kept[issued] = day
            curve = store.issued_curve(start, stop, issued)
            late = self._late_capture(date, day.get("issued_at")) if issued == ISSUED_INTRADAY else None
            if day.get("pv_kwh_p50") is not None and actual.get("pv_kwh") is not None:
                store.write_accuracy(
                    date, start, issued, day.get("sky"), day["pv_kwh_p50"], actual["pv_kwh"], kind="pv",
                    excluded=excluded, place=day.get("place"), hourly=hourly_deviation(curve, hours, "pv_w", "pv"),
                    late_capture=late, learned=learned_share(curve, self.settings["latitude"], self.settings["longitude"]),
                )
            if day.get("load_kwh_p50") is not None and actual.get("load_kwh") is not None:
                store.write_accuracy(
                    date, start, issued, day.get("sky"), day["load_kwh_p50"], actual["load_kwh"], kind="load",
                    place=day.get("place"), hourly=hourly_deviation(curve, hours, "load_w", "load"), late_capture=late,
                )
        self._score_live(store, start, stop, date, actual, hours, excluded, kept)

    def _score_live(self, store, start, stop, date, actual, hours, excluded, kept):
        """Score the live forecast of one day as the two kept ones are: each quarter hour as the forecast last had it before the quarter hour ended.

        Every run writes the curve from the quarter hour it runs in, so a
        past quarter hour holds what the last run before its end said. The
        day is the sum of its steps, in the steps the curve was written in,
        scored only when the curve holds every one of them; its sky and place
        are the kept forecasts'. A day it cannot score is marked so, and the
        rescoring leaves it.
        """

        curve = store.issued_curve(start, stop, ISSUED_LATEST)
        held = sorted(curve)
        gaps = [later - earlier for earlier, later in zip(held, held[1:])]
        step = min(gaps) if gaps else CURVE_STEP_SECONDS
        reference = kept.get(ISSUED_DAYAHEAD) or kept.get(ISSUED_INTRADAY)
        if reference is None:
            reference = store.day_forecasts(start, stop, ISSUED_LATEST).get(date) or {}
        place = reference.get("place") or self.place
        for kind, series in (("pv", "pv_w"), ("load", "load_w")):
            values = [(curve.get(at) or {}).get(series) for at in range(start, stop, step)]
            measured = actual.get(f"{kind}_kwh")
            if not values or any(value is None for value in values) or measured is None:
                store.write_unscored(date, start, ISSUED_LATEST, kind=kind, place=place)
                continue
            forecast_kwh = round(sum(values) * step / HOUR_SECONDS / 1000.0, 4)
            store.write_accuracy(
                date, start, ISSUED_LATEST, reference.get("sky"), forecast_kwh, measured, kind=kind,
                excluded=excluded if kind == "pv" else False, place=place, hourly=hourly_deviation(curve, hours, series, kind),
                learned=learned_share(curve, self.settings["latitude"], self.settings["longitude"]) if kind == "pv" else None,
            )

    def _late_capture(self, date, issued_at):
        """Whether the morning forecast for ``date`` was kept more than ``LATE_CAPTURE_HOURS`` after the time it is kept from, ``None`` when its time is not known.

        Its figure for the day holds what was measured before it was kept,
        so the later it was kept, the smaller its error looks.
        """

        if not issued_at:
            return None
        since = self._morning_forecast_at(datetime.strptime(date, "%Y-%m-%d").date())
        return issued_at > since + LATE_CAPTURE_HOURS * HOUR_SECONDS

    def _rescore(self, store, now):
        """Score again the days scored before their hours or their live forecast were, ``RESCORE_CHUNK_DAYS`` per tick, after the night's scoring."""

        today = _local(now, self.zone).date()
        if self._scored_day != today or not self._is_due("rescore", now):
            return
        reach = self._rescore_reach()
        pending = store.accuracy_days_without_hours(reach * 86400) if reach else {}
        if reach:
            for date, left_out in store.accuracy_days_without_issued(reach * 86400, ISSUED_LATEST).items():
                pending.setdefault(date, left_out)
        dates = [date for date in sorted(pending) if date < today.isoformat() and date not in self._rescore_tried]
        for date in dates[-RESCORE_CHUNK_DAYS:]:
            day = datetime.strptime(date, "%Y-%m-%d").date()
            start = int(datetime(day.year, day.month, day.day, tzinfo=self.zone).timestamp())
            stop = int((datetime(day.year, day.month, day.day, tzinfo=self.zone) + timedelta(days=1)).timestamp())
            self._score_day(store, start, stop, date, excluded=pending[date])
            self._rescore_tried.add(date)
        self._done("rescore", now, 600 if len(dates) > RESCORE_CHUNK_DAYS else 86400)

    def _rescore_reach(self):
        """How many days back the hours are scored again: ``RESCORE_DAYS``, and not past the minute bucket's retention."""

        retention = ((self.influx_config or {}).get("retention") or {}).get("one_minute_days")
        if isinstance(retention, (int, float)) and not isinstance(retention, bool) and retention > 0:
            return max(0, min(RESCORE_DAYS, int(retention) - RESCORE_MARGIN_DAYS))
        return RESCORE_DAYS

    def status(self, now=None):
        return {
            "schema_version": STATUS_SCHEMA_VERSION,
            "state": self.state,
            "updated_at": int(now if now is not None else self._clock()),
            "problems": dict(self.problems),
            "backfill_done": self._backfill_done,
            "publish": self.publisher.status() if self.publisher is not None else None,
            "snapshot": self.snapshot,
        }

    def _write_status(self, now, force=False):
        publishing = self.publisher.status() if self.publisher is not None else {}
        marker = (self.state, tuple(sorted(self.problems.items())), id(self.snapshot), publishing.get("error"), publishing.get("connected"))
        if not force and marker == self._written:
            return
        try:
            atomic_write_bytes(self.status_path, json.dumps(self.status(now), separators=(",", ":")).encode("utf-8"))
            self._written = marker
            self._solved("forecast_status_unwritten")
        except OSError as exc:
            self._problem("forecast_status_unwritten", type(exc).__name__)


def learned_share(curve, latitude, longitude):
    """The share of a day's daylight steps the model made from its own learned bins.

    A daylight step is one the forecast marks: the sun at
    ``pv_model.MIN_ELEVATION_DEG`` or higher in its middle. ``None`` without
    daylight, and for a curve with a daylight step that makes PV but has no
    mark: one kept before steps were marked so, or the day the marks began,
    which its later hours alone would judge. A step in the dawn below that
    elevation may make PV without a mark.
    """

    steps = sorted(curve)
    gaps = [later - earlier for earlier, later in zip(steps, steps[1:])]
    step = min(gaps) if gaps else CURVE_STEP_SECONDS
    for at in steps:
        values = curve[at]
        if (values.get("pv_w") or 0) > 0 and values.get("pv_learned") is None:
            if sun.solar_position(at + step / 2, latitude, longitude).elevation >= pv_model.MIN_ELEVATION_DEG:
                return None
    values = [curve[at]["pv_learned"] for at in steps if curve[at].get("pv_learned") is not None]
    return round(sum(values) / len(values), 3) if values else None


def hourly_deviation(curve, hours, series, kind):
    """``(deviation_kwh, actual_kwh)`` of one day: the sum of each hour's distance between the curve and the readings, and what came in those hours.

    Only the hours the curve covers in full and the readings hold count; a
    day with none gives ``(0.0, 0.0)``, so it is not scored again.
    """

    steps = sorted(start for start, values in curve.items() if values.get(series) is not None)
    gaps = [later - earlier for earlier, later in zip(steps, steps[1:])]
    step = min(gaps) if gaps else CURVE_STEP_SECONDS
    forecast = defaultdict(float)
    covered = defaultdict(int)
    for start in steps:
        hour = start - start % HOUR_SECONDS
        forecast[hour] += curve[start][series] * step / HOUR_SECONDS / 1000.0
        covered[hour] += step
    compared = [hour for hour in forecast if covered[hour] >= HOUR_SECONDS and (hours.get(hour) or {}).get(kind) is not None]
    deviation = sum(abs(forecast[hour] - hours[hour][kind]) for hour in compared)
    actual = sum(hours[hour][kind] for hour in compared)
    return round(deviation, 4), round(actual, 4)


def _only_dates(snapshot, dates):
    days = [day for day in snapshot["days"] if day["date"] in dates]
    if not days:
        return {**snapshot, "days": [], "curve": {}}
    start = min(day["start"] for day in days)
    end = max(day["end"] for day in days)
    curve = dict(snapshot.get("curve") or {})
    times = curve.get("times") or []
    keep = [index for index, value in enumerate(times) if start <= value < end]
    trimmed = {"times": [times[index] for index in keep]}
    for series in ("pv_w", "load_w", "soc"):
        values = curve.get(series)
        if values:
            trimmed[series] = {key: [values[key][index] for index in keep] for key in values}
    learned = curve.get("pv_learned")
    if learned:
        trimmed["pv_learned"] = [learned[index] for index in keep]
    return {**snapshot, "days": days, "curve": trimmed}

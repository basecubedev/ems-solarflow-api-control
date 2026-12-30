# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast's background work: what each tick fetches, learns, writes and keeps.

A fake store holds the half-hours and takes the writes, a fake weather
service answers from synthetic clear skies, and the clock is set by hand, so
every tick is one deterministic step. The worker reads nothing but the store
and the configuration, and never raises out of its thread.
"""

import calendar
import dataclasses
import json
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from ems.config import normalize_forecast_config
from ems.forecast import efficiency, load_model, pv_model, scenarios, store as store_module, sun, worker
from ems.forecast.weather import Sample, WeatherError, place_tag

pytestmark = pytest.mark.unit

BERLIN = ZoneInfo("Europe/Berlin")
LAT, LON = 52.5, 13.4
PLACE = place_tag(LAT, LON)
DAY = 86400


def _utc(*parts):
    return calendar.timegm((*parts, 0, 0)[:6])


def _clear(start, seconds):
    position = sun.solar_position(start + seconds / 2, LAT, LON)
    return sun.clear_sky_ghi(position.elevation)


class FakeWeather:
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []
        self.requests = []

    def _check(self, name):
        self.calls.append(name)
        if self.fail and name in self.fail:
            raise WeatherError("weather_unreachable")

    def forecast_quarter_hours(self, past_days=1, forecast_days=2):
        self._check("quarter")
        start = self.now - self.now % 86400 - past_days * 86400
        return [Sample(start=t, seconds=900, ghi=_clear(t, 900)) for t in range(start, start + (past_days + forecast_days) * 86400, 900)]

    def forecast_hours(self, past_days=1, forecast_days=7):
        self._check(f"hours:{past_days}")
        start = self.now - self.now % 86400 - past_days * 86400
        return [
            Sample(start=t, seconds=3600, ghi=_clear(t, 3600), temperature=12.0, cloud_cover=5.0)
            for t in range(start, start + (past_days + forecast_days) * 86400, 3600)
        ]

    def satellite(self, start_day, end_day, model):
        self._check(f"satellite:{model}")
        self.requests.append((model, start_day, end_day))
        start = calendar.timegm(start_day.timetuple())
        stop = calendar.timegm(end_day.timetuple()) + 86400
        return [Sample(start=t, seconds=1800, ghi=_clear(t, 1800)) for t in range(start, stop, 1800)]


    def temperature_history(self, start_day, end_day):
        self._check("temperature")
        self.requests.append(("temperature", start_day, end_day))
        start = calendar.timegm(start_day.timetuple())
        stop = calendar.timegm(end_day.timetuple()) + 86400
        return [Sample(start=t, seconds=3600, temperature=self.air(t)) for t in range(start, stop, 3600)]

    def air(self, start):
        return 15.0


class FakeStore:
    """In-memory stand-in for ``ForecastStore`` over a month of an east-facing device."""

    def __init__(self, now, days=30):
        self.now = now
        self.slots = []
        self.load = []
        start = now - now % DAY - days * DAY
        for t in range(start, now - now % 1800, 1800):
            ghi = _clear(t, 1800)
            if ghi > 1:
                self.slots.append(pv_model.DeviceSlot(start=t, device="east", solar={pv_model.TOTAL: 0.9 * ghi}, soc=50.0, max_soc=100.0, available=1.0))
            self.load.append((t, 350.0))
        self.weather_written = {}
        self.models = []
        self.snapshots = []
        self.accuracy_written = []
        self.accuracy_places = []
        self.accuracy_hourly = {}
        self.accuracy_late = {}
        self.accuracy_learned = {}
        self.accuracy_sky = {}
        self.curves = {}
        self.hours = {}
        self.unscored_hours = {}
        self.unscored_asked = []
        self.unscored_live = {}
        self.unscored_written = []
        self.live_held = set()
        self.accuracy_asked = []
        self.weather_read = []
        self.days = {}
        self.day_starts = {}
        self.grid = []
        self.windows = []
        self.flows_written = {}
        self.efficiency_written = []
        self.history_marks = {}
        self.history_reads = []

    def grid_samples(self, start, stop):
        return [item for item in self.grid if start <= item[0] < stop]

    def efficiency_windows(self, start, stop):
        return [window for window in self.windows if start <= window.start < stop]

    def write_flows(self, half_hours):
        half_hours = list(half_hours)
        for half_hour in half_hours:
            self.flows_written[(half_hour.start, half_hour.modelled)] = half_hour
        return len(half_hours)

    def flows(self, start, stop):
        held = {}
        for (begin, modelled), half_hour in sorted(self.flows_written.items(), key=lambda item: item[0][1]):
            if start <= begin < stop and begin not in held:
                held[begin] = half_hour
        return [held[key] for key in sorted(held)]

    def write_efficiency(self, stats, day_start):
        stats = list(stats)
        self.efficiency_written.extend((day_start(item.day), item) for item in stats)
        return len(stats)

    def history_days(self, start, stop):
        self.history_reads.append((start, stop))
        return {day: kind for day, kind in self.history_marks.items() if start <= day < stop}

    def mark_history_days(self, kinds):
        self.history_marks.update(kinds)
        return len(kinds)

    def oldest_half_hour(self, seconds_back):
        return self.slots[0].start if self.slots else None

    def weather_daylight_seconds(self, start, stop, place):
        if start >= stop:
            raise ValueError("cannot query an empty range")
        days = {}
        for (name, tags), samples in self.weather_written.items():
            if dict(tags).get("place") != place:
                continue
            source = dict(tags).get("source", "")
            for sample in samples:
                if name == "weather_actual" and start <= sample.start < stop and (sample.ghi or 0) > 0:
                    seconds = days.setdefault(sample.start - sample.start % DAY, {})
                    seconds[source] = seconds.get(source, 0) + sample.seconds
        return days

    def temperature_days(self, start, stop, place):
        days = {}
        for (name, tags), samples in self.weather_written.items():
            if name != "weather_temperature" or dict(tags).get("place") != place:
                continue
            for sample in samples:
                if start <= sample.start < stop and sample.temperature is not None:
                    days[sample.start - sample.start % DAY] = days.get(sample.start - sample.start % DAY, 0) + 1
        return days

    def device_slots(self, start, stop):
        return [slot for slot in self.slots if start <= slot.start < stop]

    def house_load(self, start, stop):
        return [item for item in self.load if start <= item[0] < stop]

    def write_weather(self, measurement, samples, tags=None):
        series = self.weather_written.setdefault((measurement, tuple(sorted((tags or {}).items()))), [])
        written = {sample.start for sample in samples}
        series[:] = [sample for sample in series if sample.start not in written] + list(samples)
        return len(samples)

    def weather(self, measurement, start, stop, tags=None):
        self.weather_read.append((measurement, dict(tags or {})))
        return [
            sample
            for (name, held), samples in self.weather_written.items()
            if name == measurement and (tags or {}).items() <= dict(held).items()
            for sample in samples
            if start <= sample.start < stop
        ]

    def write_model(self, model):
        self.models.append(model)

    def read_model(self, seconds_back=0):
        return getattr(self, "stored_model", None)

    def latest_states(self, seconds_back=900):
        return {"east": {"soc": 40.0, "min_soc": 10.0, "max_soc": 100.0}}

    def energy_since(self, start, stop):
        return {"pv_kwh": 1.0, "load_kwh": 2.0}

    def write_snapshot(self, snapshot, issued, place=None):
        self.snapshots.append((issued, snapshot))
        curve = snapshot.get("curve") or {}
        for index, start in enumerate(curve.get("times") or []):
            self.curves.setdefault(issued, {})[start] = {
                "pv_w": ((curve.get("pv_w") or {}).get("p50") or [None] * (index + 1))[index],
                "load_w": ((curve.get("load_w") or {}).get("p50") or [None] * (index + 1))[index],
                "pv_learned": (curve.get("pv_learned") or [None] * (index + 1))[index],
            }
        for day in snapshot["days"]:
            self.days.setdefault(issued, {})[day["date"]] = {
                "pv_kwh_p50": day["pv_kwh"]["p50"],
                "load_kwh_p50": (day.get("load_kwh") or {}).get("p50"),
                "sky": day["sky"],
                "issued_at": snapshot.get("issued_at"),
                **({"place": place} if place else {}),
            }
            self.day_starts[(issued, day["date"])] = day.get("start")

    def day_forecasts(self, start, stop, issued):
        return {
            date: fields
            for date, fields in self.days.get(issued, {}).items()
            if self.day_starts.get((issued, date)) is None or start <= self.day_starts[(issued, date)] < stop
        }

    def write_accuracy(self, date, start, issued, sky, forecast_kwh, actual_kwh, kind="pv", excluded=False, place=None, hourly=None, late_capture=None, learned=None):
        self.accuracy_written.append((date, issued, kind, forecast_kwh, actual_kwh, excluded))
        self.accuracy_learned[(date, issued, kind)] = learned
        self.accuracy_places.append(place)
        self.accuracy_hourly[(date, issued, kind)] = hourly
        self.accuracy_late[(date, issued, kind)] = late_capture
        self.accuracy_sky[(date, issued, kind)] = sky
        if issued == "latest":
            self.live_held.add(date)

    def write_unscored(self, date, start, issued, kind="pv", place=None):
        self.unscored_written.append((date, issued, kind))
        if issued == "latest":
            self.live_held.add(date)

    def issued_curve(self, start, stop, issued):
        return {at: values for at, values in self.curves.get(issued, {}).items() if start <= at < stop}

    def hourly_energy(self, start, stop):
        return {at: values for at, values in self.hours.items() if start <= at < stop}

    def accuracy_days_without_hours(self, seconds_back):
        self.unscored_asked.append(seconds_back)
        return dict(self.unscored_hours)

    def accuracy_days_without_issued(self, seconds_back, issued):
        return {date: left_out for date, left_out in self.unscored_live.items() if date not in self.live_held} if issued == "latest" else {}

    def accuracy(self, seconds_back, place, kind="pv", issued="dayahead"):
        self.accuracy_asked.append(place)
        return []


def _worker(tmp_path, now, *, settings=None, store=None, weather=None, publisher=None, zone=BERLIN):
    clock = {"now": now}
    fake_store = store or FakeStore(now)
    fake_weather = weather or FakeWeather()
    fake_weather.now = now
    config = normalize_forecast_config({"enabled": True, "latitude": LAT, "longitude": LON, "history_days": 30, **(settings or {})})
    devices = [worker.ForecastDevice(name="east", battery_kwh=2.0, pv_kwp=1.0)]
    instance = worker.ForecastWorker(
        config,
        {"bucket_prefix": "ems", "org": "ems"},
        devices,
        zone,
        tmp_path / "forecast-status.json",
        client_factory=lambda: object(),
        weather_factory=lambda: fake_weather,
        publisher=publisher,
        clock=lambda: clock["now"],
    )
    instance._store = fake_store
    return instance, clock, fake_store, fake_weather


def _status(tmp_path):
    return json.loads((tmp_path / "forecast-status.json").read_text(encoding="utf-8"))


def test_without_a_place_nothing_is_fetched_and_the_status_says_why(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, _store, weather = _worker(tmp_path, now, settings={"latitude": None})

    instance.tick()

    assert weather.calls == []
    assert _status(tmp_path)["state"] == worker.STATE_LOCATION_MISSING


def test_a_first_tick_fetches_learns_forecasts_and_writes_the_status(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, store, weather = _worker(tmp_path, now)

    instance.tick()

    assert "quarter" in weather.calls and "hours:1" in weather.calls
    assert f"satellite:{worker.RECENT_MODEL}" in weather.calls
    assert f"satellite:{worker.HISTORY_MODEL}" in weather.calls
    assert len(store.models) == 1
    status = _status(tmp_path)
    assert status["state"] == worker.STATE_OK
    assert status["snapshot"]["days"][0]["date"] == "2026-06-15"
    assert status["snapshot"]["days"][0]["pv_kwh_so_far"] == 1.0
    assert [issued for issued, _snapshot in store.snapshots] == ["latest", "intraday"]


def test_the_next_tick_within_the_hour_fetches_no_weather_and_forecasts_only_when_due(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)
    instance.tick()
    calls = len([call for call in weather.calls if call == "quarter"])
    snapshots = len(store.snapshots)

    clock["now"] = now + 60
    instance.tick()
    assert len([call for call in weather.calls if call == "quarter"]) == calls
    assert len(store.snapshots) == snapshots

    clock["now"] = now + worker.SNAPSHOT_SECONDS + 60
    instance.tick()
    assert len(store.snapshots) == snapshots + 1


def test_the_history_is_fetched_back_in_pieces_and_then_learned_again(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)

    for step in range(5):
        clock["now"] = now + step * 60
        instance.tick()

    newest = load_model._local(now - worker.SATELLITE_DELAY_DAYS * DAY, timezone.utc).date()
    oldest = load_model._local(store.slots[0].start, timezone.utc).date()
    requests = [(start, stop) for model, start, stop in weather.requests if model == worker.HISTORY_MODEL]
    assert requests == [(newest - timedelta(days=13), newest), (oldest, newest - timedelta(days=14))]
    assert oldest == newest - timedelta(days=27)
    assert instance._backfill_done
    assert len(store.models) == 1

    clock["now"] = now + 601
    instance.tick()
    assert len(store.models) == 2


def test_a_failing_weather_service_is_logged_once_and_retried_later(tmp_path, caplog):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now, weather=FakeWeather(fail={"quarter"}))

    with caplog.at_level(logging.WARNING):
        instance.tick()
        clock["now"] = now + 30
        instance.tick()

    assert caplog.text.count("event=forecast_weather_failed") == 1
    assert [call for call in weather.calls if call == "quarter"] == ["quarter"]
    assert store.snapshots == []
    assert _status(tmp_path)["state"] == worker.STATE_LEARNING
    assert _status(tmp_path)["problems"]["forecast_weather_failed"] == "weather_unreachable"

    weather.fail = None
    clock["now"] = now + worker.RETRY_SECONDS[0] + 1
    instance.tick()
    assert store.snapshots
    assert "forecast_weather_failed" not in _status(tmp_path)["problems"]


def test_the_forecast_for_the_next_days_is_kept_once_after_eight_in_the_evening(tmp_path):
    now = _utc(2026, 6, 15, 17, 30)
    instance, clock, store, _weather = _worker(tmp_path, now)

    instance.tick()
    assert [issued for issued, _snapshot in store.snapshots if issued == "dayahead"] == []

    clock["now"] = _utc(2026, 6, 15, 18, 5)
    instance.tick()
    clock["now"] = _utc(2026, 6, 15, 18, 5) + worker.SNAPSHOT_SECONDS + 60
    instance.tick()

    dayahead = [snapshot for issued, snapshot in store.snapshots if issued == "dayahead"]
    assert len(dayahead) == 1
    assert [day["date"] for day in dayahead[0]["days"]][0] == "2026-06-16"
    assert all(day["date"] > "2026-06-15" for day in dayahead[0]["days"])


def _stored_day(store, issued, date, start, issued_at, place=PLACE):
    store.days.setdefault(issued, {})[date] = {"pv_kwh_p50": 5.0, "load_kwh_p50": 8.0, "sky": "clear", "issued_at": issued_at, "place": place}
    store.day_starts[(issued, date)] = start


@pytest.mark.parametrize(("after", "late"), [(300, False), (2 * 3600, False), (2 * 3600 + 900, True), (10 * 3600, True)])
def test_a_morning_forecast_kept_more_than_two_hours_after_its_time_is_scored_as_kept_late(tmp_path, after, late):
    now = _utc(2026, 6, 15, 8, 0)
    kept_at = scenarios.morning_forecast_at(date(2026, 6, 14), BERLIN, LAT, LON) + after
    store = FakeStore(now)
    _stored_day(store, "intraday", "2026-06-14", kept_at, kept_at)
    _stored_day(store, "dayahead", "2026-06-14", _utc(2026, 6, 13, 22, 0), _utc(2026, 6, 13, 18, 5))
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.accuracy_late[("2026-06-14", "intraday", "pv")] is late
    assert store.accuracy_late[("2026-06-14", "intraday", "load")] is late
    assert store.accuracy_late[("2026-06-14", "dayahead", "pv")] is None


@pytest.mark.parametrize(
    ("now", "kept"),
    [
        (_utc(2026, 6, 15, 2, 5), False),
        (_utc(2026, 6, 15, 2, 15), True),
        (_utc(2026, 12, 15, 5, 30), False),
        (_utc(2026, 12, 15, 6, 45), True),
    ],
)
def test_the_morning_forecast_is_kept_from_half_an_hour_before_sunrise(tmp_path, now, kept):
    instance, _clock, store, _weather = _worker(tmp_path, now)

    instance.tick()

    assert [issued for issued, _snapshot in store.snapshots] == (["latest", "intraday"] if kept else ["latest"])


def test_a_morning_forecast_kept_before_six_survives_a_restart_before_six(tmp_path):
    store = FakeStore(_utc(2026, 6, 15, 2, 20))
    before, _clock, store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 2, 20), store=store)
    before.tick()

    after, _clock, store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 3, 30), store=store)
    after.tick()

    assert [issued for issued, _snapshot in store.snapshots] == ["latest", "intraday", "latest"]
    assert store.days["intraday"]["2026-06-15"]["issued_at"] == _utc(2026, 6, 15, 2, 20)


def test_an_evening_forecast_kept_after_a_morning_that_fell_on_the_day_before_is_not_taken_for_tonight_s(tmp_path):
    oslo = ZoneInfo("Europe/Oslo")
    kirkenes = {"latitude": 69.73, "longitude": 30.05}
    place = place_tag(kirkenes["latitude"], kirkenes["longitude"])
    morning = scenarios.morning_forecast_at(date(2026, 5, 17), oslo, kirkenes["latitude"], kirkenes["longitude"])
    assert datetime.fromtimestamp(morning, tz=oslo).date() == date(2026, 5, 16)
    now = _utc(2026, 5, 17, 18, 5)
    store = FakeStore(now)
    _stored_day(store, "dayahead", "2026-05-18", _utc(2026, 5, 17, 22, 0), morning + 420, place=place)
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store, settings=kirkenes, zone=oslo)

    instance.tick()

    assert "dayahead" in [issued for issued, _snapshot in store.snapshots]


def test_a_morning_forecast_without_its_time_is_not_judged_late(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    _stored_day(store, "intraday", "2026-06-14", _utc(2026, 6, 14, 4, 15), None)
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.accuracy_late[("2026-06-14", "intraday", "pv")] is None


def test_the_ranges_leave_out_morning_forecasts_kept_late_and_the_score_says_so():
    client = _Client(
        ",result,table,_time,sky,forecast_kwh,actual_kwh,excluded,late_capture\n"
        ",_result,0,2026-06-13T22:00:00Z,clear,4.0,5.0,false,false\n"
        ",_result,0,2026-06-14T22:00:00Z,clear,6.0,6.1,false,true\n"
        ",_result,0,2026-06-15T22:00:00Z,mixed,3.0,2.0,false,\n"
    )
    store = store_module.ForecastStore(client, {"bucket_prefix": "ems"})

    rows = store.accuracy(60 * 86400, PLACE, issued="intraday")
    store.write_accuracy("2026-06-14", _utc(2026, 6, 14, 13, 0), "intraday", "clear", 6.0, 6.1, place=PLACE, late_capture=True)
    store.write_accuracy("2026-06-14", _utc(2026, 6, 13, 22, 0), "dayahead", "clear", 4.0, 5.0, place=PLACE)

    assert rows == [("clear", 4.0, 5.0), ("mixed", 3.0, 2.0)]
    assert "late_capture=true" in client.writes[0][1][0]
    assert "late_capture" not in client.writes[1][1][0]


def test_this_mornings_forecast_kept_before_a_restart_is_not_replaced_after_it(tmp_path):
    store = FakeStore(_utc(2026, 6, 15, 4, 20))
    before, _clock, store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 4, 20), store=store)
    before.tick()
    kept = store.days["intraday"]["2026-06-15"]["issued_at"]
    assert store.day_starts[("intraday", "2026-06-15")] == _utc(2026, 6, 15, 4, 15)

    after, _clock, store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 12, 30), store=store)
    after.tick()

    assert [issued for issued, _snapshot in store.snapshots] == ["latest", "intraday", "latest"]
    assert store.days["intraday"]["2026-06-15"]["issued_at"] == kept == _utc(2026, 6, 15, 4, 20)


@pytest.mark.parametrize(("made", "kept_again"), [(_utc(2026, 6, 15, 18, 5), False), (_utc(2026, 6, 14, 18, 5), True)])
def test_the_evenings_capture_counts_once_a_day_across_a_restart_but_yesterdays_does_not(tmp_path, made, kept_again):
    now = _utc(2026, 6, 15, 18, 30)
    store = FakeStore(now)
    _stored_day(store, "dayahead", "2026-06-16", _utc(2026, 6, 15, 22, 0), made)
    _stored_day(store, "intraday", "2026-06-15", _utc(2026, 6, 15, 4, 15), _utc(2026, 6, 15, 4, 15))
    instance, _clock, store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert [issued for issued, _snapshot in store.snapshots] == (["latest", "dayahead"] if kept_again else ["latest"])


def test_the_history_s_air_temperature_is_fetched_newest_first_in_runs_and_the_model_learned_again_with_it(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    instance, clock, store, weather = _worker(tmp_path, now, store=store, settings={"history_days": 200})

    for _tick in range(4):
        instance.tick()
        clock["now"] += 120

    runs = [(first, last) for name, first, last in weather.requests if name == "temperature"]
    assert runs[0][1] == date(2026, 6, 14)
    assert all((last - first).days < worker.TEMPERATURE_CHUNK_DAYS for first, last in runs)
    assert [first for first, _last in runs] == sorted((first for first, _last in runs), reverse=True)
    written = store.weather_written[("weather_temperature", (("place", instance.place), ("source", worker.TEMPERATURE_SOURCE)))]
    assert written and all(sample.temperature == 15.0 for sample in written)
    assert ("weather_temperature", {"place": instance.place}) in store.weather_read
    assert instance.pv_model.temperature and 15 in next(iter(instance.pv_model.temperature.values()))


def test_a_model_learned_before_the_temperatures_came_is_learned_again_once_they_are_all_in(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    weather = FakeWeather(fail={"temperature"})
    instance, clock, store, weather = _worker(tmp_path, now, weather=weather)

    for _tick in range(8):
        instance.tick()
        clock["now"] += 120
    assert instance.pv_model is not None and instance.pv_model.temperature == {}
    assert instance._backfill_done and not instance._refit
    fitted = len(store.models)

    weather.fail = None
    clock["now"] += 3 * 3600
    for _tick in range(3):
        instance.tick()
        clock["now"] += 120

    assert len(store.models) > fitted
    assert instance.pv_model.temperature


def test_both_half_hours_of_an_hour_take_its_temperature_and_an_hour_without_one_none():
    hours = [Sample(start=3600, seconds=3600, temperature=21.5), Sample(start=7200, seconds=3600, temperature=None)]

    assert worker.half_hour_temperature(hours) == {3600: 21.5, 5400: 21.5}


def test_a_day_the_history_holds_is_not_fetched_again_and_one_that_failed_is_asked_a_day_later(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    instance, clock, store, weather = _worker(tmp_path, now, store=store)
    held = [Sample(start=t, seconds=3600, temperature=10.0) for t in range(_utc(2026, 6, 14, 0, 0), _utc(2026, 6, 15, 0, 0), 3600)]
    store.write_weather("weather_temperature", held, {"source": worker.TEMPERATURE_SOURCE, "place": instance.place})
    weather.air = lambda start: None

    instance.tick()
    clock["now"] += 120
    instance.tick()

    runs = [(first, last) for name, first, last in weather.requests if name == "temperature"]
    assert runs[0][1] == date(2026, 6, 13)
    assert len(runs) == 1


def test_the_kept_forecast_carries_each_step_s_learned_mark_trimmed_to_its_days():
    times = [1000, 1900, 2800, 3700]
    snapshot = {
        "days": [{"date": "2026-06-16", "start": 1900, "end": 3700}],
        "curve": {"times": times, "pv_w": {"p50": [0.0, 300.0, 400.0, 0.0]}, "pv_learned": [None, 1.0, 0.5, None]},
    }

    kept = worker._only_dates(snapshot, {"2026-06-16"})["curve"]

    assert kept["times"] == [1900, 2800]
    assert kept["pv_learned"] == [1.0, 0.5]


def test_yesterdays_morning_forecast_is_scored_although_its_day_starts_when_it_was_made(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    _stored_day(store, "intraday", "2026-06-14", _utc(2026, 6, 14, 4, 15), _utc(2026, 6, 14, 4, 15))
    _stored_day(store, "dayahead", "2026-06-14", _utc(2026, 6, 13, 22, 0), _utc(2026, 6, 13, 18, 5))
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-14", "intraday", "pv", 5.0, 1.0, False) in store.accuracy_written
    assert ("2026-06-14", "dayahead", "pv", 5.0, 1.0, False) in store.accuracy_written


def test_a_capture_made_for_another_place_is_made_again_for_this_one(tmp_path):
    """The morning's forecast of the old place is not kept as this morning's after the place changed."""

    now = _utc(2026, 6, 15, 10, 30)
    store = FakeStore(now)
    _stored_day(store, "intraday", "2026-06-15", _utc(2026, 6, 15, 4, 15), _utc(2026, 6, 15, 4, 15), place=place_tag(48.14, 11.58))
    instance, _clock, store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert [issued for issued, _snapshot in store.snapshots] == ["latest", "intraday"]
    assert store.days["intraday"]["2026-06-15"]["place"] == PLACE


def test_yesterday_is_scored_under_the_place_it_was_forecast_for_and_the_ranges_learn_only_this_places(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    _stored_day(store, "dayahead", "2026-06-14", _utc(2026, 6, 13, 22, 0), _utc(2026, 6, 13, 18, 5), place=place_tag(48.14, 11.58))
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-14", "dayahead", "pv", 5.0, 1.0, False) in store.accuracy_written
    assert set(store.accuracy_places) == {place_tag(48.14, 11.58)}
    assert store.accuracy_asked and set(store.accuracy_asked) == {PLACE}


class _ScoredStore(FakeStore):
    def __init__(self, now, failing=()):
        super().__init__(now)
        self.failing = set(failing)

    def accuracy(self, seconds_back, place, kind="pv", issued="dayahead"):
        super().accuracy(seconds_back, place, kind, issued)
        if issued in self.failing:
            raise OSError("down")
        if issued == "intraday":
            return [(sun.SKY_MIXED, 10.0, 10.5)] * 12
        return [(sun.SKY_MIXED, 10.0, 14.0)] * 12


def test_the_ranges_learn_the_evening_forecasts_and_the_morning_forecasts_apart(tmp_path):
    store = _ScoredStore(_utc(2026, 6, 15, 8, 0))
    instance, _clock, _store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 8, 0), store=store)

    instance.tick()

    assert instance.errors.pv_spread(sun.SKY_MIXED) == pytest.approx(0.4)
    assert instance.errors.pv_spread(sun.SKY_MIXED, intraday=True) == pytest.approx(0.05)


def test_morning_forecasts_that_cannot_be_read_leave_the_evening_s_spread_learned(tmp_path):
    store = _ScoredStore(_utc(2026, 6, 15, 8, 0), failing={"intraday"})
    instance, _clock, _store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 8, 0), store=store)

    instance.tick()

    assert instance.errors.pv_spread(sun.SKY_MIXED) == pytest.approx(0.4)
    assert instance.errors.pv_spread(sun.SKY_MIXED, intraday=True) == pytest.approx(0.4)
    assert instance.errors.pv_intraday == {}


def test_every_weather_the_worker_reads_is_the_weather_of_its_place(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, _weather = _worker(tmp_path, now)
    for at in (0, 60, 120, 180, 801):
        clock["now"] = now + at
        instance.tick()

    assert store.models
    assert store.weather_read and all(tags.get("place") == PLACE for _measurement, tags in store.weather_read)


def test_yesterday_is_scored_against_what_was_forecast_for_it(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-14", "dayahead", "pv", 4.0, 1.0, False) in store.accuracy_written
    assert ("2026-06-14", "dayahead", "load", 8.0, 2.0, False) in store.accuracy_written


def test_an_error_inside_a_tick_never_leaves_the_thread(tmp_path, caplog):
    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, store, _weather = _worker(tmp_path, now)
    ticks = []

    def broken_slots(start, stop):
        ticks.append(start)
        instance._stop.set()
        raise RuntimeError("influx exploded")

    store.device_slots = broken_slots

    with caplog.at_level(logging.WARNING):
        thread = threading.Thread(target=instance._run)
        thread.start()
        thread.join(timeout=10)

    assert not thread.is_alive()
    assert ticks
    assert "event=forecast_fit_error" in caplog.text and "reason=RuntimeError" in caplog.text


def test_a_refused_query_logs_what_influxdb_said_about_it(tmp_path, caplog):
    import requests

    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, store, _weather = _worker(tmp_path, now)
    refusal = requests.Response()
    refusal.status_code = 400
    refusal._content = b'{"code":"invalid","message":"pivot: schema collision detected"}'

    def refused(start, stop):
        raise requests.HTTPError("400 Client Error: Bad Request", response=refusal)

    store.device_slots = refused

    with caplog.at_level(logging.WARNING):
        instance.tick()

    assert "event=forecast_fit_error" in caplog.text
    assert "schema collision detected" in caplog.text


def test_the_status_file_is_not_rewritten_on_ticks_that_changed_nothing(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, _store, _weather = _worker(tmp_path, now)
    instance.tick()
    path = tmp_path / "forecast-status.json"
    first = path.stat().st_mtime_ns
    path.write_text("{}", encoding="utf-8")

    clock["now"] = now + 60
    instance.tick()

    assert path.read_text(encoding="utf-8") == "{}"
    assert first


def test_a_publish_error_reaches_the_status_file_with_the_next_tick(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, _store, _weather = _worker(tmp_path, now)
    publishing = {"broker": "garage", "connected": False, "last_publish_at": None, "error": None}

    class _Publisher:
        def status(self):
            return dict(publishing)

        def publish(self, snapshot, now, changed=False):
            return None

        def close(self, say_offline=True):
            return None

    instance.publisher = _Publisher()
    instance.tick()
    path = tmp_path / "forecast-status.json"
    publishing.update(error="refused_5")

    clock["now"] = now + 60
    instance.tick()

    assert json.loads(path.read_text(encoding="utf-8"))["publish"]["error"] == "refused_5"


def test_devices_come_from_the_enabled_entries_of_the_configuration():
    config = {
        "devices": [
            {"name": "a", "battery_kwh": 1.92, "pv_kwp": 0.8, "max_charge_power_w": 0, "max_power": 800},
            {"name": "b", "enabled": False, "battery_kwh": 1.92},
            {"name": "c", "battery_kwh": 0, "pv_kwp": 0.4, "max_charge_power_w": 600, "max_power": 0},
        ]
    }

    devices = worker.devices_from_config(config)

    assert [device.name for device in devices] == ["a", "c"]
    assert devices[0].charge_limit_w == worker.DEFAULT_CHARGE_LIMIT_W
    assert devices[1].charge_limit_w == 600.0
    assert devices[1].discharge_limit_w == worker.DEFAULT_DISCHARGE_LIMIT_W


def test_half_hours_of_irradiance_need_two_thirds_of_their_time_covered():
    samples = [Sample(start=0, seconds=600, ghi=100.0), Sample(start=600, seconds=600, ghi=200.0), Sample(start=1800, seconds=600, ghi=50.0)]

    assert worker.half_hour_irradiance(samples) == {0: 150.0}


def test_without_a_local_zone_the_worker_counts_in_utc(tmp_path):
    instance = worker.ForecastWorker(normalize_forecast_config({}), {"bucket_prefix": "ems"}, [], None, tmp_path / "s.json")

    assert instance.zone is timezone.utc


# -- the store's reading of InfluxDB answers ------------------------------------------------


class _Client:
    def __init__(self, answer=""):
        self.answer = answer
        self.queries = []
        self.writes = []

    def query_csv(self, flux):
        self.queries.append(flux)
        return self.answer

    def write_lines(self, bucket, lines):
        self.writes.append((bucket, list(lines)))


def test_a_captured_day_keeps_its_place_as_text_and_the_ranges_read_one_places_accuracy():
    client = _Client(
        ",result,table,_time,date,issued,issued_at,place,pv_kwh_p50\n"
        ",_result,0,2026-06-14T22:00:00Z,2026-06-15,dayahead,1781460000,52.50_13.40,5.5\n"
    )
    store = store_module.ForecastStore(client, {"bucket_prefix": "ems"})

    days = store.day_forecasts(_utc(2026, 6, 14, 0, 0), _utc(2026, 6, 16, 0, 0), "dayahead")
    store.accuracy(60 * 86400, "52.50_13.40")
    store.write_accuracy("2026-06-14", _utc(2026, 6, 13, 22, 0), "dayahead", "clear", 4.0, 5.0, place="52.50_13.40")
    store.write_snapshot({"issued_at": 1781460000, "curve": {}, "days": [{"date": "2026-06-15", "start": _utc(2026, 6, 14, 22, 0), "pv_kwh": {"p50": 5.5}}]}, "dayahead", "52.50_13.40")

    assert (days["2026-06-15"]["place"], days["2026-06-15"]["pv_kwh_p50"]) == ("52.50_13.40", 5.5)
    assert 'r.place == "52.50_13.40"' in client.queries[1]
    accuracy_line, day_line = client.writes[0][1][0], client.writes[1][1][0]
    assert accuracy_line.startswith("forecast_accuracy,") and "place=52.50_13.40" in accuracy_line.split(" ")[0]
    assert 'place="52.50_13.40"' in day_line


def test_a_flux_answer_with_tables_of_different_columns_is_read_table_by_table():
    text = "#group,false\n,result,table,_time,a\n,_result,0,2026-01-01T00:00:00Z,1\n\n,result,table,_time,b\n,_result,1,2026-01-01T00:30:00Z,2\n"

    assert store_module.rows(text) == [
        {"": "", "result": "_result", "table": "0", "_time": "2026-01-01T00:00:00Z", "a": "1"},
        {"": "", "result": "_result", "table": "1", "_time": "2026-01-01T00:30:00Z", "b": "2"},
    ]


def test_a_half_hour_point_written_at_its_window_end_is_keyed_by_its_start():
    answer = ",result,table,_time,device,solar,solar1,soc,available\n,_result,0,2026-06-15T10:30:00Z,east,500,300,55,true\n"
    client = _Client(answer)

    slots = store_module.ForecastStore(client, {"bucket_prefix": "ems"}).device_slots(_utc(2026, 6, 15, 10, 0), _utc(2026, 6, 15, 11, 0))

    assert slots == [
        pv_model.DeviceSlot(start=_utc(2026, 6, 15, 10, 0), device="east", solar={"total": 500.0, "solar1": 300.0}, soc=55.0, available=1.0)
    ]
    assert 'from(bucket: "ems_30m")' in client.queries[0]
    assert "range(start: 2026-06-15T10:30:00Z, stop: 2026-06-15T11:30:00Z)" in client.queries[0]


def test_a_battery_giving_back_at_its_most_is_no_charge_at_its_limit():
    answer = ",result,table,_time,device,solar,soc,pack_in,pack_out\n,_result,0,2026-06-15T18:30:00Z,east,80,60,990,0\n"
    client = _Client(answer)

    slots = store_module.ForecastStore(client, {"bucket_prefix": "ems"}).device_slots(_utc(2026, 6, 15, 18, 0), _utc(2026, 6, 15, 18, 30))

    assert slots[0].pack_out == 0.0
    assert pv_model.learnable(slots[0], charge_ceiling=1000.0) is None
    assert '"pack_out"' in client.queries[0] and '"pack_in"' not in client.queries[0]


def test_the_model_is_written_to_the_forecast_bucket_only():
    client = _Client()
    model = pv_model.PvModel(latitude=LAT, longitude=LON, fitted_at=_utc(2026, 6, 15, 2, 0))
    model.bins = {("east", "total"): {(100, 30, "clear"): pv_model.BinStat(k=1.1, n=4, spread=0.05)}}
    model.max_power = {("east", "total"): 900.0}

    store_module.ForecastStore(client, {"bucket_prefix": "ems"}).write_model(model)

    assert {bucket for bucket, _lines in client.writes} == {"ems_forecast"}
    lines = [line for _bucket, batch in client.writes for line in batch]
    assert any(line.startswith("pv_model,az=100,device=east,el=30,input=total,sky=clear k=1.1,n=4i,spread=0.05 ") for line in lines)
    assert any(line.startswith("forecast_meta,kind=pv_model ") for line in lines)


def test_the_model_read_back_is_the_model_written():
    meta = json.dumps({"latitude": LAT, "longitude": LON, "sky_k": {"east|total": {"clear": 1.0}}, "max_power": {"east|total": 900.0}, "kwp": {"east": 1.0}, "inputs": {"east": ["total"]}, "excluded_days": {"east": {"1781481600": 0.05}}, "samples": 10})
    fitted = _utc(2026, 6, 15, 2, 0)

    class Answers(_Client):
        def query_csv(self, flux):
            self.queries.append(flux)
            if "forecast_meta" in flux:
                return ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T02:00:00Z,{fitted},"{meta.replace(chr(34), chr(34) * 2)}"\n'
            return ",result,table,_time,device,input,az,el,sky,k,n,spread\n,_result,0,2026-06-15T02:00:00Z,east,total,100,30,clear,1.1,4,0.05\n"

    model = store_module.ForecastStore(Answers(), {"bucket_prefix": "ems"}).read_model()

    assert model.fitted_at == fitted
    assert model.bins[("east", "total")][(100, 30, "clear")] == pv_model.BinStat(k=1.1, n=4, spread=0.05)
    assert model.max_power[("east", "total")] == 900.0
    assert model.sky_k[("east", "total")] == {"clear": 1.0}
    assert model.excluded_days == {"east": {1781481600: 0.05}}


def test_a_device_name_with_a_bar_keeps_its_inputs_when_the_model_is_read_back():
    meta = json.dumps({"latitude": LAT, "longitude": LON, "sky_k": {"WR|1|solar2": {"clear": 1.0}}, "max_power": {"WR|1|solar2": 300.0}, "kwp": {}, "inputs": {"WR|1": ["solar2"]}, "excluded_days": {}, "samples": 10})

    class Answers(_Client):
        def query_csv(self, flux):
            self.queries.append(flux)
            if "forecast_meta" in flux:
                return ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T02:00:00Z,{_utc(2026, 6, 15, 2, 0)},"{meta.replace(chr(34), chr(34) * 2)}"\n'
            return ""

    model = store_module.ForecastStore(Answers(), {"bucket_prefix": "ems"}).read_model()

    assert model.max_power == {("WR|1", "solar2"): 300.0}
    assert model.sky_k == {("WR|1", "solar2"): {"clear": 1.0}}


def test_the_oldest_point_is_the_earliest_of_every_series_not_the_first_series_found():
    """``group() |> first()`` would take the first row of the first series in key order; each series' first comes first."""

    client = _Client(",result,table,_time\n,_result,0,2026-01-01T00:00:00Z\n")
    store = store_module.ForecastStore(client, {"bucket_prefix": "ems"})

    store.oldest_half_hour(86400)

    for flux in client.queries:
        assert flux.index("|> first()") < flux.index("|> group()") < flux.index('|> sort(columns: ["_time"])') < flux.index("|> limit(n: 1)")


def test_the_daylight_each_source_covers_is_summed_from_its_own_steps_per_utc_day():
    """Each value carries its own step, so a source that answers in ten-minute steps is not counted as fifteen."""

    client = _Client(
        ",result,table,_time,_value,source\n"
        ",_result,0,2026-01-01T00:00:00Z,28800,sarah3\n"
        ",_result,0,2026-01-02T00:00:00Z,14400,sarah3\n"
        ",_result,1,2026-01-02T00:00:00Z,18000,msg\n"
    )
    store = store_module.ForecastStore(client, {"bucket_prefix": "ems"})

    days = store.weather_daylight_seconds(_utc(2026, 1, 1, 0, 0), _utc(2026, 1, 3, 0, 0), "52.50_13.40")

    assert days == {_utc(2026, 1, 1, 0, 0): {"sarah3": 28800}, _utc(2026, 1, 2, 0, 0): {"sarah3": 14400, "msg": 18000}}
    flux = client.queries[0]
    assert 'r["place"] == "52.50_13.40"' in flux
    assert flux.index('pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")') < flux.index("r.ghi > 0.0")
    assert flux.index("_value: int(v: r.seconds)") < flux.index('aggregateWindow(every: 1d, fn: sum, createEmpty: false, timeSrc: "_start")')
    assert "group()" not in flux


def test_a_day_counts_as_covered_by_one_source_reaching_four_fifths_of_its_daylight(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, _store, _weather = _worker(tmp_path, now)
    day = _utc(2026, 6, 10, 0, 0)
    assert not instance._covered(day, {})
    daylight = instance._daylight[day]

    assert 15 * 3600 < daylight < 18 * 3600
    assert instance._covered(day, {"sarah3": 0.8 * daylight})
    assert not instance._covered(day, {"sarah3": 0.79 * daylight})
    assert not instance._covered(day, {"sarah3": 0.5 * daylight, "msg": 0.5 * daylight})


def test_a_device_no_longer_configured_is_neither_learned_nor_forecast(tmp_path):
    """A renamed device leaves its old name in the history for a year; only configured devices count."""

    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.slots += [pv_model.DeviceSlot(start=slot.start, device="old name", solar=dict(slot.solar), soc=50.0, max_soc=100.0, available=1.0) for slot in store.slots]
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.models[0].devices() == ["east"]
    assert set(instance.snapshot["devices"]) == {"east"}


def test_an_influxdb_that_refuses_writes_gets_the_same_growing_pause_as_the_weather(tmp_path, caplog):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)

    def refusing(measurement, samples, tags=None):
        raise ConnectionError("influx refused")

    store.write_weather = refusing
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)

    with caplog.at_level(logging.WARNING):
        for step in range(5):
            clock["now"] = now + step * 60
            instance.tick()

    assert weather.calls.count("quarter") == 2
    assert caplog.text.count("event=forecast_weather_error") == 1
    clock["now"] = now + worker.RETRY_SECONDS[0] + worker.RETRY_SECONDS[1] + 1
    instance.tick()
    assert weather.calls.count("quarter") == 3


def test_yesterday_is_scored_only_after_the_night_learned_it_so_a_snowed_in_day_counts_as_left_out(tmp_path):
    now = _utc(2026, 6, 14, 23, 5)
    store = FakeStore(now)
    yesterday = now - now % DAY - DAY
    store.slots = [
        pv_model.DeviceSlot(start=slot.start, device=slot.device, solar={pv_model.TOTAL: slot.solar[pv_model.TOTAL] * (0.02 if yesterday + DAY <= slot.start < yesterday + 2 * DAY else 1.0)}, soc=50.0, max_soc=100.0, available=1.0)
        for slot in store.slots
    ]
    store.days = {"dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)
    instance.tick()
    store.accuracy_written.clear()
    instance._fitted_day = load_model._local(now, BERLIN).date().replace(day=14)
    instance._scored_day = None
    instance._due.pop("score", None)

    clock["now"] = _utc(2026, 6, 14, 23, 10)
    instance.tick()
    assert store.accuracy_written == []

    clock["now"] = _utc(2026, 6, 15, 0, 10)
    instance.tick()
    scored = [row for row in store.accuracy_written if row[2] == "pv"]
    assert scored and all(row[5] is True for row in scored)


def test_a_restart_takes_the_model_learned_an_hour_ago_and_does_not_learn_again(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    first, first_clock, store, _weather = _worker(tmp_path, now)
    for at in (0, 60, 120, 180, 801):
        first_clock["now"] = now + at
        first.tick()
    assert first._backfill_done and len(store.models) == 2
    learned = store.models[-1]
    store.models.clear()
    store.stored_model = learned

    second, clock, _store, _weather = _worker(tmp_path, now + 3600, store=store)
    for step in range(3):
        clock["now"] = now + 3600 + step * 60
        second.tick()

    assert store.models == []
    assert second.pv_model is learned


def test_a_model_learned_for_another_place_is_learned_again_for_the_new_one(tmp_path):
    """Back at a place whose weather is stored: the model the other place learned an hour ago is not taken."""

    munich = {"latitude": 48.14, "longitude": 11.58}
    now = _utc(2026, 6, 15, 8, 0)
    store = None
    for offset, settings in ((0, munich), (3600, None)):
        instance, clock, store, _weather = _worker(tmp_path, now + offset, settings=settings, store=store)
        for at in (0, 60, 120, 180, 801):
            clock["now"] = now + offset + at
            instance.tick()
        assert instance._backfill_done
    store.stored_model = store.models[-1]
    assert (store.stored_model.latitude, store.stored_model.longitude) == (LAT, LON)
    store.models.clear()

    back, clock, _store, weather = _worker(tmp_path, now + 7200, settings=munich, store=store)
    for step in range(3):
        clock["now"] = now + 7200 + step * 60
        back.tick()

    assert f"satellite:{worker.HISTORY_MODEL}" not in weather.calls
    assert back.pv_model is not store.stored_model
    assert store.models and (store.models[-1].latitude, store.models[-1].longitude) == (48.14, 11.58)


def test_the_weather_of_another_place_is_neither_counted_as_history_nor_learned_from(tmp_path):
    """The weather is stored under the place it was fetched for; a new place fetches its own history."""

    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    first_day = store.slots[0].start - store.slots[0].start % DAY
    last_day = now - now % DAY - worker.SATELLITE_DELAY_DAYS * DAY
    archive = FakeWeather()
    elsewhere = archive.satellite(load_model._local(first_day, timezone.utc).date(), load_model._local(last_day, timezone.utc).date(), model=worker.HISTORY_MODEL)
    store.write_weather("weather_actual", elsewhere, {"source": "sarah3", "place": place_tag(48.14, 11.58)})
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)

    assert all(not instance._covered(day, days) for day, days in store.weather_daylight_seconds(first_day, now, PLACE).items())
    for step in range(8):
        clock["now"] = now + step * 60
        instance.tick()

    assert weather.calls.count(f"satellite:{worker.HISTORY_MODEL}") >= 1
    here = store.weather("weather_actual", first_day, now, {"place": PLACE, "source": "sarah3"})
    assert here
    assert all(dict(tags).get("place") in (PLACE, place_tag(48.14, 11.58)) for _name, tags in store.weather_written)
    assert {dict(tags).get("place") for name, tags in store.weather_written if name == "weather_forecast"} == {PLACE}


def test_without_influxdb_switched_on_the_forecast_says_so_and_reads_nothing(tmp_path):
    """The EMS started without InfluxDB: the forecast stays idle rather than reach for a database left set up."""

    now = _utc(2026, 6, 15, 8, 0)
    built = []
    instance = worker.ForecastWorker(
        normalize_forecast_config({"enabled": True, "latitude": LAT, "longitude": LON}),
        {"enabled": False, "bucket_prefix": "ems", "org": "ems"},
        [],
        BERLIN,
        tmp_path / "forecast-status.json",
        client_factory=lambda: built.append(1) or object(),
        weather_factory=lambda: FakeWeather(),
        clock=lambda: now,
    )

    instance.tick()

    assert instance.state == worker.STATE_INFLUX_UNAVAILABLE
    assert built == []


def test_a_worker_stopped_inside_a_tick_stays_alive_and_closes_its_publisher_when_the_tick_ends(tmp_path):
    """Interleaving: the tick is entered, stop() times out, the tick ends; only then does the publisher close."""

    inside, release = threading.Event(), threading.Event()
    closed = []
    publisher = SimpleNamespace(close=lambda: closed.append(threading.current_thread().name), publish=lambda *a, **k: None)
    instance, _clock, _store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 8, 0), publisher=publisher)

    def blocking_tick():
        inside.set()
        release.wait(5)

    instance.tick = blocking_tick
    instance.start()
    assert inside.wait(5)

    instance.stop(timeout=0.01)
    assert instance.alive() and closed == []

    thread = instance._thread
    release.set()
    thread.join(5)
    assert not instance.alive() and closed == ["forecast"]


def test_the_forecast_is_computed_for_the_place_on_the_grid_it_sends(tmp_path):
    """What it shows and stores gives back no more of the place than Open-Meteo gets."""

    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, _weather = _worker(tmp_path, now, settings={"latitude": 52.51234, "longitude": 13.41234})
    for at in (0, 60, 120, 180, 801):
        clock["now"] = now + at
        instance.tick()

    assert (instance.settings["latitude"], instance.settings["longitude"]) == (52.52, 13.42)
    assert store.models and (store.models[-1].latitude, store.models[-1].longitude) == (52.52, 13.42)


def test_the_snapshot_carries_no_place():
    """The dashboard answers it signed out; nothing in it is computed from more than the place on its grid."""

    now = _utc(2026, 6, 15, 8, 0)
    weather = FakeWeather()
    weather.now = now
    from ems.forecast import assemble

    inputs = assemble.Inputs(
        now=now, zone=BERLIN, latitude=LAT, longitude=LON,
        pv_model=pv_model.PvModel(latitude=LAT, longitude=LON, kwp={"east": 1.0}),
        load_model=load_model.LoadModel(zone=BERLIN),
        quarter_weather=weather.forecast_quarter_hours(), hourly_weather=weather.forecast_hours(),
        batteries=[], settings=normalize_forecast_config({}), runs=5,
    )

    snapshot = assemble.build(inputs)

    assert "location" not in snapshot


def test_a_stored_model_that_cannot_be_read_holds_up_learning_no_longer_than_the_history_does(tmp_path, caplog):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    reads = []

    def unreadable(seconds_back=0):
        reads.append(seconds_back)
        raise ValueError("bad model record")

    store.read_model = unreadable
    history = store.device_slots
    refusals = []

    def refusing_twice(start, stop):
        if len(refusals) < 2:
            refusals.append(start)
            raise ConnectionError("influx refused")
        return history(start, stop)

    store.device_slots = refusing_twice
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    with caplog.at_level(logging.WARNING):
        for step in range(8):
            clock["now"] = now + step * 60
            instance.tick()

    assert len(refusals) == 2 and len(reads) == 3
    assert store.models and instance.pv_model is store.models[-1]
    assert instance.state == worker.STATE_OK
    assert "event=forecast_fit_error detail=bad model record" in caplog.text
    assert "forecast_fit_error" not in instance.problems


@pytest.mark.parametrize("failing", ["latest_states", "write_snapshot", "capture"])
def test_a_forecast_that_fails_after_new_weather_waits_its_pause_like_any_other_job(tmp_path, caplog, failing):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    attempts = []
    keep = store.write_snapshot

    def refusing(*args, **kwargs):
        attempts.append(args)
        raise ConnectionError("influx refused")

    def refusing_captures(snapshot, issued, place=None):
        if issued == worker.ISSUED_LATEST:
            return keep(snapshot, issued, place)
        return refusing(snapshot, issued)

    if failing == "capture":
        store.write_snapshot = refusing_captures
    else:
        setattr(store, failing, refusing)
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    with caplog.at_level(logging.WARNING):
        for step in range(10):
            clock["now"] = now + step * 60
            instance.tick()

    assert len(attempts) == 3
    assert caplog.text.count("event=forecast_snapshot_error") == 1


def test_half_hours_the_schema_keeper_writes_after_the_history_looked_complete_are_fetched_and_learned(tmp_path):
    """After an upgrade the half-hour bucket fills from the 5-minute one while the forecast already runs."""

    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    written = list(store.slots)
    store.slots = [slot for slot in written if slot.start >= now - 2 * DAY]
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)
    for step in range(3):
        clock["now"] = now + step * 60
        instance.tick()
    history = f"satellite:{worker.HISTORY_MODEL}"
    assert instance._backfill_done and weather.calls.count(history) == 0
    learned = len(store.models)

    store.slots = written
    later = now + worker.BACKFILL_RECHECK_SECONDS
    for step in range(5):
        clock["now"] = later + step * 60
        instance.tick()

    assert weather.calls.count(history) == 2
    assert instance._backfill_done
    assert len(store.models) == learned + 1

    clock["now"] = later + worker.BACKFILL_RECHECK_SECONDS + 600
    instance.tick()
    assert weather.calls.count(history) == 2
    assert len(store.models) == learned + 1


def test_a_stored_model_learned_before_a_rename_forecasts_only_the_configured_devices(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.slots += [pv_model.DeviceSlot(start=slot.start, device="old name", solar=dict(slot.solar), soc=50.0, max_soc=100.0, available=1.0) for slot in store.slots]
    first, _first_clock, _store, _weather = _worker(tmp_path, now, store=store)
    first.devices.append(worker.ForecastDevice(name="old name", battery_kwh=0.0, pv_kwp=1.0))
    first.tick()
    assert set(store.models[-1].devices()) == {"east", "old name"}
    store.stored_model = store.models[-1]
    store.models.clear()

    second, _clock, _store, _weather = _worker(tmp_path, now + 3600, store=store)
    second.tick()

    assert store.models == [] and second.pv_model is store.stored_model
    assert set(second.snapshot["devices"]) == {"east"}


def test_a_model_stored_last_evening_is_taken_at_a_restart_and_learned_again_in_the_night(tmp_path):
    evening = _utc(2026, 6, 14, 20, 0)
    first, first_clock, store, _weather = _worker(tmp_path, evening)
    for at in (0, 60, 120, 180, 801):
        first_clock["now"] = evening + at
        first.tick()
    assert first._backfill_done
    store.stored_model = store.models[-1]
    store.models.clear()

    night = _utc(2026, 6, 14, 23, 0)
    second, clock, _store, _weather = _worker(tmp_path, night, store=store)
    for step in range(3):
        clock["now"] = night + step * 60
        second.tick()
    assert store.models == []

    clock["now"] = _utc(2026, 6, 15, 0, 5)
    second.tick()
    assert len(store.models) == 1


def test_the_stored_model_is_asked_for_again_when_influxdb_was_still_starting(tmp_path):
    """The EMS can start before its InfluxDB answers; a model learned an hour ago is still taken once it does."""

    now = _utc(2026, 6, 15, 8, 0)
    first, first_clock, store, _weather = _worker(tmp_path, now)
    for at in (0, 60, 120, 180, 801):
        first_clock["now"] = now + at
        first.tick()
    store.stored_model = store.models[-1]
    store.models.clear()
    starting = {"down": True}
    keep_read, keep_slots = store.read_model, store.device_slots

    def read_model(seconds_back=0):
        if starting["down"]:
            raise ConnectionError("influx starting")
        return keep_read(seconds_back)

    def device_slots(start, stop):
        if starting["down"]:
            raise ConnectionError("influx starting")
        return keep_slots(start, stop)

    store.read_model, store.device_slots = read_model, device_slots
    later = now + 3600
    second, clock, _store, _weather = _worker(tmp_path, later, store=store)
    second.tick()
    starting["down"] = False
    for step in range(1, 4):
        clock["now"] = later + step * 60
        second.tick()

    assert store.models == []
    assert second.pv_model is store.stored_model
    assert "forecast_fit_error" not in second.problems
    assert "fit" not in second._failures


def test_a_gap_in_the_weather_history_newer_than_its_oldest_day_is_filled(tmp_path):
    """After a long outage the history has a hole in the middle; the backfill fills holes, not only the far end."""

    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    first_day = store.slots[0].start - store.slots[0].start % DAY
    old = FakeWeather()
    store.write_weather(
        "weather_actual", old.satellite(*(load_model._local(first_day + offset, timezone.utc).date() for offset in (0, 7 * DAY)), model=worker.HISTORY_MODEL), {"source": "sarah3", "place": PLACE}
    )
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)

    for step in range(5):
        clock["now"] = now + step * 60
        instance.tick()

    history = f"satellite:{worker.HISTORY_MODEL}"
    assert weather.calls.count(history) == 2
    assert instance._backfill_done
    counts = store.weather_daylight_seconds(first_day, now, PLACE)
    last_day = now - now % DAY - worker.SATELLITE_DELAY_DAYS * DAY
    assert all(instance._covered(day, counts.get(day, {})) for day in range(first_day, last_day + DAY, DAY))


def test_a_job_that_recovers_leaves_no_problem_behind(tmp_path, monkeypatch):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    once = set()

    def refuse_once(name, method):
        def call(*args, **kwargs):
            if name not in once:
                once.add(name)
                raise ConnectionError(f"{name} refused")
            return method(*args, **kwargs)

        return call

    store.write_weather = refuse_once("weather", store.write_weather)
    store.write_snapshot = refuse_once("snapshot", store.write_snapshot)
    monkeypatch.setattr(worker, "atomic_write_bytes", refuse_once("status", worker.atomic_write_bytes))
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    for at in (0, 60, 120, 400, 460):
        clock["now"] = now + at
        instance.tick()

    assert once == {"weather", "snapshot", "status"}
    assert instance.problems == {}
    assert _status(tmp_path)["problems"] == {}


def test_a_tick_that_runs_again_clears_the_failure_of_the_one_before(tmp_path, monkeypatch):
    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, _store, _weather = _worker(tmp_path, now)
    monkeypatch.setattr(worker, "TICK_SECONDS", 0)
    calls = []

    def tick():
        calls.append(len(calls))
        if len(calls) == 1:
            raise RuntimeError("publisher exploded")
        instance._stop.set()

    instance.tick = tick
    thread = threading.Thread(target=instance._run)
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive() and len(calls) == 2
    assert "forecast_failed" not in instance.problems


def test_days_the_satellite_archive_has_nothing_for_are_asked_once_a_day_and_learn_nothing_new(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)
    history = f"satellite:{worker.HISTORY_MODEL}"
    recent = weather.satellite

    def empty_archive(start_day, end_day, model):
        if model == worker.HISTORY_MODEL:
            weather.calls.append(history)
            return []
        return recent(start_day, end_day, model)

    weather.satellite = empty_archive
    for step in range(4):
        clock["now"] = now + step * 60
        instance.tick()
    asked = weather.calls.count(history)
    assert asked == 2 and instance._backfill_done

    for hour in range(1, 4):
        clock["now"] = now + hour * worker.BACKFILL_RECHECK_SECONDS + 300
        instance.tick()

    assert weather.calls.count(history) == asked
    learned = len(store.models)

    later = now + DAY + worker.BACKFILL_RECHECK_SECONDS
    for at in (0, 60, 700, 1400):
        clock["now"] = later + at
        instance.tick()

    assert weather.calls.count(history) == asked + 2
    assert len(store.models) == learned + 1


def test_a_day_the_satellites_covered_only_in_the_morning_is_fetched_again(tmp_path):
    """An outage from 08:00 UTC leaves the morning stored; the day's afternoon still lacks its irradiance."""

    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    first_day = store.slots[0].start - store.slots[0].start % DAY
    last_day = now - now % DAY - worker.SATELLITE_DELAY_DAYS * DAY
    outage = last_day - 5 * DAY
    archive = FakeWeather()
    stored = archive.satellite(load_model._local(first_day, timezone.utc).date(), load_model._local(last_day, timezone.utc).date(), model=worker.HISTORY_MODEL)
    store.write_weather("weather_actual", [sample for sample in stored if not outage + 8 * 3600 <= sample.start < outage + DAY], {"source": "sarah3", "place": PLACE})
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)

    for step in range(3):
        clock["now"] = now + step * 60
        instance.tick()

    day = load_model._local(outage, timezone.utc).date()
    assert [(start, stop) for model, start, stop in weather.requests if model == worker.HISTORY_MODEL] == [(day, day)]
    assert instance._backfill_done


def test_a_half_hour_bucket_younger_than_the_archive_asks_influxdb_no_empty_range(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.slots = [slot for slot in store.slots if slot.start >= now - 6 * 3600]
    instance, clock, _store, weather = _worker(tmp_path, now, store=store)

    for step in range(3):
        clock["now"] = now + step * 60
        instance.tick()

    assert instance._backfill_done
    assert "forecast_backfill_error" not in instance.problems
    assert not [request for request in weather.requests if request[0] == worker.HISTORY_MODEL]


def test_the_newest_day_the_archive_did_not_have_yet_is_asked_again_a_day_later(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)
    newest = load_model._local(now - worker.SATELLITE_DELAY_DAYS * DAY, timezone.utc).date()
    archive = weather.satellite

    def lagging(start_day, end_day, model):
        samples = archive(start_day, end_day, model)
        if model == worker.HISTORY_MODEL and clock["now"] < now + DAY:
            return [sample for sample in samples if load_model._local(sample.start, timezone.utc).date() < newest]
        return samples

    weather.satellite = lagging
    for step in range(4):
        clock["now"] = now + step * 60
        instance.tick()
    newest_day = now - now % DAY - worker.SATELLITE_DELAY_DAYS * DAY
    assert not instance._covered(newest_day, store.weather_daylight_seconds(newest_day, newest_day + DAY, PLACE).get(newest_day, {}))

    clock["now"] = now + DAY + worker.BACKFILL_RECHECK_SECONDS
    instance.tick()

    assert instance._covered(newest_day, store.weather_daylight_seconds(newest_day, newest_day + DAY, PLACE).get(newest_day, {}))


def test_missing_days_are_asked_for_in_runs_of_two_weeks_at_most_newest_first():
    day = _utc(2026, 6, 1, 0, 0)
    days = [day - offset * DAY for offset in range(20)] + [day - 30 * DAY]

    assert worker._chunks(days, 14) == [(day - 13 * DAY, day), (day - 19 * DAY, day - 14 * DAY), (day - 30 * DAY, day - 30 * DAY)]


def test_a_day_the_archive_covers_only_in_part_is_asked_daily_but_learned_only_at_night(tmp_path):
    """The same morning back again is no new history; only the nightly fit learns after the first backfill."""

    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)
    partial = now - now % DAY - 10 * DAY
    archive = weather.satellite

    def morning_only(start_day, end_day, model):
        samples = archive(start_day, end_day, model)
        if model != worker.HISTORY_MODEL:
            return samples
        return [sample for sample in samples if not partial + 10 * 3600 <= sample.start < partial + DAY]

    weather.satellite = morning_only
    for at in (0, 60, 120, 180, 700):
        clock["now"] = now + at
        instance.tick()
    first_learned = len(store.models)
    assert first_learned == 2
    partial_day = load_model._local(partial, timezone.utc).date()

    def learning_asks():
        return sum(1 for model, start, end in weather.requests if model == worker.HISTORY_MODEL and start <= partial_day <= end)

    asked = learning_asks()

    for hour in range(1, 3 * 24):
        clock["now"] = now + hour * 3600 + 120
        instance.tick()

    assert learning_asks() == asked + 2
    later = [load_model._local(model.fitted_at, BERLIN).hour for model in store.models[first_learned:]]
    assert later == [worker.FIT_LOCAL_HOUR] * 3


def test_the_past_year_is_read_in_the_night_a_week_per_tick_and_the_days_without_readings_are_modelled(tmp_path):
    """Measured days come from the meter and the half-hours; days before them are modelled, their weather fetched once."""

    night = _utc(2026, 6, 15, 1, 30)
    store = FakeStore(night)
    measured_from = night - night % DAY - 10 * DAY
    store.grid = [(t, -200.0 if 10 <= (t % DAY) / 3600 < 14 else 150.0, 300) for t in range(measured_from, night - night % DAY, 300)]
    noon = measured_from + 11 * 3600
    store.windows = [efficiency.Window(start=noon + index * 300, device=name, solar=400.0, output=350.0, grid_input=0.0, flow=0.0) for name in ("east", "elsewhere") for index in range(30)]
    store.slots = [dataclasses.replace(slot, pack_out=200.0) for slot in store.slots]
    instance, clock, store, weather = _worker(tmp_path, night, store=store)

    clock["now"] = night - 3 * 3600
    for step in range(4):
        clock["now"] += 60
        instance.tick()
    assert instance._backfill_done and store.history_marks == {}
    assert instance.pv_model.charge_ceilings["east"] == 200.0

    for step in range(70):
        clock["now"] = night + step * 60
        instance.tick()

    marks = store.history_marks
    assert len(marks) == worker.HISTORY_DAYS
    measured_days = {day for day, kind in marks.items() if kind == "measured"}
    assert min(measured_days) >= measured_from - DAY and len(measured_days) in (10, 11)
    measured = [half_hour for (start, modelled), half_hour in store.flows_written.items() if not modelled]
    modelled = [half_hour for (start, modelled), half_hour in store.flows_written.items() if modelled]
    assert measured and all(start >= measured_from for start in (half_hour.start for half_hour in measured))
    assert any(half_hour.export_wh > 0 for half_hour in measured) and any(half_hour.import_wh > 0 for half_hour in measured)
    assert modelled and min(half_hour.start for half_hour in modelled) < night - 300 * DAY
    assert {item.device for _day, item in store.efficiency_written} == {"east"}
    oldest = load_model._local(store.slots[0].start, timezone.utc).date()
    assert any(model == worker.HISTORY_MODEL and end < oldest for model, _start, end in weather.requests)
    assert instance._history_day == load_model._local(night, BERLIN).date()

    asked = len(weather.requests)
    store.flows_written = {}
    next_night = night + DAY
    for step in range(5):
        clock["now"] = next_night + step * 60
        instance.tick()
    rewritten = sorted({half_hour.start for (start, modelled), half_hour in store.flows_written.items() if not modelled})
    assert rewritten and rewritten[0] >= next_night - next_night % DAY - worker.HISTORY_REDO_DAYS * DAY - DAY
    assert len([request for request in weather.requests[asked:] if request[0] == worker.HISTORY_MODEL]) <= 2


def test_the_past_years_held_back_and_modelled_half_hours_take_the_stored_air_temperature(tmp_path, monkeypatch):
    now = _utc(2026, 6, 15, 8, 0)
    instance, clock, store, weather = _worker(tmp_path, now)
    instance.tick()
    day = worker._midnight(now, BERLIN, -1)
    hot = [Sample(start=t, seconds=3600, temperature=31.0) for t in range(day, day + DAY, 3600)]
    store.write_weather("weather_temperature", hot, {"source": worker.TEMPERATURE_SOURCE, "place": instance.place})
    handed = {}

    def measured(*args, temperatures=None, **kwargs):
        handed["measured"] = temperatures
        return {}

    def modelled(*args):
        handed["modelled"] = args[6] if len(args) > 6 else None
        return {}

    monkeypatch.setattr(worker.unused, "measured", measured)
    monkeypatch.setattr(worker.unused, "modelled", modelled)
    instance._history_chunk(store, [day])
    instance._history_empty = [day]
    instance._model_empty_days(store)

    for name in ("measured", "modelled"):
        assert handed[name] and set(handed[name].values()) == {31.0}, name
        assert handed[name][day + 1800] == 31.0


def test_the_past_year_is_not_read_by_day(tmp_path):
    instance, clock, store, _weather = _worker(tmp_path, _utc(2026, 6, 15, 10, 0))

    for step in range(10):
        clock["now"] = _utc(2026, 6, 15, 10, 0) + step * 60
        instance.tick()

    assert instance._backfill_done and store.history_marks == {} and store.history_reads == []


def test_the_year_s_weather_is_fetched_only_for_days_before_the_learning_s_history_and_once_a_day(tmp_path):
    now = _utc(2026, 6, 15, 1, 30)
    store = FakeStore(now, days=0)
    instance, clock, store, weather = _worker(tmp_path, now, store=store)
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON)
    first = worker._midnight(now, BERLIN, -40)
    week = [worker._midnight(first, BERLIN, offset) for offset in range(7)]
    instance._history_weather_until = worker._midnight(first, BERLIN, 3)

    instance._history_chunk(store, week)
    instance._history_chunk(store, week)

    fetched = [(start, end) for model, start, end in weather.requests if model == worker.HISTORY_MODEL]
    assert len(fetched) == 1
    assert fetched[0][1] <= load_model._local(instance._history_weather_until, timezone.utc).date()
    assert all(store.history_marks[day] == "empty" for day in week)

    instance._history_weather_until = worker._midnight(first, BERLIN, 0)
    clock["now"] = now + 2 * DAY
    instance._history_chunk(store, week[1:])
    assert len([1 for model, _start, _end in weather.requests if model == worker.HISTORY_MODEL]) == 1


def test_the_past_year_is_read_once_a_night_however_long_the_night_window_stays_open(tmp_path):
    night = _utc(2026, 6, 15, 1, 30)
    instance, clock, store, _weather = _worker(tmp_path, night - 3 * 3600)
    for step in range(4):
        clock["now"] = night - 3 * 3600 + step * 60
        instance.tick()
    for step in range(70):
        clock["now"] = night + step * 60
        instance.tick()
    assert instance._history_day is not None
    reads = len(store.history_reads)

    for minutes in (60, 90, 120):
        clock["now"] = night + minutes * 60
        instance.tick()

    assert len(store.history_reads) == reads


def test_a_measured_day_before_the_learning_s_history_gets_its_weather_before_it_is_measured(tmp_path):
    now = _utc(2026, 6, 15, 1, 30)
    store = FakeStore(now, days=0)
    first = worker._midnight(now, BERLIN, -40)
    week = [worker._midnight(first, BERLIN, offset) for offset in range(7)]
    store.grid = [(t, 100.0, 300) for t in range(week[0], worker._midnight(week[-1], BERLIN, 1), 300)]
    instance, clock, store, weather = _worker(tmp_path, now, store=store)
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON, charge_ceilings={"east": 1000.0})
    instance._history_weather_until = worker._midnight(first, BERLIN, 7)

    instance._history_chunk(store, week)

    assert all(store.history_marks[day] == "measured" for day in week)
    assert [model for model, _start, _end in weather.requests] == [worker.HISTORY_MODEL]
    assert len([read for read in store.weather_read if read[0] == "weather_actual"]) == 2


def test_a_day_measured_before_the_model_knew_a_charge_ceiling_is_read_again_the_next_night(tmp_path):
    now = _utc(2026, 6, 15, 1, 30)
    store = FakeStore(now, days=0)
    day = worker._midnight(now, BERLIN, -10)
    quiet = worker._midnight(now, BERLIN, -9)
    store.grid = [(t, 100.0, 300) for t in range(day, worker._midnight(quiet, BERLIN, 1), 300)]
    store.slots = [
        pv_model.DeviceSlot(start=day + 12 * 3600, device="east", solar={pv_model.TOTAL: 400.0}, soc=50.0, max_soc=100.0, pack_out=300.0),
        pv_model.DeviceSlot(start=quiet + 12 * 3600, device="east", solar={pv_model.TOTAL: 400.0}, soc=50.0, max_soc=100.0, pack_out=0.0),
        pv_model.DeviceSlot(start=quiet + 13 * 3600, device="elsewhere", solar={pv_model.TOTAL: 400.0}, soc=50.0, max_soc=100.0, pack_out=300.0),
    ]
    instance, clock, store, _weather = _worker(tmp_path, now, store=store)
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON)

    instance._history_chunk(store, [day, quiet])
    assert store.history_marks[day] == "provisional"
    assert store.history_marks[quiet] == "measured"

    instance._backfill_done = True
    instance._history_queue = None
    clock["now"] = now + DAY
    instance._history(store, now + DAY)
    queued = [days for days in (instance._history_queue or [])]
    assert any(day in chunk for chunk in queued)

    instance.pv_model.charge_ceilings = {"east": 1000.0}
    instance._history_chunk(store, [day])
    assert store.history_marks[day] == "measured"


def test_the_days_read_again_are_fetched_in_runs_of_consecutive_days(tmp_path):
    now = _utc(2026, 6, 15, 1, 30)
    instance, clock, store, _weather = _worker(tmp_path, now, store=FakeStore(now, days=0))
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON)
    instance._backfill_done = True
    first = worker._midnight(now, BERLIN, -worker.HISTORY_DAYS)
    days = []
    day = first
    while day < worker._midnight(now, BERLIN, -worker.HISTORY_REDO_DAYS):
        days.append(day)
        day = worker._midnight(day, BERLIN, 1)
    store.history_marks = {day: "measured" for day in days}
    for index in (5, 6, 7, 200):
        store.history_marks[days[index]] = "provisional"

    read = []
    instance._history_chunk = lambda _store, chunk: read.append(chunk)
    instance._history(store, now)

    runs = read + instance._history_queue
    assert [days[5], days[6], days[7]] in runs and [days[200]] in runs
    for run in runs:
        assert len(run) <= worker.HISTORY_CHUNK_DAYS
        assert all(later == worker._midnight(earlier, BERLIN, 1) for earlier, later in zip(run, run[1:]))


def test_a_device_without_a_charge_ceiling_keeps_its_charging_day_provisional_beside_one_that_has_it(tmp_path):
    now = _utc(2026, 6, 15, 1, 30)
    store = FakeStore(now, days=0)
    west_day = worker._midnight(now, BERLIN, -10)
    east_day = worker._midnight(now, BERLIN, -9)
    store.grid = [(t, 100.0, 300) for t in range(west_day, worker._midnight(east_day, BERLIN, 1), 300)]
    store.slots = [
        pv_model.DeviceSlot(start=west_day + 12 * 3600, device="west", solar={pv_model.TOTAL: 400.0}, soc=50.0, max_soc=100.0, pack_out=300.0),
        pv_model.DeviceSlot(start=east_day + 12 * 3600, device="east", solar={pv_model.TOTAL: 400.0}, soc=50.0, max_soc=100.0, pack_out=300.0),
    ]
    instance, clock, store, _weather = _worker(tmp_path, now, store=store)
    instance.devices = [worker.ForecastDevice(name="east", battery_kwh=2.0, pv_kwp=1.0), worker.ForecastDevice(name="west", battery_kwh=2.0, pv_kwp=1.0)]
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON, charge_ceilings={"east": 1000.0})

    instance._history_chunk(store, [west_day, east_day])

    assert store.history_marks[west_day] == "provisional"
    assert store.history_marks[east_day] == "measured"


def test_days_without_readings_are_modelled_in_runs_of_consecutive_days(tmp_path, monkeypatch):
    now = _utc(2026, 6, 15, 1, 30)
    instance, clock, store, _weather = _worker(tmp_path, now, store=FakeStore(now, days=0))
    instance.pv_model = pv_model.PvModel(latitude=LAT, longitude=LON)
    instance.load_model = SimpleNamespace(power=lambda start, seconds: 300.0)
    days = [worker._midnight(now, BERLIN, offset) for offset in (-40, -39, -38, -20)]
    instance._history_empty = set(days)
    runs = []
    monkeypatch.setattr(worker.unused, "modelled", lambda starts, *rest: runs.append(sorted(starts)) or {})

    instance._model_empty_days(store)

    assert len(runs) == 2
    assert runs[0][0] == days[0] and runs[0][-1] < days[3] and runs[1][0] == days[3]


class _RegionalWeather(FakeWeather):
    def forecast_quarter_hours(self, past_days=1, forecast_days=2):
        return [dataclasses.replace(sample, model="meteofrance_arome_france") for sample in super().forecast_quarter_hours(past_days, forecast_days)]

    def forecast_hours(self, past_days=1, forecast_days=7):
        return [dataclasses.replace(sample, model="best_match") for sample in super().forecast_hours(past_days, forecast_days)]


def test_the_stored_forecast_keeps_its_two_series_apart_and_its_model_out_of_the_series_key(tmp_path):
    """A step whose model changed between two fetches must still be overwritten by the newer one."""

    now = _utc(2026, 6, 15, 8, 0)
    instance, _clock, store, _weather = _worker(tmp_path, now, weather=_RegionalWeather())

    instance.tick()

    written = {tags for name, tags in store.weather_written if name == "weather_forecast"}
    assert written == {(("place", PLACE), ("series", "fine")), (("place", PLACE), ("series", "hourly"))}
    assert [run["model"] for run in instance.snapshot["status"]["weather_models"]] == ["meteofrance_arome_france", "best_match"]


def test_the_weather_client_asks_the_models_of_the_country_the_place_name_ends_with(tmp_path):
    config = normalize_forecast_config(
        {"enabled": True, "latitude": 46.16, "longitude": -1.15, "place_name": "La Rochelle, Nouvelle-Aquitaine, FR"}
    )
    instance = worker.ForecastWorker(
        config,
        {"bucket_prefix": "ems", "org": "ems"},
        [worker.ForecastDevice(name="east", battery_kwh=2.0, pv_kwp=1.0)],
        BERLIN,
        tmp_path / "forecast-status.json",
        client_factory=lambda: object(),
    )

    assert instance._weather_client().models == ("meteofrance_arome_france", "dwd_icon_d2", "best_match")



def test_an_hour_counts_with_what_the_curve_and_the_readings_say_for_it():
    hour = _utc(2026, 6, 14, 10, 0)
    curve = {hour + quarter * 900: {"pv_w": 2000.0, "load_w": 400.0} for quarter in range(4)}
    curve.update({hour + 3600 + quarter * 900: {"pv_w": 1000.0, "load_w": 400.0} for quarter in range(4)})
    hours = {hour: {"pv": 1.5, "load": 0.5}, hour + 3600: {"pv": 1.5, "load": 0.3}}

    assert worker.hourly_deviation(curve, hours, "pv_w", "pv") == (1.0, 3.0)
    assert worker.hourly_deviation(curve, hours, "load_w", "load") == (0.2, 0.8)


def test_a_half_hour_curve_is_read_in_its_own_steps():
    hour = _utc(2026, 6, 14, 10, 0)
    curve = {hour: {"pv_w": 2000.0}, hour + 1800: {"pv_w": 2000.0}}

    assert worker.hourly_deviation(curve, {hour: {"pv": 1.0}}, "pv_w", "pv") == (1.0, 1.0)


def test_an_hour_the_curve_covers_only_in_part_or_the_readings_lack_is_left_out():
    hour = _utc(2026, 6, 14, 6, 0)
    curve = {hour + quarter * 900: {"pv_w": 400.0} for quarter in range(1, 4)}
    curve.update({hour + 3600 + quarter * 900: {"pv_w": 800.0} for quarter in range(4)})
    curve.update({hour + 7200 + quarter * 900: {"pv_w": 800.0} for quarter in range(4)})
    hours = {hour: {"pv": 0.1}, hour + 3600: {"pv": 0.6}}

    assert worker.hourly_deviation(curve, hours, "pv_w", "pv") == (0.2, 0.6)


def test_a_day_without_an_hour_to_compare_scores_nothing_and_says_so():
    assert worker.hourly_deviation({}, {}, "pv_w", "pv") == (0.0, 0.0)


def _kept_curve(store, issued, day_start, watts):
    store.curves[issued] = {day_start + step * 900: {"pv_w": watts, "load_w": 500.0} for step in range(96)}
    store.hours = {day_start + hour * 3600: {"pv": 0.5, "load": 0.5} for hour in range(24)}


def test_yesterday_is_scored_hour_by_hour_for_both_kept_forecasts(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {
        "dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}},
        "intraday": {"2026-06-14": {"pv_kwh_p50": 5.0, "load_kwh_p50": 9.0, "sky": "clear"}},
    }
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "dayahead", start, 700.0)
    morning = start + 6 * 3600 + 900
    store.curves["intraday"] = {at: {"pv_w": 500.0, "load_w": 500.0} for at in range(morning, start + 86400, 900)}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.accuracy_hourly[("2026-06-14", "dayahead", "pv")] == (4.8, 12.0)
    assert store.accuracy_hourly[("2026-06-14", "intraday", "pv")] == (0.0, 8.5)
    assert store.accuracy_hourly[("2026-06-14", "dayahead", "load")] == (0.0, 12.0)


def test_yesterdays_live_forecast_is_its_quarter_hours_scored_as_the_kept_ones_are(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {
        "dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "mixed", "place": "52.52,13.40"}},
        "intraday": {"2026-06-14": {"pv_kwh_p50": 5.0, "load_kwh_p50": 9.0, "sky": "clear", "place": "elsewhere"}},
    }
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "latest", start, 0.0)
    for at in range(start + 10 * 3600, start + 14 * 3600, 900):
        store.curves["latest"][at] = {"pv_w": 1000.0, "load_w": 500.0}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    pv = ("2026-06-14", "latest", "pv", 4.0, 1.0, False)
    assert pv in store.accuracy_written
    assert ("2026-06-14", "latest", "load", 12.0, 2.0, False) in store.accuracy_written
    assert store.accuracy_hourly[("2026-06-14", "latest", "pv")] == (12.0, 12.0)
    assert store.accuracy_hourly[("2026-06-14", "latest", "load")] == (0.0, 12.0)
    assert store.accuracy_sky[("2026-06-14", "latest", "pv")] == "mixed"
    assert store.accuracy_places[store.accuracy_written.index(pv)] == "52.52,13.40"
    assert store.accuracy_late[("2026-06-14", "latest", "pv")] is None


def test_each_scored_pv_forecast_keeps_the_share_of_its_daylight_steps_the_model_had_learned(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "dayahead", start, 700.0)
    _kept_curve(store, "latest", start, 500.0)
    for at in store.curves["dayahead"]:
        if not start + 6 * 3600 <= at < start + 20 * 3600:
            store.curves["dayahead"][at]["pv_w"] = store.curves["latest"][at]["pv_w"] = 0.0
    for index, at in enumerate(range(start + 6 * 3600, start + 20 * 3600, 900)):
        store.curves["dayahead"][at]["pv_learned"] = 1.0 if index % 4 else 0.0
        store.curves["latest"][at]["pv_learned"] = 1.0
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.accuracy_learned[("2026-06-14", "dayahead", "pv")] == 0.75
    assert store.accuracy_learned[("2026-06-14", "latest", "pv")] == 1.0
    assert store.accuracy_learned[("2026-06-14", "dayahead", "load")] is None
    assert store.accuracy_learned[("2026-06-14", "latest", "load")] is None


NOON = _utc(2026, 6, 14, 10, 0)


def test_a_curve_kept_before_its_steps_were_marked_gives_no_learned_share():
    assert worker.learned_share({NOON: {"pv_w": 0.0}, NOON + 900: {"pv_w": 300.0, "pv_learned": None}}, 52.52, 13.40) is None
    marked = {NOON: {"pv_w": 0.0, "pv_learned": None}, NOON + 900: {"pv_w": 300.0, "pv_learned": 0.5}, NOON + 1800: {"pv_w": 300.0, "pv_learned": 1.0}}
    assert worker.learned_share(marked, 52.52, 13.40) == 0.75


def test_the_day_the_marks_began_gives_no_learned_share_rather_than_one_of_its_later_hours():
    curve = {NOON: {"pv_w": 200.0}, NOON + 900: {"pv_w": 300.0}, NOON + 1800: {"pv_w": 300.0, "pv_learned": 1.0}, NOON + 2700: {"pv_w": 0.0, "pv_learned": None}}

    assert worker.learned_share(curve, 52.52, 13.40) is None


def test_dawn_steps_below_the_lowest_learned_elevation_make_pv_without_a_mark_and_do_not_void_the_share():
    dawn = _utc(2026, 6, 14, 2, 45)
    curve = {dawn: {"pv_w": 0.4, "pv_learned": None}, NOON: {"pv_w": 300.0, "pv_learned": 1.0}, NOON + 900: {"pv_w": 300.0, "pv_learned": 0.5}}

    assert 0 < sun.solar_position(dawn + 450, 52.52, 13.40).elevation < pv_model.MIN_ELEVATION_DEG
    assert worker.learned_share(curve, 52.52, 13.40) == 0.75


def test_a_live_curve_missing_a_quarter_hour_scores_no_live_day_and_the_kept_ones_still_count(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "latest", start, 300.0)
    del store.curves["latest"][start + 12 * 3600]
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert [entry for entry in store.accuracy_written if entry[:2] == ("2026-06-14", "latest")] == []
    assert ("2026-06-14", "latest", "pv") in store.unscored_written
    assert [entry for entry in store.accuracy_written if entry[:3] == ("2026-06-14", "dayahead", "pv")] == [("2026-06-14", "dayahead", "pv", 4.0, 1.0, False)]


def test_a_half_hour_live_curve_is_summed_in_its_own_steps(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-14": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    store.curves["latest"] = {start + step * 1800: {"pv_w": 1000.0 if 20 <= step < 24 else 0.0, "load_w": 500.0} for step in range(48)}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-14", "latest", "pv", 2.0, 1.0, False) in store.accuracy_written
    assert ("2026-06-14", "latest", "load", 12.0, 2.0, False) in store.accuracy_written


def test_a_live_day_without_a_kept_forecast_takes_the_live_days_sky_and_this_place(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"latest": {"2026-06-14": {"pv_kwh_p50": 9.0, "load_kwh_p50": 9.0, "sky": "overcast"}}}
    start = int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "latest", start, 100.0)
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    pv = ("2026-06-14", "latest", "pv", 2.4, 1.0, False)
    assert pv in store.accuracy_written
    assert store.accuracy_sky[("2026-06-14", "latest", "pv")] == "overcast"
    assert store.accuracy_places[store.accuracy_written.index(pv)] == instance.place


def test_a_day_scored_before_its_live_forecast_was_is_scored_again_with_it_and_keeps_its_left_out_mark(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-10": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    store.unscored_live = {"2026-06-10": True}
    start = int(datetime(2026, 6, 10, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "latest", start, 250.0)
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-10", "latest", "pv", 6.0, 1.0, True) in store.accuracy_written
    assert ("2026-06-10", "latest", "load", 12.0, 2.0, False) in store.accuracy_written
    assert ("2026-06-10", "dayahead", "pv", 4.0, 1.0, True) in store.accuracy_written


def test_a_day_the_live_forecast_cannot_score_is_marked_once_and_left_at_every_later_start(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-10": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    store.unscored_live = {"2026-06-10": False}
    start = int(datetime(2026, 6, 10, tzinfo=BERLIN).timestamp())
    _kept_curve(store, "latest", start, 250.0)
    del store.curves["latest"][start + 9 * 3600]

    for restart in range(3):
        instance, _clock, _store, _weather = _worker(tmp_path, now + restart * 60, store=store)
        instance.tick()

    assert [entry for entry in store.accuracy_written if entry[:3] == ("2026-06-10", "dayahead", "pv")] == [("2026-06-10", "dayahead", "pv", 4.0, 1.0, False)]
    assert [entry for entry in store.unscored_written if entry[0] == "2026-06-10"] == [("2026-06-10", "latest", "pv"), ("2026-06-10", "latest", "load")]


def test_the_days_scored_before_their_hours_are_scored_again_a_few_per_tick_after_the_night(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    dates = [f"2026-06-{day:02d}" for day in range(1, 14)]
    store.days = {"dayahead": {date: {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"} for date in dates}}
    store.unscored_hours = {date: False for date in dates}
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    rescored = {date for date, issued, kind, *_rest in store.accuracy_written if date in dates}
    assert rescored == set(dates[-worker.RESCORE_CHUNK_DAYS:])
    store.unscored_hours = {date: False for date in dates[: -worker.RESCORE_CHUNK_DAYS]}
    clock["now"] = now + 60
    instance.tick()
    assert {date for date, *_rest in store.accuracy_written if date in dates} == set(dates[-worker.RESCORE_CHUNK_DAYS:])
    clock["now"] = now + 601
    instance.tick()
    assert {date for date, *_rest in store.accuracy_written if date in dates} == set(dates)


def test_no_day_is_scored_again_before_the_night_scored_yesterday(tmp_path):
    now = _utc(2026, 6, 14, 22, 30)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-10": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    store.unscored_hours = {"2026-06-10": False}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert not [entry for entry in store.accuracy_written if entry[0] == "2026-06-10"]



def test_a_day_whose_hours_cannot_be_scored_is_tried_once_and_then_left(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    dates = [f"2026-06-{day:02d}" for day in range(1, 11)]
    store.days = {"dayahead": {date: {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"} for date in dates}}
    store.unscored_hours = {date: False for date in dates}
    asked = []
    measured = store.energy_since

    def energy_since(start, stop):
        if start >= int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp()):
            return measured(start, stop)
        asked.append(start)
        return {}

    store.energy_since = energy_since
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()
    clock["now"] = now + 601
    instance.tick()
    instance._due["rescore"] = 0
    clock["now"] = now + 1202
    instance.tick()

    assert len(asked) == len(set(asked)) == len(dates)


def test_hours_are_scored_again_no_further_back_than_the_minute_bucket_keeps(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)
    instance.influx_config = {**instance.influx_config, "retention": {"one_minute_days": 10}}

    instance.tick()

    assert store.unscored_asked == [8 * 86400]


def test_a_minute_bucket_kept_two_days_or_less_scores_no_day_again(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.unscored_hours = {"2026-06-14": False}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)
    instance.influx_config = {**instance.influx_config, "retention": {"one_minute_days": 2}}

    instance.tick()

    assert store.unscored_asked == []


def test_a_day_scored_again_keeps_the_left_out_mark_it_was_scored_with(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-10": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}, "2026-06-11": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    store.unscored_hours = {"2026-06-10": True, "2026-06-11": False}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert ("2026-06-10", "dayahead", "pv", 4.0, 1.0, True) in store.accuracy_written
    assert ("2026-06-11", "dayahead", "pv", 4.0, 1.0, False) in store.accuracy_written



def test_a_day_scored_again_marks_a_morning_forecast_kept_late(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    _stored_day(store, "intraday", "2026-06-10", _utc(2026, 6, 10, 11, 0), _utc(2026, 6, 10, 11, 0))
    _stored_day(store, "intraday", "2026-06-11", _utc(2026, 6, 11, 4, 5), _utc(2026, 6, 11, 4, 5))
    store.unscored_hours = {"2026-06-10": False, "2026-06-11": False}
    instance, _clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()

    assert store.accuracy_late[("2026-06-10", "intraday", "pv")] is True
    assert store.accuracy_late[("2026-06-10", "intraday", "load")] is True
    assert store.accuracy_late[("2026-06-11", "intraday", "pv")] is False


def test_a_day_whose_scoring_failed_is_scored_again_after_the_pause(tmp_path):
    now = _utc(2026, 6, 15, 8, 0)
    store = FakeStore(now)
    store.days = {"dayahead": {"2026-06-11": {"pv_kwh_p50": 4.0, "load_kwh_p50": 8.0, "sky": "clear"}}}
    store.unscored_hours = {"2026-06-11": False}
    measured = store.hourly_energy
    failures = [RuntimeError("influx timed out")]

    def hourly_energy(start, stop):
        if start < int(datetime(2026, 6, 14, tzinfo=BERLIN).timestamp()) and failures:
            raise failures.pop()
        return measured(start, stop)

    store.hourly_energy = hourly_energy
    instance, clock, _store, _weather = _worker(tmp_path, now, store=store)

    instance.tick()
    assert not [entry for entry in store.accuracy_written if entry[0] == "2026-06-11"]
    clock["now"] = now + 3600
    instance.tick()

    assert ("2026-06-11", "dayahead", "pv", 4.0, 1.0, False) in store.accuracy_written

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast while the EMS runs: its worker follows the settings without a restart.

Each ``follow()`` is one check, driven by hand; the workers are fakes that
record what was asked of them, so every interleaving is a fixed sequence.
"""

import logging

import pytest

from ems.config import forecast_over, normalize_forecast_config
from ems.forecast.service import ForecastService, worker_starter

pytestmark = pytest.mark.unit


class FakeWorker:
    def __init__(self, settings, *, ends=True):
        self.settings = settings
        self.stopped = 0
        self.ends = ends

    def stop(self, timeout=2.0):
        self.stopped += 1

    def alive(self):
        return self.stopped > 0 and not self.ends


class Harness:
    def __init__(self, settings):
        self.settings = settings
        self.started = []
        self.fail = None
        self.ends = True
        self.service = ForecastService(lambda: self.settings, self._start)

    def _start(self, settings):
        if self.fail is not None:
            raise self.fail
        worker = FakeWorker(settings, ends=self.ends)
        self.started.append(worker)
        return worker


def _on(**changes):
    return {**normalize_forecast_config({"enabled": True, "latitude": 52.5, "longitude": 13.4}), **changes}


def test_switched_on_it_starts_one_worker_and_keeps_it_while_nothing_changes():
    harness = Harness(_on())

    for _ in range(3):
        harness.service.follow()

    assert len(harness.started) == 1
    assert harness.service.worker is harness.started[0]
    assert harness.started[0].settings == _on()


def test_switched_off_its_worker_stops_and_none_starts():
    harness = Harness(_on())
    harness.service.follow()

    harness.settings = _on(enabled=False)
    harness.service.follow()
    harness.service.follow()

    assert harness.started[0].stopped == 1
    assert harness.service.worker is None
    assert len(harness.started) == 1


def test_a_changed_setting_replaces_the_worker_with_one_that_runs_it():
    harness = Harness(_on())
    harness.service.follow()

    harness.settings = _on(latitude=48.14, longitude=11.58)
    harness.service.follow()

    first, second = harness.started
    assert first.stopped == 1
    assert (second.settings["latitude"], second.settings["longitude"]) == (48.14, 11.58)
    assert harness.service.worker is second


def test_a_new_name_for_the_same_place_keeps_the_worker():
    harness = Harness(_on(place_name="Berlin, Land Berlin, DE"))
    harness.service.follow()

    harness.settings = _on(place_name="Berlin Mitte, Berlin, DE")
    harness.service.follow()

    assert len(harness.started) == 1
    assert harness.started[0].stopped == 0


def test_a_name_that_names_another_country_restarts_the_worker_with_its_weather_models():
    """The country after the name picks the weather models (``weather.place_country``)."""

    harness = Harness(_on(place_name="Berlin, Land Berlin, DE"))
    harness.service.follow()

    harness.settings = _on(place_name="Berlin")
    harness.service.follow()

    assert len(harness.started) == 2
    assert harness.started[0].stopped == 1


def test_where_the_place_search_looks_keeps_the_worker():
    harness = Harness(_on())
    harness.service.follow()

    harness.settings = _on(nominatim_enabled=False, nominatim_url="https://nominatim.example.org/search")
    harness.service.follow()

    assert len(harness.started) == 1
    assert harness.started[0].stopped == 0


def test_a_worker_still_inside_its_tick_is_waited_for_before_the_next_starts():
    """Interleaving: the change arrives, the old worker does not end within its stop, two checks later it has."""

    harness = Harness(_on())
    harness.ends = False
    harness.service.follow()
    old = harness.started[0]

    harness.settings = _on(history_days=90)
    harness.service.follow()
    assert old.stopped == 1 and len(harness.started) == 1

    harness.service.follow()
    assert len(harness.started) == 1

    old.ends = True
    harness.service.follow()
    assert len(harness.started) == 2
    assert harness.service.worker.settings["history_days"] == 90


def test_a_start_that_fails_is_tried_again_only_for_other_settings(caplog):
    harness = Harness(_on())
    harness.fail = RuntimeError("no thread")
    with caplog.at_level(logging.WARNING):
        harness.service.follow()
        harness.service.follow()
    assert harness.service.worker is None
    assert sum("forecast_start_failed" in record.getMessage() for record in caplog.records) == 1

    harness.fail = None
    harness.service.follow()
    assert harness.started == []

    harness.settings = _on(enabled=False)
    harness.service.follow()
    harness.settings = _on()
    harness.service.follow()
    assert len(harness.started) == 1


def test_settings_that_cannot_be_read_leave_the_worker_running_and_are_named_once(caplog):
    harness = Harness(_on())
    harness.service.follow()

    def unreadable():
        raise RuntimeError("runtime state locked")

    harness.service._read_settings = unreadable
    with caplog.at_level(logging.WARNING):
        harness.service.follow()
        harness.service.follow()

    assert harness.started[0].stopped == 0
    assert sum("forecast_settings_unreadable" in record.getMessage() for record in caplog.records) == 1


def test_stop_ends_the_worker_and_one_still_ending():
    harness = Harness(_on())
    harness.ends = False
    harness.service.follow()
    harness.settings = _on(history_days=90)
    harness.service.follow()
    ending = harness.started[0]

    harness.service.stop()

    assert ending.stopped == 2


def test_the_runtime_state_decides_over_the_config_and_a_value_it_cannot_read_gives_way():
    config = {"enabled": False, "latitude": 50.0, "longitude": 8.0, "history_days": 200}
    runtime = {"forecast": {"enabled": True, "latitude": 52.52, "longitude": "east", "history_days": 90, "publish": {"broker": "Home Broker"}}}

    settings = forecast_over(config, runtime)

    assert settings["enabled"] is True
    assert (settings["latitude"], settings["longitude"]) == (52.52, 8.0)
    assert settings["history_days"] == 90
    assert settings["publish"]["broker"] == "Home Broker"


def test_a_stopped_service_starts_no_worker_on_a_last_check():
    """Interleaving: stop() returns while the service's thread still runs one more follow()."""

    harness = Harness(_on())
    harness.service.stop()

    harness.service.follow()

    assert harness.started == []


def test_a_worker_that_fails_to_start_leaves_no_publisher_open():
    closed = []
    publisher = type("Publisher", (), {"close": lambda self: closed.append(True)})()

    def broken(settings, held):
        raise RuntimeError("no thread")

    start = worker_starter(lambda settings: publisher, broken)

    with pytest.raises(RuntimeError):
        start(_on())
    assert closed == [True]

    started = []
    worker = type("Worker", (), {"start": lambda self: started.append(True)})()
    assert worker_starter(lambda settings: None, lambda settings, held: worker)(_on()) is worker
    assert started == [True]


def test_a_worker_start_first_wakes_the_schema_keeper():
    from ems.forecast.service import waking

    seen = []
    start = waking(lambda settings: seen.append(("start", settings)) or "worker", lambda: seen.append(("wake",)))

    assert start({"enabled": True}) == "worker"
    assert seen == [("wake",), ("start", {"enabled": True})]


def test_the_ems_plans_the_forecasts_schema_by_the_forecasts_switch():
    """The keeper and the writer's gap check both ask the forecast's switch, and a worker start wakes the keeper."""

    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8"))
    calls = {
        node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None): node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }

    for name in ("start_schema_keeper", "InfluxTelemetryWriter"):
        assert "forecast_wanted" in {keyword.arg for keyword in calls[name].keywords}, name
    assert any(isinstance(argument, ast.Call) and getattr(argument.func, "id", None) == "waking" for argument in calls["ForecastService"].args)

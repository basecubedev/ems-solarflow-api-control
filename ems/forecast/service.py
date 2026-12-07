# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast while the EMS runs: its worker follows the settings without a restart.

The forecast's settings are operating values (``ems.config.forecast_over``,
the runtime state's over the config's). Switched on, a worker starts; switched
off, it stops; any other change stops it and starts a new one with the new
settings, as a start of the EMS did. A worker still inside a tick finishes it
before the next one starts, so two never write at once. The service checks
the settings on a thread of its own every ``POLL_SECONDS``; the control loop
never waits on it. Import-side-effect-free.
"""

import copy
import logging
import threading

from ems.forecast.weather import place_country
from ems.logging_utils import log_event

POLL_SECONDS = 5.0
SHOWN_ONLY = frozenset({"place_name", "nominatim_enabled", "nominatim_url"})
"""Settings the worker never reads but for the country the name ends with: a change to them alone keeps it running."""


def _running(settings):
    """The settings the worker runs on: those it reads, and the country its weather models follow from the name."""

    if not isinstance(settings, dict):
        return settings
    running = {key: value for key, value in settings.items() if key not in SHOWN_ONLY}
    running["weather_country"] = place_country(settings.get("place_name"))
    return running


def worker_starter(build_publisher, build_worker):
    """``start_worker`` for the service: the settings' publisher and a worker with it, started.

    A publisher whose worker never started is closed again, so a failed start
    leaves no MQTT connection behind.
    """

    def start(settings):
        publisher = build_publisher(settings)
        try:
            worker = build_worker(settings, publisher)
            worker.start()
        except Exception:
            if publisher is not None:
                publisher.close()
            raise
        return worker

    return start


def waking(start_worker, wake):
    """``start_worker`` that calls ``wake`` first, so the schema keeper makes the forecast's buckets as its worker starts."""

    def start(settings):
        wake()
        return start_worker(settings)

    return start


class ForecastService:
    """Keeps one forecast worker running as ``read_settings()`` asks; ``start_worker(settings)`` starts one."""

    def __init__(self, read_settings, start_worker, *, poll_seconds=POLL_SECONDS, stop_timeout=2.0):
        self._read_settings = read_settings
        self._start_worker = start_worker
        self._poll_seconds = poll_seconds
        self._stop_timeout = stop_timeout
        self._stop = threading.Event()
        self._thread = None
        self.worker = None
        self.settings = None
        self._ending = None
        self._failed = None
        self._unreadable = False

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="forecast-service", daemon=True)
        self._thread.start()

    def stop(self, timeout=2.0):
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            self._thread = None
        for worker in (self.worker, self._ending):
            if worker is not None:
                worker.stop(timeout=timeout)

    def _run(self):
        while not self._stop.is_set():
            self.follow()
            self._stop.wait(self._poll_seconds)

    def follow(self):
        """One check: the worker the settings ask for, started, stopped or replaced."""

        try:
            settings = copy.deepcopy(self._read_settings())
        except Exception as exc:
            if not self._unreadable:
                log_event(logging.WARNING, "forecast_settings_unreadable", error=type(exc).__name__)
            self._unreadable = True
            return
        self._unreadable = False
        wanted = settings if isinstance(settings, dict) and settings.get("enabled") is True else None
        if wanted is None:
            self._failed = None
        if self.worker is not None and _running(wanted) != _running(self.settings):
            self.worker.stop(timeout=self._stop_timeout)
            self._ending, self.worker = self.worker, None
            self.settings = None
            log_event(logging.INFO, "forecast_stopped" if wanted is None else "forecast_settings_changed")
        if self._ending is not None:
            if self._ending.alive():
                return
            self._ending = None
        if self.worker is not None or wanted is None or _running(wanted) == _running(self._failed) or self._stop.is_set():
            return
        try:
            self.worker = self._start_worker(wanted)
        except Exception as exc:
            self._failed = wanted
            log_event(logging.WARNING, "forecast_start_failed", error=type(exc).__name__, detail=str(exc)[:200])
            return
        self.settings = wanted
        self._failed = None

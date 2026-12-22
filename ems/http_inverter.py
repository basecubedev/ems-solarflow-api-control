# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inverters read over a local web API, each on a thread of its own, never controlled.

An OpenDTU, an AhoyDTU and an APsystems EZ1 answer one inverter's output and
the power of each PV input over HTTP. :class:`HttpInverterReader` reads one of
them every ``POLL_SECONDS``, backs off when it does not answer and keeps the
last result, which the control loop only takes; a subclass says how its device
is asked (:meth:`HttpInverterReader._read`). :class:`HttpInverterRuntime`
tiles them for the dashboard and the history. Only ``GET`` is ever sent.
"""

import logging
import math
import threading
import time
from dataclasses import dataclass

import requests

from ems.logging_utils import log_event
from ems.models import DeviceState

CONNECT_TIMEOUT_SECONDS = 1.0
READ_TIMEOUT_SECONDS = 2.0
MAXIMUM_RETRY_SECONDS = 30.0
POLL_SECONDS = 5.0
RESULT_STALE_SECONDS = 30.0
DUSK_OUTPUT_W = 25.0
CLOSE_SECONDS = CONNECT_TIMEOUT_SECONDS + READ_TIMEOUT_SECONDS + 1.0
PLAUSIBLE_POWER_W = (-100.0, 100000.0)
PV_INPUT_SLOTS = 4


class InverterAnswerError(ValueError):
    """The device answered, but not with a reading of the configured inverter."""


def plausible_power(value):
    """``value`` as watts when it is a finite number in the plausible range, else ``None``."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    low, high = PLAUSIBLE_POWER_W
    return number if math.isfinite(number) and low <= number <= high else None


@dataclass(frozen=True)
class InverterReading:
    """One inverter as its device last reported it."""

    serial: str
    reachable: bool
    data_age_seconds: float | None
    output_w: float
    pv_inputs_w: tuple
    limit_w: float | None

    @property
    def solar_w(self):
        return float(sum(value for value in self.pv_inputs_w if value is not None))


def inverter_device_state(reading):
    """The DeviceState a dashboard tile and the history read; all zero without a current reading."""

    reading_inputs = [value or 0.0 for value in reading.pv_inputs_w] if reading else []
    slots = (reading_inputs + [0.0] * PV_INPUT_SLOTS)[:PV_INPUT_SLOTS]
    return DeviceState(
        soc=0,
        min_soc=0,
        max_soc=0,
        solar=reading.solar_w if reading else 0,
        output=reading.output_w if reading else 0,
        pack_in=0,
        pack_out=0,
        temp=None,
        voltage=None,
        rssi=0,
        remain_minutes=0,
        solar1=slots[0],
        solar2=slots[1],
        solar3=slots[2],
        solar4=slots[3],
        output_limit=(reading.limit_w or 0) if reading else 0,
        soc_limit=0,
        pack_state=0,
        fault_level=0,
        smart_mode=0,
        grid_off_mode=0,
        ac_mode=0,
        ac_status=0,
        dc_status=0,
        grid_state=0,
        pack_num=0,
        pv_inputs_reported=tuple(
            index < len(reading_inputs) and reading.pv_inputs_w[index] is not None
            for index in range(PV_INPUT_SLOTS)
        ),
    )


def history_fields(reading):
    """The fields the history records for a current reading: what the inverter reports, nothing in its place."""

    fields = ["output", "solar"]
    fields += [
        f"solar{index}"
        for index, value in enumerate(reading.pv_inputs_w[:PV_INPUT_SLOTS], start=1)
        if value is not None
    ]
    if reading.limit_w is not None:
        fields.append("output_limit")
    return tuple(fields)


@dataclass(frozen=True)
class InverterStatus:
    """What the last read of one inverter found.

    ``measured_zero`` is an answer that the inverter is off after it last
    produced at most ``DUSK_OUTPUT_W``, as every night: a DTU that no longer
    reaches it, or a device that goes silent with its panels. Its 0 W is a
    measurement, so the device is offline without making the cycle
    unmeasured. One lost while it produced more, a radio link gone in daylight,
    and a failed or out-of-date read are unmeasured.
    """

    reading: InverterReading | None
    online: bool
    measured_zero: bool
    error: str | None
    taken: float | None


class HttpInverterReader:
    """One configured inverter, read over its device's web API on a thread of its own.

    The control loop only takes the last result (:meth:`status`), so a slow or
    unreachable device, or a host name that takes long to resolve, never holds
    a cycle up. A result older than ``RESULT_STALE_SECONDS`` counts as no read.

    A subclass names its log events and thread (``EVENT``), says what it is
    called in an error (``LABEL``), how it is asked (:meth:`_read`) and what it
    forgets after a failed read (:meth:`_forget`). ``SILENT_WHEN_OFF`` marks a
    device that, being the inverter itself, stops answering at night: a
    connection it refuses or lets time out after it answered, last with at most
    ``DUSK_OUTPUT_W``, is then its 0 W. One that has not answered since the
    start is not measured, as a wrong address or a switched-off API look the
    same.
    """

    EVENT = "http_inverter"
    LABEL = "the device"
    SILENT_WHEN_OFF = False

    def __init__(self, settings, *, session=None, clock=time.monotonic):
        self.name = settings["name"]
        self.host = settings["host"]
        self.port = settings["port"]
        self.max_age_seconds = settings.get("max_age_seconds")
        self._session = session or requests.Session()
        self._clock = clock
        self._lock = threading.Lock()
        self._status = InverterStatus(None, False, False, "not read yet", None)
        self.consecutive_failures = 0
        self._last_output_w = None
        self._stop = threading.Event()
        self._thread = None

    @property
    def base_url(self):
        return f"http://{self.host}:{self.port}"

    def status(self):
        with self._lock:
            status = self._status
        if status.taken is None or self._clock() - status.taken > RESULT_STALE_SECONDS:
            return InverterStatus(None, False, False, status.error or "no answer for a while", status.taken)
        return status

    def start(self):
        if self._thread is None:
            thread_name = f"{self.EVENT.replace('_', '-')}-{self.name}"
            self._thread = threading.Thread(target=self._run, name=thread_name, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def join(self, deadline):
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        self._session.close()

    def close(self):
        self.stop()
        self.join(time.monotonic() + CLOSE_SECONDS)

    def _run(self):
        while not self._stop.is_set():
            try:
                delay = self.poll_once()
            except Exception as exc:
                log_event(logging.ERROR, f"{self.EVENT}_reader_failed", device=self.name, error_type=type(exc).__name__, error=exc)
                delay = MAXIMUM_RETRY_SECONDS
            self._stop.wait(delay)

    def poll_once(self):
        """Read the inverter once and keep what was found; the seconds until the next read."""

        try:
            reading = self._read()
        except Exception as exc:
            return self._failed(exc)
        return self._succeeded(reading)

    def _get_json(self, path, params=None):
        response = self._session.get(
            f"{self.base_url}{path}", params=params, timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
        )
        self._refused(response)
        response.raise_for_status()
        return response.json()

    def _refused(self, response):
        """Raise for an answer that refuses the read, with what the operator can do about it."""

    def _read(self):
        raise NotImplementedError

    def _forget(self):
        """Drop what a read learned for the next ones, after a failed read."""

    def _keep(self, status):
        with self._lock:
            self._status = status

    def _off_at_dusk(self):
        return (self._last_output_w or 0.0) <= DUSK_OUTPUT_W

    def _succeeded(self, reading):
        if self.consecutive_failures:
            log_event(logging.INFO, f"{self.EVENT}_recovered", device=self.name, failed_reads=self.consecutive_failures)
        self.consecutive_failures = 0
        age = reading.data_age_seconds
        current = reading.reachable and age is not None and (self.max_age_seconds is None or age <= self.max_age_seconds)
        measured_zero = not reading.reachable and self._off_at_dusk()
        if current:
            error = None
            self._last_output_w = reading.output_w
        elif not reading.reachable:
            error = f"{self.LABEL} does not reach the inverter"
        elif age is None:
            error = f"{self.LABEL} does not say when it last heard from the inverter"
        else:
            error = f"{self.LABEL}'s last answer from the inverter is {age} s old"
        self._keep(InverterStatus(reading if current else None, current, measured_zero, error, self._clock()))
        return POLL_SECONDS

    def _failed(self, exc):
        self.consecutive_failures += 1
        self._forget()
        silent = isinstance(exc, (requests.ConnectionError, requests.Timeout))
        measured_zero = self.SILENT_WHEN_OFF and silent and self._last_output_w is not None and self._off_at_dusk()
        self._keep(InverterStatus(None, False, measured_zero, str(exc), self._clock()))
        if self.consecutive_failures == 1 and not measured_zero:
            log_event(
                logging.WARNING,
                f"{self.EVENT}_read_error",
                device=self.name,
                host=self.host,
                port=self.port,
                error_type=type(exc).__name__,
                error=exc,
            )
        return min(2 ** min(self.consecutive_failures - 1, 16), MAXIMUM_RETRY_SECONDS)


class HttpInverterRuntime:
    """The entries of ``devices[]`` of one such kind, each read on a thread of its own.

    They are never controller devices: nothing here allocates, limits,
    reconciles or writes. The dashboard and the history read :meth:`tiles`
    beside the controlled devices, under ``source=read_only`` like a device the
    MQTT mapping reads, so a series written that way goes on under the same name.
    """

    def __init__(self, devices):
        self._devices = list(devices)

    @property
    def names(self):
        return [device.name for device in self._devices]

    def refresh(self):
        for device in self._devices:
            device.start()

    def close(self):
        """Stop every reader, then wait for them against one deadline."""

        for device in self._devices:
            device.stop()
        deadline = time.monotonic() + CLOSE_SECONDS
        for device in self._devices:
            device.join(deadline)

    def tiles(self):
        tiles = []
        for device in self._devices:
            status = device.status()
            reading = status.reading
            fields = {
                "output_limit_applicable": reading is not None and reading.limit_w is not None,
                "firmware_status_applicable": False,
            }
            if reading is not None:
                fields["pv_inputs_w"] = [None if value is None else round(value, 1) for value in reading.pv_inputs_w]
            tile = {
                "name": device.name,
                "source": "read_only",
                "online": status.online,
                "measured_offline": status.measured_zero,
                "state": inverter_device_state(reading),
                "has_reading": reading is not None,
                "soc_reported": False,
                "hardware": {"pv": True, "battery": False},
                "fields": fields,
            }
            if reading is not None:
                tile["history_fields"] = history_fields(reading)
            tiles.append(tile)
        return tiles


def build_http_inverter_runtime(device_configs, *, kind, settings, reader, runtime, session_factory=requests.Session):
    """The runtime for the enabled ``devices[]`` entries of ``kind``, or ``None`` if there are none."""

    from ems.read_only_devices import device_config_type
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    devices = [
        reader(settings(item), session=session_factory())
        for item in device_configs or ()
        if device_config_type(item) == kind and config_entry_enabled(item)
    ]
    return runtime(devices) if devices else None

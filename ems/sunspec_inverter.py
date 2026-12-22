# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""PV inverters read through their SunSpec models over Modbus TCP, never controlled.

Each inverter is read every ``POLL_SECONDS`` on a thread of its own, and one
that does not answer backs off; the control loop only takes the last result.
The read goes over the endpoint's :class:`ems.sunspec.SunSpecLink`, which a
SunSpec meter at the same endpoint shares, and the client underneath cannot
send a write.
"""

import logging
import threading
import time
from dataclasses import dataclass

from ems.logging_utils import log_event
from ems.models import DeviceState
from ems.sunspec import SunSpecLinks, locate_inverter, read_inverter

POLL_SECONDS = 5.0
RESULT_STALE_SECONDS = 30.0
MAXIMUM_RETRY_SECONDS = 30.0
CLOSE_SECONDS = 4.0
PV_INPUT_SLOTS = 4


@dataclass(frozen=True)
class SunSpecInverterStatus:
    """What the last read of one inverter found."""

    reading: object | None
    online: bool
    error: str | None
    taken: float | None


def sunspec_device_state(reading):
    """The DeviceState a dashboard tile and the history read; all zero without a current reading.

    An inverter that reports no PV power has its AC power stand for its PV:
    everything a PV inverter puts out came from its panels.
    """

    inputs = [value or 0.0 for value in reading.pv_inputs_w] if reading else []
    slots = (inputs + [0.0] * PV_INPUT_SLOTS)[:PV_INPUT_SLOTS]
    solar = 0.0
    if reading is not None:
        solar = reading.solar_w if reading.solar_w is not None else max(reading.output_w, 0.0)
    return DeviceState(
        soc=0,
        min_soc=0,
        max_soc=0,
        solar=solar,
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
        output_limit=0,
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
            index < len(inputs) and reading.pv_inputs_w[index] is not None for index in range(PV_INPUT_SLOTS)
        ),
    )


def history_fields(reading):
    """The fields the history records for a current reading: what the inverter reports, nothing in its place."""

    fields = ["output"]
    if reading.solar_w is not None:
        fields.append("solar")
    fields += [
        f"solar{index}"
        for index, value in enumerate(reading.pv_inputs_w[:PV_INPUT_SLOTS], start=1)
        if value is not None
    ]
    return tuple(fields)


class SunSpecInverterDevice:
    """One configured inverter, read over its endpoint's link on a thread of its own.

    The control loop only takes the last result (:meth:`status`), so an
    inverter that is slow to answer, or unreachable, never holds a cycle up. A
    result older than ``RESULT_STALE_SECONDS`` counts as no read. The models
    are looked up once and again after a failed read.

    ``locate`` and ``read`` say how the inverter is read, its SunSpec models
    by default; an inverter with its maker's own register map passes its own,
    and ``event`` names its log events and thread.
    """

    def __init__(self, settings, link, *, clock=time.monotonic, locate=locate_inverter, read=read_inverter, event="sunspec_modbus"):
        """``link`` reads the inverter's unit ID, as :meth:`ems.sunspec.SunSpecLink.unit` hands one out."""

        self.name = settings["name"]
        self._locate = locate
        self._read = read
        self.event = event
        self.host = settings["host"]
        self.port = settings["port"]
        self.unit_id = settings["unit_id"]
        self._link = link
        self._clock = clock
        self._models = None
        self._lock = threading.Lock()
        self._status = SunSpecInverterStatus(None, False, "not read yet", None)
        self.consecutive_failures = 0
        self._stop = threading.Event()
        self._thread = None

    @property
    def endpoint(self):
        return f"{self.host}:{self.port} unit {self.unit_id}"

    def status(self):
        with self._lock:
            status = self._status
        if status.taken is None or self._clock() - status.taken > RESULT_STALE_SECONDS:
            return SunSpecInverterStatus(None, False, status.error or "no answer for a while", status.taken)
        return status

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"{self.event.replace('_', '-')}-{self.name}", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def join(self, deadline):
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))

    def _run(self):
        while not self._stop.is_set():
            try:
                delay = self.poll_once()
            except Exception as exc:
                log_event(logging.ERROR, f"{self.event}_reader_failed", device=self.name, error_type=type(exc).__name__, error=exc)
                delay = MAXIMUM_RETRY_SECONDS
            self._stop.wait(delay)

    def poll_once(self):
        """Read the inverter once and keep what was found; the seconds until the next read."""

        try:
            if self._models is None:
                self._models = self._locate(self._link)
            reading = self._read(self._link, self._models)
        except Exception as exc:
            self._models = None
            return self._failed(exc)
        return self._succeeded(reading)

    def _keep(self, status):
        with self._lock:
            self._status = status

    def _succeeded(self, reading):
        if self.consecutive_failures:
            log_event(logging.INFO, f"{self.event}_recovered", device=self.name, failed_reads=self.consecutive_failures)
        self.consecutive_failures = 0
        self._keep(SunSpecInverterStatus(reading, True, None, self._clock()))
        return POLL_SECONDS

    def _failed(self, exc):
        self.consecutive_failures += 1
        self._keep(SunSpecInverterStatus(None, False, str(exc), self._clock()))
        if self.consecutive_failures == 1:
            log_event(
                logging.WARNING,
                f"{self.event}_read_error",
                device=self.name,
                endpoint=self.endpoint,
                error_type=type(exc).__name__,
                error=exc,
            )
        return min(2 ** min(self.consecutive_failures - 1, 16), MAXIMUM_RETRY_SECONDS)


class SunSpecInverterRuntime:
    """The ``sunspec_modbus`` entries of ``devices[]``, each read on a thread of its own.

    They are never controller devices: nothing here allocates, limits,
    reconciles or writes. The dashboard and the history read :meth:`tiles`
    beside the controlled devices, under ``source=read_only``.
    """

    def __init__(self, devices, *, owned_links=None):
        self._devices = list(devices)
        self._owned_links = owned_links

    @property
    def names(self):
        return [device.name for device in self._devices]

    def refresh(self):
        for device in self._devices:
            device.start()

    def close(self):
        """Stop every reader, then wait for them against one deadline; close the links it opened itself."""

        for device in self._devices:
            device.stop()
        deadline = time.monotonic() + CLOSE_SECONDS
        for device in self._devices:
            device.join(deadline)
        if self._owned_links is not None:
            self._owned_links.close()

    def tiles(self):
        tiles = []
        for device in self._devices:
            status = device.status()
            reading = status.reading
            fields = {"output_limit_applicable": False, "firmware_status_applicable": False}
            if reading is not None:
                fields["pv_inputs_w"] = [None if value is None else round(value, 1) for value in reading.pv_inputs_w]
            tile = {
                "name": device.name,
                "source": "read_only",
                "online": status.online,
                "state": sunspec_device_state(reading),
                "has_reading": reading is not None,
                "soc_reported": False,
                "hardware": {"pv": True, "battery": False},
                "fields": fields,
            }
            if reading is not None:
                tile["history_fields"] = history_fields(reading)
            tiles.append(tile)
        return tiles


def build_sunspec_inverter_runtime(device_configs, links=None):
    """Build the runtime for the enabled SunSpec inverter entries, or ``None`` if there are none."""

    from ems.config import sunspec_modbus_device_settings
    from ems.read_only_devices import is_sunspec_modbus_device_config
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    owned = SunSpecLinks() if links is None else None
    links = links if links is not None else owned
    devices = []
    for item in device_configs or ():
        if not is_sunspec_modbus_device_config(item) or not config_entry_enabled(item):
            continue
        settings = sunspec_modbus_device_settings(item)
        link = links.link(settings["host"], settings["port"]).unit(settings["unit_id"])
        devices.append(SunSpecInverterDevice(settings, link))
    return SunSpecInverterRuntime(devices, owned_links=owned) if devices else None

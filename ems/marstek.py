# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A Marstek Venus battery over the Marstek Local API: read always, controlled only behind its own write gate.

The Local API (Marstek's document, Rev 3.1.2) is JSON over UDP, port 30000 by
default, switched on in the Marstek app. A request is ``{"id", "method",
"params"}``, the answer carries the same ``id`` and a ``result``. The EMS asks
``ES.GetStatus`` (state of charge, capacity, PV, grid and battery power) and
``Bat.GetStatus`` (whether the battery may charge and discharge, its
temperature), and controls the battery with ``ES.SetMode`` in ``Passive``
mode: a power and a countdown (``cd_time``) after which the battery stops
following it, so a target the EMS no longer renews ends by itself.

The document leaves the signs open. This module follows the community's reading
of the API: ``bat_power`` is positive while the battery charges,
``ongrid_power`` positive while the device draws from the grid, and a
``Passive`` power is negative to charge and positive to discharge -- the same
sign as the EMS's own targets. It is not confirmed on hardware.

The battery is said to stop answering when it is asked too often, so every
request to one device waits ``REQUEST_GAP_SECONDS`` after the last one, the
status is read every ``poll_seconds`` (60 s by default, never below 30 s, also
after a target), and a target is sent at most every ``MIN_WRITE_GAP_SECONDS``.
While the EMS may not command the battery -- control or the device switched
off, the write gate shut, the device kept from output by its role -- nothing is
renewed and the battery is handed back to its own ``Auto`` mode, as it is on a
clean stop. One worker thread per device does all of it
(:class:`ems.paced_battery.PacedBattery`): the control loop reads the last
status and hands over targets, and never waits on the network (``queued``,
then ``published`` through the dispatch observer). Import-side-effect-free.
"""

import itertools
import json
import socket
import threading
import time
from dataclasses import dataclass

from ems.models import DeviceCapabilities, DeviceState
from ems.paced_battery import PacedBattery, build_read_only_batteries

MARSTEK_DEVICE_TYPE = "marstek_venus"
FAMILY_MARSTEK = "marstek"
CONTROL_GATE = "marstek_local"
DEFAULT_PORT = 30000
REQUEST_TIMEOUT_SECONDS = 2.0
REQUEST_GAP_SECONDS = 1.0
DEFAULT_POLL_SECONDS = 60.0
MIN_POLL_SECONDS = 30.0
STALE_POLLS = 3
COUNTDOWN_SECONDS = 60
KEEPALIVE_SECONDS = 30.0
MIN_WRITE_GAP_SECONDS = 10.0
SETTLE_POLL_SECONDS = 5.0
MAXIMUM_RETRY_SECONDS = 120.0
MAX_PASSIVE_W = 10000
PLAUSIBLE_POWER_W = 20000.0


class MarstekError(Exception):
    """The device did not answer, or answered with an error or without a result."""


class MarstekUdp:
    """Requests to one Marstek device over UDP, one at a time and never closer than ``gap`` seconds apart."""

    def __init__(self, host, port=DEFAULT_PORT, *, timeout=REQUEST_TIMEOUT_SECONDS, gap=REQUEST_GAP_SECONDS,
                 socket_factory=socket.socket, clock=time.monotonic, sleep=time.sleep):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self.gap = float(gap)
        self._socket_factory = socket_factory
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._socket = None
        self._ids = itertools.count(1)
        self._last_request = None

    def _open(self):
        if self._socket is None:
            self._socket = self._socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
        return self._socket

    def call(self, method, params):
        """Send ``method`` with ``params``; return the ``result`` of the answer that carries the request's id."""

        with self._lock:
            if self._last_request is not None:
                wait = self._last_request + self.gap - self._clock()
                if wait > 0:
                    self._sleep(wait)
            request_id = next(self._ids) % 1000000 or next(self._ids)
            payload = json.dumps({"id": request_id, "method": method, "params": params}).encode("utf-8")
            sock = self._open()
            self._last_request = self._clock()
            try:
                sock.sendto(payload, (self.host, self.port))
                deadline = self._clock() + self.timeout
                while True:
                    remaining = deadline - self._clock()
                    if remaining <= 0:
                        raise MarstekError(f"{method}: no answer within {self.timeout:g} s")
                    sock.settimeout(remaining)
                    try:
                        data, _sender = sock.recvfrom(65535)
                    except TimeoutError:
                        raise MarstekError(f"{method}: no answer within {self.timeout:g} s") from None
                    try:
                        answer = json.loads(data.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        continue
                    if not isinstance(answer, dict) or answer.get("id") != request_id:
                        continue
                    if isinstance(answer.get("error"), dict):
                        error = answer["error"]
                        raise MarstekError(f"{method}: error {error.get('code')} {error.get('message', '')}".strip())
                    result = answer.get("result")
                    if not isinstance(result, dict):
                        raise MarstekError(f"{method}: answer without a result")
                    return result
            except OSError as exc:
                raise MarstekError(f"{method}: {exc}") from exc

    def close(self):
        with self._lock:
            if self._socket is not None:
                try:
                    self._socket.close()
                finally:
                    self._socket = None


def _number(result, key):
    value = result.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _power(result, key):
    value = _number(result, key)
    if value is None or abs(value) > PLAUSIBLE_POWER_W:
        return None
    return value


@dataclass(frozen=True)
class MarstekReading:
    """One status of a Marstek battery; signs as the community reads the API (see the module docstring)."""

    soc: float
    capacity_wh: float | None
    pv_w: float
    grid_w: float
    battery_w: float
    can_charge: bool | None
    can_discharge: bool | None
    temp_c: float | None

    @property
    def output_w(self):
        """What the device feeds the house: its grid-side power while it does not draw."""

        return max(0.0, -self.grid_w)

    @property
    def ac_input_w(self):
        """What the device draws from the grid to charge."""

        return max(0.0, self.grid_w)


def read_status(udp):
    """This moment's :class:`MarstekReading`: ``ES.GetStatus``, and ``Bat.GetStatus`` when the device answers it."""

    es = udp.call("ES.GetStatus", {"id": 0})
    soc = _number(es, "bat_soc")
    if soc is None or not 0 <= soc <= 100:
        raise MarstekError("ES.GetStatus: no state of charge")
    try:
        bat = udp.call("Bat.GetStatus", {"id": 0})
    except MarstekError:
        bat = {}
    charge_flag = bat.get("charg_flag")
    discharge_flag = bat.get("dischrg_flag")
    return MarstekReading(
        soc=soc,
        capacity_wh=_number(es, "bat_cap"),
        pv_w=max(0.0, _power(es, "pv_power") or 0.0),
        grid_w=_power(es, "ongrid_power") or 0.0,
        battery_w=_power(es, "bat_power") or 0.0,
        can_charge=charge_flag if isinstance(charge_flag, bool) else None,
        can_discharge=discharge_flag if isinstance(discharge_flag, bool) else None,
        temp_c=_number(bat, "bat_temp"),
    )


def device_state(reading, *, min_soc, max_soc, output_limit=0):
    """The neutral :class:`ems.models.DeviceState` of a reading; the fields only Zendure firmware sets stay at their defaults.

    ``output_limit`` is the feed-in target the EMS has the battery follow, so
    the loop tells a discharge it commanded from one that is not its own.
    """

    charge = max(0.0, reading.battery_w)
    discharge = max(0.0, -reading.battery_w)
    return DeviceState(
        soc=round(reading.soc), min_soc=min_soc, max_soc=max_soc, solar=round(reading.pv_w),
        output=round(reading.output_w), pack_in=round(discharge), pack_out=round(charge), temp=reading.temp_c,
        voltage=None, rssi=0, remain_minutes=0, solar1=round(reading.pv_w), solar2=0, solar3=0, solar4=0,
        output_limit=max(0, int(output_limit)), soc_limit=0, pack_state=1 if charge > 0 else 2 if discharge > 0 else 0, fault_level=0,
        smart_mode=0, grid_off_mode=0, ac_mode=0, ac_status=0, dc_status=0, grid_state=0, input_limit_w=0,
        grid_input=round(reading.ac_input_w), pack_num=1,
    )


AUTO_MODE = {"id": 0, "config": {"mode": "Auto", "auto_cfg": {"enable": 1}}}


def passive_mode(power_w, countdown_s=COUNTDOWN_SECONDS):
    """The ``ES.SetMode`` parameters that make the battery follow ``power_w`` (negative charges) for ``countdown_s`` seconds."""

    power = max(-MAX_PASSIVE_W, min(MAX_PASSIVE_W, int(round(power_w))))
    return {"id": 0, "config": {"mode": "Passive", "passive_cfg": {"power": power, "cd_time": int(countdown_s)}}}


class MarstekVenus(PacedBattery):
    """One Marstek battery as the control loop sees it (``ems.device_contract``), read and paced by a worker of its own.

    ``controlled`` is whether the EMS may hand it targets; a battery that is
    only read is never sent ``ES.SetMode``.
    """

    family = FAMILY_MARSTEK
    control_gate = CONTROL_GATE
    event_prefix = "marstek"
    transport_error = MarstekError
    refused_error = "set_result_false"
    write_failed_reason = "marstek_set_mode_failed"
    write_field = "passive"
    handed_back_event = "marstek_returned_to_auto"
    hand_back_failed_event = "marstek_return_to_auto_failed"
    default_port = DEFAULT_PORT
    default_rated_charge_power_w = 2500
    default_battery_kwh = 5.12
    default_poll_seconds = DEFAULT_POLL_SECONDS
    min_poll_seconds = MIN_POLL_SECONDS
    stale_polls = STALE_POLLS
    keepalive_seconds = KEEPALIVE_SECONDS
    min_write_gap_seconds = MIN_WRITE_GAP_SECONDS
    settle_poll_seconds = SETTLE_POLL_SECONDS
    maximum_retry_seconds = MAXIMUM_RETRY_SECONDS
    close_join_seconds = REQUEST_TIMEOUT_SECONDS + REQUEST_GAP_SECONDS + 1.0

    def __init__(self, settings, *, udp=None, clock=time.monotonic, controlled=False):
        super().__init__(settings, clock=clock, controlled=controlled)
        self.udp = udp or MarstekUdp(self.ip, self.port)

    def _read(self):
        return read_status(self.udp)

    def _apply(self, target):
        return self.udp.call("ES.SetMode", passive_mode(target)).get("set_result") is True

    def _release(self):
        return self.udp.call("ES.SetMode", AUTO_MODE).get("set_result") is True

    def _close_transport(self):
        self.udp.close()

    def _device_state(self, reading, output_limit):
        return device_state(reading, min_soc=self.min_soc, max_soc=self.max_soc, output_limit=output_limit)

    def capabilities(self, state):
        reading = self.last_reading
        charge_flag = True if reading is None or reading.can_charge is None else reading.can_charge
        discharge_flag = True if reading is None or reading.can_discharge is None else reading.can_discharge
        soc = state.soc
        return DeviceCapabilities(
            can_charge=charge_flag and soc < self.max_soc,
            can_discharge=discharge_flag and soc > self.min_soc,
            can_export=True,
            can_ac_charge=charge_flag,
            reason=(
                "normal" if charge_flag and discharge_flag
                else "discharge_inhibit" if charge_flag
                else "charge_inhibit" if discharge_flag
                else "pack_standby"
            ),
        )


def identify(host, port=DEFAULT_PORT, *, timeout=1.0, socket_factory=socket.socket):
    """``Marstek.GetDevice`` once over a connected socket: ``(model, ble_mac)`` of a Venus that answers, else ``None``.

    A connected socket hears a host's refusal (ICMP port unreachable) at once,
    so a host without a Marstek API costs no full timeout.
    """

    sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.connect((host, int(port)))
        sock.send(json.dumps({"id": 0, "method": "Marstek.GetDevice", "params": {"ble_mac": "0"}}).encode("utf-8"))
        data = sock.recv(65535)
        answer = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    finally:
        sock.close()
    result = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(result, dict):
        return None
    model = result.get("device")
    if not isinstance(model, str) or not model.strip().lower().startswith("venus") or len(model) > 40:
        return None
    mac = result.get("ble_mac")
    return model.strip(), mac.strip() if isinstance(mac, str) and mac.strip().isalnum() else None


def build_marstek_device_runtime(device_configs, *, control_open=False, start=True):
    """The read-only runtime for the enabled Marstek entries the EMS does not control, or ``None`` if there are none.

    An entry that opts in (:func:`marstek_controlled`) is a controller device
    instead while ``control_open`` -- ``allow_marstek_control_writes`` is set
    (:func:`ems.config.marstek_controller_configs`); with the gate shut it is
    only read, so no share of the target waits on writes that never go out.
    """

    from ems.config import marstek_device_settings

    return build_read_only_batteries(
        device_configs, is_config=is_marstek_device_config, controlled=marstek_controlled,
        build=lambda config: MarstekVenus(marstek_device_settings(config)), control_open=control_open, start=start,
    )


def is_marstek_device_config(config):
    """True for a ``devices[]`` entry of a Marstek Venus battery."""

    return isinstance(config, dict) and str(config.get("type") or "").strip().lower() == MARSTEK_DEVICE_TYPE


def marstek_controlled(config):
    """Whether a Marstek entry asks to be controlled: ``capabilities.write_output_limit`` true."""

    capabilities = config.get("capabilities") if isinstance(config, dict) else None
    return isinstance(capabilities, dict) and capabilities.get("write_output_limit") is True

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
clean stop. One worker thread
per device does all of it: the control loop reads the last status and hands
over targets, and never waits on the network (``queued``, then ``published``
through the dispatch observer). Import-side-effect-free.
"""

import itertools
import json
import logging
import socket
import threading
import time
from dataclasses import dataclass

from ems.device_contract import DeviceChargeProfile
from ems.health import CommHealth
from ems.logging_utils import log_event
from ems.models import DeviceCapabilities, DeviceState
from ems.mqtt_control import dispatch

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


class MarstekVenus:
    """One Marstek battery as the control loop sees it (``ems.device_contract``), read and paced by a worker of its own.

    ``controlled`` is whether the EMS may hand it targets; a battery that is
    only read is never sent ``ES.SetMode``.
    """

    family = FAMILY_MARSTEK
    control_gate = CONTROL_GATE
    supports_state_reconciliation = False

    def __init__(self, settings, *, udp=None, clock=time.monotonic, controlled=False):
        self.name = settings["name"]
        self.ip = settings["host"]
        self.port = settings.get("port", DEFAULT_PORT)
        self.controlled = bool(controlled)
        self.max_power = float(settings.get("max_power") or 800)
        self.max_charge_power_w = float(settings.get("max_charge_power_w") or 0)
        self.rated_charge_power_w = int(settings.get("rated_charge_power_w") or 2500)
        self.battery_kwh = float(settings.get("battery_kwh") or 5.12)
        self.pv_kwp = float(settings.get("pv_kwp") or 1.0)
        self.pv_priority_factor = float(settings.get("pv_priority_factor") or 1.0)
        self.min_soc = float(settings.get("min_soc", 10))
        self.max_soc = float(settings.get("max_soc", 100))
        self.ac_charge_enabled = bool(settings.get("ac_charge_enabled", True))
        self.ac_discharge_enabled = bool(settings.get("ac_discharge_enabled", True))
        self.poll_seconds = max(MIN_POLL_SECONDS, float(settings.get("poll_seconds") or DEFAULT_POLL_SECONDS))
        self.hardware_profile = None
        self.observed_product = None
        self.read_health = CommHealth(self.name, kind="read")
        self.write_health = CommHealth(self.name, kind="write")
        self.charge_exit_due = False
        self.charge_exit_exhausted = False
        self.found_exit_due = False
        self.found_exit_exhausted = False
        self.found_exit_attempts = 0
        self.found_charge_left = None
        self.udp = udp or MarstekUdp(self.ip, self.port)
        self._clock = clock
        self._lock = threading.Condition()
        self._reading = None
        self._read_at = None
        self._next_poll = 0.0
        self._retry_seconds = self.poll_seconds
        self._wanted = None
        self._wanted_id = None
        self._sent = None
        self._sent_at = None
        self._failed_at = None
        self._said_write_failed = False
        self._commandable = True
        self._hand_back = False
        self._sequence = itertools.count(1)
        self._observer = None
        self._thread = None
        self._stopping = False
        self._said_offline = False

    @property
    def charge_commanded(self):
        with self._lock:
            target = self._wanted if self._wanted is not None else self._sent
        return target is not None and target < 0

    def fetch(self):
        """The last status as a :class:`ems.models.DeviceState`, or ``None`` once it is older than ``STALE_POLLS`` polls."""

        with self._lock:
            reading, read_at, sent = self._reading, self._read_at, self._sent
        if reading is None or self._clock() - read_at > STALE_POLLS * self.poll_seconds:
            return None
        return device_state(reading, min_soc=self.min_soc, max_soc=self.max_soc, output_limit=sent or 0)

    def capabilities(self, state):
        with self._lock:
            reading = self._reading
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

    def charge_profile(self):
        return DeviceChargeProfile(supports_charge=True, rated_charge_power_w=self.rated_charge_power_w)

    def resolved_hardware_profile(self):
        return None

    def set_dispatch_observer(self, observer):
        self._observer = observer if callable(observer) else None

    def dispatch_output_limit(self, value, charge_exit=None):
        """Hand the worker a target in signed watts; it goes out when the pacing allows (``queued``)."""

        if not self.controlled:
            return dispatch.rejected(int(value), reason="marstek_read_only")
        target = int(round(value))
        with self._lock:
            if not self._commandable:
                if self._sent is not None or self._wanted is not None:
                    self._hand_back = True
                self._wanted = None
                self._wanted_id = None
                self._lock.notify_all()
                return dispatch.withheld(target, reason="marstek_handed_back")
            self._wanted = target
            self._wanted_id = f"marstek-{next(self._sequence)}"
            correlation = self._wanted_id
            self._lock.notify_all()
        return dispatch.queued(target, correlation_id=correlation)

    def write_output_limit(self, value):
        return self.dispatch_output_limit(value)

    def release_charge_record(self):
        """Forget the charge the battery left; a charge target still waiting to go out stays."""

        with self._lock:
            if self._sent is not None and self._sent < 0:
                self._sent = None

    def note_commandable(self, commandable):
        """Whether the EMS may command the battery this cycle; when it may not, nothing is renewed and the battery is handed back to ``Auto``."""

        with self._lock:
            was = self._commandable
            self._commandable = bool(commandable)
            if was and not self._commandable and self.controlled and (self._sent is not None or self._wanted is not None):
                self._hand_back = True
                self._wanted = None
                self._wanted_id = None
            if self._commandable:
                self._hand_back = False
            self._lock.notify_all()

    def step(self):
        """One turn of the worker: a due target, a due renewal or a due status; return the seconds until the next one is due."""

        now = self._clock()
        with self._lock:
            wanted, wanted_id, sent, sent_at = self._wanted, self._wanted_id, self._sent, self._sent_at
            last_try = max(at for at in (sent_at, self._failed_at, -1e18) if at is not None)
            hand_back = self._hand_back
        if hand_back:
            if self._failed_at is not None and now - self._failed_at < MIN_WRITE_GAP_SECONDS:
                return self._failed_at + MIN_WRITE_GAP_SECONDS - now
            self._return_to_auto()
            return 0.0
        if self.controlled and wanted is not None and now - last_try >= MIN_WRITE_GAP_SECONDS:
            self._send(wanted, wanted_id)
            return 0.0
        if self.controlled and sent is not None and sent_at is not None and now - sent_at >= KEEPALIVE_SECONDS:
            self._send(sent, None)
            return 0.0
        if now >= self._next_poll:
            self._poll()
            return 0.0
        due = [self._next_poll - now]
        if self.controlled and wanted is not None:
            due.append(last_try + MIN_WRITE_GAP_SECONDS - now)
        if self.controlled and sent is not None and sent_at is not None:
            due.append(sent_at + KEEPALIVE_SECONDS - now)
        return max(0.0, min(due))

    def _return_to_auto(self):
        try:
            ok = self.udp.call("ES.SetMode", AUTO_MODE).get("set_result") is True
            error = None if ok else "set_result_false"
        except MarstekError as exc:
            ok, error = False, str(exc)
        with self._lock:
            if ok:
                self._hand_back = False
                self._sent = None
                self._sent_at = None
            else:
                self._failed_at = self._clock()
        log_event(logging.INFO if ok else logging.WARNING, "marstek_returned_to_auto" if ok else "marstek_return_to_auto_failed",
                  device=self.name, **({} if ok else {"error": error}))
        return ok

    def _send(self, target, correlation):
        start = self._clock()
        try:
            result = self.udp.call("ES.SetMode", passive_mode(target))
            ok = result.get("set_result") is True
            error = None if ok else "set_result_false"
        except MarstekError as exc:
            ok, error = False, str(exc)
        latency = (self._clock() - start) * 1000.0
        with self._lock:
            if self._wanted_id == correlation and correlation is not None:
                self._wanted = None
                self._wanted_id = None
            if ok:
                self._sent = target
                self._sent_at = self._clock()
                self._failed_at = None
                settle = self._sent_at + SETTLE_POLL_SECONDS
                if self._read_at is not None:
                    settle = max(settle, self._read_at + MIN_POLL_SECONDS)
                self._next_poll = min(self._next_poll, settle)
            else:
                self._failed_at = self._clock()
        if ok:
            self.write_health.record_success(latency, field="passive")
            if self._said_write_failed:
                self._said_write_failed = False
                log_event(logging.INFO, "marstek_setpoint_recovered", device=self.name, target_w=target)
        else:
            self.write_health.record_failure(error=error, latency_ms=latency, field="passive")
            if not self._said_write_failed:
                self._said_write_failed = True
                log_event(logging.WARNING, "marstek_setpoint_failed", device=self.name, target_w=target, error=error)
        if correlation is not None and self._observer is not None:
            outcome = dispatch.published(target, correlation_id=correlation) if ok else dispatch.failed(target, reason="marstek_set_mode_failed", correlation_id=correlation)
            try:
                self._observer(outcome)
            except Exception:
                pass

    def _poll(self):
        start = self._clock()
        try:
            reading = read_status(self.udp)
        except MarstekError as exc:
            self.read_health.record_failure(error=exc, latency_ms=(self._clock() - start) * 1000.0)
            self._retry_seconds = min(MAXIMUM_RETRY_SECONDS, self._retry_seconds * 2)
            self._next_poll = self._clock() + self._retry_seconds
            if not self._said_offline:
                self._said_offline = True
                log_event(logging.WARNING, "marstek_read_failed", device=self.name, error=exc, retry_s=round(self._retry_seconds))
            return
        self.read_health.record_success((self._clock() - start) * 1000.0)
        if self._said_offline:
            self._said_offline = False
            log_event(logging.INFO, "marstek_read_recovered", device=self.name)
        self._retry_seconds = self.poll_seconds
        with self._lock:
            self._reading = reading
            self._read_at = self._clock()
            self._next_poll = self._read_at + self.poll_seconds

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"marstek-{self.name}", daemon=True)
            self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                if self._stopping:
                    return
            try:
                wait = self.step()
            except Exception as exc:
                log_event(logging.WARNING, "marstek_worker_error", device=self.name, error=exc)
                wait = self.poll_seconds
            with self._lock:
                if self._stopping:
                    return
                if wait > 0:
                    self._lock.wait(wait)

    def close(self, timeout=None):
        """Stop the worker, send a target still waiting for its turn (the release of a charge on a stop), hand the battery back to ``Auto``, close the socket."""

        with self._lock:
            self._stopping = True
            self._lock.notify_all()
        if self._thread is not None:
            self._thread.join(REQUEST_TIMEOUT_SECONDS + REQUEST_GAP_SECONDS + 1.0 if timeout is None else timeout)
        with self._lock:
            wanted, wanted_id = self._wanted, self._wanted_id
            commanded = self._sent is not None or self._hand_back
        if self.controlled and wanted is not None:
            self._send(wanted, wanted_id)
            commanded = True
        if self.controlled and commanded:
            self._return_to_auto()
        self.udp.close()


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


class MarstekReadOnlyRuntime:
    """The Marstek batteries the EMS only reads, tiled for the dashboard and the history beside the controlled devices."""

    def __init__(self, devices):
        self._devices = list(devices)

    @property
    def names(self):
        return [device.name for device in self._devices]

    def refresh(self):
        return None

    def tiles(self):
        tiles = []
        for device in self._devices:
            state = device.fetch()
            tiles.append({
                "name": device.name,
                "source": "read_only",
                "online": state is not None,
                "state": state,
                "has_reading": state is not None,
                "fields": {"output_limit_applicable": False, "firmware_status_applicable": False},
            })
        return tiles

    def close(self):
        for device in self._devices:
            device.close()


def build_marstek_device_runtime(device_configs, *, control_open=False, start=True):
    """The read-only runtime for the enabled Marstek entries the EMS does not control, or ``None`` if there are none.

    An entry that opts in (:func:`marstek_controlled`) is a controller device
    instead while ``control_open`` -- ``allow_marstek_control_writes`` is set
    (:func:`ems.config.marstek_controller_configs`); with the gate shut it is
    only read, so no share of the target waits on writes that never go out.
    """

    from ems.config import marstek_device_settings
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    devices = []
    for config in device_configs or []:
        if not is_marstek_device_config(config) or (control_open and marstek_controlled(config)) or not config_entry_enabled(config):
            continue
        device = MarstekVenus(marstek_device_settings(config))
        if start:
            device.start()
        devices.append(device)
    return MarstekReadOnlyRuntime(devices) if devices else None


def is_marstek_device_config(config):
    """True for a ``devices[]`` entry of a Marstek Venus battery."""

    return isinstance(config, dict) and str(config.get("type") or "").strip().lower() == MARSTEK_DEVICE_TYPE


def marstek_controlled(config):
    """Whether a Marstek entry asks to be controlled: ``capabilities.write_output_limit`` true."""

    capabilities = config.get("capabilities") if isinstance(config, dict) else None
    return isinstance(capabilities, dict) and capabilities.get("write_output_limit") is True

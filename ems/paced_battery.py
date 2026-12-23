# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A battery of another maker, read and commanded by a worker of its own at a pace the device keeps up with.

The control loop never waits on such a battery: it reads the last status the
worker fetched (:meth:`PacedBattery.fetch`) and hands over a target in signed
watts, negative to charge (:meth:`PacedBattery.dispatch_output_limit`), which
is ``queued`` and reported ``published`` or ``failed`` through the dispatch
observer once it went out. The worker polls the status every ``poll_seconds``,
sends a target at most every ``min_write_gap_seconds``, renews the one in force
every ``keepalive_seconds``, and polls again ``settle_poll_seconds`` after a
target. While the EMS may not command the battery -- control or the device
switched off, the write gate shut, its role keeping it from output; the loop
says so every cycle (:meth:`PacedBattery.note_commandable`) -- nothing is
renewed and the battery is handed back to its own mode, as it is on a clean
stop after a target still waiting went out. A battery that is only read is
never sent anything.

A maker's module subclasses :class:`PacedBattery` with the few things its
device does differently: how a status is read (``_read``), how a target goes
out (``_apply``), how the battery is handed back (``_release``), how its
transport closes, and what a status means to the loop (``_device_state``,
``capabilities``). Import-side-effect-free.
"""

import itertools
import logging
import threading
import time

from ems.device_contract import DeviceChargeProfile
from ems.health import CommHealth
from ems.logging_utils import log_event
from ems.mqtt_control import dispatch


class PacedBattery:
    """One battery as the control loop sees it (``ems.device_contract``); ``controlled`` is whether the EMS may hand it targets."""

    family = None
    control_gate = None
    supports_state_reconciliation = False
    event_prefix = "battery"
    transport_error = OSError
    refused_error = "refused"
    write_failed_reason = "battery_write_failed"
    write_field = "setpoint"
    handed_back_event = "battery_handed_back"
    hand_back_failed_event = "battery_hand_back_failed"
    default_port = None
    default_max_power = 800
    default_rated_charge_power_w = 2500
    default_battery_kwh = 5.12
    default_poll_seconds = 60.0
    min_poll_seconds = 30.0
    stale_polls = 3
    keepalive_seconds = 30.0
    min_write_gap_seconds = 10.0
    settle_poll_seconds = 5.0
    maximum_retry_seconds = 120.0
    hand_back_retry_seconds = None
    close_join_seconds = 4.0

    def __init__(self, settings, *, clock=time.monotonic, controlled=False):
        self.name = settings["name"]
        self.ip = settings["host"]
        self.port = settings.get("port", self.default_port)
        self.controlled = bool(controlled)
        self.max_power = float(settings.get("max_power") or self.default_max_power)
        self.max_charge_power_w = float(settings.get("max_charge_power_w") or 0)
        self.rated_charge_power_w = int(settings.get("rated_charge_power_w") or self.default_rated_charge_power_w)
        self.battery_kwh = float(settings.get("battery_kwh") or self.default_battery_kwh)
        self.pv_kwp = float(settings.get("pv_kwp") or 1.0)
        self.pv_priority_factor = float(settings.get("pv_priority_factor") or 1.0)
        self.min_soc = float(settings.get("min_soc", 10))
        self.max_soc = float(settings.get("max_soc", 100))
        self.ac_charge_enabled = bool(settings.get("ac_charge_enabled", True))
        self.ac_discharge_enabled = bool(settings.get("ac_discharge_enabled", True))
        self.poll_seconds = max(self.min_poll_seconds, float(settings.get("poll_seconds") or self.default_poll_seconds))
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

    def _read(self):
        """This moment's status of the battery; raises ``transport_error`` when it gives none."""

        raise NotImplementedError

    def _apply(self, target):
        """Send ``target`` (signed watts, negative charges); true when the device took it, raises ``transport_error`` when it did not answer."""

        raise NotImplementedError

    def _release(self):
        """Hand the battery back to its own mode: true when the device took it, false when it refused, ``None`` when there was nothing to hand back; raises ``transport_error`` when it did not answer."""

        raise NotImplementedError

    def _close_transport(self):
        return None

    def _holds_control(self):
        """Whether the battery follows the EMS although no target of its own went out yet (a mode it switched); such a battery is handed back too."""

        return False

    def _worker_stopping(self):
        """True on the worker thread once the EMS stops: what it was still doing must not write after the hand-back."""

        with self._lock:
            return self._stopping and threading.current_thread() is self._thread

    def _device_state(self, reading, output_limit):
        raise NotImplementedError

    def capabilities(self, state):
        raise NotImplementedError

    @property
    def last_reading(self):
        with self._lock:
            return self._reading

    @property
    def charge_commanded(self):
        with self._lock:
            target = self._wanted if self._wanted is not None else self._sent
        return target is not None and target < 0

    def fetch(self):
        """The last status as a :class:`ems.models.DeviceState`, or ``None`` once it is older than ``stale_polls`` polls."""

        with self._lock:
            reading, read_at, sent = self._reading, self._read_at, self._sent
        if reading is None or self._clock() - read_at > self.stale_polls * self.poll_seconds:
            return None
        return self._device_state(reading, sent or 0)

    def charge_profile(self):
        return DeviceChargeProfile(supports_charge=True, rated_charge_power_w=self.rated_charge_power_w)

    def resolved_hardware_profile(self):
        return None

    def set_dispatch_observer(self, observer):
        self._observer = observer if callable(observer) else None

    def dispatch_output_limit(self, value, charge_exit=None):
        """Hand the worker a target in signed watts; it goes out when the pacing allows (``queued``)."""

        if not self.controlled:
            return dispatch.rejected(int(value), reason=f"{self.event_prefix}_read_only")
        target = int(round(value))
        with self._lock:
            if not self._commandable:
                if self._sent is not None or self._wanted is not None or self._holds_control():
                    self._hand_back = True
                self._wanted = None
                self._wanted_id = None
                self._lock.notify_all()
                return dispatch.withheld(target, reason=f"{self.event_prefix}_handed_back")
            self._wanted = target
            self._wanted_id = f"{self.event_prefix}-{next(self._sequence)}"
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
        """Whether the EMS may command the battery this cycle; when it may not, nothing is renewed and the battery is handed back."""

        with self._lock:
            was = self._commandable
            self._commandable = bool(commandable)
            if was and not self._commandable and self.controlled and (self._sent is not None or self._wanted is not None or self._holds_control()):
                self._hand_back = True
                self._wanted = None
                self._wanted_id = None
            if self._commandable:
                self._hand_back = False
            self._lock.notify_all()

    def step(self):
        """One turn of the worker: a due hand-back, target, renewal or status; return the seconds until the next one is due."""

        now = self._clock()
        with self._lock:
            wanted, wanted_id, sent, sent_at = self._wanted, self._wanted_id, self._sent, self._sent_at
            last_try = max(at for at in (sent_at, self._failed_at, -1e18) if at is not None)
            hand_back = self._hand_back
        if hand_back:
            retry = self.min_write_gap_seconds if self.hand_back_retry_seconds is None else self.hand_back_retry_seconds
            if self._failed_at is not None and now - self._failed_at < retry:
                return self._failed_at + retry - now
            self._hand_back_now()
            return 0.0
        if self.controlled and wanted is not None and now - last_try >= self.min_write_gap_seconds:
            self._send(wanted, wanted_id)
            return 0.0
        if self.controlled and sent is not None and sent_at is not None and now - sent_at >= self.keepalive_seconds:
            self._send(sent, None)
            return 0.0
        if now >= self._next_poll:
            self._poll()
            return 0.0
        due = [self._next_poll - now]
        if self.controlled and wanted is not None:
            due.append(last_try + self.min_write_gap_seconds - now)
        if self.controlled and sent is not None and sent_at is not None:
            due.append(sent_at + self.keepalive_seconds - now)
        return max(0.0, min(due))

    def _hand_back_now(self):
        try:
            released = self._release()
            ok = released is True or released is None
            error = None if ok else self.refused_error
        except self.transport_error as exc:
            released, ok, error = False, False, str(exc)
        with self._lock:
            if ok:
                self._hand_back = False
                self._sent = None
                self._sent_at = None
            else:
                self._failed_at = self._clock()
        if released is not None:
            log_event(logging.INFO if ok else logging.WARNING, self.handed_back_event if ok else self.hand_back_failed_event,
                      device=self.name, **({} if ok else {"error": error}))
        return ok

    def _send(self, target, correlation):
        start = self._clock()
        try:
            ok = self._apply(target) is True
            error = None if ok else self.refused_error
        except self.transport_error as exc:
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
                settle = self._sent_at + self.settle_poll_seconds
                if self._read_at is not None:
                    settle = max(settle, self._read_at + self.min_poll_seconds)
                self._next_poll = min(self._next_poll, settle)
            else:
                self._failed_at = self._clock()
        if ok:
            self.write_health.record_success(latency, field=self.write_field)
            if self._said_write_failed:
                self._said_write_failed = False
                log_event(logging.INFO, f"{self.event_prefix}_setpoint_recovered", device=self.name, target_w=target)
        else:
            self.write_health.record_failure(error=error, latency_ms=latency, field=self.write_field)
            if not self._said_write_failed:
                self._said_write_failed = True
                log_event(logging.WARNING, f"{self.event_prefix}_setpoint_failed", device=self.name, target_w=target, error=error)
        if correlation is not None and self._observer is not None:
            outcome = (dispatch.published(target, correlation_id=correlation) if ok
                       else dispatch.failed(target, reason=self.write_failed_reason, correlation_id=correlation))
            try:
                self._observer(outcome)
            except Exception:
                pass

    def _poll(self):
        start = self._clock()
        try:
            reading = self._read()
        except self.transport_error as exc:
            self.read_health.record_failure(error=exc, latency_ms=(self._clock() - start) * 1000.0)
            self._retry_seconds = min(self.maximum_retry_seconds, self._retry_seconds * 2)
            self._next_poll = self._clock() + self._retry_seconds
            if not self._said_offline:
                self._said_offline = True
                log_event(logging.WARNING, f"{self.event_prefix}_read_failed", device=self.name, error=exc, retry_s=round(self._retry_seconds))
            return
        self.read_health.record_success((self._clock() - start) * 1000.0)
        if self._said_offline:
            self._said_offline = False
            log_event(logging.INFO, f"{self.event_prefix}_read_recovered", device=self.name)
        self._retry_seconds = self.poll_seconds
        with self._lock:
            self._reading = reading
            self._read_at = self._clock()
            self._next_poll = self._read_at + self.poll_seconds

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"{self.event_prefix}-{self.name}", daemon=True)
            self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                if self._stopping:
                    return
            try:
                wait = self.step()
            except Exception as exc:
                log_event(logging.WARNING, f"{self.event_prefix}_worker_error", device=self.name, error=exc)
                wait = self.poll_seconds
            with self._lock:
                if self._stopping:
                    return
                if wait > 0:
                    self._lock.wait(wait)

    def close(self, timeout=None):
        """Stop the worker, send a target still waiting for its turn (the release of a charge on a stop), hand the battery back, close the transport."""

        with self._lock:
            self._stopping = True
            self._lock.notify_all()
        if self._thread is not None:
            self._thread.join(self.close_join_seconds if timeout is None else timeout)
        with self._lock:
            wanted, wanted_id = self._wanted, self._wanted_id
            commanded = self._sent is not None or self._hand_back or self._holds_control()
        if self.controlled and wanted is not None:
            self._send(wanted, wanted_id)
            commanded = True
        if self.controlled and commanded:
            self._hand_back_now()
        self._close_transport()


class ReadOnlyBatteries:
    """The batteries of other makers the EMS only reads, tiled for the dashboard and the history beside the controlled devices."""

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


def build_read_only_batteries(device_configs, *, is_config, controlled, build, control_open=False, start=True):
    """The read-only runtime for the enabled entries ``is_config`` picks that the EMS does not control, or ``None`` if there are none.

    An entry that opts in (``controlled``) is a controller device instead while
    ``control_open`` -- its maker's write gate is set; with the gate shut it is
    only read, so no share of the target waits on writes that never go out.
    ``build`` makes the battery of one entry.
    """

    from ems.zendure_mqtt.config_entries import config_entry_enabled

    devices = []
    for config in device_configs or []:
        if not is_config(config) or (control_open and controlled(config)) or not config_entry_enabled(config):
            continue
        device = build(config)
        if start:
            device.start()
        devices.append(device)
    return ReadOnlyBatteries(devices) if devices else None

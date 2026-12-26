# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run the EMS control loop over simulated Zendure firmware and record everything it does.

The harness is the instrument of the control equivalence net
(``tests/test_control_golden.py``, ``tests/test_control_equivalence.py``). It
builds the EMS the way the entry script does -- ``cfg.initialize`` over a
config file, the runtime state, the scheduler, the frost recorder, the
controller -- and drives ``run_guarded`` cycle by cycle against devices whose
firmware this module simulates behind a fake HTTP session, and a grid meter
that measures what those devices feed and draw. Time is a fake clock: every
``time`` and ``datetime`` reading the EMS takes comes from it, so a run is the
same on every host and in every process started with the same
``PYTHONHASHSEED``.

Recorded per cycle: every request the EMS sends a device (address, path,
body), every log record (level and message, no traceback), the control
snapshot (``build_control_status``), what the dashboard and the InfluxDB
writer receive, and the device decisions of the history. A run ends with the
shutdown the entry script performs.

Only ``ems`` (and what it imports) is the subject; this module and the fakes
are the instrument, so the equivalence test runs one instrument over two
versions of ``ems`` by putting a copy of the other version first on the path.

Run: ``python -B tests/golden/control_harness.py --scenario NAME --out FILE``
or ``--seed N`` for a generated scenario; ``--list`` names the scenarios.
"""

import argparse
import datetime as _datetime_module
import hashlib
import importlib
import json
import logging
import math
import os
import pkgutil
import random
import re
import subprocess
import sys
import tempfile
import time as _time
from concurrent.futures import Future
from types import SimpleNamespace

_REAL_SLEEP = _time.sleep
_REAL_DATETIME = _datetime_module.datetime
_REAL_DATE = _datetime_module.date
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


class FakeClock:
    """Wall clock and monotonic clock moved only by the harness."""

    def __init__(self, start_epoch):
        self.epoch = float(start_epoch)
        self.mono = 1000.0

    def advance(self, seconds):
        self.epoch += seconds
        self.mono += seconds

    def time(self):
        return self.epoch

    def time_ns(self):
        return int(self.epoch * 1e9)

    def monotonic(self):
        return self.mono

    def monotonic_ns(self):
        return int(self.mono * 1e9)

    def sleep(self, seconds):
        """A sleep of the EMS moves the clock; one of the library (a subprocess wait) takes real time and moves nothing."""

        caller = sys._getframe(1).f_globals.get("__name__", "")
        if caller == "ems" or caller.startswith("ems."):
            if seconds and seconds > 0:
                self.advance(seconds)
        else:
            _REAL_SLEEP(seconds)


CLOCK = FakeClock(0)


def _install_time(clock):
    real_localtime = _time.localtime
    real_gmtime = _time.gmtime
    real_strftime = _time.strftime
    real_ctime = _time.ctime
    _time.time = clock.time
    _time.time_ns = clock.time_ns
    _time.monotonic = clock.monotonic
    _time.monotonic_ns = clock.monotonic_ns
    _time.perf_counter = clock.monotonic
    _time.perf_counter_ns = clock.monotonic_ns
    _time.sleep = clock.sleep
    _time.localtime = lambda secs=None: real_localtime(clock.time() if secs is None else secs)
    _time.gmtime = lambda secs=None: real_gmtime(clock.time() if secs is None else secs)
    _time.ctime = lambda secs=None: real_ctime(clock.time() if secs is None else secs)
    _time.strftime = lambda fmt, t=None: real_strftime(fmt, real_localtime(clock.time()) if t is None else t)


class _DateTimeMeta(type):
    def __instancecheck__(cls, obj):
        return isinstance(obj, _REAL_DATETIME)


class _DateMeta(type):
    def __instancecheck__(cls, obj):
        return isinstance(obj, _REAL_DATE)


class FakeDateTime(_REAL_DATETIME, metaclass=_DateTimeMeta):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(CLOCK.time(), tz)

    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp(CLOCK.time(), _datetime_module.timezone.utc).replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()


class FakeDate(_REAL_DATE, metaclass=_DateMeta):
    @classmethod
    def today(cls):
        day = FakeDateTime.now().date()
        return cls(day.year, day.month, day.day)


def _install_datetime():
    fake_module = SimpleNamespace(**{name: getattr(_datetime_module, name) for name in dir(_datetime_module) if not name.startswith("__")})
    fake_module.datetime = FakeDateTime
    fake_module.date = FakeDate
    for name, module in list(sys.modules.items()):
        if not (name == "ems" or name.startswith("ems.") or name == "dashboard" or name.startswith("dashboard.")):
            continue
        if module is None:
            continue
        if getattr(module, "datetime", None) is _REAL_DATETIME:
            module.datetime = FakeDateTime
        elif getattr(module, "datetime", None) is _datetime_module:
            module.datetime = fake_module
        if getattr(module, "date", None) is _REAL_DATE:
            module.date = FakeDate


def _import_all(package_name):
    """Import every module of ``package_name``; return the names of those that failed, so a run says which ones it could not set to the fake clock."""

    package = importlib.import_module(package_name)
    failed = []
    for info in pkgutil.walk_packages(package.__path__, package_name + "."):
        if ".tests" in info.name:
            continue
        try:
            importlib.import_module(info.name)
        except Exception as exc:
            failed.append(f"{info.name}: {type(exc).__name__}")
    return failed


class SyncExecutor:
    """A ThreadPoolExecutor stand-in that runs each call at once, in order."""

    def __init__(self, max_workers=None, **_kwargs):
        self.max_workers = max_workers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *args, **kwargs):
        future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future

    def shutdown(self, wait=True, **_kwargs):
        return None


def _as_completed(futures, timeout=None):
    return list(futures)




class FirmwareSpec:
    """What one simulated Zendure device is and how it starts."""

    def __init__(
        self,
        name,
        *,
        profile="solarflow_800_pro_2",
        max_output_w=800,
        charge_w=1000,
        battery_wh=2000,
        soc=50,
        min_soc=10,
        max_soc=100,
        pv_peak_w=800,
        pv_shape="day",
        temp_c=20,
        grid_reverse=2,
        report_input_limit=True,
        report_charge_limit=None,
        refuse=(),
        pv_inputs=2,
        product=None,
        config=None,
        transport="http",
    ):
        self.name = name
        self.transport = transport
        self.profile = profile
        self.max_output_w = max_output_w
        self.charge_w = charge_w
        self.battery_wh = battery_wh
        self.soc = soc
        self.min_soc = min_soc
        self.max_soc = max_soc
        self.pv_peak_w = pv_peak_w
        self.pv_shape = pv_shape
        self.temp_c = temp_c
        self.grid_reverse = grid_reverse
        self.report_input_limit = report_input_limit
        self.report_charge_limit = report_charge_limit
        self.refuse = tuple(refuse)
        self.pv_inputs = pv_inputs
        self.product = product
        self.config = dict(config or {})


def pv_at(spec_peak, shape, local):
    hour = local.hour + local.minute / 60.0 + local.second / 3600.0
    if shape == "none" or spec_peak <= 0:
        return 0.0
    if shape == "flat":
        return float(spec_peak)
    if shape == "cloudy":
        base = max(0.0, math.sin(math.pi * (hour - 6.0) / 14.0)) if 6.0 <= hour <= 20.0 else 0.0
        flicker = 0.55 + 0.45 * math.sin(hour * 7.3) * math.sin(hour * 2.1)
        return round(spec_peak * base * max(0.1, flicker), 1)
    if 6.0 <= hour <= 20.0:
        return round(spec_peak * max(0.0, math.sin(math.pi * (hour - 6.0) / 14.0)), 1)
    return 0.0


class Firmware:
    """One Zendure device's firmware: its properties, its battery and what it does with a write."""

    def __init__(self, spec, ip, sn):
        self.spec = spec
        self.ip = ip
        self.sn = sn
        self.energy_wh = spec.battery_wh * spec.soc / 100.0
        self.offline = False
        self.post_fails = False
        self.write_status = 200
        self.temp_c = spec.temp_c
        self.pv_override = None
        self.props = {
            "minSoc": int(spec.min_soc * 10),
            "socSet": int(spec.max_soc * 10),
            "smartMode": 1,
            "acMode": 2,
            "outputLimit": 0,
            "inputLimit": 0,
            "gridReverse": spec.grid_reverse,
            "gridOffMode": 0,
            "lampSwitch": 1,
            "buzzerSwitch": 0,
        }
        self.flows = dict(pv=0.0, out=0.0, charge=0.0, discharge=0.0, ac_in=0.0)
        self.refused = set(spec.refuse)
        self.soc_limit = 0

    def soc_percent(self):
        return 100.0 * self.energy_wh / self.spec.battery_wh if self.spec.battery_wh else 0.0

    def step(self, seconds, local):
        pv = pv_at(self.spec.pv_peak_w, self.spec.pv_shape, local) if self.pv_override is None else float(self.pv_override)
        soc = self.soc_percent()
        min_soc = self.props["minSoc"] / 10.0
        max_soc = self.props["socSet"] / 10.0
        can_discharge = self.spec.battery_wh > 0 and soc > min_soc + 0.01 and self.temp_c > -20
        can_charge = self.spec.battery_wh > 0 and soc < max_soc - 0.01 and self.temp_c >= 0
        out = charge = discharge = ac_in = 0.0
        if self.props.get("acMode") == 1:
            want = min(float(self.props.get("inputLimit") or 0), float(self.spec.charge_w))
            if can_charge:
                charge = min(pv + want, float(self.spec.charge_w))
                ac_in = max(0.0, charge - pv)
                pv_used = charge - ac_in
            else:
                pv_used = 0.0
        else:
            target = max(0.0, min(float(self.props.get("outputLimit") or 0), float(self.spec.max_output_w)))
            from_pv = min(pv, target)
            if can_discharge:
                discharge = min(target - from_pv, float(self.spec.max_output_w))
            out = from_pv + discharge
            left = pv - from_pv
            if can_charge:
                charge = min(left, float(self.spec.charge_w))
            left -= charge
            if self.props.get("gridReverse") == 1 and not can_charge and left > 0:
                bypass = min(left, float(self.spec.max_output_w) - out)
                out += max(0.0, bypass)
                left -= max(0.0, bypass)
            pv_used = pv - left
        self.energy_wh += (charge * 0.95 - discharge / 0.95) * seconds / 3600.0
        self.energy_wh = min(max(self.energy_wh, 0.0), float(self.spec.battery_wh))
        self.flows = dict(pv=pv_used, out=out, charge=charge, discharge=discharge, ac_in=ac_in)
        soc = self.soc_percent()
        if soc >= max_soc - 0.01:
            self.soc_limit = 1
        elif soc <= min_soc + 0.01:
            self.soc_limit = 2
        elif self.soc_limit == 1 and soc < max_soc - 3.0 or self.soc_limit == 2 and soc > min_soc + 3.0:
            self.soc_limit = 0

    def report(self):
        soc = self.soc_percent()
        soc_limit = self.soc_limit
        flows = self.flows
        pack_state = 1 if flows["charge"] > 0 else 2 if flows["discharge"] > 0 else 0
        props = dict(self.props)
        if not self.spec.report_input_limit:
            props.pop("inputLimit", None)
        pv = flows["pv"]
        split = max(1, self.spec.pv_inputs)
        props.update(
            electricLevel=int(round(soc)),
            solarInputPower=int(round(pv)),
            outputHomePower=int(round(flows["out"])),
            outputPackPower=int(round(flows["charge"])),
            packInputPower=int(round(flows["discharge"])),
            gridInputPower=int(round(flows["ac_in"])),
            socLimit=soc_limit,
            packState=pack_state,
            faultLevel=0,
            acStatus=1,
            dcStatus=1,
            gridState=1,
            hyperTmp=int(round(2731 + self.temp_c * 10)),
            BatVolt=5120,
            rssi=-60,
            remainOutTime=0,
            packNum=1,
        )
        for index in range(1, 5):
            props[f"solarPower{index}"] = int(round(pv / split)) if index <= split else 0
        if self.spec.report_charge_limit is not None:
            props["chargeMaxLimit"] = self.spec.report_charge_limit
        report = {"product": self.spec.product or self.spec.profile, "properties": props}
        return report

    def write(self, properties):
        for key, value in properties.items():
            if key in self.refused:
                continue
            if isinstance(value, bool):
                value = int(value)
            self.props[key] = value


class VendorClient:
    """A battery of another maker that docks to the EMS through the device contract alone (``ems.device_contract``).

    It names its own family, answers its capabilities and its charge profile
    itself and takes signed watts. It says it takes state writes, as a battery
    of its own maker may, and has a ``write_properties`` that records every
    call as a request to ``/vendor/properties``; it has no AC role, no
    Max-SoC and no bypass, and its telemetry fills the state fields Zendure
    firmware reports (``acMode`` 1 while it charges and 2 otherwise,
    ``smartMode`` 0, ``gridReverse`` 1, all marked reported). Only its family keeps the Zendure state care from it.
    ``hold`` is its own refusal to discharge, which nothing in its telemetry
    shows; ``ac_mode`` overrides the mode its telemetry reports, as if its own
    firmware said ``acMode`` 1 while the EMS has it feed the house. Every setpoint is recorded as a request to ``/vendor/setpoint``.
    """

    family = "testvendor"
    control_gate = "api"
    supports_state_reconciliation = True

    def __init__(self, firmware, recorder):
        from ems.health import CommHealth

        spec = firmware.spec
        self.firmware = firmware
        self.recorder = recorder
        self.name = spec.name
        self.ip = firmware.ip
        self.max_power = float(spec.max_output_w)
        self.pv_kwp = max(spec.pv_peak_w, 100) / 1000.0
        self.battery_kwh = spec.battery_wh / 1000.0
        self.pv_priority_factor = 1.0
        self.min_soc = float(spec.min_soc)
        self.max_soc = float(spec.max_soc)
        self.ac_charge_enabled = True
        self.ac_discharge_enabled = True
        self.max_charge_power_w = float(spec.charge_w)
        self.hardware_profile = None
        self.observed_product = None
        self.read_health = CommHealth(self.name, kind="read")
        self.write_health = CommHealth(self.name, kind="write")
        self.setpoint = None
        self.charge_exit_due = False
        self.charge_exit_exhausted = False
        self.found_exit_due = False
        self.found_exit_exhausted = False
        self.found_exit_attempts = 0
        self.found_charge_left = None
        self.hold = False
        self.ac_mode = None

    @property
    def charge_commanded(self):
        return self.setpoint is not None and self.setpoint < 0

    def fetch(self):
        from ems.models import DeviceState

        firmware = self.firmware
        if firmware.offline:
            return None
        flows = firmware.flows
        charge, discharge = flows["charge"], flows["discharge"]
        return DeviceState(
            soc=int(round(firmware.soc_percent())), min_soc=self.min_soc, max_soc=self.max_soc, solar=int(round(flows["pv"])),
            output=int(round(flows["out"])), pack_in=int(round(discharge)), pack_out=int(round(charge)), temp=firmware.temp_c,
            voltage=51.2, rssi=0, remain_minutes=0, solar1=int(round(flows["pv"])), solar2=0, solar3=0, solar4=0,
            output_limit=max(0, int(self.setpoint or 0)), soc_limit=0, pack_state=1 if charge > 0 else 2 if discharge > 0 else 0,
            fault_level=0, smart_mode=0, grid_off_mode=0, ac_mode=self.ac_mode if self.ac_mode is not None else 1 if self.charge_commanded else 2, ac_status=0, dc_status=0,
            grid_state=0, input_limit_w=0, grid_reverse=1,
            grid_input=int(round(flows["ac_in"])), pack_num=1, ac_mode_reported=True, smart_mode_reported=True,
            grid_off_mode_reported=True, min_soc_reported=True, max_soc_reported=True, grid_reverse_reported=True,
        )

    def capabilities(self, state):
        from ems.models import DeviceCapabilities

        soc = state.soc
        return DeviceCapabilities(
            can_charge=soc < self.max_soc and self.firmware.temp_c >= 0, can_discharge=soc > self.min_soc and not self.hold,
            can_export=True, can_ac_charge=True, reason="vendor",
        )

    def charge_profile(self):
        from ems.device_contract import DeviceChargeProfile

        return DeviceChargeProfile(supports_charge=True, rated_charge_power_w=int(self.firmware.spec.charge_w))

    def dispatch_output_limit(self, value, charge_exit=None):
        value = int(value)
        self.recorder.write(self.ip, "/vendor/setpoint", {"w": value})
        if self.firmware.offline:
            return False
        self.setpoint = value
        if value < 0:
            self.firmware.write({"acMode": 1, "inputLimit": -value, "outputLimit": 0})
        else:
            self.firmware.write({"acMode": 2, "outputLimit": value, "inputLimit": 0})
        return True

    def write_output_limit(self, value):
        return self.dispatch_output_limit(value)

    def write_properties(self, properties, *, reason, field=None, error_event=None, log_fields=None):
        from ems.mqtt_control import dispatch

        self.recorder.write(self.ip, "/vendor/properties", {"properties": properties, "reason": reason})
        return dispatch.published(None)

    def release_charge_record(self):
        self.setpoint = None

    def resolved_hardware_profile(self):
        return None


class MarstekApi:
    """The Marstek Local API of one simulated battery, answered in process; every ``ES.SetMode`` is recorded as a request."""

    def __init__(self, firmware, recorder):
        self.firmware = firmware
        self.recorder = recorder

    def call(self, method, params):
        from ems.marstek import MarstekError

        firmware = self.firmware
        if firmware.offline:
            raise MarstekError(f"{method}: no answer within 2 s")
        flows = firmware.flows
        if method == "ES.GetStatus":
            return {"id": 0, "bat_soc": int(round(firmware.soc_percent())), "bat_cap": firmware.spec.battery_wh, "pv_power": int(round(flows["pv"])),
                    "ongrid_power": int(round(flows["ac_in"] - flows["out"])), "bat_power": int(round(flows["charge"] - flows["discharge"]))}
        if method == "Bat.GetStatus":
            soc = firmware.soc_percent()
            return {"id": 0, "soc": int(round(soc)), "charg_flag": soc < 99.5 and firmware.temp_c >= 0, "dischrg_flag": soc > 10.5, "bat_temp": firmware.temp_c}
        if method == "ES.SetMode":
            self.recorder.write(firmware.ip, "/marstek/ES.SetMode", params)
            if params["config"]["mode"] != "Passive":
                firmware.write({"acMode": 2, "outputLimit": 0, "inputLimit": 0})
                return {"id": 0, "set_result": True}
            power = params["config"]["passive_cfg"]["power"]
            if power < 0:
                firmware.write({"acMode": 1, "inputLimit": -power, "outputLimit": 0})
            else:
                firmware.write({"acMode": 2, "outputLimit": power, "inputLimit": 0})
            return {"id": 0, "set_result": True}
        raise MarstekError(f"{method}: error -32601 Method not found")

    def close(self):
        return None


class AnkerLink:
    """The Modbus TCP map of one simulated Anker battery, answered in process; every mode and setpoint write is recorded as a request."""

    def __init__(self, firmware, recorder):
        self.firmware = firmware
        self.recorder = recorder
        self.mode = 0
        self.setpoint = 0

    @staticmethod
    def _words(value):
        raw = int(round(value)) & 0xFFFFFFFF
        return [raw >> 16, raw & 0xFFFF]

    def _registers(self):
        firmware = self.firmware
        flows = firmware.flows
        battery = flows["discharge"] - flows["charge"]
        registers = {10000: 1, 10001: 1 if battery < 0 else 2 if battery > 0 else 0, 10014: int(round(firmware.soc_percent())), 10064: self.mode,
                     60000: 100, 60001: 0}
        for address, value in ((10002, flows["pv"]), (10004, 0), (10008, battery), (10010, 0), (10012, 0), (10036, firmware.spec.charge_w),
                               (10038, firmware.spec.max_output_w), (10208, flows["out"] - flows["ac_in"]), (10250, firmware.spec.battery_wh / 100),
                               (10071, self.setpoint)):
            registers[address], registers[address + 1] = self._words(value)
        return registers

    def read(self, address, count, function_code):
        from ems.e3dc_modbus import ModbusError

        if self.firmware.offline:
            raise ModbusError("timeout waiting for the Modbus response")
        registers = self._registers()
        return tuple(registers.get(at, 0) for at in range(address, address + count))

    def write_mode(self, mode):
        self.recorder.write(self.firmware.ip, "/anker/10064", {"mode": mode})
        self.mode = mode
        if mode != 3:
            self.firmware.write({"acMode": 2, "outputLimit": 0, "inputLimit": 0})

    def write_setpoint(self, watts):
        from ems.e3dc_modbus import ModbusError

        if self.firmware.offline:
            raise ModbusError("timeout waiting for the Modbus response")
        self.recorder.write(self.firmware.ip, "/anker/10071", {"power": int(watts)})
        self.setpoint = int(watts)
        if self.mode != 3:
            return
        if watts < 0:
            self.firmware.write({"acMode": 1, "inputLimit": -int(watts), "outputLimit": 0})
        else:
            self.firmware.write({"acMode": 2, "outputLimit": int(watts), "inputLimit": 0})

    def close(self):
        return None

    def shut(self):
        return None


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload) if payload is not None else ""
        self.ok = status_code < 400

    def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


class FakeSession:
    """The devices' local API, as one requests session the EMS shares."""

    def __init__(self, firmwares, recorder):
        self.by_ip = {firmware.ip: firmware for firmware in firmwares}
        self.recorder = recorder

    def _firmware(self, url):
        address = url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        return self.by_ip.get(address), "/" + url.split("//", 1)[-1].split("/", 1)[-1]

    def get(self, url, **_kwargs):
        import requests

        firmware, path = self._firmware(url)
        if firmware is None or firmware.offline:
            raise requests.ConnectionError(f"no route to {url}")
        if path.startswith("/properties/report"):
            return FakeResponse(200, firmware.report())
        return FakeResponse(404, {"error": "not found"})

    def post(self, url, json=None, data=None, **_kwargs):
        import requests

        firmware, path = self._firmware(url)
        body = json if json is not None else data
        self.recorder.write(firmware.ip if firmware else url, path, body)
        if firmware is None or firmware.offline or firmware.post_fails:
            raise requests.ConnectionError(f"no route to {url}")
        if path.startswith("/properties/write") and isinstance(body, dict):
            if firmware.write_status < 300:
                firmware.write(body.get("properties") or {})
            return FakeResponse(firmware.write_status, {"code": 200 if firmware.write_status < 300 else 500})
        return FakeResponse(404, {"error": "not found"})

    def close(self):
        return None

    def mount(self, *_args, **_kwargs):
        return None


class FakeMeter:
    """A grid meter that measures the house load against what the devices feed and draw."""

    def __init__(self, house_load, firmwares):
        self.house_load = house_load
        self.firmwares = firmwares
        self.sequence = 0
        self.repeat_for = 0
        self.failing = False
        self.last = None

    def measure(self, local):
        power = self.house_load(local)
        for firmware in self.firmwares:
            power -= firmware.flows["out"]
            power += firmware.flows["ac_in"]
        return round(power, 1)

    def get_reading(self):
        from ems.grid_reading import GridReading

        if self.failing:
            raise OSError("meter unreachable")
        local = FakeDateTime.now()
        if self.last is not None and self.repeat_for > 0 and self.sequence % (self.repeat_for + 1) != 0:
            self.sequence += 1
            return GridReading(self.last.power_w, sequence=self.last.sequence, received_at=self.last.received_at)
        self.sequence += 1
        self.last = GridReading(self.measure(local), sequence=self.sequence, received_at=CLOCK.monotonic())
        return self.last

    def get_power(self):
        return self.get_reading().power_w


def house_load_profile(base_w=300, spikes=(), seed=0, noise_w=40, external_pv_w=0):
    rng = random.Random(seed)
    jitter = [rng.uniform(-noise_w, noise_w) for _ in range(997)]

    def load(local):
        minute = local.hour * 60 + local.minute
        value = base_w + 120 * math.sin(minute / 90.0) + jitter[(minute * 61 + local.second) % len(jitter)]
        for start, end, power in spikes:
            if start <= minute < end:
                value += power
        return max(0.0, value) - pv_at(external_pv_w, "day", local)

    return load




class Recorder:
    def __init__(self, workdir):
        self.workdir = workdir
        self.writes = []
        self.logs = []

    def normal(self, text):
        text = str(text).replace(self.workdir, "<work>")
        return _ADDRESS.sub(" at 0x?", text)

    def write(self, address, path, body):
        self.writes.append([address, path, json.loads(self.normal(json.dumps(body, sort_keys=True)))])

    def take(self):
        writes, logs = self.writes, self.logs
        self.writes, self.logs = [], []
        return writes, logs


class RecordingHandler(logging.Handler):
    def __init__(self, recorder):
        super().__init__(level=logging.DEBUG)
        self.recorder = recorder

    def emit(self, record):
        try:
            message = record.getMessage()
        except Exception as exc:
            message = f"<unformattable {type(exc).__name__}>"
        entry = [record.levelname, record.name, self.recorder.normal(message)]
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            entry.append(f"{type(exc).__name__}: {self.recorder.normal(exc)}")
        self.recorder.logs.append(entry)


class FakeDashboardStore:
    def __init__(self):
        self.snapshots = []

    def record(self, snapshot):
        self.snapshots.append(snapshot)

    def __getattr__(self, name):
        def accept(*_args, **_kwargs):
            return None
        return accept


class FakeInfluxWriter:
    def __init__(self):
        self.batches = []

    def enqueue(self, lines):
        self.batches.append(list(lines) if not isinstance(lines, str) else [lines])

    def stop(self):
        return None

    def __bool__(self):
        return True


def _jsonable(value, recorder):
    return json.loads(recorder.normal(json.dumps(value, sort_keys=True, default=lambda item: repr(item))))




def scenario(name, **kwargs):
    kwargs.setdefault("start", "2027-06-15T10:00:00")
    kwargs.setdefault("cycles", 240)
    kwargs.setdefault("devices", [FirmwareSpec("SF1")])
    kwargs.setdefault("events", [])
    kwargs.setdefault("system", {})
    kwargs.setdefault("sections", {})
    kwargs.setdefault("load", dict(base_w=300))
    kwargs.setdefault("schedules", [])
    kwargs["name"] = name
    return kwargs


def builtin_scenarios():
    two = [FirmwareSpec("SF1", soc=60), FirmwareSpec("SF2", soc=35, pv_peak_w=600)]
    return [
        scenario("discharge_evening", start="2027-06-15T19:30:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=85)], load=dict(base_w=450, spikes=[(1190, 1195, 1800)])),
        scenario("pv_noon_charge", start="2027-06-15T11:00:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=30, pv_peak_w=900)], load=dict(base_w=250)),
        scenario("two_devices_pv_first", start="2027-06-15T09:00:00", cycles=360, devices=two,
                 load=dict(base_w=500, spikes=[(545, 552, 2200)])),
        scenario("full_battery_export_hold", start="2027-06-15T12:00:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=99, max_soc=100, pv_peak_w=900, grid_reverse=2)], load=dict(base_w=150)),
        scenario("min_soc_night_idle", start="2027-06-15T23:30:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=11, min_soc=10)], load=dict(base_w=200)),
        scenario("ac_charge_surplus", start="2027-06-15T12:30:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=40, pv_peak_w=0, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880),
                          FirmwareSpec("SF2", soc=60, pv_peak_w=2400, profile="solarflow_2400_pro", max_output_w=2400, charge_w=2400, battery_wh=2880)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=200, external_pv_w=1800)),
        scenario("ac_charge_role", start="2027-06-15T14:00:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=40, pv_shape="none")],
                 events=[(20, "device", "SF1", {"runtime_role": "ac_input", "ac_charge_power_w": 600}),
                         (180, "device", "SF1", {"runtime_role": "ac_output"})]),
        scenario("direction_change", start="2027-06-15T10:00:00", cycles=420,
                 devices=[FirmwareSpec("SF1", soc=50, pv_peak_w=1000, pv_shape="cloudy")],
                 load=dict(base_w=350, spikes=[(605, 615, 1500), (640, 650, 900)])),
        scenario("system_switched_off_and_on", start="2027-06-15T18:00:00", cycles=240,
                 devices=two, events=[(60, "system", {"enabled": False}), (150, "system", {"enabled": True})]),
        scenario("device_switched_off", start="2027-06-15T18:00:00", cycles=240,
                 devices=two, events=[(50, "device", "SF2", {"enabled": False}), (170, "device", "SF2", {"enabled": True})]),
        scenario("device_offline", start="2027-06-15T18:00:00", cycles=240,
                 devices=two, events=[(40, "offline", "SF1", True), (120, "offline", "SF1", False)]),
        scenario("meter_fails_and_repeats", start="2027-06-15T18:00:00", cycles=240,
                 devices=[FirmwareSpec("SF1", soc=70)], events=[(30, "meter_fail", True), (60, "meter_fail", False), (100, "meter_repeat", 3), (170, "meter_repeat", 0)]),
        scenario("write_refused", start="2027-06-15T18:00:00", cycles=200,
                 devices=[FirmwareSpec("SF1", soc=70)], events=[(30, "write_status", "SF1", 500), (80, "write_status", "SF1", 200)]),
        scenario("winter_min_soc_step", start="2027-11-20T11:00:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=45, min_soc=15, pv_peak_w=300)], sections={"winter": {"enabled": True}},
                 events=[(40, "jump", 3600), (200, "jump", 86400)]),
        scenario("frost_cold_battery", start="2027-01-10T08:00:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=40, temp_c=-3, pv_peak_w=400)], sections={"winter": {"enabled": False}},
                 events=[(150, "temp", "SF1", 5)]),
        scenario("full_charge_assist", start="2027-06-15T09:00:00", cycles=420,
                 devices=[FirmwareSpec("SF1", soc=82, pv_peak_w=900)],
                 sections={"battery_full_charge_assist": {"enabled": True, "interval_days": 1, "assist_window_days": 1, "assist_start_soc": 80, "force_time": "10:00"}},
                 events=[(60, "jump", 86400), (240, "jump", 1800), (300, "jump", 86400)]),
        scenario("surplus_export_bypass", start="2027-06-15T12:00:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=99, pv_peak_w=900, grid_reverse=2), FirmwareSpec("SF2", soc=30, pv_peak_w=0, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880)],
                 sections={"ac_charge_control": {"enabled": True, "surplus_export_devices": 1}}, load=dict(base_w=150)),
        scenario("charge_limit_reported", start="2027-06-15T12:00:00", cycles=240,
                 devices=[FirmwareSpec("SF1", soc=30, pv_peak_w=0, pv_shape="none", report_charge_limit=400, report_input_limit=False)],
                 load=dict(base_w=100), events=[(20, "device", "SF1", {"runtime_role": "ac_input", "ac_charge_power_w": 800})]),
        scenario("hub_without_ac_charge", start="2027-06-15T10:00:00", cycles=240,
                 devices=[FirmwareSpec("HUB", profile="hub_1200", max_output_w=800, charge_w=800, soc=60, pv_peak_w=800)],
                 load=dict(base_w=300)),
        scenario("three_devices_mixed", start="2027-06-15T16:00:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=90), FirmwareSpec("SF2", soc=50, profile="hyper_2000", max_output_w=1200, charge_w=1200, battery_wh=1920),
                          FirmwareSpec("SF3", soc=20, profile="solarflow_2400_pro", max_output_w=2400, charge_w=2400, battery_wh=2880, pv_peak_w=1600)],
                 load=dict(base_w=900, spikes=[(980, 995, 2500)])),
        scenario("operating_values_changed", start="2027-06-15T18:00:00", cycles=300,
                 devices=two, events=[(40, "system", {"max_total_power": 600}), (90, "system", {"deadband": 25}),
                                      (140, "section", "system.output_control", {"ramp_enabled": False}), (200, "system", {"grid_target_discharge_w": 40})]),
        scenario("min_soc_raised_by_operator", start="2027-06-15T20:00:00", cycles=240,
                 devices=[FirmwareSpec("SF1", soc=30, min_soc=10)], events=[(30, "firmware", "SF1", {"minSoc": 200}), (100, "firmware", "SF1", {"acMode": 1, "inputLimit": 300})]),
        scenario("device_settings_handed_to_ems", start="2027-06-15T18:00:00", cycles=200,
                 devices=[FirmwareSpec("SF1", soc=60), FirmwareSpec("SF2", soc=50, profile="hyper_2000", max_output_w=1200, charge_w=1200, battery_wh=1920)],
                 events=[(10, "cmd", "device", "light", "off", "SF1"), (20, "cmd", "device", "buzzer", "on", "SF1"), (30, "cmd", "device", "fan", "auto", "SF1"),
                         (40, "cmd", "device", "auto-heat", "on", "SF1"), (60, "firmware", "SF1", {"lampSwitch": 1}), (120, "cmd", "device", "light", "on", "SF1"),
                         (150, "device", "SF1", {"enabled": False}), (170, "device", "SF1", {"enabled": True})]),
        scenario("schedules_switch_and_window", start="2027-06-15T17:55:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("SF2", soc=40, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880)],
                 schedules=[
                     {"name": "Evening cap", "when": {"start": "2027-06-15T18:00", "end": "2027-06-15T18:10"}, "action": {"id": "total_output_limit", "value": 300, "end_value": 2400}, "target": {"scope": "system"}},
                     {"name": "Grid charge", "when": {"start": "2027-06-15T18:12", "end": "2027-06-15T18:20"}, "action": {"id": "charge_from_grid", "value": 500, "end_value": 0}, "target": {"scope": "device", "device": "SF2"}},
                     {"name": "Pause", "when": {"start": "2027-06-15T18:21"}, "action": {"id": "ems_control", "value": False}, "target": {"scope": "system"}},
                     {"name": "Resume", "when": {"start": "2027-06-15T18:23"}, "action": {"id": "ems_control", "value": True}, "target": {"scope": "system"}},
                 ]),
        scenario("median_filter_device_ramp_dead_time", start="2027-06-15T17:00:00", cycles=360,
                 devices=two, sections={"system.output_control": {"filter_enabled": True, "median_window": 5, "device_ramp_enabled": True,
                                                                  "device_ramp_up_w_per_cycle": 60, "device_ramp_down_w_per_cycle": 120, "write_dead_time_seconds": 4}},
                 load=dict(base_w=500, spikes=[(1030, 1034, 1800), (1045, 1047, 2500)])),
        scenario("ema_filter_sign_change", start="2027-06-15T11:00:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=55, pv_peak_w=1000, pv_shape="cloudy")],
                 sections={"system.output_control": {"filter_enabled": True, "ema_alpha": 0.3, "sign_change_fast_response_enabled": True,
                                                     "sign_change_threshold_w": 80, "ramp_enabled": True, "ramp_up_w_per_cycle": 80, "ramp_down_w_per_cycle": 200,
                                                     "direction_change_dead_time_seconds": 10}},
                 load=dict(base_w=400, spikes=[(665, 670, 1500)])),
        scenario("full_charge_assist_ac_completion", start="2027-03-10T13:50:00", cycles=480,
                 devices=[FirmwareSpec("AC1", soc=86, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880, max_soc=90)],
                 sections={"battery_full_charge_assist": {"enabled": True, "interval_days": 1, "assist_window_days": 1, "assist_start_soc": 50, "force_time": "13:55",
                                                          "ac_charge_power": 900, "enable_ac_charge_mode": True}, "winter": {"enabled": False}},
                 events=[(2, "jump", 86400), (100, "jump", 600), (200, "jump", 900), (300, "jump", 900)], load=dict(base_w=250)),
        scenario("firmware_settings_drift", start="2027-06-15T18:00:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=70)],
                 events=[(20, "firmware", "SF1", {"smartMode": 0}), (60, "firmware", "SF1", {"gridOffMode": 1}), (100, "firmware", "SF1", {"socSet": 800}),
                         (140, "firmware", "SF1", {"acMode": 1, "inputLimit": 400}), (200, "firmware", "SF1", {"minSoc": 50}), (240, "firmware", "SF1", {"gridReverse": 1})]),
        scenario("night_idle_into_morning", start="2027-06-15T04:40:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=11, min_soc=10, pv_peak_w=900), FirmwareSpec("SF2", soc=60, pv_peak_w=500)],
                 events=[(40, "jump", 4200), (120, "jump", 1800)], load=dict(base_w=250)),
        scenario("mqtt_device_beside_http", start="2027-06-15T17:30:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=70), FirmwareSpec("MQ1", soc=60, transport="mqtt", pv_peak_w=600)],
                 events=[(80, "offline", "MQ1", True), (130, "offline", "MQ1", False), (200, "device", "MQ1", {"enabled": False}), (240, "device", "MQ1", {"enabled": True})],
                 load=dict(base_w=700, spikes=[(1080, 1086, 1600)])),
        scenario("mqtt_only_charge_and_discharge", start="2027-06-15T11:30:00", cycles=360,
                 devices=[FirmwareSpec("MQ1", soc=40, transport="mqtt", pv_peak_w=1000, pv_shape="cloudy")],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=300, external_pv_w=900, spikes=[(705, 712, 1800)])),
        scenario("full_charge_assist_switched_off_midway", start="2027-04-10T13:50:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=70, pv_peak_w=300), FirmwareSpec("AC1", soc=60, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880)],
                 sections={"battery_full_charge_assist": {"enabled": True, "interval_days": 1, "assist_window_days": 1, "assist_start_soc": 50, "force_time": "13:55", "ac_charge_power": 700}},
                 events=[(2, "jump", 86400), (120, "section", "battery_full_charge_assist", {"enabled": False}), (200, "section", "battery_full_charge_assist", {"enabled": True})],
                 load=dict(base_w=350)),
        scenario("writes_fail_in_transport", start="2027-06-15T19:00:00", cycles=240,
                 devices=two, events=[(30, "post_fails", "SF1", True), (90, "post_fails", "SF1", False), (120, "device", "SF2", {"runtime_role": "ac_input", "ac_charge_power_w": 400}),
                                      (130, "post_fails", "SF2", True), (170, "post_fails", "SF2", False), (200, "device", "SF2", {"runtime_role": "ac_output"})]),
        scenario("winter_days_mixed_energy_classes", start="2027-12-02T10:00:00", cycles=420,
                 devices=[FirmwareSpec("SF1", soc=35, min_soc=15, pv_peak_w=400), FirmwareSpec("AC1", soc=55, min_soc=15, pv_shape="none", profile="solarflow_2400_ac", max_output_w=2400, charge_w=2400, battery_wh=2880)],
                 sections={"winter": {"enabled": True, "adjust_hour": 11}},
                 events=[(30, "jump", 3600), (100, "jump", 86400), (180, "jump", 86400), (260, "jump", 3 * 86400), (340, "temp", "SF1", -4)], load=dict(base_w=450)),
        scenario("legacy_grid_off_mode_config", start="2027-06-15T18:00:00", cycles=120,
                 devices=[FirmwareSpec("SF1", soc=60, config={"grid_off_mode": 1})]),
        scenario("restart_mid_charge_shutdown", start="2027-06-15T13:00:00", cycles=180,
                 devices=[FirmwareSpec("SF1", soc=30, pv_shape="none")], load=dict(base_w=100),
                 events=[(10, "device", "SF1", {"runtime_role": "ac_input", "ac_charge_power_w": 500})]),
    ]


def generated_scenario(seed):
    rng = random.Random(seed)
    profiles = [
        ("solarflow_800_pro_2", 800, 1000, 2000),
        ("solarflow_800_plus", 800, 1000, 1920),
        ("solarflow_2400_ac", 2400, 2400, 2880),
        ("hyper_2000", 1200, 1200, 1920),
        ("hub_1200", 800, 800, 1920),
    ]
    devices = []
    for index in range(rng.choice((1, 1, 2, 2, 3))):
        profile, out_w, charge_w, battery_wh = rng.choice(profiles)
        devices.append(FirmwareSpec(
            f"D{index + 1}", profile=profile, max_output_w=out_w, charge_w=charge_w, battery_wh=battery_wh,
            soc=rng.randint(5, 100), min_soc=rng.choice((5, 10, 15, 20)), max_soc=rng.choice((90, 100, 100)),
            pv_peak_w=rng.choice((0, 400, 800, 1200, 1800)), pv_shape=rng.choice(("day", "cloudy", "flat", "none")),
            temp_c=rng.choice((20, 20, 20, 2, -2)), grid_reverse=rng.choice((0, 1, 2)),
            report_input_limit=rng.random() > 0.2, report_charge_limit=rng.choice((None, None, 300, 800)),
            transport="mqtt" if profile == "solarflow_800_pro_2" and rng.random() < 0.3 else "http",
        ))
    month = rng.randint(1, 12)
    start = f"2027-{month:02d}-{rng.randint(1, 28):02d}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00"
    names = [device.name for device in devices]
    events = []
    cycles = rng.randint(200, 500)
    for _ in range(rng.randint(2, 9)):
        cycle = rng.randint(1, cycles - 1)
        name = rng.choice(names)
        kind = rng.random()
        if kind < 0.12:
            events.append((cycle, "system", {"enabled": rng.random() > 0.5}))
        elif kind < 0.24:
            events.append((cycle, "device", name, {"enabled": rng.random() > 0.4}))
        elif kind < 0.38:
            role = rng.choice(("ac_input", "ac_output"))
            payload = {"runtime_role": role}
            if role == "ac_input":
                payload["ac_charge_power_w"] = rng.choice((200, 500, 800))
            events.append((cycle, "device", name, payload))
        elif kind < 0.48:
            events.append((cycle, "offline", name, rng.random() > 0.5))
        elif kind < 0.56:
            events.append((cycle, "meter_fail", rng.random() > 0.5))
        elif kind < 0.62:
            events.append((cycle, "meter_repeat", rng.choice((0, 1, 3))))
        elif kind < 0.70:
            events.append((cycle, "jump", rng.choice((600, 3600, 4 * 3600))))
        elif kind < 0.76:
            events.append((cycle, "temp", name, rng.choice((-5, 1, 20))))
        elif kind < 0.79:
            events.append((cycle, "write_status", name, rng.choice((200, 500))))
        elif kind < 0.82:
            events.append((cycle, "post_fails", name, rng.random() < 0.5))
        elif kind < 0.88:
            events.append((cycle, "system", {rng.choice(("deadband", "max_total_power", "grid_target_discharge_w")): rng.choice((0, 10, 40, 600, 1200))}))
        elif kind < 0.94:
            events.append((cycle, "firmware", name, rng.choice(({"acMode": 1, "inputLimit": 300}, {"minSoc": 250}, {"gridReverse": 1}, {"smartMode": 0}))))
        else:
            events.append((cycle, "pv", name, rng.choice((None, 0, 300, 1500))))
    sections = {}
    if rng.random() < 0.4:
        sections["system.output_control"] = {
            key: value for key, value in (
                ("filter_enabled", rng.random() < 0.5), ("median_window", rng.choice((3, 5))),
                ("ema_alpha", rng.choice((0.2, 0.5))), ("device_ramp_enabled", rng.random() < 0.5), ("device_ramp_up_w_per_cycle", rng.choice((30, 100))),
                ("ramp_enabled", rng.random() < 0.7), ("ramp_up_w_per_cycle", rng.choice((50, 200))), ("write_dead_time_seconds", rng.choice((0, 3, 8))),
                ("direction_change_dead_time_seconds", rng.choice((0, 10))), ("sign_change_fast_response_enabled", rng.random() < 0.5),
            ) if rng.random() < 0.6
        }
    if rng.random() < 0.3:
        sections["winter"] = {"enabled": rng.random() > 0.5}
    if rng.random() < 0.3:
        sections["battery_full_charge_assist"] = {"enabled": True, "interval_days": 1, "assist_window_days": 1, "assist_start_soc": rng.choice((50, 80)), "force_time": rng.choice(("10:00", "14:00")),
                                                  "enable_ac_charge_mode": rng.random() < 0.7, "ac_charge_power": rng.choice((400, 900))}
    if rng.random() < 0.3:
        sections["ac_charge_control"] = {"surplus_export_devices": rng.choice((0, 2))}
    return scenario(
        f"seed_{seed}", start=start, cycles=cycles, devices=devices, events=sorted(events, key=lambda event: event[0]),
        sections=sections, load=dict(base_w=rng.choice((100, 300, 600, 1200)), spikes=[(rng.randint(0, 1439), rng.randint(0, 1439), rng.choice((800, 2000)))], seed=seed,
                                    external_pv_w=rng.choice((0, 0, 600, 1500))),
    )


def vendor_scenarios():
    """Scenarios with a battery of another maker (:class:`VendorClient`); they need the device contract, so the base revision cannot run them."""

    return [
        scenario("vendor_beside_zendure", start="2027-06-15T18:30:00", cycles=300,
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("V1", soc=70, transport="vendor", pv_peak_w=400, max_output_w=1000, charge_w=1000, battery_wh=2500)],
                 events=[(80, "offline", "V1", True), (130, "offline", "V1", False), (180, "system", {"enabled": False}), (220, "system", {"enabled": True}),
                         (250, "vendor_hold", "V1", True), (280, "vendor_hold", "V1", False),
                         (150, "vendor_ac_mode", "V1", 1), (176, "vendor_ac_mode", "V1", None)],
                 load=dict(base_w=900, spikes=[(1120, 1126, 1500)])),
        scenario("vendor_charges_from_surplus", start="2027-06-15T11:30:00", cycles=300,
                 devices=[FirmwareSpec("V1", soc=30, transport="vendor", pv_shape="none", max_output_w=1000, charge_w=1000, battery_wh=2500),
                          FirmwareSpec("SF1", soc=60, pv_peak_w=600)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=250, external_pv_w=1800)),
    ]


def anker_scenarios():
    """Scenarios with an Anker SOLIX battery (:class:`AnkerLink`); the base revision has no Anker client to run them."""

    battery = dict(transport="anker", pv_shape="none", max_output_w=1200, charge_w=1200, battery_wh=5000)
    return [
        scenario("anker_beside_zendure", start="2027-06-15T18:30:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("A1", soc=70, **battery)],
                 events=[(120, "offline", "A1", True), (200, "offline", "A1", False), (250, "system", {"enabled": False}), (300, "system", {"enabled": True})],
                 load=dict(base_w=900, spikes=[(1120, 1126, 1500)])),
        scenario("anker_charges_from_surplus", start="2027-06-15T11:30:00", cycles=300,
                 devices=[FirmwareSpec("A1", soc=30, **battery), FirmwareSpec("SF1", soc=60, pv_peak_w=600)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=250, external_pv_w=1800)),
        scenario("anker_switched_off_mid_charge", start="2027-06-15T11:30:00", cycles=240,
                 devices=[FirmwareSpec("A1", soc=30, **battery), FirmwareSpec("SF1", soc=60, pv_peak_w=600)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=250, external_pv_w=1800),
                 events=[(120, "device", "A1", {"enabled": False})]),
        scenario("anker_gate_shut", start="2027-06-15T18:30:00", cycles=120, system={"allow_anker_control_writes": False, "max_total_power": 800},
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("A1", soc=70, **battery)],
                 load=dict(base_w=900)),
    ]


def marstek_scenarios():
    """Scenarios with a Marstek Venus (:class:`MarstekApi`); the base revision has no Marstek client to run them."""

    return [
        scenario("marstek_beside_zendure", start="2027-06-15T18:30:00", cycles=360,
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("M1", soc=70, transport="marstek", pv_shape="none", max_output_w=800, charge_w=2500, battery_wh=5120)],
                 events=[(120, "offline", "M1", True), (200, "offline", "M1", False), (250, "system", {"enabled": False}), (300, "system", {"enabled": True})],
                 load=dict(base_w=900, spikes=[(1120, 1126, 1500)])),
        scenario("marstek_charges_from_surplus", start="2027-06-15T11:30:00", cycles=300,
                 devices=[FirmwareSpec("M1", soc=30, transport="marstek", pv_shape="none", max_output_w=800, charge_w=2500, battery_wh=5120),
                          FirmwareSpec("SF1", soc=60, pv_peak_w=600)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=250, external_pv_w=1800)),
        scenario("marstek_switched_off_mid_charge", start="2027-06-15T11:30:00", cycles=240,
                 devices=[FirmwareSpec("M1", soc=30, transport="marstek", pv_shape="none", max_output_w=800, charge_w=2500, battery_wh=5120),
                          FirmwareSpec("SF1", soc=60, pv_peak_w=600)],
                 sections={"ac_charge_control": {"enabled": True}}, load=dict(base_w=250, external_pv_w=1800),
                 events=[(120, "device", "M1", {"enabled": False})]),
        scenario("marstek_gate_shut", start="2027-06-15T18:30:00", cycles=120, system={"allow_marstek_control_writes": False, "max_total_power": 800},
                 devices=[FirmwareSpec("SF1", soc=80), FirmwareSpec("M1", soc=70, transport="marstek", pv_shape="none", max_output_w=800, charge_w=2500, battery_wh=5120)],
                 load=dict(base_w=900)),
    ]


def find_scenario(name):
    for candidate in builtin_scenarios() + vendor_scenarios() + marstek_scenarios() + anker_scenarios():
        if candidate["name"] == name:
            return candidate
    raise SystemExit(f"unknown scenario {name}")




def _identity(index, device):
    if device.transport == "marstek":
        return f"192.168.79.{10 + index}", f"MARSTEK{index:04d}"
    if device.transport == "anker":
        return f"192.168.80.{10 + index}", f"ANKER{index:04d}"
    if device.transport == "vendor":
        return f"192.168.78.{10 + index}", f"VENDOR{index:04d}"
    if device.transport == "mqtt":
        return None, f"HOA9MQTT{index:04d}"
    return f"192.168.77.{10 + index}", f"HOA9GOLDEN{index:04d}"


def _mqtt_scenario(spec):
    from tests.helpers import mqtt_scenarios as ms

    devices = []
    for index, device in enumerate(spec["devices"]):
        if device.transport != "mqtt":
            continue
        _address, serial = _identity(index, device)
        devices.append(ms.DeviceSpec(
            name=device.name, role=ms.ROLE_INVERTER_CONTROL, transport=ms.TRANSPORT_LOCAL_MQTT_A,
            payload_family=ms.PAYLOAD_LEGACY_JSON, broker_ref="local", serial=serial, device_id=serial,
            product_key="PKGOLDEN", control_enabled=True, hardware_profile=device.profile, max_power=device.max_output_w,
        ))
    if not devices:
        return None
    return ms.Scenario(name=spec["name"], brokers=(ms.BrokerSpec(ref="local", host="192.168.77.3"),), devices=tuple(devices))


def _config(spec, workdir, template_path):
    with open(template_path, encoding="utf-8") as handle:
        config = json.load(handle)
    devices = []
    mqtt = _mqtt_scenario(spec)
    mqtt_entries = {}
    if mqtt is not None:
        from tests.helpers import mqtt_scenarios as ms

        mqtt_config = ms.build_config(mqtt)
        config["zendure_mqtt"] = mqtt_config["zendure_mqtt"]
        mqtt_entries = {entry["name"]: entry for entry in mqtt_config["devices"]}
    for index, device in enumerate(spec["devices"]):
        if device.transport == "vendor":
            continue
        if device.transport == "marstek":
            entry = {"type": "marstek_venus", "name": device.name, "ip": _identity(index, device)[0], "max_power": device.max_output_w,
                     "battery_kwh": device.battery_wh / 1000.0, "min_soc": device.min_soc, "max_soc": device.max_soc,
                     "rated_charge_power_w": device.charge_w, "capabilities": {"write_output_limit": True}}
            entry.update(device.config)
            devices.append(entry)
            continue
        if device.transport == "anker":
            entry = {"type": "anker_solix", "name": device.name, "ip": _identity(index, device)[0], "max_power": device.max_output_w,
                     "battery_kwh": device.battery_wh / 1000.0, "min_soc": device.min_soc, "max_soc": device.max_soc,
                     "rated_charge_power_w": device.charge_w, "capabilities": {"write_output_limit": True}}
            entry.update(device.config)
            devices.append(entry)
            continue
        if device.transport == "mqtt":
            entry = dict(mqtt_entries[device.name])
            entry.update({"battery_kwh": device.battery_wh / 1000.0, "pv_kwp": max(device.pv_peak_w, 100) / 1000.0})
            entry.update(device.config)
            devices.append(entry)
            continue
        entry = {
            "name": device.name,
            "ip": f"192.168.77.{10 + index}",
            "sn": f"HOA9GOLDEN{index:04d}",
            "smart_mode": 1,
            "max_power": device.max_output_w,
            "pv_kwp": max(device.pv_peak_w, 100) / 1000.0,
            "battery_kwh": device.battery_wh / 1000.0,
            "hardware_profile": device.profile,
            "min_soc": device.min_soc,
            "max_soc": device.max_soc,
        }
        entry.update(device.config)
        devices.append(entry)
    config["devices"] = devices
    config["grid_meter"]["ip"] = "192.168.77.2"
    config["system"]["max_total_power"] = max(800, sum(device.max_output_w for device in spec["devices"]))
    config["system"]["max_device_power"] = max(device.max_output_w for device in spec["devices"])
    config["system"]["timezone"] = "Europe/Berlin"
    config["dashboard"]["enabled"] = False
    config["influxdb"]["enabled"] = False
    config["forecast"]["enabled"] = False
    config.setdefault("auto_update", {})["enabled"] = False
    storage = config.setdefault("storage", {})
    for key in list(storage):
        if key.endswith("_path") or key.endswith("_dir"):
            storage[key] = ""
    storage["frost_trace_location"] = "path"
    storage["frost_trace_dir"] = os.path.join(workdir, "frost")
    config["battery_full_charge_assist"]["state_database_path"] = os.path.join(workdir, "data", "ems_state.sqlite")
    for key, value in spec["system"].items():
        config["system"][key] = value
    if any(device.transport == "marstek" for device in spec["devices"]) and "allow_marstek_control_writes" not in spec["system"]:
        config["system"]["allow_marstek_control_writes"] = True
    if any(device.transport == "anker" for device in spec["devices"]) and "allow_anker_control_writes" not in spec["system"]:
        config["system"]["allow_anker_control_writes"] = True
    return config


def _strip_comments(value):
    if isinstance(value, dict):
        return {key: _strip_comments(item) for key, item in value.items() if not key.startswith("_comment")}
    if isinstance(value, list):
        return [_strip_comments(item) for item in value]
    return value


def _start_line_recording(root):
    """Record each line of ``root`` that runs, once, through ``sys.monitoring``."""

    monitoring = sys.monitoring
    tool = monitoring.COVERAGE_ID
    monitoring.use_tool_id(tool, "control-harness")
    executed = set()

    def on_line(code, line):
        if code.co_filename.startswith(root):
            executed.add((code.co_filename, line))
        return monitoring.DISABLE

    monitoring.register_callback(tool, monitoring.events.LINE, on_line)
    monitoring.set_events(tool, monitoring.events.LINE)
    return executed


def run(spec, workdir, coverage_out=None):
    os.environ["TZ"] = "Europe/Berlin"
    _time.tzset()
    start = _REAL_DATETIME.fromisoformat(spec["start"]).timestamp()
    CLOCK.epoch = float(start)
    CLOCK.mono = 1000.0
    _install_time(CLOCK)
    import secrets

    counter = iter(range(1, 1 << 30))
    secrets.token_hex = lambda nbytes=None: f"{next(counter):0{2 * (nbytes or 16)}x}"

    import ems

    ems_root = os.path.dirname(os.path.dirname(os.path.abspath(ems.__file__)))
    executed = _start_line_recording(os.path.dirname(os.path.abspath(ems.__file__))) if coverage_out else None
    template_path = os.path.join(ems_root, "config", "config.template.json")
    os.environ["EMS_TEMPLATE_FILE"] = template_path
    os.environ.pop("EMS_CONFIG_FILE", None)
    import_failures = _import_all("ems")
    try:
        import_failures += _import_all("dashboard")
    except Exception as exc:
        import_failures.append(f"dashboard: {type(exc).__name__}")
    _install_datetime()

    from ems import clients
    clients.ThreadPoolExecutor = SyncExecutor
    clients.as_completed = _as_completed

    recorder = Recorder(workdir)
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.addHandler(RecordingHandler(recorder))
    root.setLevel(logging.INFO)

    os.makedirs(os.path.join(workdir, "config"), exist_ok=True)
    os.makedirs(os.path.join(workdir, "data"), exist_ok=True)
    config_path = os.path.join(workdir, "config", "config.json")
    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(_strip_comments(_config(spec, workdir, template_path)), handle, indent=2)

    from ems import config as cfg
    from ems.control_status import build_control_status
    from ems.controller import EMSController, history_decisions
    from ems.frost_recorder import build as build_frost_recorder
    from ems.runtime_commands import LiveValidationContext, apply_device_update, apply_section_update, apply_system_update, run_command
    from ems.runtime_state import build_runtime_defaults, start_runtime_state
    from ems.schedule_store import ScheduleStore
    from ems.scheduler import Scheduler, local_zone
    from ems.winter_reserve import build_winter_store
    from ems import paths

    args = SimpleNamespace(config=config_path, dry_run=False, replay=None, self_test=False, simulate=False, once=False, max_cycles=None, duration=None)
    cfg.initialize(args, workdir)
    gates = (cfg.ALLOW_HARDWARE_WRITES, cfg.ALLOW_STATE_RECONCILIATION_WRITES, cfg.DRY_RUN, cfg.SIMULATION_MODE)
    if gates != (True, True, False, False):
        raise SystemExit(f"write gates not live: {gates}")

    firmwares = []
    for index, device_spec in enumerate(spec["devices"]):
        address, serial = _identity(index, device_spec)
        firmwares.append(Firmware(device_spec, address, serial))
    session = FakeSession(firmwares, recorder)
    by_name = {firmware.spec.name: firmware for firmware in firmwares}

    devices = [
        clients.ZendureClient(
            d["name"], d["ip"], d["sn"], session,
            hardware_profile=d.get("hardware_profile"),
            **cfg.device_client_settings(d),
        )
        for d in cfg.http_control_device_configs()
    ]
    network = mqtt_runtime = None
    mqtt_firmwares = [firmware for firmware in firmwares if firmware.spec.transport == "mqtt"]
    if mqtt_firmwares:
        from ems.mqtt_credentials import MqttCredentials
        from ems.zendure_mqtt.control_runtime import build_zendure_mqtt_control_runtime
        from ems.zendure_mqtt.runtime import build_zendure_mqtt_runtime
        from tests.helpers.fake_mqtt import FakeMqttNetwork

        class Resolver:
            def resolve(self, _credentials_ref):
                return MqttCredentials(username="golden", password="golden", client_id="golden", app_key="golden")

        network = FakeMqttNetwork(clock=CLOCK)
        network.broker("local")
        control_runtime = build_zendure_mqtt_control_runtime(cfg.CONFIG, service_factory=network.control_service_factory(), credential_resolver=Resolver())
        control_runtime.start()
        mqtt_runtime = build_zendure_mqtt_runtime(cfg.CONFIG, service_factory=network.telemetry_service_factory(),
                                                  shared_services=control_runtime.services_by_ref, credential_resolver=Resolver())
        mqtt_runtime.start()
        devices.extend(control_runtime.devices)
    devices.extend(VendorClient(firmware, recorder) for firmware in firmwares if firmware.spec.transport == "vendor")
    paced_batteries = []
    marstek_firmwares = {firmware.spec.name: firmware for firmware in firmwares if firmware.spec.transport == "marstek"}
    if marstek_firmwares:
        from ems.marstek import MarstekVenus

        for entry in cfg.marstek_controller_configs():
            paced_batteries.append(MarstekVenus(cfg.marstek_device_settings(entry), udp=MarstekApi(marstek_firmwares[entry["name"]], recorder),
                                                clock=CLOCK.monotonic, controlled=True))
    anker_firmwares = {firmware.spec.name: firmware for firmware in firmwares if firmware.spec.transport == "anker"}
    if anker_firmwares:
        from ems.anker import AnkerSolix

        for entry in cfg.anker_controller_configs():
            paced_batteries.append(AnkerSolix(cfg.anker_device_settings(entry), link=AnkerLink(anker_firmwares[entry["name"]], recorder),
                                              clock=CLOCK.monotonic, controlled=True))
    devices.extend(paced_batteries)

    def run_paced_workers():
        for device in paced_batteries:
            for _turn in range(8):
                if device.step() > 0:
                    break
    by_serial = {firmware.sn: firmware for firmware in mqtt_firmwares}
    published = [0]

    def publish_reports():
        for firmware in mqtt_firmwares:
            if firmware.offline:
                continue
            report = firmware.report()
            body = {"sn": firmware.sn, "product": report["product"], "properties": report["properties"]}
            network.broker("local").inject(f"iot/PKGOLDEN/{firmware.sn}/properties/report", json.dumps(body).encode("utf-8"))

    def collect_mqtt_writes():
        if network is None:
            return
        writes = network.broker("local").writes
        for record in writes[published[0]:]:
            try:
                body = json.loads(record.payload)
            except ValueError:
                body = {"raw": recorder.normal(record.payload)}
            recorder.write(record.topic, "mqtt", body)
            parts = record.topic.split("/")
            firmware = by_serial.get(parts[2]) if len(parts) > 2 else None
            if firmware is not None and not firmware.offline and isinstance(body, dict):
                firmware.write(body.get("properties") or {})
        published[0] = len(writes)

    load = house_load_profile(**spec["load"])
    meter = FakeMeter(load, firmwares)

    runtime_state = start_runtime_state(
        cfg.runtime_state_path(),
        build_runtime_defaults(devices, cfg.ZENDURE_CONFIG),
        cfg.config_path(),
        cfg.runtime_defaults_revision(),
        placeholder_start=bool(cfg.template_placeholder_paths(cfg.CONFIG)),
    )
    cfg.move_startup_operating_values(runtime_state.data, runtime_state.save_unless_changed, loaded=not runtime_state.load_failed)
    validation = LiveValidationContext(cfg.config_path(), cfg.CONFIG, runtime_state)
    for section, values in spec["sections"].items():
        apply_section_update(runtime_state, section, values, validation, source="golden")
    schedule_store = ScheduleStore(paths.resolve_schedules_path(cfg.runtime_state_path()))
    for rule in spec["schedules"]:
        schedule_store.create(dict(rule, enabled=True), by="emsctl")
    scheduler = Scheduler(schedule_store, runtime_state, zone=local_zone(), validation_context=validation, devices=cfg.device_identities([dev.name for dev in devices]))
    frost = build_frost_recorder(lambda: cfg.frost_placement(runtime_state), devices, enabled=True)
    dashboard = FakeDashboardStore()
    influx = FakeInfluxWriter()
    controller = EMSController(
        devices,
        meter,
        sleep_enabled=False,
        runtime_state=runtime_state,
        dashboard_store=dashboard,
        influx_writer=influx,
        zendure_mqtt_runtime=mqtt_runtime,
        winter_store=build_winter_store(),
        scheduler=scheduler,
        power_limits=validation,
        frost_recorder=frost,
    )

    loop_seconds = float(cfg.LOOP_INTERVAL or 5)
    events = sorted(spec["events"], key=lambda event: event[0])
    trace = []
    _, setup_logs = recorder.take()
    trace.append({"c": -1, "logs": setup_logs, "import_failures": import_failures})

    def apply(event):
        kind = event[1]
        if kind == "system":
            apply_system_update(runtime_state, event[2], validation, source="golden")
        elif kind == "section":
            apply_section_update(runtime_state, event[2], event[3], validation, source="golden")
        elif kind == "device":
            apply_device_update(runtime_state, event[2], event[3], validation, source="golden")
        elif kind == "offline":
            by_name[event[2]].offline = event[3]
        elif kind == "vendor_hold":
            next(device for device in devices if device.name == event[2]).hold = event[3]
        elif kind == "vendor_ac_mode":
            next(device for device in devices if device.name == event[2]).ac_mode = event[3]
        elif kind == "post_fails":
            by_name[event[2]].post_fails = event[3]
        elif kind == "write_status":
            by_name[event[2]].write_status = event[3]
        elif kind == "temp":
            by_name[event[2]].temp_c = event[3]
        elif kind == "pv":
            by_name[event[2]].pv_override = event[3]
        elif kind == "firmware":
            by_name[event[2]].write(event[3])
        elif kind == "cmd":
            run_command(runtime_state, event[2], event[3], event[4], device=event[5] if len(event) > 5 else None, validation_context=validation, source="golden")
        elif kind == "meter_fail":
            meter.failing = event[2]
        elif kind == "meter_repeat":
            meter.repeat_for = event[2]
        elif kind == "jump":
            remaining = float(event[2])
            while remaining > 0:
                piece = min(60.0, remaining)
                CLOCK.advance(piece)
                for firmware in firmwares:
                    firmware.step(piece, FakeDateTime.now())
                remaining -= piece

    for cycle in range(spec["cycles"]):
        while events and events[0][0] == cycle:
            try:
                apply(events.pop(0))
            except Exception as exc:
                recorder.logs.append(["HARNESS", "event", f"{type(exc).__name__}: {recorder.normal(exc)}"])
        _install_datetime()
        CLOCK.advance(loop_seconds)
        local = FakeDateTime.now()
        for firmware in firmwares:
            firmware.step(loop_seconds, local)
        if network is not None:
            publish_reports()
        run_paced_workers()
        ok = controller.run_guarded()
        collect_mqtt_writes()
        run_paced_workers()
        status = build_control_status(controller, now=CLOCK.time(), now_monotonic=CLOCK.monotonic())
        try:
            decisions = history_decisions(controller)
        except Exception as exc:
            decisions = f"{type(exc).__name__}: {exc}"
        writes, logs = recorder.take()
        record = {
            "c": cycle,
            "ok": ok,
            "w": writes,
            "logs": logs,
            "status": _jsonable(status, recorder),
            "decisions": _jsonable(decisions, recorder),
            "dashboard": _jsonable(dashboard.snapshots, recorder),
            "influx": _jsonable(influx.batches, recorder),
            "soc": [round(firmware.soc_percent(), 3) for firmware in firmwares],
        }
        dashboard.snapshots.clear()
        influx.batches.clear()
        trace.append(record)

    charging = controller.charges_held_by_ems()
    controller.release_charging_devices()
    controller.restore_grid_export()
    collect_mqtt_writes()
    for device in paced_batteries:
        device.close()
    writes, logs = recorder.take()
    frost_files = {}
    frost_dir = os.path.join(workdir, "frost")
    for root_dir, _dirs, files in os.walk(frost_dir):
        for file_name in sorted(files):
            with open(os.path.join(root_dir, file_name), encoding="utf-8", errors="replace") as handle:
                frost_files[file_name] = recorder.normal(handle.read())
    trace.append({"c": "shutdown", "w": writes, "logs": logs, "charging": _jsonable(charging, recorder), "frost": frost_files})
    if coverage_out:
        sys.monitoring.set_events(sys.monitoring.COVERAGE_ID, 0)
        lines = {}
        for file_name, line in executed:
            lines.setdefault(os.path.relpath(file_name, ems_root), []).append(line)
        with open(coverage_out, "w", encoding="utf-8") as handle:
            json.dump({name: sorted(numbers) for name, numbers in lines.items()}, handle)
    return trace


def _executable_lines(path):
    with open(path, encoding="utf-8") as handle:
        code = compile(handle.read(), path, "exec")
    lines, stack = set(), [code]
    while stack:
        current = stack.pop()
        lines.update(line for _start, _end, line in current.co_lines() if line is not None)
        stack.extend(const for const in current.co_consts if hasattr(const, "co_lines"))
    return lines


def _functions(path):
    import ast

    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            spans.append((node.lineno, node.end_lineno, node.name))
    return spans


def coverage_report(files, seeds, jobs=4):
    """Run every built-in scenario and the seeds with line recording; print what of ``files`` ran."""

    from concurrent.futures import ThreadPoolExecutor as Pool

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    runs = [["--scenario", candidate["name"]] for candidate in builtin_scenarios()] + [["--seed", str(seed)] for seed in seeds]
    merged = {}
    with tempfile.TemporaryDirectory(prefix="golden-coverage-") as scratch:
        def one(index_arguments):
            index, arguments = index_arguments
            workdir = os.path.join(scratch, str(index))
            out = os.path.join(workdir, "lines.json")
            os.makedirs(workdir)
            subprocess.run(harness_command(*arguments, "--out", os.path.join(workdir, "trace.json"), "--workdir", os.path.join(workdir, "work"), "--coverage", out),
                           env=harness_environment(), check=True, capture_output=True, timeout=900)
            with open(out, encoding="utf-8") as handle:
                return json.load(handle)

        with Pool(max_workers=jobs) as pool:
            for result in pool.map(one, enumerate(runs)):
                for name, numbers in result.items():
                    merged.setdefault(name, set()).update(numbers)
    for name in files:
        executable = _executable_lines(os.path.join(root, name))
        ran = merged.get(name, set()) & executable
        print(f"{name}: {len(ran)}/{len(executable)} lines ({100.0 * len(ran) / max(1, len(executable)):.1f} %)")
        missed = []
        for start, end, function in _functions(os.path.join(root, name)):
            body = {line for line in executable if start <= line <= end}
            gap = body - ran
            if gap and len(gap) == len(body):
                missed.append((len(gap), function, start, "never ran"))
            elif gap:
                missed.append((len(gap), function, start, ",".join(str(line) for line in sorted(gap))[:160]))
        for count, function, start, where in sorted(missed, reverse=True):
            print(f"  {count:4d} {function} (line {start}): {where}")


GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "control")
BLOCK_CYCLES = 20


def _block_key(record):
    cycle = record["c"]
    return cycle if isinstance(cycle, str) or cycle < 0 else cycle // BLOCK_CYCLES


def golden_summary(document):
    """What a golden file keeps of a trace: every request in full, and a digest per block of cycles."""

    trace = document["trace"]
    writes = [[record["c"], *write] for record in trace for write in record.get("w", [])]
    blocks = []
    current, members = None, []
    for record in trace:
        key = _block_key(record)
        if members and key != current:
            blocks.append([str(current), _digest(members)])
            members = []
        current = key
        members.append(record)
    if members:
        blocks.append([str(current), _digest(members)])
    return {"scenario": document["scenario"], "cycles": len(trace) - 2, "writes": writes, "blocks": blocks, "digest": _digest(trace)}


def _digest(value):
    return hashlib.sha256(json.dumps(_settled(value), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:20]


def _settled(value):
    """``value`` with every float to six decimal places, as a digest takes it.

    Python 3.12 adds floats in ``sum()`` with compensation and 3.11 plainly, so
    an explained target can differ in its last bit between the two; that is no
    change of behaviour, and the required check runs on both.
    """

    if isinstance(value, float):
        return round(value, 6) + 0.0
    if isinstance(value, dict):
        return {key: _settled(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_settled(item) for item in value]
    return value


def harness_command(*arguments):
    return [sys.executable, "-B", os.path.abspath(__file__), *arguments]


def harness_environment(ems_first=None):
    """The environment a harness process runs in: a fixed hash seed, and ``ems_first`` ahead of this checkout."""

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    environment = dict(os.environ)
    environment["PYTHONHASHSEED"] = "0"
    environment["PYTHONPATH"] = os.pathsep.join(path for path in (ems_first, root) if path)
    environment.pop("EMS_CONFIG_FILE", None)
    return environment


def run_in_process(arguments, workdir, ems_first=None):
    """Run the harness in a process of its own; return its trace document."""

    out = os.path.join(workdir, "trace.json")
    result = subprocess.run(
        harness_command(*arguments, "--out", out, "--workdir", os.path.join(workdir, "work")),
        env=harness_environment(ems_first),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"harness {' '.join(arguments)} failed:\n{result.stderr[-4000:]}")
    with open(out, encoding="utf-8") as handle:
        return json.load(handle)


def record_golden(names=None):
    """Write the golden file of each built-in scenario from this checkout."""

    os.makedirs(GOLDEN_DIR, exist_ok=True)
    for candidate in builtin_scenarios():
        name = candidate["name"]
        if names and name not in names:
            continue
        with tempfile.TemporaryDirectory(prefix=f"golden-{name}-") as workdir:
            document = run_in_process(["--scenario", name], workdir)
        with open(os.path.join(GOLDEN_DIR, f"{name}.json"), "w", encoding="utf-8") as handle:
            json.dump(golden_summary(document), handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
        print(name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--out")
    parser.add_argument("--workdir")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--coverage", help="write the lines of ems that ran to this file")
    parser.add_argument("--coverage-report", nargs="+", metavar="FILE", help="print what of these files the scenarios run (paths below the checkout)")
    parser.add_argument("--coverage-seeds", default="1-40")
    parser.add_argument("--record", nargs="*", metavar="SCENARIO", help="write the golden files (all, or the scenarios named)")
    args = parser.parse_args(argv)
    if args.coverage_report:
        first, _, last = args.coverage_seeds.partition("-")
        coverage_report(args.coverage_report, range(int(first), int(last or first) + 1))
        return 0
    if args.record is not None:
        record_golden(set(args.record))
        return 0
    if args.list:
        for candidate in builtin_scenarios():
            print(candidate["name"])
        return 0
    spec = generated_scenario(args.seed) if args.seed is not None else find_scenario(args.scenario)
    workdir = args.workdir or tempfile.mkdtemp(prefix="golden-")
    os.makedirs(workdir, exist_ok=True)
    if os.listdir(workdir):
        raise SystemExit(f"{workdir} is not empty: a run starts from nothing")
    trace = run(spec, os.path.realpath(workdir), coverage_out=args.coverage)
    text = json.dumps({"scenario": spec["name"], "trace": trace}, sort_keys=True, separators=(",", ":"))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import logging
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ems import config as cfg
from ems.device_contract import FAMILY_ZENDURE
from ems.zendure import device_settings
from ems.zendure.capabilities import detect_capabilities
from ems.charge_record import (
    CHARGE_EXIT_FINAL,
    CHARGE_EXIT_IN_INPUT,
    CHARGE_EXIT_PENDING,
    CHARGE_EXIT_TO_OUTPUT,
    ChargeRecord,
)
from ems.grid_reading import GridReading
from ems.health import CommHealth, redact_error, redact_url_credentials
from ems.logging_utils import log_event
from ems.models import DEVICE_STATE_PROPERTIES, MAX_PACK_NUMBER, PACK_CELLS_APART, DeviceState, PackCells, parse_pack_count
from ems.power_direction import AC_MODE_INPUT, DEFAULT_SAFETY_PREEMPT_MARGIN_W
from ems.zendure_mqtt.payloads import extract_packs
from ems.zendure_mqtt.snapshot import observable_metrics


def zendure_write_succeeded(error_event, dev, response, **fields):
    """Log failed Zendure write responses and return success state."""

    status_code = getattr(response, "status_code", 0)

    if status_code < 300:
        return True

    response_text = getattr(response, "text", "") or ""
    fields.setdefault("device", dev.name)

    log_event(
        logging.WARNING,
        error_event,
        status_code=status_code,
        response_text=response_text[:200],
        **fields
    )

    return False


_ZENDURE_WRITE_PARAMETERS = frozenset({"dev", "field", "properties", "error_event", "timeout"})


def write_log_context(log_fields):
    """Log fields safe to pass to ``zendure_write``.

    A caller's context naming ``field`` collided with the parameter of the same
    name, and the TypeError meant the write was never sent at all.
    """

    return {
        key: value
        for key, value in (log_fields or {}).items()
        if key not in _ZENDURE_WRITE_PARAMETERS
    }


def zendure_write(dev, field, properties, error_event, timeout=2, **fields):
    """POST a Zendure properties write, record write health, return success.

    Records latency and success/failure on ``dev.write_health`` when present,
    and hands the properties and the outcome to ``dev.write_observer`` when
    set (``ems.frost_recorder``). On transport exceptions the failure is
    recorded before re-raising so callers keep their existing error logging
    and control flow.
    """

    health = getattr(dev, "write_health", None)
    observer = getattr(dev, "write_observer", None)
    start = time.monotonic()

    try:
        response = dev.session.post(
            f"http://{dev.ip}/properties/write",
            json={"sn": dev.sn, "properties": properties},
            timeout=timeout,
        )
    except Exception as exc:
        if health is not None:
            health.record_failure(
                error=exc,
                latency_ms=(time.monotonic() - start) * 1000.0,
                field=field,
            )
        if observer is not None:
            observer(properties, False)
        raise

    latency_ms = (time.monotonic() - start) * 1000.0
    ok = zendure_write_succeeded(error_event, dev, response, **fields)
    if observer is not None:
        observer(properties, ok)

    if health is not None:
        if ok:
            health.record_success(latency_ms, field=field)
        else:
            health.record_failure(
                error=f"http_status_{getattr(response, 'status_code', 0)}",
                latency_ms=latency_ms,
                field=field,
            )

    return ok

# =====================
# HTTP SESSION
# =====================


def create_session():
    """Create a requests session that retries a failed request once.

    The control loop runs again in a few seconds, so a retry inside a cycle
    only delays every later read and write. A write is never re-sent once it
    reached the device: read and status retries cover GET only, and only a
    connection that was never established is retried for a POST. A POST to an
    unreachable device used to block for about ten seconds and be sent four
    times.
    """

    session = requests.Session()

    retry = Retry(
        total=1,
        backoff_factor=0.3,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["GET"]
    )

    adapter = HTTPAdapter(max_retries=retry)

    session.mount("http://", adapter)
    session.mount("https://", adapter)

    return session


def _observed_pack_count(data, props):
    """Return the reported pack count, unless the report contradicts itself.

    A zero beside a populated ``packData`` is one bad poll, not a device that
    lost its battery, and absence unlocks behaviour that only a confirmed
    absence may unlock. Both placements the report uses are weighed, and the
    MQTT callers pass the aggregator's pack list under the same key.
    """

    packs = parse_pack_count(props.get("packNum"))

    if packs == 0 and (data.get("packData") or props.get("packData")):
        return None

    return packs


ZENDURE_TENTHS_KELVIN_AT_ZERO_C = 2731
PLAUSIBLE_DEVICE_TEMPERATURE_C = (-60.0, 120.0)
ZENDURE_CELL_VOLTAGE_HUNDREDTHS = 100
PLAUSIBLE_CELL_VOLTAGE_V = (1.5, 5.0)
PLAUSIBLE_PACK_POWER_W = (-10000.0, 10000.0)
ZENDURE_BATTERY_VOLTAGE_HUNDREDTHS = 100
PLAUSIBLE_BATTERY_VOLTAGE_V = (5.0, 120.0)
ZENDURE_PACK_CURRENT_TENTHS = 10
PLAUSIBLE_PACK_CURRENT_A = (-500.0, 500.0)
INT16_NEGATIVE_FIRST = 32768
UINT16_MAX = 65535
ZENDURE_PACK_STATES = (0, 1, 2)


def _zendure_reading(value, *, offset, divisor, digits, plausible):
    """A scaled Zendure reading, ``None`` when it is missing or no device can have it."""

    if isinstance(value, bool):
        return None
    try:
        raw = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(raw):
        return None
    reading = round((raw - offset) / divisor, digits)
    low, high = plausible
    return reading if low <= reading <= high else None


def zendure_temperature_c(value):
    """A Zendure temperature in °C, ``None`` when the device reports none.

    The devices report tenths of a kelvin (``hyperTmp``, ``packData[].maxTemp``),
    as Zendure's own Home Assistant integration reads them; a missing value
    would otherwise come out as −273 °C. A reading no device can have is no
    reading either.
    """

    return _zendure_reading(
        value,
        offset=ZENDURE_TENTHS_KELVIN_AT_ZERO_C,
        divisor=10,
        digits=1,
        plausible=PLAUSIBLE_DEVICE_TEMPERATURE_C,
    )


def zendure_cell_voltage_v(value):
    """A cell voltage in volts, ``None`` when the pack reports none.

    Zendure reports ``packData[].minVol``/``maxVol`` in hundredths of a volt.
    A reading no cell chemistry can have is no reading.
    """

    return _zendure_reading(
        value,
        offset=0,
        divisor=ZENDURE_CELL_VOLTAGE_HUNDREDTHS,
        digits=2,
        plausible=PLAUSIBLE_CELL_VOLTAGE_V,
    )


def zendure_pack_power_w(value):
    """A pack's own ``packData[].power`` in whole watts, ``None`` when it reports none.

    The direction is the pack's ``state``. Zendure sends a signed 16-bit value
    as unsigned (``batcur`` 65535 beside a 4 W drain is -1), so 32768-65535
    read as the negative value they encode; no pack moves 32 kW. A reading no
    pack can have is no reading.
    """

    reading = _signed_int16(value, divisor=1, digits=0)
    low, high = PLAUSIBLE_PACK_POWER_W
    return reading if reading is not None and low <= reading <= high else None


def _signed_int16(value, *, divisor, digits):
    """A signed 16-bit Zendure reading the device sends as unsigned, scaled."""

    reading = _zendure_reading(value, offset=0, divisor=1, digits=0, plausible=(-65536.0, 65536.0))
    if reading is None:
        return None
    if INT16_NEGATIVE_FIRST <= reading <= UINT16_MAX:
        reading -= UINT16_MAX + 1
    return round(reading / divisor, digits)


def zendure_battery_voltage_v(value):
    """A battery's voltage in volts, ``None`` when it reports none.

    The device's ``BatVolt`` and each pack's ``packData[].totalVol`` come in
    hundredths of a volt: the voltage across all the cells in series, about
    48 V, where ``minVol``/``maxVol`` name a single cell's. A missing value
    would otherwise read as 0 V; a reading no battery can have is no reading.
    """

    return _zendure_reading(
        value,
        offset=0,
        divisor=ZENDURE_BATTERY_VOLTAGE_HUNDREDTHS,
        digits=2,
        plausible=PLAUSIBLE_BATTERY_VOLTAGE_V,
    )


def zendure_pack_current_a(value):
    """The size of a pack's ``packData[].batcur`` in amps, ``None`` when it reports none.

    Zendure reports tenths of an amp as a signed 16-bit value sent unsigned
    (65535 beside a 4 W drain is -0.1 A). Only the size is kept: the
    direction is the pack's ``state``, as for its power.
    """

    reading = _signed_int16(value, divisor=ZENDURE_PACK_CURRENT_TENTHS, digits=1)
    low, high = PLAUSIBLE_PACK_CURRENT_A
    return abs(reading) + 0.0 if reading is not None and low <= reading <= high else None


def pack_flow(size, state):
    """A pack reading signed by the direction its state names, as the history keeps the battery.

    Positive while the pack charges (state 1), negative while it discharges
    (state 2), 0 for an idle pack that reports none; ``None`` when the state
    names no direction or an idle pack reports some, rather than a guess.
    A chart draws it below zero while charging, as it draws the battery.
    """

    if size is None:
        return None
    if state == 1:
        return abs(size) + 0.0
    if state == 2:
        return -abs(size) + 0.0
    return 0.0 if state == 0 and size == 0 else None


def zendure_pack_state(value):
    """A pack's ``packData[].state``: 0 idle, 1 charging, 2 discharging; ``None`` otherwise."""

    reading = _zendure_reading(value, offset=0, divisor=1, digits=6, plausible=(0.0, 2.0))
    if reading is None or reading not in ZENDURE_PACK_STATES:
        return None
    return int(reading)


def zendure_pack_soc(value):
    """A pack's ``packData[].socLevel`` in whole percent, ``None`` when it reports none or one no pack can have."""

    reading = _zendure_reading(value, offset=0, divisor=1, digits=0, plausible=(0.0, 100.0))
    return None if reading is None else reading + 0.0


def battery_pack_cells(data, props):
    """Each pack's lowest and highest cell voltage, the packs numbered from 1.

    Empty unless the report counts its packs (``packNum``, at most
    ``MAX_PACK_NUMBER``), lists as many and names each by a serial of its own:
    a list short of one pack, or one in an order of its own, would file one
    pack's cells under another's number. The packs are numbered in serial
    order, so reports that list the same packs in another order number them
    the same, and adding or removing a pack renumbers the ones after it; the
    serial itself is not kept.
    """

    packs = extract_packs(data, props)
    count = parse_pack_count(props.get("packNum"))
    serials = [pack.get("sn") for pack in packs]
    if not packs or count != len(packs) or count > MAX_PACK_NUMBER:
        return ()
    if not all(isinstance(sn, str) and sn for sn in serials) or len(set(serials)) != len(serials):
        return ()
    packs = sorted(packs, key=lambda pack: pack["sn"])
    return tuple(_pack_cells(number, pack) for number, pack in enumerate(packs, start=1))


def _pack_cells(number, pack):
    low = zendure_cell_voltage_v(pack.get("minVol"))
    high = zendure_cell_voltage_v(pack.get("maxVol"))
    if low is not None and high is not None and low > high:
        low = high = None
    power = zendure_pack_power_w(pack.get("power"))
    state = zendure_pack_state(pack.get("state"))
    return PackCells(
        pack=number,
        cell_min_v=low,
        cell_max_v=high,
        power_w=power,
        state=state,
        temp_c=zendure_temperature_c(pack.get("maxTemp")),
        soc=zendure_pack_soc(pack.get("socLevel")),
        voltage_v=zendure_battery_voltage_v(pack.get("totalVol")),
        current_a=pack_flow(zendure_pack_current_a(pack.get("batcur")), state),
        flow_w=pack_flow(power, state),
        cells_paired=not pack.get(PACK_CELLS_APART),
    )


def parse_device(data):
    """Extract relevant values from Zendure API response."""

    props = data.get("properties", {})

    return DeviceState(
        soc=props.get("electricLevel") or 0,

        min_soc=(props.get("minSoc") or 0) / 10,
        max_soc=(props.get("socSet") or 0) / 10,

        solar=props.get("solarInputPower") or 0,
        output=props.get("outputHomePower") or 0,

        pack_in=props.get("packInputPower") or 0,
        pack_out=props.get("outputPackPower") or 0,

        temp=zendure_temperature_c(props.get("hyperTmp")),
        voltage=zendure_battery_voltage_v(props.get("BatVolt")),
        rssi=props.get("rssi") or 0,

        remain_minutes=round((props.get("remainOutTime") or 0), 1),

        solar1=props.get("solarPower1") or 0,
        solar2=props.get("solarPower2") or 0,
        solar3=props.get("solarPower3") or 0,
        solar4=props.get("solarPower4") or 0,
        pv_inputs_reported=tuple(props.get(f"solarPower{index}") is not None for index in range(1, 5)),

        output_limit=props.get("outputLimit") or 0,
        soc_limit=props.get("socLimit") or 0,
        pack_state=props.get("packState") or 0,

        fault_level=props.get("faultLevel") or 0,

        smart_mode=props.get("smartMode") or 0,
        grid_off_mode=props.get("gridOffMode") or 0,
        ac_mode=props.get("acMode") or 0,
        ac_status=props.get("acStatus") or 0,
        dc_status=props.get("dcStatus") or 0,
        grid_state=props.get("gridState") or 0,
        input_limit_w=props.get("inputLimit") or 0,
        charge_max_limit_w=_reported_charge_ceiling(props),
        grid_input=props.get("gridInputPower") or 0,
        grid_reverse=props.get("gridReverse") or 0,
        grid_reverse_reported=_whole_number(props.get("gridReverse")) is not None,
        pass_state=_whole_number(props.get("pass")),
        reverse_state=_whole_number(props.get("reverseState")),
        heat_state=_whole_number(props.get("heatState")),
        low_temp=_whole_number(props.get("lowTemperature")),
        error_flag=_whole_number(props.get("is_error")),
        charge_avail_w=_whole_number(props.get("chargeAvailPower")),
        discharge_avail_w=_whole_number(props.get("dischargeAvailPower")),
        derate=_whole_number(props.get("derateFlag")),
        pack_num=_observed_pack_count(data, props),
        soc_status=props.get("socStatus") or 0,
        battery_calibration_time=props.get("batCalTime"),
        battery_packs=battery_pack_cells(data, props),
        ac_mode_reported=props.get("acMode") is not None,
        min_soc_reported=props.get("minSoc") is not None,
        max_soc_reported=props.get("socSet") is not None,
        smart_mode_reported=props.get("smartMode") is not None,
        grid_off_mode_reported=props.get("gridOffMode") is not None,
        input_limit_reported=props.get("inputLimit") is not None,
        setting_properties=device_settings.reported_properties(props),
    )


def _whole_number(value):
    """``value`` as an int when the report carries it as a whole number, else None."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if float(value).is_integer() else None


def _reported_charge_ceiling(props):
    """The charge ceiling the device reports, or None when it reports none.

    Absent and zero are different answers: a device that says 0 has refused a
    charge, and only one that says nothing may fall back to its model rating.
    """

    for key in ("chargeMaxLimit", "chargeLimit"):
        if props.get(key) is not None:
            return props[key]
    return None


def zero_device_state():
    """Create an empty telemetry state for unavailable devices."""

    return DeviceState(
        soc=0,
        min_soc=0,
        max_soc=0,
        solar=0,
        output=0,
        pack_in=0,
        pack_out=0,
        temp=None,
        voltage=None,
        rssi=0,
        remain_minutes=0,
        solar1=0,
        solar2=0,
        solar3=0,
        solar4=0,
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
        input_limit_w=0,
        charge_max_limit_w=None,
        grid_input=0,
        grid_reverse=0,
        pack_num=None,
        soc_status=0,
        battery_calibration_time=None,
        ac_mode_reported=False,
        min_soc_reported=False,
        max_soc_reported=False,
        smart_mode_reported=False,
        grid_off_mode_reported=False,
        input_limit_reported=False,
    )

class ZendureClient:
    """Client for a single Zendure device.

    ``charge_commanded`` is true from a charge command until the device reports
    that it left the charge after an exit (see :class:`ChargeRecord`). It
    decides the shape of the next write, and the controller reads it as its own
    record of a charge, the one that outlives a reset of its regulation memory
    or the device's absence.
    """

    control_gate = "api"
    family = FAMILY_ZENDURE
    supports_state_reconciliation = True

    def __init__(
        self,
        name,
        ip,
        sn,
        session,
        min_soc,
        max_soc,
        smart_mode,
        grid_off_mode,
        max_power=None,
        pv_kwp=1.0,
        battery_kwh=1.0,
        pv_priority_factor=1.0,
        *,
        hardware_profile=None,
        ac_discharge_enabled=True,
        ac_charge_enabled=True,
        max_charge_power_w=0
    ):
        self.name = name
        self.ip = ip
        self.sn = sn
        self.session = session
        self.min_soc = cfg.device_soc_limit(name, "min_soc", min_soc)
        self.max_soc = cfg.device_soc_limit(name, "max_soc", max_soc)
        self.smart_mode = smart_mode
        self.grid_off_mode = grid_off_mode
        self.max_power = cfg.device_power_ceiling(max_power)
        self.pv_kwp = pv_kwp or 1.0
        self.battery_kwh = battery_kwh or 1.0
        self.pv_priority_factor = pv_priority_factor or 1.0
        self.hardware_profile = hardware_profile or None
        self.ac_discharge_enabled = bool(ac_discharge_enabled)
        self.ac_charge_enabled = bool(ac_charge_enabled)
        self.max_charge_power_w = max_charge_power_w or 0
        self.observed_product = None
        self.observed_settings = {}
        self.last_report = None
        self.write_observer = None
        self._charge = ChargeRecord()
        self.observed_in_charge_mode = False
        self._ignored_report_values_named = set()
        self.read_health = CommHealth(name, kind="read")
        self.write_health = CommHealth(name, kind="write")

    @property
    def charge_commanded(self):
        return self._charge.open

    def charge_exit_due(self):
        return self._charge.exit_due(time.monotonic())

    def charge_exit_exhausted(self):
        return self._charge.exit_exhausted(time.monotonic())

    def found_exit_due(self):
        return self._charge.found_exit_due(time.monotonic())

    def found_exit_exhausted(self):
        return self._charge.found_exit_exhausted(time.monotonic())

    @property
    def found_exit_attempts(self):
        return self._charge.found_exit_attempts

    @property
    def found_charge_left(self):
        return self._charge.found_charge_left

    def release_charge_record(self):
        """The charge is not the EMS's from here: a claim that writes its own, or the device's."""

        self._charge.release()

    def fetch(self):
        """Fetch current device state."""

        start = time.monotonic()
        try:
            r = self.session.get(
                f"http://{self.ip}/properties/report",
                timeout=2
            )
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code} from /properties/report")
            data = r.json()
            if not isinstance(data, dict) or not isinstance(
                data.get("properties"), dict
            ):
                raise ValueError("report carries no properties object")

            if data.get("product"):
                self.observed_product = str(data["product"])
            self.last_report = data
            report = data["properties"]
            properties = observable_metrics(report)
            self._note_ignored_report_values(report, properties)
            state = parse_device({
                "properties": properties,
                "packData": data.get("packData") or report.get("packData"),
            })
            self.observed_settings = state.setting_properties
            self.observed_in_charge_mode = (
                state.ac_mode == AC_MODE_INPUT and state.smart_mode == 1
            )
            self._charge.observe(
                state, setpoint_reported="inputLimit" in properties
            )
            self.read_health.record_success((time.monotonic() - start) * 1000.0)
            return state

        except Exception as e:
            self.observed_in_charge_mode = False
            self.read_health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
            )
            logging.warning(f"{self.name} fetch failed: {e}")
            return None

    def _note_ignored_report_values(self, report, readable):
        """Name once each field ``parse_device`` reads that a report carried as no usable number."""

        for name in sorted(DEVICE_STATE_PROPERTIES.intersection(report).difference(readable)):
            if name in self._ignored_report_values_named:
                continue
            self._ignored_report_values_named.add(name)
            log_event(
                logging.INFO,
                "http_report_value_ignored",
                device=self.name,
                metric=name,
                reason="not_a_usable_number",
            )

    def capabilities(self, state):
        """What the device can do this cycle, read from its firmware's report (ems.device_contract)."""

        return detect_capabilities(state)

    def write_output_limit(self, value):
        """POST outputLimit to the local device API; return success."""

        return zendure_write(
            self,
            "outputLimit",
            {"outputLimit": int(value)},
            "write_output_limit_error",
            target_w=value,
        )

    def resolved_hardware_profile(self):
        """Resolve this device's model id, or None.

        A config-pinned value is decisive and the device's own ``product`` field
        corroborates it — the same evidence precedence discovery already uses, so
        a local HTTP device needs no separate identification rule.
        """

        from ems.mqtt_control.zendure_profiles import resolve_device_profile

        return resolve_device_profile(self.hardware_profile, self.observed_product)

    def dispatch_output_limit(self, value, charge_exit=None):
        """Dispatch a signed power target over the local HTTP API.

        A non-negative target keeps the historic single-property write: the
        atomic set would also carry ``smartMode`` on every loop, and that is a
        flash-persistent operating mode nothing measured says is free to
        rewrite at five-second cadence. A device someone else holds in AC input
        gets that write too; taking it back is the state reconciler's, behind
        its own gate.

        Leaving a charge is a direction change, and a bare ``outputLimit`` is
        ignored by a device in ``acMode = 1``. So while this client's charge is
        on record, a non-negative target is the exit: the atomic set, the same
        command MQTT sends, or with ``charge_exit=CHARGE_EXIT_IN_INPUT`` the
        bare ``inputLimit = 0`` that ends the charge and leaves the device in
        the AC-input role a claim gave it. The record ends when the device
        reports it left the charge, not when it answered the exit; until then
        the exit goes out again once per resend window, and in between nothing
        is written. An exit the device answered with an error counts as sent:
        it is asked again after the window, not every cycle.
        ``charge_exit=CHARGE_EXIT_TO_OUTPUT`` sends the atomic exit for a charge
        that is not on record -- the one exit the controller decides for an AC
        input it cannot attribute. One the device answered, accepted or
        refused, is held back the same way until the resend window has passed,
        and for good once it was answered ``FOUND_EXIT_ATTEMPTS`` times;
        whether the device took it is the next report's to say. A stop to 0 W,
        or a cut by ``DEFAULT_SAFETY_PREEMPT_MARGIN_W`` below the target the
        last exit carried, is not held behind the exit of the EMS's own charge
        (K23): it goes out as the device's target, not as an exit, and keeps
        that exit's resend window and count.
        ``charge_exit=CHARGE_EXIT_FINAL`` is the shutdown release: the atomic
        exit, whatever the window says.

        A charge needs a model whose AC charge path is established — the
        command shape is shared across the ZenSDK family, the capability is
        not. Entering one is the atomic set; inside a charge this client
        started and the device shows in ``acMode = 1`` with ``smartMode = 1``,
        a power change is the bare ``inputLimit`` the device honours there, so
        ``smartMode`` is not rewritten on every change either. Whenever the
        device shows anything else, the set is sent whole again.
        """

        from ems.mqtt_control import dispatch
        from ems.mqtt_control.power_capability import (
            BLOCK_TRANSPORT_WRITE_NOT_IMPLEMENTED,
            WRITE_PROFILE_ZENSDK_PROPERTIES,
        )
        from ems.mqtt_control.zendure_profiles import (
            OPERATION_CHARGE,
            hardware_profile_by_name,
        )
        from ems.zendure.power_command import build_zensdk_power_operation

        target = int(value)
        record = self._charge
        final = charge_exit == CHARGE_EXIT_FINAL
        found_exit = charge_exit == CHARGE_EXIT_TO_OUTPUT
        if target >= 0 and not (record.open or final or found_exit):
            ok = self.write_output_limit(target)
            return (
                dispatch.published(target)
                if ok
                else dispatch.failed(target, reason="http_write_failed")
            )

        if target >= 0:
            now = time.monotonic()
            held = not final and (
                not record.exit_due(now)
                if record.open
                else found_exit and not record.found_exit_due(now)
            )
            if held and not record.reduces_exit(
                target, margin_w=DEFAULT_SAFETY_PREEMPT_MARGIN_W
            ):
                return dispatch.coalesced(target, command_state=CHARGE_EXIT_PENDING)
            field, properties = (
                ("inputLimit", {"inputLimit": 0})
                if record.open and charge_exit == CHARGE_EXIT_IN_INPUT
                else ("outputLimit", build_zensdk_power_operation(target).properties)
            )
            ok = zendure_write(
                self,
                field,
                properties,
                "write_output_limit_error",
                target_w=target,
            )
            if held:
                record.reduction_sent(target)
            else:
                record.exit_sent(now, target)
                if found_exit:
                    record.found_exit_sent(now)
            return (
                dispatch.published(target)
                if ok
                else dispatch.failed(target, reason="http_write_failed")
            )

        profile_id = self.resolved_hardware_profile()
        profile = hardware_profile_by_name(profile_id) if profile_id else None
        if profile is None:
            return dispatch.rejected(target, reason="unknown_hardware_profile")
        if not profile.supports_operation(OPERATION_CHARGE):
            return dispatch.rejected(target, reason="charge_target_unsupported")
        if profile.power_write_profile != WRITE_PROFILE_ZENSDK_PROPERTIES:
            return dispatch.rejected(
                target, reason=BLOCK_TRANSPORT_WRITE_NOT_IMPLEMENTED
            )

        operation = build_zensdk_power_operation(target)
        properties = (
            {"inputLimit": operation.properties["inputLimit"]}
            if record.open and self.observed_in_charge_mode
            else operation.properties
        )
        record.charge_sent(operation.properties["inputLimit"])
        ok = zendure_write(
            self,
            "inputLimit",
            properties,
            "write_charge_limit_error",
            target_w=target,
        )
        return (
            dispatch.published(target)
            if ok
            else dispatch.failed(target, reason="http_write_failed")
        )

    def write_properties(
        self, properties, *, reason, field=None, error_event=None, log_fields=None
    ):
        """Transport-neutral property-write capability, HTTP implementation.

        POSTs the properties to the device's local ``/properties/write``
        endpoint and returns a structured dispatch result. ``reason`` names the
        controller path for health/diagnostics; ``field``/``error_event`` keep
        the historic write-health and error-log identities.
        """

        from ems.mqtt_control import dispatch

        ok = zendure_write(
            self,
            field or ",".join(properties),
            properties,
            error_event or "write_properties_error",
            **write_log_context(log_fields),
        )
        if ok:
            return dispatch.published(None)
        return dispatch.failed(None, reason="http_write_failed")


class ShellyClient:
    """Client for Shelly power meter."""

    provider = "Shelly"

    def __init__(self, ip, session, channels=None):
        self.ip = ip
        self.session = session
        self._channels = _normalize_shelly_channels(channels)
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    @property
    def channels(self):
        return self._channels

    def get_power(self):
        """Return current household power usage."""

        start = time.monotonic()
        try:
            r = self.session.get(
                f"http://{self.ip}/rpc/Shelly.GetStatus",
                timeout=3
            )

            self.last_value = round(
                _parse_shelly_power(
                    r.json(),
                    channels=self._channels,
                ),
                1
            )
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "shelly_read_error",
                ip=self.ip,
                channels=self._channels,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value


class Shelly3EMGen1Client:
    """Client for Shelly 3EM Gen1 power meters."""

    provider = "Shelly 3EM Gen1"

    def __init__(self, ip, session, channels=None):
        self.ip = ip
        self.session = session
        self._channels = _normalize_shelly_channels(channels)
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    @property
    def channels(self):
        return self._channels

    def get_power(self):
        """Return current household/grid power usage."""

        start = time.monotonic()
        try:
            r = self.session.get(
                f"http://{self.ip}/status",
                timeout=3
            )

            self.last_value = round(
                _parse_shelly_3em_gen1_power(
                    r.json(),
                    channels=self._channels,
                ),
                1
            )
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "shelly_3em_gen1_read_error",
                ip=self.ip,
                channels=self._channels,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value


class EcoTrackerClient:
    """Client for everHome EcoTracker local REST API."""

    provider = "EcoTracker"

    def __init__(self, ip, session):
        self.ip = ip
        self.session = session
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    def get_power(self):
        """Return current household/grid power usage."""

        start = time.monotonic()
        try:
            r = self.session.get(
                f"http://{self.ip}/v1/json",
                timeout=3
            )

            self.last_value = round(
                _parse_ecotracker_power(r.json()),
                1
            )
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "ecotracker_read_error",
                ip=self.ip,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value


METER_FROZEN_AFTER_S = 30.0


class FrozenTimestampGuard:
    """Fails a reading whose meter time stamp has not moved for too long.

    A reader in front of a smart meter keeps answering with the last telegram
    when the meter stops sending; its time stamp is the only sign of that. A
    reading without a time stamp passes, since there is nothing to compare.
    :meth:`check` answers whether the reading is a new one.
    """

    def __init__(self, clock=time.monotonic, frozen_after_s=METER_FROZEN_AFTER_S):
        self._clock = clock
        self._frozen_after_s = frozen_after_s
        self._timestamp = None
        self._since = None

    def check(self, timestamp):
        now = self._clock()
        if timestamp is None or timestamp != self._timestamp:
            self._timestamp, self._since = timestamp, now
            return True
        frozen_s = now - self._since
        if frozen_s > self._frozen_after_s:
            raise ValueError(
                f"the smart meter has sent no new reading for {frozen_s:.0f} s (time stamp {timestamp})"
            )
        return False


class HomeWizardP1Client:
    """Client for the HomeWizard P1 Meter local API v2.

    The meter's own time stamp tells a new reading from an old one; when it has
    not moved for :data:`METER_FROZEN_AFTER_S` the smart meter has stopped
    sending, and the reading counts as failed instead of being regulated on.
    """

    provider = "HomeWizard P1"

    def __init__(self, api, *, clock=time.monotonic):
        self.api = api
        self.ip = api.host
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")
        self._clock = clock
        self._frozen = FrozenTimestampGuard(clock)
        self._sequence = 0
        self._received_at = None

    def get_power(self):
        """Return current grid power: positive import, negative export."""

        start = time.monotonic()
        polled_at = self._clock()
        try:
            power, timestamp = _parse_homewizard_p1_measurement(self.api.measurement())
            power = round(power, 1)
            if self._frozen.check(timestamp) or power != self.last_value:
                self._sequence += 1
                self._received_at = polled_at
            self.last_value = power
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "homewizard_p1_read_error",
                ip=self.ip,
                reason=getattr(e, "reason", None),
                error=e,
                stale_value=self.last_value
            )

        return self.last_value

    def get_reading(self):
        """The grid power; a new meter time stamp or a new value is a new reading.

        A reading is dated by the read that first returned it.
        """

        power = self.get_power()
        return GridReading(power, self._sequence, self._received_at)

    def close(self):
        self.api.close()


class PowerfoxClient:
    """Client for the local API of a powerfox poweropti.

    The poweropti answers at ``/value`` with its meter's OBIS values and its own
    time stamp, which stops moving when the optical head loses the meter.
    """

    provider = "powerfox poweropti"

    def __init__(self, ip, session, api_key, *, port=80, clock=time.monotonic):
        self.ip = ip
        self.session = session
        self._url = f"http://{ip}/value" if port == 80 else f"http://{ip}:{port}/value"
        self._api_key = api_key
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")
        self._clock = clock
        self._frozen = FrozenTimestampGuard(clock)
        self._sequence = 0
        self._received_at = None

    def get_power(self):
        """Return current grid power: positive import, negative export."""

        start = time.monotonic()
        polled_at = self._clock()
        try:
            r = self.session.get(self._url, headers={"X-API-KEY": self._api_key}, timeout=3)
            if r.status_code == 401:
                raise ValueError("the poweropti refused the API key, or its PRO service is not active")
            r.raise_for_status()
            power, timestamp = _parse_powerfox_value(r.json())
            power = round(power, 1)
            if self._frozen.check(timestamp) or power != self.last_value:
                self._sequence += 1
                self._received_at = polled_at
            self.last_value = power
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "powerfox_read_error",
                ip=self.ip,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value

    def get_reading(self):
        """The grid power; a new meter time stamp or a new value is a new reading.

        A reading is dated by the read that first returned it.
        """

        power = self.get_power()
        return GridReading(power, self._sequence, self._received_at)


DSMR_MAX_AGE_S = 15.0


class DsmrTcpClient:
    """Grid power from DSMR P1 telegrams that a bridge passes on over TCP.

    A telegram counts once it arrives; between two telegrams the last one
    stands, and when none has arrived for :data:`DSMR_MAX_AGE_S` the reading
    counts as failed and the connection is opened again, since a bridge that
    restarted never says so on a connection that only receives.
    """

    provider = "DSMR P1"
    transport = "tcp"

    def __init__(self, reader, *, clock=time.monotonic):
        self.reader = reader
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")
        self._clock = clock
        self._received_at = None
        self._quiet_since = None
        self._sequence = 0

    @property
    def endpoint(self):
        return self.reader.endpoint

    def get_power(self):
        """Return current grid power: positive import, negative export."""

        start = time.monotonic()
        try:
            try:
                telegrams = self.reader.poll()
            except OSError:
                self._quiet_since = None
                raise
            reading = _newest_dsmr_reading(telegrams)
            now = self._clock()
            if reading is not None:
                self.last_value = reading.power_w
                self._received_at = self._quiet_since = now
                self._sequence += 1
            else:
                self._check_quiet(now)
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "dsmr_p1_tcp_read_error",
                endpoint=self.endpoint,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value

    def get_reading(self):
        """The grid power; each telegram is one reading, dated by the poll that took it."""

        power = self.get_power()
        return GridReading(power, self._sequence, self._received_at)

    def close(self):
        self.reader.close()

    def _check_quiet(self, now):
        if self._quiet_since is None:
            self._quiet_since = now
        if now - self._quiet_since > DSMR_MAX_AGE_S:
            self.reader.close()
            self._quiet_since = now
        if self._received_at is None:
            raise ValueError("no telegram from the P1 bridge yet")
        age = now - self._received_at
        if age > DSMR_MAX_AGE_S:
            raise ValueError(f"no telegram from the P1 bridge for {age:.0f} s")


def _newest_dsmr_reading(telegrams):
    from ems.dsmr import DsmrError, parse_telegram

    error = None
    for raw in reversed(telegrams):
        try:
            return parse_telegram(raw)
        except DsmrError as exc:
            error = error or exc
    if error is not None:
        raise error
    return None


class TasmotaHttpClient:
    """Client for Tasmota HTTP JSON smart meter payloads."""

    provider = "Tasmota"

    def __init__(self, url, power_path, session, export_path=""):
        self.url = url
        self.power_path = power_path
        self.export_path = export_path
        self.session = session
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    def get_power(self):
        """Return current household/grid power usage."""

        start = time.monotonic()
        try:
            r = self.session.get(
                self.url,
                timeout=3
            )

            self.last_value = round(
                _parse_tasmota_http_power(r.json(), self.power_path, self.export_path),
                1
            )
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "tasmota_http_read_error",
                url=redact_url_credentials(self.url),
                power_path=self.power_path,
                error=redact_error(e),
                stale_value=self.last_value
            )

        return self.last_value


class ZendureGridMeterHttpClient:
    """Client for a Zendure local-HTTP grid meter (D0 or Smart Meter 3CT).

    Both models serve a flat numeric ``total_power`` at ``/properties/report``.
    The discovered port is preserved (default 80) so mDNS-advertised endpoints on
    a non-default port keep working at runtime.
    """

    provider = "Zendure Grid Meter (HTTP)"

    def __init__(self, ip, session, *, port=80):
        self.ip = ip
        self.port = int(port or 80)
        self.session = session
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    @property
    def endpoint(self):
        return f"http://{self.ip}:{self.port}/properties/report"

    def get_power(self):
        """Return current household/grid power usage."""

        start = time.monotonic()
        try:
            r = self.session.get(self.endpoint, timeout=3)

            self.last_value = round(
                _parse_zendure_grid_meter_http_power(r.json()),
                1
            )
            self.health.record_success((time.monotonic() - start) * 1000.0)

        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "zendure_grid_meter_http_read_error",
                ip=self.ip,
                port=self.port,
                error=e,
                stale_value=self.last_value
            )

        return self.last_value




class MqttGridMeterClient:
    """Non-blocking MQTT subscriber for grid power values."""

    provider = "MQTT"
    transport = "mqtt"

    def __init__(
        self,
        host,
        port,
        topic,
        *,
        username="",
        password="",
        payload_format="number",
        value_path="",
        export_value_path="",
        value_scale=1.0,
        max_age_seconds=15,
        tls=False,
        tls_insecure=False,
        client_factory=None,
        provider=None,
    ):
        if provider:
            self.provider = provider
        self.host = str(host).strip()
        self.port = int(port)
        self.topic = str(topic).strip()
        self.username = str(username or "")
        self.payload_format = str(payload_format or "number").strip().lower()
        self.value_path = str(value_path or "").strip()
        self.export_value_path = str(export_value_path or "").strip()
        self.value_scale = float(value_scale)
        self._export_seen = False
        self.max_age_seconds = max(1, int(max_age_seconds))
        self.tls = bool(tls)
        self.tls_insecure = bool(tls_insecure)
        self.last_value = 0
        self.last_message_monotonic = None
        self.health = CommHealth(self.provider, kind="read")
        self._lock = threading.Lock()
        self._sequence = 0
        self._connect_error = None
        self._client = self._create_client(client_factory)

        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message
        self._client.on_disconnect = self._on_disconnect

        if self.username:
            self._client.username_pw_set(self.username, password or None)

        # TLS mirrors the Zendure MQTT read client: normal certificate
        # verification by default; tls_insecure disables chain and hostname
        # verification only when explicitly enabled (and is surfaced in
        # diagnostics). Applied before connect.
        cfg.configure_mqtt_client_tls(
            self._client, tls=self.tls, tls_insecure=self.tls_insecure
        )

        try:
            self._client.connect_async(self.host, self.port, keepalive=30)
            self._client.loop_start()
        except Exception as exc:
            self._connect_error = exc
            log_event(
                logging.WARNING,
                "mqtt_grid_meter_connect_error",
                host=self.host,
                port=self.port,
                topic=self.topic,
                error=exc,
            )

    @property
    def endpoint(self):
        return f"{self.host}:{self.port} {self.topic}"

    def _create_client(self, client_factory):
        if client_factory is not None:
            return client_factory()

        try:
            import paho.mqtt.client as mqtt
        except ImportError as exc:
            raise RuntimeError(
                "MQTT grid meter requires the paho-mqtt package"
            ) from exc

        try:
            return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        except (AttributeError, TypeError):
            return mqtt.Client()

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if _mqtt_rc_success(rc):
            self._connect_error = None
            client.subscribe(self.topic)
            log_event(
                logging.INFO,
                "mqtt_grid_meter_connected",
                host=self.host,
                port=self.port,
                topic=self.topic,
            )
            return

        self._connect_error = f"connect_rc_{rc}"
        log_event(
            logging.WARNING,
            "mqtt_grid_meter_connect_error",
            host=self.host,
            port=self.port,
            topic=self.topic,
            rc=rc,
        )

    def _on_disconnect(self, client, userdata, *args):
        rc = args[-2] if len(args) >= 3 else (args[0] if args else 0)
        if _mqtt_rc_success(rc):
            return
        self._connect_error = f"disconnect_rc_{rc}"
        log_event(
            logging.WARNING,
            "mqtt_grid_meter_disconnected",
            host=self.host,
            port=self.port,
            topic=self.topic,
            rc=rc,
        )

    def _on_message(self, client, userdata, message):
        try:
            value = _parse_mqtt_grid_power_payload(
                message.payload,
                payload_format=self.payload_format,
                value_path=self.value_path,
                export_value_path=self.export_value_path,
                missing_export_is_zero=self._export_seen,
                value_scale=self.value_scale,
            )
            self._export_seen = bool(self.export_value_path)
        except Exception as exc:
            self.health.record_failure(error=exc, latency_ms=0.0, stale_used=True)
            log_event(
                logging.WARNING,
                "mqtt_grid_meter_parse_error",
                topic=getattr(message, "topic", self.topic),
                payload_format=self.payload_format,
                value_path=self.value_path,
                error=exc,
                stale_value=self.last_value,
            )
            return

        with self._lock:
            self.last_value = round(value, 1)
            self.last_message_monotonic = time.monotonic()
            self._sequence += 1

    def get_power(self):
        """Return the latest received MQTT grid power without blocking."""

        return self.get_reading().power_w

    def get_reading(self):
        """The latest received grid power; each message is one reading, dated when it arrived."""

        start = time.monotonic()
        with self._lock:
            value = self.last_value
            last_message_monotonic = self.last_message_monotonic
            sequence = self._sequence

        latency_ms = (time.monotonic() - start) * 1000.0
        if last_message_monotonic is None:
            error = self._connect_error or "no MQTT message received yet"
            self.health.record_failure(
                error=error,
                latency_ms=latency_ms,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "mqtt_grid_meter_no_value",
                host=self.host,
                port=self.port,
                topic=self.topic,
                error=error,
                stale_value=value,
            )
            return GridReading(value, sequence, last_message_monotonic)

        age_seconds = time.monotonic() - last_message_monotonic
        if age_seconds > self.max_age_seconds:
            self.health.record_failure(
                error=f"MQTT value stale after {age_seconds:.1f}s",
                latency_ms=latency_ms,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                "mqtt_grid_meter_stale",
                host=self.host,
                port=self.port,
                topic=self.topic,
                age_seconds=round(age_seconds, 1),
                max_age_seconds=self.max_age_seconds,
                stale_value=value,
            )
            return GridReading(value, sequence, last_message_monotonic)

        self.health.record_success(latency_ms)
        return GridReading(value, sequence, last_message_monotonic)

    def close(self):
        try:
            self._client.loop_stop()
        except Exception:
            pass
        try:
            self._client.disconnect()
        except Exception:
            pass


class E3dcModbusGridMeterClient:
    """Grid power from an E3/DC, read once per control cycle over Modbus TCP.

    The read runs on the control loop's own call, so the poll period is the loop
    interval and every cycle gets its own reading. The session is shared with an
    E3/DC device tile for the same system, which then costs no second request.
    There is deliberately no write method: the E3/DC is a meter to the EMS.
    """

    provider = "E3/DC"
    transport = "modbus_tcp"

    def __init__(self, session, *, owns_session=True):
        self.session = session
        self._owns_session = owns_session
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    @property
    def endpoint(self):
        return self.session.endpoint

    def get_power(self):
        """Return this cycle's grid power, or the last good value on failure."""

        reading, error = self.session.reading_for_cycle()
        if reading is None:
            error = error or "no E3/DC reading"
            self.health.record_failure(error=error, latency_ms=None, stale_used=True)
            log_event(
                logging.WARNING,
                "e3dc_modbus_grid_read_error",
                endpoint=self.endpoint,
                error=error,
                stale_value=self.last_value,
            )
            return self.last_value

        self.last_value = round(reading.grid_w, 1)
        self.health.record_success(reading.round_trip_ms)
        return self.last_value

    def close(self):
        if self._owns_session:
            self.session.close()


class ModbusMeterClient:
    """Grid power from a meter read over Modbus TCP, once per control cycle.

    The meter object turns the device's registers into grid power, positive
    when drawn from the grid. There is deliberately no write method.
    """

    provider = "Modbus meter"
    transport = "modbus_tcp"
    read_error_event = "modbus_meter_read_error"

    def __init__(self, meter, *, provider=None):
        self.meter = meter
        if provider:
            self.provider = provider
        self.last_value = 0
        self.health = CommHealth(self.provider, kind="read")

    @property
    def endpoint(self):
        return self.meter.endpoint

    def get_power(self):
        """Return this cycle's grid power, or the last good value on failure."""

        start = time.monotonic()
        try:
            self.last_value = self.meter.read_power()
            self.health.record_success((time.monotonic() - start) * 1000.0)
        except Exception as e:
            self.health.record_failure(
                error=e,
                latency_ms=(time.monotonic() - start) * 1000.0,
                stale_used=True,
            )
            log_event(
                logging.WARNING,
                self.read_error_event,
                endpoint=self.endpoint,
                error=e,
                stale_value=self.last_value,
            )
        return self.last_value

    def close(self):
        self.meter.close()


class SunSpecMeterClient(ModbusMeterClient):
    """Grid power from a SunSpec meter model over Modbus TCP."""

    provider = "SunSpec meter"
    read_error_event = "sunspec_meter_read_error"


GRID_METER_READY_SECONDS = 15


def wait_for_grid_meter(client, timeout=GRID_METER_READY_SECONDS):
    """Wait for a grid meter that reads in the background to hold a good reading.

    Answers whether it does; a meter that reads on demand is always ready.
    """

    wait_until_ready = getattr(client, "wait_until_ready", None)
    return bool(wait_until_ready(timeout)) if callable(wait_until_ready) else True


def close_grid_meter_client(client):
    """Idempotently release a grid-meter client's runtime resources.

    The MQTT grid-meter client owns a network loop, a broker connection and a
    background thread; HTTP clients own none. This is safe on any grid-meter
    client (a missing ``close`` is a no-op), safe after a partial startup, and
    safe to call repeatedly. It never raises: a cleanup error is logged and
    swallowed so it can never mask the primary shutdown or startup error.
    """

    if client is None:
        return
    close = getattr(client, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception as exc:
        log_event(logging.WARNING, "grid_meter_client_close_failed", error=exc)


def create_grid_meter_client(
    config,
    session,
    *,
    mqtt_credential_resolver=None,
    e3dc_sessions=None,
    sunspec_links=None,
    bridge_password_resolver=None,
    max_age_seconds=None,
):
    """Create the configured household/grid power meter client.

    ``e3dc_sessions`` lets an E3/DC meter share its connection with an E3/DC
    device read in the same process; without it the meter owns its own.
    ``sunspec_links`` does the same for a meter and an inverter read over
    Modbus TCP at one endpoint, a SunSpec one or one with its maker's own
    register map, which a SolarEdge inverter, taking a single Modbus leader,
    and a Huawei SDongle need.
    ``max_age_seconds`` bounds a cached reading's age; without it the client
    asks at every reading for the ``telemetry_max_age_seconds`` the EMS runs.
    """

    config = config if isinstance(config, dict) else {}
    meter_type = str(config.get("type", "shelly")).strip().lower()
    ip = config.get("ip", "")

    if meter_type == "shelly":
        return ShellyClient(
            ip,
            session,
            channels=config.get("channels"),
        )

    if meter_type == "shelly_3em_gen1":
        return Shelly3EMGen1Client(
            ip,
            session,
            channels=config.get("channels"),
        )

    if meter_type == "ecotracker":
        return EcoTrackerClient(ip, session)

    if meter_type == cfg.HOMEWIZARD_P1_GRID_METER_TYPE:
        from ems.homewizard import HomeWizardP1Api

        settings = cfg.homewizard_p1_grid_meter_settings(config)
        return HomeWizardP1Client(
            HomeWizardP1Api(
                settings["host"],
                serial=settings["serial"],
                token=settings["token"],
                port=settings["port"],
            )
        )

    if meter_type == cfg.POWERFOX_GRID_METER_TYPE:
        settings = cfg.powerfox_grid_meter_settings(config)
        return PowerfoxClient(settings["host"], session, settings["token"], port=settings["port"])

    if meter_type in cfg.MODBUS_METER_PROFILES:
        from ems.modbus_meters import ProfileMeter

        profile = cfg.MODBUS_METER_PROFILES[meter_type]
        settings = cfg.modbus_profile_grid_meter_settings(config, meter_type)
        shared = {}
        if sunspec_links is not None:
            shared["client_factory"] = sunspec_links.link(settings["host"], settings["port"]).client
        return ModbusMeterClient(
            ProfileMeter(settings["host"], profile, port=settings["port"], unit_id=settings["unit_id"], **shared),
            provider=profile.label,
        )

    if meter_type == cfg.SUNSPEC_MODBUS_GRID_METER_TYPE:
        from ems.sunspec import SunSpecMeter

        settings = cfg.sunspec_modbus_grid_meter_settings(config)
        shared = {}
        if sunspec_links is not None:
            shared["client_factory"] = sunspec_links.link(settings["host"], settings["port"]).client
        return SunSpecMeterClient(
            SunSpecMeter(settings["host"], port=settings["port"], unit_id=settings["unit_id"], **shared)
        )

    if meter_type == cfg.DSMR_P1_TCP_GRID_METER_TYPE:
        from ems.dsmr import DsmrTcpReader

        settings = cfg.dsmr_p1_tcp_grid_meter_settings(config)
        return DsmrTcpClient(DsmrTcpReader(settings["host"], settings["port"]))

    if meter_type in cfg.ZENDURE_HTTP_GRID_METER_TYPES:
        if not ip:
            raise ValueError(
                "Zendure HTTP grid meter requires ip"
            )
        try:
            port = int(config.get("port") or 80)
        except (TypeError, ValueError) as exc:
            raise ValueError("Zendure HTTP grid meter port must be an integer") from exc
        return ZendureGridMeterHttpClient(ip, session, port=port)

    if meter_type == cfg.E3DC_MODBUS_GRID_METER_TYPE:
        from ems.e3dc_runtime import E3dcModbusSession

        settings = cfg.e3dc_modbus_grid_meter_settings(config)
        if e3dc_sessions is not None:
            session = e3dc_sessions.session(
                settings["host"], settings["port"], settings["unit_id"]
            )
            return E3dcModbusGridMeterClient(session, owns_session=False)
        session = E3dcModbusSession(
            settings["host"], port=settings["port"], unit_id=settings["unit_id"]
        )
        return E3dcModbusGridMeterClient(session)

    if meter_type == cfg.TIBBER_PULSE_GRID_METER_TYPE:
        from ems.mqtt_credentials import FileBridgePasswordResolver
        from ems.tibber_pulse import MAX_AGE_SECONDS, TibberPulseBridge, TibberPulseGridMeterClient

        settings = cfg.tibber_pulse_grid_meter_settings(config, require_password=False)
        resolver = bridge_password_resolver or FileBridgePasswordResolver()

        def password():
            if settings["credentials_ref"] is None:
                raise ValueError("grid_meter.credentials_ref is not set")
            return resolver.resolve(settings["credentials_ref"])

        bridge = TibberPulseBridge(
            settings["host"],
            port=settings["port"],
            node_id=settings["node_id"],
            password_provider=password,
        )
        if max_age_seconds is None:
            def max_age():
                return cfg.safe_float(
                    cfg.OUTPUT_CONTROL_CONFIG.get("telemetry_max_age_seconds", MAX_AGE_SECONDS),
                    MAX_AGE_SECONDS,
                    minimum=1.0,
                )
        else:
            max_age = cfg.safe_float(max_age_seconds, MAX_AGE_SECONDS, minimum=1.0)
        return TibberPulseGridMeterClient(bridge, max_age_seconds=max_age)

    if meter_type == "tasmota_http":
        power_path = config.get("power_path")
        if not isinstance(power_path, str) or not power_path.strip():
            raise ValueError("Tasmota HTTP grid meter requires power_path")

        url = str(config.get("url") or "").strip()
        if not url:
            if not ip:
                raise ValueError("Tasmota HTTP grid meter requires url or ip")
            url = f"http://{ip}/cm?cmnd=Status%2010"

        export_path = config.get("export_path")
        export_path = export_path.strip() if isinstance(export_path, str) else ""
        return TasmotaHttpClient(url, power_path.strip(), session, export_path=export_path)

    if meter_type in cfg.MQTT_GRID_METER_TYPES:
        mqtt_config = cfg.grid_meter_mqtt_settings(config)
        from ems.mqtt_credentials import resolve_mqtt_profile_credentials

        mqtt_config = resolve_mqtt_profile_credentials(
            mqtt_config, resolver=mqtt_credential_resolver
        )
        host = str(mqtt_config.get("host") or "").strip()
        topic = str(mqtt_config.get("topic") or "").strip()
        if not host:
            raise ValueError("MQTT grid meter requires host")
        if not topic:
            raise ValueError("MQTT grid meter requires topic")

        try:
            tls, tls_insecure = cfg.resolve_mqtt_tls_metadata(
                tls_mode=mqtt_config.get("tls_mode"),
                tls=mqtt_config.get("tls"),
                tls_insecure=mqtt_config.get("tls_insecure"),
            )
            port = cfg.parse_mqtt_port(
                mqtt_config.get("port"),
                default=cfg.default_mqtt_port(tls),
            )
        except ValueError as exc:
            # Covers both TLS and port validation; preserve the field-specific
            # message rather than mislabeling a TLS error as a port error.
            raise ValueError(f"MQTT grid meter connection is invalid: {exc}") from exc

        provider = (
            "Zendure SmartMeter D0"
            if meter_type == cfg.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE
            else "MQTT"
        )
        return MqttGridMeterClient(
            host,
            port,
            topic,
            username=mqtt_config.get("username") or "",
            password=mqtt_config.get("password") or "",
            payload_format=mqtt_config.get("payload_format") or "number",
            value_path=mqtt_config.get("value_path") or "",
            export_value_path=mqtt_config.get("export_value_path") or "",
            value_scale=(
                1.0
                if meter_type == cfg.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE
                else cfg.mqtt_grid_meter_value_scale(mqtt_config)
            ),
            max_age_seconds=mqtt_config.get("max_age_seconds") or 15,
            tls=tls,
            tls_insecure=tls_insecure,
            client_factory=mqtt_config.get("_mqtt_client_factory"),
            provider=provider,
        )

    raise ValueError(f"Unsupported grid meter type: {meter_type}")


def _is_numeric(value):
    """Return True for finite power values reported as JSON numbers.

    ``json`` accepts ``NaN``/``Infinity``; a meter that publishes one while a
    sensor is unavailable must count as a failed read, not as a load.
    """

    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


_SHELLY_PHASE_KEYS = ("em1:0", "em1:1", "em1:2")
_SHELLY_CHANNEL_KEYS = {
    "a": "em1:0",
    "b": "em1:1",
    "c": "em1:2",
    "em1:0": "em1:0",
    "em1:1": "em1:1",
    "em1:2": "em1:2",
}


def _normalize_shelly_channels(channels):
    if channels is None:
        return None

    if not isinstance(channels, list):
        raise ValueError("Shelly channels must be a list")

    normalized = []
    for item in channels:
        value = str(item).strip().lower()
        if not value:
            raise ValueError("Shelly channels must not contain empty values")
        normalized.append(value)

    if not normalized:
        return None

    return normalized


def _parse_shelly_phase_sum(data):
    total = 0.0
    found = False
    for key in _SHELLY_PHASE_KEYS:
        meter = data.get(key)
        if not isinstance(meter, dict):
            continue

        value = meter.get("act_power")
        if _is_numeric(value):
            total += float(value)
            found = True

    if found:
        return total

    raise ValueError(
        "Unsupported Shelly status payload: missing numeric em1:* act_power values"
    )


def _parse_shelly_channel(data, channel, meter_key):
    meter = data.get(meter_key)
    if isinstance(meter, dict):
        value = meter.get("act_power")
        if _is_numeric(value):
            return float(value)

    raise ValueError(
        "Unsupported Shelly status payload: missing numeric "
        f"{meter_key}.act_power for channel {channel}"
    )


def _parse_shelly_power(data, channels=None):
    """Extract grid power from Shelly Pro 3EM status payloads."""

    if not isinstance(data, dict):
        raise ValueError("Unsupported Shelly status payload: expected object")

    channels = _normalize_shelly_channels(channels)
    if channels:
        for item in channels:
            if item not in _SHELLY_CHANNEL_KEYS:
                raise ValueError(f"Unsupported Shelly channel in channels: {item}")

        return sum(
            _parse_shelly_channel(data, item, _SHELLY_CHANNEL_KEYS[item])
            for item in channels
        )

    em = data.get("em:0")
    if isinstance(em, dict):
        value = em.get("total_act_power")
        if _is_numeric(value):
            return float(value)

    try:
        return _parse_shelly_phase_sum(data)
    except ValueError as e:
        raise ValueError(
            "Unsupported Shelly status payload: missing "
            "em:0.total_act_power or em1:* act_power values"
        ) from e


_SHELLY_3EM_GEN1_CHANNEL_INDEX = {
    "a": 0,
    "b": 1,
    "c": 2,
    "emeter:0": 0,
    "emeter:1": 1,
    "emeter:2": 2,
    "0": 0,
    "1": 1,
    "2": 2,
}


def _parse_shelly_3em_gen1_emeter_power(data, index, channel):
    emeters = data.get("emeters")
    if isinstance(emeters, list) and 0 <= index < len(emeters):
        meter = emeters[index]
        if isinstance(meter, dict):
            value = meter.get("power")
            if _is_numeric(value):
                return float(value)

    raise ValueError(
        "Unsupported Shelly 3EM Gen1 status payload: missing numeric "
        f"emeters[{index}].power for channel {channel}"
    )


def _parse_shelly_3em_gen1_power(data, channels=None):
    """Extract grid power from Shelly 3EM Gen1 /status payloads."""

    if not isinstance(data, dict):
        raise ValueError("Unsupported Shelly 3EM Gen1 status payload: expected object")

    channels = _normalize_shelly_channels(channels)
    if channels:
        for item in channels:
            if item not in _SHELLY_3EM_GEN1_CHANNEL_INDEX:
                raise ValueError(
                    f"Unsupported Shelly 3EM Gen1 channel in channels: {item}"
                )

        return sum(
            _parse_shelly_3em_gen1_emeter_power(
                data, _SHELLY_3EM_GEN1_CHANNEL_INDEX[item], item
            )
            for item in channels
        )

    total_power = data.get("total_power")
    if _is_numeric(total_power):
        return float(total_power)

    emeters = data.get("emeters")
    if isinstance(emeters, list):
        total = 0.0
        found = False
        for meter in emeters:
            if not isinstance(meter, dict):
                continue
            value = meter.get("power")
            if _is_numeric(value):
                total += float(value)
                found = True

        if found:
            return total

    raise ValueError(
        "Unsupported Shelly 3EM Gen1 status payload: missing numeric "
        "total_power or emeters[].power values"
    )


def _parse_ecotracker_power(data):
    """Extract grid power from everHome EcoTracker /v1/json payload."""

    if not isinstance(data, dict):
        raise ValueError("Unsupported EcoTracker payload: expected object")

    value = data.get("power")
    if _is_numeric(value):
        return float(value)

    raise ValueError("Unsupported EcoTracker payload: missing numeric power")


def _parse_homewizard_p1_measurement(data):
    """Grid power and meter time stamp from a HomeWizard ``/api/measurement`` answer.

    ``power_w`` is the sum of all phases, negative while exporting. The time
    stamp is when the smart meter sent the reading, or ``None`` when the meter
    reports none.
    """

    if not isinstance(data, dict):
        raise ValueError("Unsupported HomeWizard payload: expected object")

    value = data.get("power_w")
    if not _is_numeric(value):
        raise ValueError("Unsupported HomeWizard payload: missing numeric power_w")
    timestamp = data.get("timestamp")
    return float(value), timestamp if isinstance(timestamp, str) and timestamp else None


def _parse_powerfox_value(data):
    """Grid power and meter time stamp from a poweropti ``/value`` answer.

    ``1.7.0`` is the power the meter reports. A poweropti that reports import
    and export apart also sends ``2.7.0``, which then counts as export.
    """

    values = data.get("values") if isinstance(data, dict) else None
    if not isinstance(values, list):
        raise ValueError("Unsupported powerfox payload: expected a values list")
    by_obis = {item.get("obis"): item.get("value") for item in values if isinstance(item, dict)}
    if not _is_numeric(by_obis.get("1.7.0")):
        raise ValueError("Unsupported powerfox payload: missing numeric 1.7.0")
    power = float(by_obis["1.7.0"])
    if power >= 0 and _is_numeric(by_obis.get("2.7.0")):
        power -= float(by_obis["2.7.0"])
    timestamp = data.get("timestamp")
    return power, timestamp if _is_numeric(timestamp) else None


_POINTER_INDEX = re.compile(r"0|[1-9][0-9]*")


def _get_json_path(data, path):
    """Return a nested JSON value from a dot-separated object path.

    A path that starts with ``/`` is a JSON Pointer (RFC 6901) instead, for a
    key that itself contains dots, such as the OBIS code ``1.7.0``; a number
    in it indexes into a list.
    """

    if not isinstance(path, str) or not path.strip():
        raise ValueError("JSON path must be a non-empty string")

    if path.startswith("/"):
        parts = [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]
    else:
        parts = path.split(".")
    value = data
    for part in parts:
        if isinstance(value, list) and path.startswith("/") and _POINTER_INDEX.fullmatch(part) and int(part) < len(value):
            value = value[int(part)]
            continue
        if not isinstance(value, dict) or part not in value:
            raise ValueError(f"Missing JSON path: {path}")
        value = value[part]

    return value


def _parse_tasmota_http_power(data, power_path, export_path=""):
    """Extract grid power from a Tasmota HTTP JSON payload.

    A reader that reports import and export apart names the export with
    ``export_path``; its value is subtracted.
    """

    if not isinstance(data, dict):
        raise ValueError("Unsupported Tasmota payload: expected object")

    power = 0.0
    for path, sign in ((power_path, 1.0), (export_path, -1.0)):
        if sign < 0 and not path:
            continue
        value = _get_json_path(data, path)
        if not _is_numeric(value):
            raise ValueError(f"Tasmota power path is not numeric: {path}")
        power += sign * float(value)
    return power


def _parse_zendure_grid_meter_http_power(data):
    """Extract grid power from a Zendure local-HTTP grid-meter payload.

    Both a Zendure D0 and a Smart Meter 3CT report a flat numeric
    ``total_power`` at ``/properties/report``; only that value is read and its
    reported sign is preserved. The per-phase apparent-power fields are not used.
    """

    if not isinstance(data, dict):
        raise ValueError(
            "Unsupported Zendure grid meter payload: expected object"
        )

    value = data.get("total_power")
    if _is_numeric(value):
        return float(value)

    raise ValueError(
        "Unsupported Zendure grid meter payload: missing numeric total_power"
    )




def _mqtt_rc_success(rc):
    if rc in (0, None):
        return True
    return str(rc).lower() in ("0", "success", "normal disconnection")


def _parse_mqtt_number_value(value):
    if _is_numeric(value):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = float(value.strip())
        except ValueError:
            parsed = None
        if parsed is not None and math.isfinite(parsed):
            return parsed
    raise ValueError("MQTT grid power value is not numeric")


def _parse_mqtt_grid_power_payload(
    payload,
    *,
    payload_format="number",
    value_path="",
    export_value_path="",
    missing_export_is_zero=False,
    value_scale=1.0,
):
    """Extract grid power from an MQTT payload.

    A JSON payload may carry export as a separate, positive value, which is
    then subtracted. A payload without it is refused, unless the caller has
    seen it before and lets it count as zero. The result is multiplied by
    ``value_scale``, 1000 for a meter that reports kW.
    """

    if isinstance(payload, bytes):
        text = payload.decode("utf-8").strip()
    else:
        text = str(payload).strip()

    payload_format = str(payload_format or "number").strip().lower()
    if payload_format in ("number", "numeric", "plain", "text"):
        return _parse_mqtt_number_value(text) * value_scale

    if payload_format == "json":
        data = json.loads(text)
        value = _get_json_path(data, value_path) if value_path else data
        power = _parse_mqtt_number_value(value)
        if export_value_path:
            try:
                exported = _get_json_path(data, export_value_path)
            except ValueError:
                if not missing_export_is_zero:
                    raise ValueError(f"the message has carried no export value at {export_value_path} yet") from None
                exported = 0
            power -= _parse_mqtt_number_value(exported)
        return power * value_scale

    raise ValueError(f"Unsupported MQTT payload_format: {payload_format}")


def fetch_all_devices(devices):
    """Fetch all device states in parallel.

    A read that raises an error leaves its device's slot ``None`` and is
    logged with the device's name; anything that is not an ``Exception``, an
    exit among them, reaches the caller.
    """

    results = [None] * len(devices)

    if not devices:
        return results

    with ThreadPoolExecutor(max_workers=len(devices)) as executor:

        futures = {
            executor.submit(dev.fetch): i
            for i, dev in enumerate(devices)
        }

        for future in as_completed(futures):
            i = futures[future]

            try:
                results[i] = future.result()
            except Exception as e:
                log_event(
                    logging.WARNING,
                    "device_fetch_failed",
                    device=getattr(devices[i], "name", i),
                    error=e
                )

    return results

# =====================
# CONTROL LOGIC
# =====================

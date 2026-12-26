# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An Anker SOLIX battery over its local Modbus TCP: read always, controlled only behind its own write gate.

Anker publishes the register map: the Modbus protocol document V1.0.0 on its
support site, and the device files of its own integration
(github.com/anker-charging/ha-anker-solix-official, MIT), in which the
Solarbank Max AC, Solarbank Max, XE AC, XE and Solarbank 4 E5000 Pro share one
map. Modbus TCP is switched on in the Anker app; port 502, unit 1, every word
big-endian and a 32-bit value high word first.

The EMS reads input registers (function 4) 10000 plant status, 10001 battery
status, 10002 PV and 10004 third-party PV power, 10008 battery power (positive
while it discharges), 10012 the paired meter's grid power, 10014 state of
charge, 10100 the serial number, 10208 the grid-tie port's power (positive while the
device feeds, negative while it charges from AC) and 10250 the rated energy;
and holding registers (function 3) 10064 the operating mode, 10071 the power
setpoint and 60000/60001 the device's own charge and discharge limits.

Mode 3 (third-party control) makes the battery follow 10071, a signed 32-bit
power, negative to charge and positive to discharge -- the EMS's own sign.
Anker says the setpoint lives in RAM and may be written as often as every
second. The device has no timeout: when its controller goes, it keeps the last
setpoint until a state-of-charge limit, as a Zendure device keeps its
``outputLimit``. So the EMS sets mode 3 before its first target (keeping the
mode it found), renews the setpoint every ``KEEPALIVE_SECONDS`` (setting mode
3 again with a target once the device still reports another mode
``MODE_SETTLE_SECONDS`` after the EMS set it), and hands the battery back --
setpoint 0, then the mode it found, or self-consumption when it found mode 3
-- whenever it may no longer command it and on a clean stop, also when only
the mode went out (:class:`ems.paced_battery.PacedBattery`). A setpoint is sent
as the loop gives it: the battery takes what it can of it, and Anker's own
integration does not bound it by the power the battery reports either.

:class:`AnkerModbusLink` writes the mode and the setpoint register and refuses
every other address. Nothing here is confirmed on a real battery yet.
Import-side-effect-free.
"""

import logging
import struct
import threading
import time
from dataclasses import dataclass

from ems.e3dc_modbus import (
    READ_HOLDING_REGISTERS,
    READ_INPUT_REGISTERS,
    ModbusError,
    ModbusExceptionResponse,
    ReadOnlyModbusTcpClient,
    decode_string,
)
from ems.logging_utils import log_event
from ems.models import DeviceCapabilities, DeviceState
from ems.paced_battery import PacedBattery, build_read_only_batteries

ANKER_DEVICE_TYPE = "anker_solix"
FAMILY_ANKER = "anker"
CONTROL_GATE = "anker_local"
DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
REQUEST_TIMEOUT_SECONDS = 3.0
DEFAULT_POLL_SECONDS = 5.0
MIN_POLL_SECONDS = 5.0
STALE_POLLS = 3
KEEPALIVE_SECONDS = 30.0
MIN_WRITE_GAP_SECONDS = 2.0
SETTLE_POLL_SECONDS = 2.0
MAXIMUM_RETRY_SECONDS = 60.0
MODE_SETTLE_SECONDS = 20.0
PLAUSIBLE_POWER_W = 20000
MAX_SETPOINT_W = 10000

WRITE_SINGLE_REGISTER = 6
WRITE_MULTIPLE_REGISTERS = 16
STATUS_REGISTER = 10000
STATUS_COUNT = 40
PORT_REGISTER = 10208
PORT_COUNT = 44
SERIAL_REGISTER = 10100
SERIAL_COUNT = 12
MODE_REGISTER = 10064
SETPOINT_REGISTER = 10071
CONTROL_COUNT = SETPOINT_REGISTER + 2 - MODE_REGISTER
LIMITS_REGISTER = 60000
WRITABLE_REGISTERS = {MODE_REGISTER: 1, SETPOINT_REGISTER: 2}

SELF_CONSUMPTION = 0
THIRD_PARTY_CONTROL = 3
OPERATING_MODES = frozenset({0, 1, 3, 4, 5, 6, 7})
PLANT_OFF_GRID = 2
PLANT_FAULT = 4

PRODUCT_CODES = {
    "DMWH": "Solarbank Max AC", "DMXU": "Solarbank Max AC", "E25H": "Solarbank Max AC",
    "DNMS": "XE AC", "DPP4": "XE AC", "DNN3": "XE AC",
    "DMY6": "Solarbank Max", "DN9U": "Solarbank Max", "DPTK": "Solarbank Max",
    "DNMT": "XE", "DPP5": "XE", "DNN4": "XE", "DRE4": "XE", "E3DS": "XE",
    "DN7M": "Solarbank 4 E5000 Pro", "DPM4": "Solarbank 4 E5000 Pro",
}


class AnkerError(ModbusError):
    """The battery answered, but not with a status the EMS can use."""


def _int32(high, low):
    raw = (high << 16) | low
    return raw - 0x100000000 if raw & 0x80000000 else raw


def _power(high, low):
    value = _int32(high, low)
    return float(value) if abs(value) <= PLAUSIBLE_POWER_W else None


def product_model(serial):
    """The model a serial number names (its product code: characters 4 to 6 of 16, 4 to 7 of 17), or ``None`` for any other device."""

    serial = (serial or "").strip()
    code = serial[3:6] if len(serial) == 16 else serial[3:7] if len(serial) == 17 else None
    return PRODUCT_CODES.get(code) if code else None


class AnkerModbusLink(ReadOnlyModbusTcpClient):
    """One Modbus TCP connection to an Anker battery, opened when it is first needed and dropped on a failure.

    It reads through :class:`ems.e3dc_modbus.ReadOnlyModbusTcpClient` and
    writes only the mode register (one word, function 6) and the setpoint
    register (two words, function 16); any other address is refused before a
    byte goes out.
    """

    def __init__(self, host, port=DEFAULT_PORT, unit_id=DEFAULT_UNIT_ID, timeout=REQUEST_TIMEOUT_SECONDS):
        super().__init__(host, port=port, unit_id=unit_id, timeout=timeout)
        self._exchange_lock = threading.RLock()
        self._shut = False

    def close(self):
        with self._exchange_lock:
            super().close()

    def shut(self):
        """Close the connection for good: no request after it opens another."""

        with self._exchange_lock:
            self._shut = True
            super().close()

    def _ensure_connected(self):
        if self._shut:
            raise ModbusError("the link is shut")
        if self._socket is None:
            self.connect()

    def read(self, address, count, function_code):
        with self._exchange_lock:
            try:
                self._ensure_connected()
                return self.read_registers(address, count, function_code=function_code)
            except ModbusExceptionResponse:
                raise
            except ModbusError:
                self.close()
                raise

    def write_mode(self, mode):
        if mode not in OPERATING_MODES:
            raise ModbusError(f"operating mode {mode} is not one the device knows; refused")
        self._write(MODE_REGISTER, [int(mode)])

    def write_setpoint(self, watts):
        value = max(-MAX_SETPOINT_W, min(MAX_SETPOINT_W, int(round(watts)))) & 0xFFFFFFFF
        self._write(SETPOINT_REGISTER, [value >> 16, value & 0xFFFF])

    def _write(self, address, values):
        if WRITABLE_REGISTERS.get(address) != len(values):
            raise ModbusError(f"register {address} ({len(values)} words) is not a control register; refused")
        with self._exchange_lock:
            try:
                self._ensure_connected()
                self._exchange(address, values)
            except ModbusExceptionResponse:
                raise
            except ModbusError:
                self.close()
                raise

    def _exchange(self, address, values):
        self._transaction_id = (self._transaction_id + 1) & 0xFFFF
        if len(values) == 1:
            function_code = WRITE_SINGLE_REGISTER
            pdu = struct.pack(">BBHH", self.unit_id, function_code, address, values[0])
            expected = (address, values[0])
        else:
            function_code = WRITE_MULTIPLE_REGISTERS
            pdu = struct.pack(f">BBHHB{len(values)}H", self.unit_id, function_code, address, len(values), 2 * len(values), *values)
            expected = (address, len(values))
        try:
            self._socket.sendall(struct.pack(">HHH", self._transaction_id, 0, len(pdu)) + pdu)
        except OSError as exc:
            raise ModbusError(f"socket error while sending: {exc}")
        transaction_id, protocol_id, length = struct.unpack(">HHH", self._receive_exactly(6))
        if protocol_id != 0:
            raise ModbusError(f"unexpected Modbus protocol id {protocol_id}")
        if not 2 <= length <= 253:
            raise ModbusError(f"implausible Modbus frame length {length}")
        body = self._receive_exactly(length)
        if transaction_id != self._transaction_id:
            raise ModbusError(f"transaction id mismatch (sent {self._transaction_id}, got {transaction_id})")
        if body[1] == (function_code | 0x80):
            if len(body) < 3:
                raise ModbusError("truncated Modbus exception response")
            raise ModbusExceptionResponse(function_code, body[2])
        if body[1] != function_code or len(body) < 6 or struct.unpack(">HH", body[2:6]) != expected:
            raise ModbusError(f"device did not confirm the write of register {address}")


@dataclass(frozen=True)
class AnkerReading:
    """One status of an Anker battery: battery power positive while it discharges, port power positive while it feeds."""

    soc: float
    pv_w: float
    battery_w: float
    port_w: float
    grid_w: float | None
    plant_status: int
    battery_status: int
    mode: int
    setpoint_w: int
    rated_kwh: float | None
    charge_limit_soc: float | None
    discharge_limit_soc: float | None

    @property
    def output_w(self):
        """What the device feeds the house through its grid-tie port."""

        return max(0.0, self.port_w)

    @property
    def ac_input_w(self):
        """What the device draws through its grid-tie port to charge."""

        return max(0.0, -self.port_w)


def _device_limits(link):
    try:
        charge, discharge = link.read(LIMITS_REGISTER, 2, READ_HOLDING_REGISTERS)
    except ModbusExceptionResponse:
        return None, None
    return (float(charge) if 80 <= charge <= 100 else None), (float(discharge) if 0 <= discharge <= 20 else None)


def read_status(link):
    """This moment's :class:`AnkerReading`: the status block, the port block, the mode and setpoint, and the device's SoC limits where it has them."""

    status = link.read(STATUS_REGISTER, STATUS_COUNT, READ_INPUT_REGISTERS)
    soc = status[14]
    if not 0 <= soc <= 100:
        raise AnkerError(f"state of charge {soc} outside 0..100")
    port = link.read(PORT_REGISTER, PORT_COUNT, READ_INPUT_REGISTERS)
    control = link.read(MODE_REGISTER, CONTROL_COUNT, READ_HOLDING_REGISTERS)
    port_w = _power(port[0], port[1])
    if port_w is None:
        raise AnkerError("grid-tie port power out of range")
    pv = sum(value for value in (_power(status[2], status[3]), _power(status[4], status[5])) if value is not None and value > 0)
    charge_limit, discharge_limit = _device_limits(link)
    rated = (port[42] << 16) | port[43]
    return AnkerReading(
        soc=float(soc),
        pv_w=float(pv),
        battery_w=_power(status[8], status[9]) or 0.0,
        port_w=port_w,
        grid_w=_power(status[12], status[13]),
        plant_status=status[0],
        battery_status=status[1],
        mode=control[0],
        setpoint_w=_int32(control[7], control[8]),
        rated_kwh=rated / 10.0 if rated else None,
        charge_limit_soc=charge_limit,
        discharge_limit_soc=discharge_limit,
    )


def device_state(reading, *, min_soc, max_soc, output_limit=0):
    """The neutral :class:`ems.models.DeviceState` of a reading; the fields only Zendure firmware sets stay at their defaults.

    ``output_limit`` is the feed-in target the EMS has the battery follow, so
    the loop tells a discharge it commanded from one that is not its own.
    """

    discharge = max(0.0, reading.battery_w)
    charge = max(0.0, -reading.battery_w)
    return DeviceState(
        soc=round(reading.soc), min_soc=min_soc, max_soc=max_soc, solar=round(reading.pv_w),
        output=round(reading.output_w), pack_in=round(discharge), pack_out=round(charge), temp=None,
        voltage=None, rssi=0, remain_minutes=0, solar1=round(reading.pv_w), solar2=0, solar3=0, solar4=0,
        output_limit=max(0, int(output_limit)), soc_limit=0, pack_state=1 if charge > 0 else 2 if discharge > 0 else 0, fault_level=0,
        smart_mode=0, grid_off_mode=0, ac_mode=0, ac_status=0, dc_status=0, grid_state=0, input_limit_w=0,
        grid_input=round(reading.ac_input_w), pack_num=1,
    )


class AnkerSolix(PacedBattery):
    """One Anker SOLIX battery as the control loop sees it (``ems.device_contract``), read and paced by a worker of its own.

    ``controlled`` is whether the EMS may hand it targets; a battery that is
    only read is never written to.
    """

    family = FAMILY_ANKER
    control_gate = CONTROL_GATE
    event_prefix = "anker"
    transport_error = ModbusError
    write_failed_reason = "anker_setpoint_refused"
    handed_back_event = "anker_handed_back"
    hand_back_failed_event = "anker_hand_back_failed"
    hand_back_retry_seconds = 10.0
    default_port = DEFAULT_PORT
    default_rated_charge_power_w = 1200
    default_battery_kwh = 5.0
    default_poll_seconds = DEFAULT_POLL_SECONDS
    min_poll_seconds = MIN_POLL_SECONDS
    stale_polls = STALE_POLLS
    keepalive_seconds = KEEPALIVE_SECONDS
    min_write_gap_seconds = MIN_WRITE_GAP_SECONDS
    settle_poll_seconds = SETTLE_POLL_SECONDS
    maximum_retry_seconds = MAXIMUM_RETRY_SECONDS
    close_join_seconds = 2 * REQUEST_TIMEOUT_SECONDS + 1.0

    def __init__(self, settings, *, link=None, clock=time.monotonic, controlled=False):
        super().__init__(settings, clock=clock, controlled=controlled)
        self.unit_id = int(settings.get("unit_id") or DEFAULT_UNIT_ID)
        self.link = link or AnkerModbusLink(self.ip, self.port, self.unit_id)
        self._own_mode = None
        self._mode_set_at = None
        self._mode_pending = False
        self._control_lock = threading.RLock()
        self._said_foreign_control = False

    def _read(self):
        reading = read_status(self.link)
        if not self.controlled and reading.mode == THIRD_PARTY_CONTROL and not self._said_foreign_control:
            self._said_foreign_control = True
            log_event(logging.WARNING, "anker_in_third_party_control", device=self.name, setpoint_w=reading.setpoint_w)
        elif reading.mode != THIRD_PARTY_CONTROL:
            self._said_foreign_control = False
        return reading

    def _holds_control(self):
        return self._mode_set_at is not None

    def _write_mode(self, mode):
        if self._worker_stopping():
            raise ModbusError("the EMS is stopping")
        self.link.write_mode(mode)

    def _write_setpoint(self, watts):
        if self._worker_stopping():
            raise ModbusError("the EMS is stopping")
        self.link.write_setpoint(watts)

    def _apply(self, target):
        with self._control_lock:
            if self._mode_set_at is None:
                found = self.link.read(MODE_REGISTER, 1, READ_HOLDING_REGISTERS)[0]
                self._own_mode = found if found in OPERATING_MODES and found != THIRD_PARTY_CONTROL else SELF_CONSUMPTION
                self._mode_set_at = self._clock()
                self._mode_pending = found != THIRD_PARTY_CONTROL
                log_event(logging.INFO, "anker_took_control", device=self.name, found_mode=found)
            if self._mode_pending:
                self._write_mode(THIRD_PARTY_CONTROL)
                self._mode_pending = False
                self._mode_set_at = self._clock()
            else:
                with self._lock:
                    reading, read_at = self._reading, self._read_at
                if reading is not None and reading.mode != THIRD_PARTY_CONTROL and read_at - self._mode_set_at >= MODE_SETTLE_SECONDS:
                    self._write_mode(THIRD_PARTY_CONTROL)
                    self._mode_set_at = self._clock()
                    log_event(logging.WARNING, "anker_took_control_again", device=self.name, found_mode=reading.mode)
            self._write_setpoint(target)
            return True

    def _release(self):
        with self._control_lock:
            if self._mode_set_at is None:
                return None
            self._write_setpoint(0)
            self._write_mode(self._own_mode)
            self._mode_set_at = None
            self._mode_pending = False
            return True

    def _close_transport(self):
        self.link.shut()

    def _device_state(self, reading, output_limit):
        return device_state(reading, min_soc=self.min_soc, max_soc=self.max_soc, output_limit=output_limit)

    def capabilities(self, state):
        reading = self.last_reading
        held = reading is not None and reading.plant_status in (PLANT_OFF_GRID, PLANT_FAULT)
        top, bottom = self.max_soc, self.min_soc
        if reading is not None and reading.charge_limit_soc is not None:
            top = min(top, reading.charge_limit_soc)
        if reading is not None and reading.discharge_limit_soc is not None:
            bottom = max(bottom, reading.discharge_limit_soc)
        return DeviceCapabilities(
            can_charge=not held and state.soc < top,
            can_discharge=not held and state.soc > bottom,
            can_export=not held,
            can_ac_charge=not held,
            reason="pack_standby" if held else "normal",
        )


def read_identity(client):
    """``(model, serial)`` of an Anker battery the EMS knows, read from its serial number through any reading client, else ``None``."""

    serial = decode_string(client.read_registers(SERIAL_REGISTER, SERIAL_COUNT, function_code=READ_INPUT_REGISTERS))
    model = product_model(serial)
    return (model, serial) if model else None


def identify(host, port=DEFAULT_PORT, unit_id=DEFAULT_UNIT_ID, *, timeout=1.0):
    """The serial number once over Modbus TCP with the read-only client: ``(model, serial)`` of an Anker battery the EMS knows, else ``None``."""

    client = ReadOnlyModbusTcpClient(host, port, unit_id=unit_id, timeout=timeout)
    try:
        client.connect()
        return read_identity(client)
    except ModbusError:
        return None
    finally:
        client.close()


def build_anker_device_runtime(device_configs, *, control_open=False, start=True):
    """The read-only runtime for the enabled Anker entries the EMS does not control, or ``None`` if there are none.

    An entry that opts in (:func:`anker_controlled`) is a controller device
    instead while ``control_open`` -- ``allow_anker_control_writes`` is set
    (:func:`ems.config.anker_controller_configs`).
    """

    from ems.config import anker_device_settings

    return build_read_only_batteries(
        device_configs, is_config=is_anker_device_config, controlled=anker_controlled,
        build=lambda config: AnkerSolix(anker_device_settings(config)), control_open=control_open, start=start,
    )


def is_anker_device_config(config):
    """True for a ``devices[]`` entry of an Anker SOLIX battery."""

    return isinstance(config, dict) and str(config.get("type") or "").strip().lower() == ANKER_DEVICE_TYPE


def anker_controlled(config):
    """Whether an Anker entry asks to be controlled: ``capabilities.write_output_limit`` true."""

    capabilities = config.get("capabilities") if isinstance(config, dict) else None
    return isinstance(capabilities, dict) and capabilities.get("write_output_limit") is True

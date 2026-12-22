# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""PV inverters read over Modbus TCP from their makers' own register maps, never controlled.

Each kind names how its inverter is found and read; the reading is a
:class:`ems.sunspec.InverterReading`, and the thread, the back-off and the
tile are those of :class:`ems.sunspec_inverter.SunSpecInverterDevice`. The
read goes over the endpoint's shared link, so a grid meter read from the same
device shares its connection, and the client underneath cannot send a write.

- **Huawei SUN2000** (holding registers, each 32-bit value high word first):
  the number of PV strings at 30071, each string's voltage (I16, 0.1 V) and
  current (I16, 0.01 A) from 32016 on, the input power at 32064 (I32, W), the
  active power at 32080 (I32, W) and the yield at 32106 (U32, 0.01 kWh).
  Through an SDongle at unit ID 1; directly at the inverter's own access
  point, port 6607 and unit ID 0. An inverter that answers the strings or the
  yield with a Modbus exception is still read, without them.
- **Sungrow** SG string and SH hybrid inverters (input registers, addresses
  one below the numbers Sungrow's document gives, 32-bit values low word
  first), through a WiNet-S at unit ID 1: the device type code at 5000 tells
  an SH from an SG by the codes Sungrow lists for each, an unlisted code in
  0x0D00 to 0x0EFF counted as an SH; the yield at 5004 (U32, kWh), MPPT 1
  and 2 at 5011 to 5014 (U16, 0.1 V and 0.1 A), the total DC power at 5017
  (32-bit, W) as the PV, and the active power at 5031 (SG, U32, W) or 13034
  (SH, S32, W) as the output. An SH's battery is not read; its active power
  holds what the battery gives too. The WiNet-S drops requests that come too
  fast, so an SG is read in one request and an SH in two.
- **Victron GX** (holding registers of the system service, unit ID 100): the
  PV of the whole system, as three inputs, each the sum of its phases where
  it has several: the DC-coupled PV of the solar chargers at 850 (uint16, W),
  the AC-coupled PV on the output at 808 to 810 and on the grid side at 811
  to 813 (uint16, W). Their sum is both the PV and the output; a source the
  system does not have (0xFFFF, or a Modbus exception) is not reported. The
  battery of the system is not read.

Import-side-effect-free.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ems.e3dc_modbus import (
    READ_HOLDING_REGISTERS,
    READ_INPUT_REGISTERS,
    ModbusExceptionResponse,
    decode_int16,
    decode_string,
)
from ems.sunspec import InverterReading

PV_INPUT_SLOTS = 4
PLAUSIBLE_POWER_W = (-100_000.0, 1_000_000.0)


class ModbusInverterError(ValueError):
    """The device answered, but not with a usable reading."""


def _int32_high_first(registers):
    raw = (registers[0] << 16) | registers[1]
    return raw - 0x100000000 if raw & 0x80000000 else raw


def _uint32_high_first(registers):
    return (registers[0] << 16) | registers[1]


def _optional(client, address, count):
    """Registers a device may not serve: ``None`` when it answers them with a Modbus exception."""

    try:
        return client.read_registers(address, count, function_code=READ_HOLDING_REGISTERS)
    except ModbusExceptionResponse:
        return None


def _power(value, label):
    low, high = PLAUSIBLE_POWER_W
    if not low <= value <= high:
        raise ModbusInverterError(f"{label} of {value} W is out of range")
    return float(value)


HUAWEI_MODEL_NAME = (30000, 15)
HUAWEI_STRINGS = 30071
HUAWEI_PV_FIRST = 32016
HUAWEI_MAX_STRINGS = 24
HUAWEI_POWER_BLOCK = (32064, 18)
HUAWEI_YIELD = 32106


def locate_huawei(client):
    """How many PV strings the inverter has, read once."""

    strings = client.read_registers(HUAWEI_STRINGS, 1, function_code=READ_HOLDING_REGISTERS)[0]
    if not 0 <= strings <= HUAWEI_MAX_STRINGS:
        raise ModbusInverterError(f"the inverter reports {strings} PV strings")
    return {"strings": strings}


def read_huawei(client, located):
    """The inverter's active power, its input power and each of its first strings' power."""

    shown = min(located["strings"], PV_INPUT_SLOTS)
    inputs = ()
    pv = _optional(client, HUAWEI_PV_FIRST, 2 * shown) if shown else None
    if pv is not None:
        inputs = tuple(
            round(decode_int16(pv[2 * index:2 * index + 1]) / 10 * decode_int16(pv[2 * index + 1:2 * index + 2]) / 100, 1)
            for index in range(shown)
        )
    first, count = HUAWEI_POWER_BLOCK
    block = client.read_registers(first, count, function_code=READ_HOLDING_REGISTERS)
    yield_registers = _optional(client, HUAWEI_YIELD, 2)
    return InverterReading(
        output_w=_power(_int32_high_first(block[16:18]), "the active power"),
        solar_w=max(_power(_int32_high_first(block[0:2]), "the input power"), 0.0),
        pv_inputs_w=tuple(max(value, 0.0) for value in inputs),
        energy_wh=None if yield_registers is None else _uint32_high_first(yield_registers) * 10.0,
        state=None,
        temperature_c=None,
    )


HUAWEI_SERIAL = (30015, 10)


def huawei_model(client):
    """The model name the inverter reports, ``""`` when it names none."""

    first, count = HUAWEI_MODEL_NAME
    return decode_string(client.read_registers(first, count, function_code=READ_HOLDING_REGISTERS))


def huawei_serial(client):
    """The serial number the inverter reports, ``""`` when it names none."""

    first, count = HUAWEI_SERIAL
    return decode_string(client.read_registers(first, count, function_code=READ_HOLDING_REGISTERS))


SUNGROW_DEVICE_TYPE = 4999
SUNGROW_SERIAL = (4989, 10)
SUNGROW_BLOCK_FIRST = 5003
SUNGROW_SG_BLOCK_COUNT = 29
SUNGROW_SH_BLOCK_COUNT = 15
SUNGROW_SH_ACTIVE_POWER = 13033
SUNGROW_SH_CODES = frozenset((
    0x0D03, 0x0D06, 0x0D07, 0x0D09, 0x0D0A, 0x0D0B, 0x0D0C, 0x0D0D, 0x0D0E,
    0x0D0F, 0x0D10, 0x0E00, 0x0E01, 0x0E02, 0x0E03, 0x0E0C, 0x0E0F, 0x0E13,
))
SUNGROW_SG_CODES = frozenset((
    0x0026, 0x0027, 0x0028, 0x0029, 0x002A, 0x002C, 0x002D, 0x002E, 0x002F,
    0x0070, 0x0072, 0x0073, 0x0074, 0x010F, 0x011B, 0x0122, 0x0126, 0x0131,
    0x0132, 0x0134, 0x0135, 0x0136, 0x0137, 0x0138, 0x0139, 0x013B, 0x013C,
    0x013D, 0x013E, 0x013F, 0x0141, 0x0142, 0x0143, 0x0147, 0x0148, 0x0149,
    0x014C, 0x2403, 0x2430, 0x2431, 0x2432, 0x2433, 0x2434, 0x2435, 0x2436,
    0x2437, 0x243C, 0x243D, 0x243E, 0x2603, 0x2604, 0x2605, 0x2606, 0x2607,
    0x2609, 0x260E, 0x2C00, 0x2C01, 0x2C02, 0x2C03, 0x2C06, 0x2C0A, 0x2C0B,
    0x2C0C, 0x2C0F, 0x2C10, 0x2C11, 0x2C12, 0x2C13, 0x2C15, 0x2C22,
))
SUNGROW_HYBRID_CODES = range(0x0D00, 0x0F00)


def _int32_low_first(registers):
    raw = (registers[1] << 16) | registers[0]
    return raw - 0x100000000 if raw & 0x80000000 else raw


def _uint32_low_first(registers):
    return (registers[1] << 16) | registers[0]


def _input(client, address, count):
    return client.read_registers(address, count, function_code=READ_INPUT_REGISTERS)


def _sungrow_hybrid(code):
    return code in SUNGROW_SH_CODES or (code not in SUNGROW_SG_CODES and code in SUNGROW_HYBRID_CODES)


def locate_sungrow(client):
    """Whether the inverter is an SH hybrid, by its device type code, read once."""

    code = _input(client, SUNGROW_DEVICE_TYPE, 1)[0]
    return {"code": code, "hybrid": _sungrow_hybrid(code)}


def read_sungrow(client, located):
    """The inverter's active power, its DC power, MPPT 1 and 2 and its yield."""

    hybrid = located["hybrid"]
    block = _input(client, SUNGROW_BLOCK_FIRST, SUNGROW_SH_BLOCK_COUNT if hybrid else SUNGROW_SG_BLOCK_COUNT)

    def at(address, count):
        offset = address - SUNGROW_BLOCK_FIRST
        return block[offset:offset + count]

    mppt = at(5010, 4)
    inputs = tuple(round(mppt[2 * index] / 10 * mppt[2 * index + 1] / 10, 1) for index in range(2))
    if hybrid:
        active = _int32_low_first(_input(client, SUNGROW_SH_ACTIVE_POWER, 2))
    else:
        active = _uint32_low_first(at(5030, 2))
    return InverterReading(
        output_w=_power(active, "the active power"),
        solar_w=max(_power(_int32_low_first(at(5016, 2)), "the DC power"), 0.0),
        pv_inputs_w=inputs,
        energy_wh=_uint32_low_first(at(5003, 2)) * 1000.0,
        state=None,
        temperature_c=None,
    )


def sungrow_identity(client):
    """``(hybrid, serial)`` of a Sungrow that answers its device type code, ``None`` for anything else.

    The code must be one Sungrow lists for an SG or an SH, and the serial printable.
    """

    code = _input(client, SUNGROW_DEVICE_TYPE, 1)[0]
    if code not in SUNGROW_SH_CODES and code not in SUNGROW_SG_CODES:
        return None
    first, count = SUNGROW_SERIAL
    serial = decode_string(_input(client, first, count))
    if not serial or not serial.isprintable() or not serial.isascii():
        return None
    return code in SUNGROW_SH_CODES, serial


VICTRON_SERIAL = (800, 6)
VICTRON_AC_PV = (808, 6)
VICTRON_DC_PV = 850
VICTRON_NOT_AVAILABLE = 0xFFFF


def _victron_registers(client, address, count):
    try:
        return client.read_registers(address, count, function_code=READ_HOLDING_REGISTERS)
    except ModbusExceptionResponse:
        return None


def _victron_sum(values):
    present = [value for value in values or () if value != VICTRON_NOT_AVAILABLE]
    return float(sum(present)) if present else None


def locate_victron(client):
    """Nothing to look up: the system service serves the same registers on every GX."""

    return {}


def read_victron(client, located):
    """The system's PV: DC-coupled, AC-coupled on the output and on the grid side."""

    dc = _victron_registers(client, VICTRON_DC_PV, 1)
    first, count = VICTRON_AC_PV
    ac = _victron_registers(client, first, count)
    inputs = (
        _victron_sum(dc),
        _victron_sum(ac[0:3]) if ac else None,
        _victron_sum(ac[3:6]) if ac else None,
    )
    if all(value is None for value in inputs):
        raise ModbusInverterError("the GX reports no PV, neither DC- nor AC-coupled")
    total = _power(sum(value for value in inputs if value is not None), "the PV")
    return InverterReading(output_w=total, solar_w=total, pv_inputs_w=inputs, energy_wh=None, state=None, temperature_c=None)


def victron_serial(client):
    """The GX's serial, ``None`` when what answers names none a GX would."""

    first, count = VICTRON_SERIAL
    serial = decode_string(client.read_registers(first, count, function_code=READ_HOLDING_REGISTERS))
    return serial if len(serial) >= 6 and serial.isascii() and serial.isalnum() else None


@dataclass(frozen=True)
class ModbusInverterKind:
    """One maker's inverter: its ``devices[]`` type, its name, where it answers, and how it is read."""

    device_type: str
    label: str
    default_port: int
    default_unit_id: int
    locate: Callable
    read: Callable


HUAWEI_SUN2000 = ModbusInverterKind(
    "huawei_sun2000_modbus", "Huawei SUN2000", 502, 1, locate_huawei, read_huawei
)

SUNGROW = ModbusInverterKind("sungrow_modbus", "Sungrow", 502, 1, locate_sungrow, read_sungrow)

VICTRON_GX = ModbusInverterKind("victron_gx_modbus", "Victron GX", 502, 100, locate_victron, read_victron)

KINDS = {kind.device_type: kind for kind in (HUAWEI_SUN2000, SUNGROW, VICTRON_GX)}


def build_modbus_inverter_runtime(device_configs, device_type, links=None):
    """The runtime for the enabled ``devices[]`` entries of one kind, or ``None`` if there are none."""

    from ems.config import modbus_inverter_device_settings
    from ems.read_only_devices import device_config_type
    from ems.sunspec import SunSpecLinks
    from ems.sunspec_inverter import SunSpecInverterDevice, SunSpecInverterRuntime
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    kind = KINDS[device_type]
    entries = [item for item in device_configs or () if device_config_type(item) == device_type and config_entry_enabled(item)]
    if not entries:
        return None
    owned = SunSpecLinks() if links is None else None
    links = links if links is not None else owned
    devices = []
    for item in entries:
        settings = modbus_inverter_device_settings(item)
        link = links.link(settings["host"], settings["port"]).unit(settings["unit_id"])
        devices.append(SunSpecInverterDevice(settings, link, locate=kind.locate, read=kind.read, event=kind.device_type))
    return SunSpecInverterRuntime(devices, owned_links=owned)

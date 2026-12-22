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

Import-side-effect-free.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ems.e3dc_modbus import READ_HOLDING_REGISTERS, ModbusExceptionResponse, decode_int16, decode_string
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

KINDS = {kind.device_type: kind for kind in (HUAWEI_SUN2000,)}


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

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""PV inverters read over Modbus TCP from their makers' own register maps, shown and never controlled.

The register maps follow the makers' published Modbus documents as open
client libraries read them; no installation has confirmed them.
"""

import pytest

from ems.e3dc_modbus import READ_HOLDING_REGISTERS, READ_INPUT_REGISTERS, ModbusExceptionResponse
from ems.sunspec import SunSpecLink, SunSpecLinks

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
]


class _Device:
    """A Modbus device by unit ID and function code: ``{(unit, function): {address: register}}``; a missing register answers exception 2."""

    def __init__(self, registers):
        self.registers = registers
        self.requests = []

    def factory(self, host, port=502, unit_id=1, timeout=3.0):
        return _Client(self)


class _Client:
    def __init__(self, device):
        self.device = device

    def connect(self):
        return None

    def close(self):
        return None

    def read_registers(self, address, count, function_code=READ_HOLDING_REGISTERS, unit_id=None):
        self.device.requests.append((unit_id, function_code, address, count))
        table = self.device.registers.get((unit_id, function_code), {})
        if any(item not in table for item in range(address, address + count)):
            raise ModbusExceptionResponse(function_code, 2)
        return [table[item] for item in range(address, address + count)]


def test_a_shared_link_reads_input_registers_when_asked_and_holding_ones_otherwise():
    device = _Device({(1, READ_INPUT_REGISTERS): {4999: 7}, (1, READ_HOLDING_REGISTERS): {30071: 2}})
    unit = SunSpecLink("192.0.2.5", 502, client_factory=device.factory).unit(1)

    assert unit.read_registers(4999, 1, function_code=READ_INPUT_REGISTERS) == [7]
    assert unit.read_registers(30071, 1) == [2]
    assert [request[1] for request in device.requests] == [READ_INPUT_REGISTERS, READ_HOLDING_REGISTERS]


def test_a_profile_meter_shares_the_connection_an_inverter_at_its_address_uses():
    from ems.clients import create_grid_meter_client
    from ems.sunspec import _LinkedClient

    links = SunSpecLinks()
    config = {"type": "huawei_sun2000_modbus", "ip": "192.0.2.9"}

    client = create_grid_meter_client(config, None, sunspec_links=links)

    linked = client.meter._client_factory("192.0.2.9", port=502, unit_id=1, timeout=3.0)
    assert isinstance(linked, _LinkedClient)
    assert linked.link is links.link("192.0.2.9", 502)


def _words(value):
    raw = value & 0xFFFFFFFF
    return [raw >> 16, raw & 0xFFFF]


def _string(text, count):
    raw = text.encode("latin-1").ljust(2 * count, b"\x00")
    return [int.from_bytes(raw[index:index + 2], "big") for index in range(0, 2 * count, 2)]


def huawei(strings=2, *, active=3650, input_power=3800):
    registers = {30071: strings}
    registers.update({30000 + index: word for index, word in enumerate(_string("SUN2000-10KTL-M1", 15))})
    pv = [(3800, 520), (3700, 480), (3600, 0), (0, 0)][:strings]
    for index, (volts, amps) in enumerate(pv):
        registers[32016 + 2 * index] = volts
        registers[32017 + 2 * index] = amps
    block = [0] * 18
    block[0:2] = _words(input_power)
    block[16:18] = _words(active)
    registers.update({32064 + index: word for index, word in enumerate(block)})
    registers.update({32106 + index: word for index, word in enumerate(_words(1234567))})
    return {(1, READ_HOLDING_REGISTERS): registers}


def _unit(registers, unit_id=1):
    return SunSpecLink("192.0.2.20", 502, client_factory=_Device(registers).factory).unit(unit_id)


def test_a_huawei_inverter_reads_its_active_power_input_power_strings_and_yield():
    from ems.modbus_inverters import HUAWEI_SUN2000

    unit = _unit(huawei())
    reading = HUAWEI_SUN2000.read(unit, HUAWEI_SUN2000.locate(unit))

    assert (reading.output_w, reading.solar_w, reading.pv_inputs_w, reading.energy_wh) == (3650.0, 3800.0, (1976.0, 1776.0), 12345670.0)


def test_a_huawei_inverter_shows_at_most_four_strings_and_its_whole_input_power():
    from ems.modbus_inverters import HUAWEI_SUN2000, huawei_model

    registers = huawei(strings=4, input_power=7000)
    registers[(1, READ_HOLDING_REGISTERS)][30071] = 8
    unit = _unit(registers)
    reading = HUAWEI_SUN2000.read(unit, HUAWEI_SUN2000.locate(unit))

    assert (len(reading.pv_inputs_w), reading.solar_w) == (4, 7000.0)
    assert huawei_model(unit) == "SUN2000-10KTL-M1"


def test_a_huawei_inverter_that_names_an_impossible_string_count_or_power_is_no_reading():
    from ems.modbus_inverters import HUAWEI_SUN2000, ModbusInverterError

    registers = huawei()
    registers[(1, READ_HOLDING_REGISTERS)][30071] = 99
    with pytest.raises(ModbusInverterError, match="99 PV strings"):
        HUAWEI_SUN2000.locate(_unit(registers))
    with pytest.raises(ModbusInverterError, match="out of range"):
        unit = _unit(huawei(active=2_000_000))
        HUAWEI_SUN2000.read(unit, HUAWEI_SUN2000.locate(unit))


def test_a_huawei_entry_is_read_only_validated_with_its_defaults_and_tiled():
    from ems import config as cfg
    from ems.modbus_inverters import build_modbus_inverter_runtime
    from ems.read_only_devices import is_read_only_device_config

    entry = {"name": "Roof", "type": "huawei_sun2000_modbus", "ip": "192.0.2.20"}
    assert is_read_only_device_config(entry)
    assert cfg.http_control_device_configs([entry]) == []
    assert cfg.modbus_inverter_device_settings(entry) == {"name": "Roof", "host": "192.0.2.20", "port": 502, "unit_id": 1}
    assert cfg.modbus_inverter_device_settings({**entry, "port": 6607, "unit_id": 0})["unit_id"] == 0
    with pytest.raises(ValueError, match="Huawei SUN2000 device Roof requires ip"):
        cfg.modbus_inverter_device_settings({**entry, "ip": ""})

    links = SunSpecLinks(link_factory=lambda host, port: SunSpecLink(host, port, client_factory=_Device(huawei()).factory))
    runtime = build_modbus_inverter_runtime([entry, {**entry, "name": "Off", "enabled": False}], "huawei_sun2000_modbus", links)
    device = runtime._devices[0]
    assert device.poll_once() == 5.0
    tile = runtime.tiles()[0]
    assert (tile["name"], tile["source"], tile["online"], tile["history_fields"]) == ("Roof", "read_only", True, ("output", "solar", "solar1", "solar2"))
    assert device.event == "huawei_sun2000_modbus" and runtime.names == ["Roof"]
    assert build_modbus_inverter_runtime([], "huawei_sun2000_modbus", links) is None


def test_the_network_search_offers_a_huawei_that_names_itself_and_nothing_else():
    from admin import discovery
    from admin.models import ROLE_READ_ONLY_DEVICE
    from tests.test_grid_meter_discovery import LoopbackModbus

    registers = dict(huawei()[(1, READ_HOLDING_REGISTERS)])
    registers.update({30015 + index: word for index, word in enumerate(_string("HV2150012345", 10))})
    server = LoopbackModbus({1: registers})
    try:
        found = discovery.probe_huawei_modbus(None, "127.0.0.1", 1.0, port=server.port)
        other = LoopbackModbus({1: {30000 + index: word for index, word in enumerate(_string("SG10RT", 15))}})
        assert discovery.probe_huawei_modbus(None, "127.0.0.1", 1.0, port=other.port) is None
        other.close()
    finally:
        server.close()

    assert (found.api_family, found.role_suggestion, found.unit_id, found.port) == ("huawei_sun2000_modbus", ROLE_READ_ONLY_DEVICE, 1, server.port)
    assert (found.display_name, found.serial_number) == ("Huawei SUN2000-10KTL-M1", "HV2150012345")
    assert discovery.PROBES.index(discovery.probe_sunspec_modbus) < discovery.PROBES.index(discovery.probe_huawei_modbus)


def test_a_huawei_that_answers_its_strings_and_yield_with_an_exception_is_read_without_them():
    from ems.modbus_inverters import HUAWEI_SUN2000

    registers = huawei()
    for address in [*range(32016, 32020), 32106, 32107]:
        del registers[(1, READ_HOLDING_REGISTERS)][address]
    unit = _unit(registers)
    reading = HUAWEI_SUN2000.read(unit, HUAWEI_SUN2000.locate(unit))

    assert (reading.output_w, reading.solar_w, reading.pv_inputs_w, reading.energy_wh) == (3650.0, 3800.0, (), None)


def test_a_port_that_takes_no_connection_is_asked_once_in_a_hosts_probes_and_anew_in_the_next_search(monkeypatch):
    import functools
    import socket

    from admin import discovery

    listener = socket.create_server(("127.0.0.1", 0))
    closed = listener.getsockname()[1]
    listener.close()
    opened = []
    real = discovery.e3dc_modbus.ReadOnlyModbusTcpClient

    def counting(*args, **kwargs):
        opened.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(discovery.e3dc_modbus, "ReadOnlyModbusTcpClient", counting)
    makers = (discovery.probe_huawei_modbus, discovery.probe_huawei_modbus)
    monkeypatch.setattr(discovery, "PROBES", tuple(functools.partial(probe, port=closed) for probe in makers))

    assert discovery.probe_host(None, "127.0.0.1", 0.5) is None
    assert len(opened) == 1
    assert discovery.probe_host(None, "127.0.0.1", 0.5) is None
    assert len(opened) == 2
    assert discovery.probe_huawei_modbus(None, "127.0.0.1", 0.5, port=closed) is None
    assert discovery.probe_huawei_modbus(None, "127.0.0.1", 0.5, port=closed) is None
    assert len(opened) == 4

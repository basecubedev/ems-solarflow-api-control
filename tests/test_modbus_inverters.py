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

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin console edits an Anker SOLIX entry as one, and its network search finds the battery by its serial number."""

import socket

import pytest

from admin import discovery
from admin import maintenance_config as mc
from tests.test_anker import ModbusServer, _registers

pytestmark = [pytest.mark.unit, pytest.mark.admin, pytest.mark.maintenance]


def test_a_stored_anker_entry_is_edited_as_an_anker_battery_not_as_a_zendure_device():
    stored = {"type": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61", "unit_id": 2, "custom": "kept",
              "capabilities": {"write_output_limit": True, "other": 1}}

    draft = mc._device_draft(stored)
    assert (draft["kind"], draft["control"], draft["unit_id"]) == ("anker_solix", True, 2)
    assert "sn" not in draft

    saved = mc._materialize_paced_battery(stored, dict(draft, control=False, max_power=1000, unit_id="", port=1502))
    assert saved == {"type": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61", "custom": "kept", "capabilities": {"other": 1},
                     "max_power": 1000, "port": 1502}
    again = mc._materialize_paced_battery(saved, dict(mc._device_draft(saved), control=True))
    assert again["capabilities"] == {"other": 1, "write_output_limit": True}


def test_a_new_anker_item_never_takes_an_entry_of_another_kind_as_its_base():
    marstek = {"type": "marstek_venus", "name": "Venus", "ip": "192.0.2.60", "port": 30000}
    zendure = {"name": "SF", "ip": "192.0.2.10", "sn": "HOA1", "smart_mode": 1}
    item = {"kind": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61", "control": False}

    assert mc._materialize_paced_battery(zendure, item) == {"type": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61"}
    assert mc._materialize_paced_battery(marstek, item) == {"type": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61"}


def test_an_anker_entry_needs_an_address_and_no_serial_and_its_kind_is_told_from_the_others():
    config = {"devices": [{"type": "anker_solix", "name": "Solarbank", "ip": "192.0.2.61"}, {"type": "anker_solix", "name": "Broken", "ip": "not a host!"}]}

    errors = mc._validate(config)["errors"]
    assert "device_host_invalid" in [issue["code"] for issue in errors if "Broken" in issue["message"]]
    assert not [issue for issue in errors if "Solarbank" in issue["message"]]
    assert mc._paced_battery_kind({"type": "anker_solix"}) == "anker_solix"
    assert mc._paced_battery_kind({"type": "marstek_venus"}) == "marstek_venus"
    assert mc._paced_battery_kind({"name": "SF", "sn": "HOA1"}) is None


def test_the_search_finds_an_anker_battery_by_its_serial_number_and_reads_nothing_else():
    server = ModbusServer(_registers())
    try:
        found = discovery.probe_anker(None, "127.0.0.1", 1.0, port=server.port)
    finally:
        server.close()

    assert (found.api_family, found.role_suggestion, found.display_name, found.model, found.serial_number, found.port) == (
        "anker_solix", discovery.ROLE_READ_ONLY_DEVICE, "Anker SOLIX Solarbank Max AC", "Solarbank Max AC", "AZVDMWH1234567890", server.port)
    assert [frame[7] for frame in server.frames] == [4]


def test_a_modbus_device_with_another_serial_and_a_port_that_refuses_are_no_find():
    registers = _registers()
    for index in range(12):
        registers[10100 + index] = 0x4142
    other = ModbusServer(registers)
    try:
        assert discovery.probe_anker(None, "127.0.0.1", 1.0, port=other.port) is None
    finally:
        other.close()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    assert discovery.probe_anker(None, "127.0.0.1", 1.0, port=port) is None
    assert discovery.PROBES.index(discovery.probe_marstek) + 1 == discovery.PROBES.index(discovery.probe_anker)
    assert discovery.PROBES.index(discovery.probe_anker) + 1 == discovery.PROBES.index(discovery.probe_e3dc_modbus)

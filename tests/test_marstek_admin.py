# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin edits a Marstek Venus entry as what it is, and the network search finds one by its Local API."""

import json
import socket
import threading

import pytest

from admin import discovery
from admin import maintenance_config as mc

pytestmark = [pytest.mark.unit, pytest.mark.admin, pytest.mark.maintenance]


def test_a_stored_marstek_entry_is_edited_as_a_marstek_battery_not_as_a_zendure_device():
    stored = {"type": "marstek_venus", "name": "Venus", "ip": "192.0.2.60", "port": 30001, "custom": "kept",
              "capabilities": {"write_output_limit": True, "other": 1}}

    draft = mc._device_draft(stored)
    assert (draft["kind"], draft["control"], draft["port"]) == ("marstek_venus", True, 30001)
    assert "sn" not in draft

    saved = mc._materialize_marstek_device(stored, dict(draft, control=False, max_power=600, port=""))
    assert saved == {"type": "marstek_venus", "name": "Venus", "ip": "192.0.2.60", "custom": "kept", "capabilities": {"other": 1}, "max_power": 600}
    again = mc._materialize_marstek_device(saved, dict(mc._device_draft(saved), control=True))
    assert again["capabilities"] == {"other": 1, "write_output_limit": True}


def test_a_new_marstek_item_never_takes_a_zendure_entry_as_its_base():
    zendure = {"name": "SF", "ip": "192.0.2.10", "sn": "HOA1", "smart_mode": 1}

    saved = mc._materialize_marstek_device(zendure, {"kind": "marstek_venus", "name": "Venus", "ip": "192.0.2.60", "control": False})

    assert saved == {"type": "marstek_venus", "name": "Venus", "ip": "192.0.2.60"}


def test_a_marstek_entry_needs_an_address_and_no_serial():
    config = {"devices": [{"type": "marstek_venus", "name": "Venus", "ip": "192.0.2.60"}, {"type": "marstek_venus", "name": "Broken", "ip": "not a host!"}]}

    errors = mc._validate(config)["errors"]
    codes = sorted(issue["code"] for issue in errors if "Broken" in issue["message"] or "Venus" in issue["message"])
    assert "device_host_invalid" in codes
    assert not [issue for issue in errors if "Venus" in issue["message"] and "Broken" not in issue["message"]]


class Venus:
    """A Marstek Venus on the loopback answering ``Marstek.GetDevice``."""

    def __init__(self, reply):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.reply = reply
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        try:
            data, sender = self.sock.recvfrom(65535)
        except OSError:
            return
        request = json.loads(data)
        answer = self.reply(request)
        if answer is not None:
            self.sock.sendto(json.dumps(answer).encode(), sender)

    def close(self):
        self.sock.close()


def test_the_search_finds_a_venus_by_its_device_answer_and_names_it():
    venus = Venus(lambda request: {"id": request["id"], "src": "VenusE-24215edb178f", "result": {"device": "VenusE", "ver": 154, "ble_mac": "24215edb178f", "ip": "127.0.0.1"}})
    try:
        found = discovery.probe_marstek(None, "127.0.0.1", 1.0, port=venus.port)
    finally:
        venus.close()

    assert (found.api_family, found.role_suggestion, found.display_name, found.serial_number, found.port) == (
        "marstek_venus", discovery.ROLE_READ_ONLY_DEVICE, "Marstek VenusE", "24215edb178f", venus.port)


def test_an_answer_that_is_not_a_venus_and_a_port_that_refuses_are_no_find():
    other = Venus(lambda request: {"id": request["id"], "result": {"device": "SomethingElse"}})
    try:
        assert discovery.probe_marstek(None, "127.0.0.1", 1.0, port=other.port) is None
    finally:
        other.close()
    closed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    assert discovery.probe_marstek(None, "127.0.0.1", 1.0, port=port) is None
    assert discovery.PROBES.index(discovery.probe_marstek) == discovery.PROBES.index(discovery.probe_e3dc_modbus) - 1

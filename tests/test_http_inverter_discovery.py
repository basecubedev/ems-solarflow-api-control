# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The network search finds an AhoyDTU's inverters and an APsystems EZ1 as read-only devices."""

import pytest

from admin import discovery
from admin.models import ROLE_READ_ONLY_DEVICE
from ems import ahoydtu_http, apsystems_ez1
from ems.config import ahoydtu_http_device_settings
from tests.test_admin_discovery import _probe_single

pytestmark = [
    pytest.mark.admin,
    pytest.mark.setup,
    pytest.mark.maintenance,
    pytest.mark.contract,
]


def _ahoy_list(*inverters):
    return {"inverter": list(inverters), "interval": "15", "max_num_inverters": 10}


HM800 = {"enabled": True, "id": 0, "name": "HM-800", "serial": "114182937283", "channels": 2}
HM600 = {"enabled": True, "id": 1, "name": "Garage", "serial": "114100000002", "channels": 2}
EZ1_INFO = {"data": {"deviceId": "E07000012345", "devVer": "EZ1 1.6.6", "ssid": "home", "ipAddr": "192.0.2.90", "minPower": "30", "maxPower": "800"}, "message": "SUCCESS", "deviceId": "E07000012345"}


class _Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self.payload = payload

    def json(self):
        return self.payload


class _Session:
    def __init__(self, response):
        self.response = response
        self.urls = []

    def get(self, url, timeout=None, headers=None):
        self.urls.append(url)
        return self.response


def test_the_scan_offers_each_enabled_inverter_an_ahoydtu_lists():
    found = _probe_single({ahoydtu_http.LIST_PATH: _ahoy_list(HM800, HM600, {**HM600, "id": 2, "serial": "114100000003", "enabled": False})})

    assert [(item.serial_number, item.display_name) for item in found] == [("114182937283", "HM-800"), ("114100000002", "Garage")]
    for item in found:
        assert (item.api_family, item.device_type, item.role_suggestion, item.port) == ("ahoydtu_http", "ahoydtu_http", ROLE_READ_ONLY_DEVICE, 80)
        assert ahoydtu_http_device_settings({"name": "AhoyDTU", "ip": "192.0.2.80", "serial": item.serial_number})["serial"] == item.serial_number


def test_an_ahoydtu_that_lists_no_usable_inverter_or_another_answer_offers_nothing():
    assert _probe_single({ahoydtu_http.LIST_PATH: _ahoy_list({**HM800, "serial": "x"})}) is None
    assert _probe_single({ahoydtu_http.LIST_PATH: {"inverter": [HM800]}}) is None


def test_an_ez1_with_local_mode_on_is_offered_with_its_serial_at_port_8050():
    session = _Session(_Response(200, EZ1_INFO))

    found = discovery.probe_apsystems_ez1(session, "192.0.2.90", 0.5)

    assert session.urls == [f"http://192.0.2.90:8050{apsystems_ez1.INFO_PATH}"]
    assert (found.api_family, found.role_suggestion, found.port, found.serial_number, found.firmware) == ("apsystems_ez1", ROLE_READ_ONLY_DEVICE, 8050, "E07000012345", "EZ1 1.6.6")


@pytest.mark.parametrize(
    "payload",
    [
        {**EZ1_INFO, "message": "FAILED"},
        {**EZ1_INFO, "data": {**EZ1_INFO["data"], "devVer": "DS3 1.0.2"}},
        {"status": "ok"},
    ],
)
def test_an_answer_no_ez1_gives_is_not_offered(payload):
    assert discovery.probe_apsystems_ez1(_Session(_Response(200, payload)), "192.0.2.90", 0.5) is None


def test_both_probes_run_with_the_http_probes_after_the_opendtu_one_and_before_the_modbus_ones():
    order = discovery.PROBES.index
    assert order(discovery.probe_opendtu) < order(discovery.probe_ahoydtu) < order(discovery.probe_e3dc_modbus)
    assert order(discovery.probe_apsystems_ez1) < order(discovery.probe_e3dc_modbus)

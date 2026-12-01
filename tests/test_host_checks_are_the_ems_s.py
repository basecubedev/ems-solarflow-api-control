# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin console checks a host by the EMS's own rules.

A device's or meter's ``ip`` is an IPv4 address or a DNS name
(``ems.config.plain_host``); a Zendure MQTT broker's host may also be an IPv6
literal (``ems.zendure_mqtt.config_entries.is_valid_mqtt_broker_host``). The
Admin used to keep a copy of the first for both, so it refused an IPv6 broker
the EMS connects to.
"""

import pytest

from admin.config_preview import _apply_manual_zendure_mqtt_broker
from admin.zendure_mqtt_broker_profiles import _provision_local_broker
from ems.config import plain_host
from ems.zendure_mqtt.config_entries import is_valid_mqtt_broker_host

pytestmark = [pytest.mark.unit, pytest.mark.admin, pytest.mark.config]


@pytest.mark.parametrize(
    "value, accepted",
    [
        ("192.0.2.10", True),
        (" 192.0.2.10 ", True),
        ("meter.local", True),
        ("fd00::1", False),
        ("http://192.0.2.10", False),
        ("", False),
        (None, False),
    ],
)
def test_a_device_host_is_an_ipv4_address_or_a_name(value, accepted):
    assert plain_host(value) is accepted


@pytest.mark.parametrize("host", ["fd00::1", "[fd00::1]", "192.0.2.20", "broker.local"])
def test_the_admin_takes_a_zendure_broker_host_the_ems_accepts(host):
    assert is_valid_mqtt_broker_host(host)
    validation = {"errors": [], "warnings": []}

    _apply_manual_zendure_mqtt_broker({}, {"host": host, "port": 1883}, validation)

    assert [issue["code"] for issue in validation["errors"]] == []


@pytest.mark.parametrize("host", ["fd00::1", "[fd00::1]"])
def test_a_local_broker_with_an_ipv6_host_is_stored_as_the_client_connects_to_it(host):
    config = {}
    validation = {"errors": [], "warnings": []}

    provisioned = _provision_local_broker(
        config, "local", {"host": host, "port": 1883, "tls": False}, "WR1", validation
    )

    assert provisioned is True
    assert validation["errors"] == []
    assert config["zendure_mqtt"]["brokers"]["local"]["host"] == "fd00::1"


def test_a_manual_zendure_broker_in_brackets_is_stored_without_them():
    preview = {}
    validation = {"errors": [], "warnings": []}

    name = _apply_manual_zendure_mqtt_broker(preview, {"host": "[fd00::1]", "port": 1883}, validation)

    assert validation["errors"] == []
    assert preview["zendure_mqtt"]["brokers"][name]["host"] == "fd00::1"


def test_a_discovered_broker_in_brackets_is_the_broker_already_stored():
    from admin.zendure_mqtt_broker_profiles import broker_endpoint, resolve_broker_ref

    config = {}
    validation = {"errors": [], "warnings": []}
    _provision_local_broker(config, "local_mqtt", {"host": "fd00::1", "port": 1883, "tls": False}, "WR1", validation)
    endpoint = broker_endpoint({"broker_host": "[fd00::1]", "broker_port": 1883, "connection_source": "local_mqtt"})

    ref = resolve_broker_ref(config, "local_mqtt", endpoint, "WR1", validation, lambda: False, ref_conflict="reject")

    assert endpoint["host"] == "fd00::1"
    assert ref == "local_mqtt"
    assert validation["errors"] == []

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A device entry reads alike over HTTP and MQTT, and emsctl starts one from the template's defaults.

One reading of a controlled device's entry (``ems.config.device_client_settings``)
serves both transports; a key the entry leaves out means the same on either.
"""

from types import SimpleNamespace

import pytest

from ems import config as cfg
from ems import config_init
from ems.clients import ZendureClient
from ems.config_catalog import device_common_defaults
from ems.zendure_mqtt.control_runtime import build_zendure_mqtt_control_runtime
from tests.test_admin_config_runtime_overlap import _config_silent_on_every_overlap_key

pytestmark = [pytest.mark.unit, pytest.mark.config, pytest.mark.power_control]

READ = (
    "max_power",
    "pv_kwp",
    "battery_kwh",
    "pv_priority_factor",
    "min_soc",
    "max_soc",
    "smart_mode",
    "ac_charge_enabled",
    "ac_discharge_enabled",
    "max_charge_power_w",
)


@pytest.mark.parametrize("entry", [{}, {"max_power": 600, "pv_kwp": 2.4, "battery_kwh": 3.84, "min_soc": 12, "max_charge_power_w": 900}])
def test_a_device_entry_reads_alike_over_http_and_mqtt(monkeypatch, entry):
    monkeypatch.setattr(cfg, "MAX_DEVICE_POWER", 1200)
    config = _config_silent_on_every_overlap_key()
    config["devices"][0].update(entry)

    mqtt = build_zendure_mqtt_control_runtime(config, service_factory=lambda _broker: SimpleNamespace()).devices[0]
    http = ZendureClient("WR1", "192.0.2.1", "SN1", None, **cfg.device_client_settings(config["devices"][0]))

    assert {key: getattr(mqtt, key) for key in READ} == {key: getattr(http, key) for key in READ}
    assert http.max_power == entry.get("max_power", 1200)


def test_a_missing_key_reads_as_the_ems_has_always_read_it(monkeypatch):
    monkeypatch.setattr(cfg, "MAX_DEVICE_POWER", 1200)

    assert cfg.device_client_settings({}) == {
        "min_soc": 0,
        "max_soc": 0,
        "smart_mode": 1,
        "grid_off_mode": None,
        "max_power": 1200,
        "pv_kwp": 1.0,
        "battery_kwh": 1.0,
        "pv_priority_factor": 1.0,
        "ac_discharge_enabled": True,
        "ac_charge_enabled": True,
        "max_charge_power_w": 0,
    }


def test_a_device_emsctl_adds_without_a_template_device_takes_the_template_s_defaults():
    common = device_common_defaults()
    device = config_init._device_defaults({})

    assert device["battery_kwh"] == common["battery_kwh"]
    assert {key: device[key] for key in ("max_power", "pv_kwp", "min_soc", "max_soc")} == {
        key: common[key] for key in ("max_power", "pv_kwp", "min_soc", "max_soc")
    }

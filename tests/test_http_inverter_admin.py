# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An AhoyDTU inverter and an APsystems EZ1 in Maintenance: drawn, saved and refused as the EMS would."""

import json

import pytest

from admin.maintenance_config import load_maintenance_config, prepare_maintenance_config_apply

pytestmark = [
    pytest.mark.admin,
    pytest.mark.maintenance,
    pytest.mark.config,
    pytest.mark.contract,
]

_ZENDURE = {"name": "WR1", "ip": "192.168.1.100", "sn": "AAA", "max_power": 800}
_AHOY = {"name": "HM-800", "type": "ahoydtu_http", "ip": "192.168.1.71", "serial": "114182937283", "max_age_seconds": 90}
_EZ1 = {"name": "EZ1", "type": "apsystems_ez1", "ip": "192.168.1.72", "port": 8051}


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


def _write_devices(base_dir, devices):
    config_dir = base_dir / "config"
    config_dir.mkdir(exist_ok=True)
    payload = {"system": {"max_total_power": 800}, "devices": devices, "grid_meter": {"type": "shelly", "ip": "192.168.1.3"}}
    (config_dir / "config.json").write_text(json.dumps(payload), encoding="utf-8")


def _apply(tmp_path, change):
    loaded = load_maintenance_config(base_dir=str(tmp_path))
    draft = loaded["draft"]
    change(draft)
    return prepare_maintenance_config_apply(draft, loaded["revision"], base_dir=str(tmp_path))


@pytest.mark.parametrize("entry", [_AHOY, _EZ1], ids=["ahoydtu", "ez1"])
def test_maintenance_draws_each_as_its_own_read_only_kind_and_saves_it_unchanged(tmp_path, entry):
    _write_devices(tmp_path, [dict(_ZENDURE), dict(entry)])

    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]["devices"][1]
    prepared = _apply(tmp_path, lambda draft: draft["devices"][1].update(name=entry["name"] + " roof"))

    assert draft["kind"] == entry["type"]
    assert prepared["status"] == "ok", prepared
    assert json.loads(prepared["payload"])["devices"][1] == {**entry, "name": entry["name"] + " roof"}


@pytest.mark.parametrize(
    "entry, change, code",
    [
        (_AHOY, {"serial": "11-64"}, "ahoydtu_http_device_invalid"),
        (_AHOY, {"max_age_seconds": 2}, "ahoydtu_http_device_invalid"),
        (_EZ1, {"port": 70000}, "apsystems_ez1_device_invalid"),
    ],
)
def test_maintenance_refuses_an_entry_the_ems_would_refuse(tmp_path, entry, change, code):
    _write_devices(tmp_path, [dict(_ZENDURE), dict(entry)])

    prepared = _apply(tmp_path, lambda draft: draft["devices"][1].update(change))

    assert prepared["status"] != "ok"
    assert code in json.dumps(prepared)

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A PV inverter read over SunSpec, as the Admin console's maintenance edits it."""

import json

import pytest

from admin.maintenance_config import load_maintenance_config, prepare_maintenance_config_apply
from ems import config as cfg

pytestmark = [
    pytest.mark.admin,
    pytest.mark.maintenance,
    pytest.mark.config,
    pytest.mark.contract,
]


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


_ZENDURE = {"name": "WR1", "ip": "192.168.1.100", "sn": "AAA", "max_power": 800}
_SUNSPEC = {"name": "SolarEdge", "type": "sunspec_modbus", "ip": "192.168.1.71", "port": 1502, "note": "kept"}


def _write_devices(base_dir, devices):
    config_dir = base_dir / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "config.json").write_text(
        json.dumps(
            {
                "system": {"max_total_power": 800},
                "devices": devices,
                "grid_meter": {"type": "shelly", "ip": "192.168.1.3"},
            }
        ),
        encoding="utf-8",
    )


def _apply(tmp_path, change):
    loaded = load_maintenance_config(base_dir=str(tmp_path))
    draft = loaded["draft"]
    change(draft)
    return prepare_maintenance_config_apply(draft, loaded["revision"], base_dir=str(tmp_path))


def test_maintenance_shows_a_sunspec_inverter_as_its_own_read_only_kind(tmp_path):
    _write_devices(tmp_path, [dict(_ZENDURE), dict(_SUNSPEC)])

    loaded = load_maintenance_config(base_dir=str(tmp_path))

    draft = loaded["draft"]["devices"][1]
    assert {key: draft[key] for key in ("kind", "original_name", "name", "ip", "port", "enabled", "has_enabled_key")} == {
        "kind": "sunspec_modbus",
        "original_name": "SolarEdge",
        "name": "SolarEdge",
        "ip": "192.168.1.71",
        "port": 1502,
        "enabled": True,
        "has_enabled_key": False,
    }
    assert "unit_id" not in draft
    assert loaded["summary"]["device_count"] == 1
    assert loaded["summary"]["read_only_device_count"] == 1


def test_maintenance_round_trips_a_sunspec_inverter_and_keeps_its_custom_keys(tmp_path):
    _write_devices(tmp_path, [dict(_ZENDURE), dict(_SUNSPEC)])

    def change(draft):
        draft["devices"][1].update({"name": "Kostal", "ip": " 192.168.1.72 ", "port": "1502", "unit_id": "71", "enabled": False})

    prepared = _apply(tmp_path, change)

    assert prepared["status"] == "ok", prepared
    written = json.loads(prepared["payload"])["devices"][1]
    assert written == {**_SUNSPEC, "name": "Kostal", "ip": "192.168.1.72", "port": 1502, "unit_id": 71, "enabled": False}
    assert cfg.sunspec_modbus_device_settings(written)["unit_id"] == 71


def test_maintenance_adds_a_sunspec_inverter_from_its_draft_and_removes_it(tmp_path):
    _write_devices(tmp_path, [dict(_ZENDURE)])

    def add(draft):
        draft["devices"].append(
            {"kind": "sunspec_modbus", "original_name": None, "name": "SunSpec", "ip": "192.168.1.71", "enabled": True, "has_enabled_key": True}
        )

    prepared = _apply(tmp_path, add)

    assert prepared["status"] == "ok", prepared
    written = json.loads(prepared["payload"])
    assert written["devices"][1] == {"name": "SunSpec", "type": "sunspec_modbus", "ip": "192.168.1.71", "enabled": True}

    (tmp_path / "config" / "config.json").write_bytes(prepared["payload"])
    removed = _apply(tmp_path, lambda draft: draft["devices"][1].update({"removed": True}))

    assert removed["status"] == "ok", removed
    assert [device["name"] for device in json.loads(removed["payload"])["devices"]] == ["WR1"]


@pytest.mark.parametrize(
    "change, code",
    [
        ({"ip": "not a host!"}, "device_host_invalid"),
        ({"unit_id": 300}, "sunspec_modbus_device_invalid"),
        ({"port": 70000}, "sunspec_modbus_device_invalid"),
    ],
)
def test_maintenance_refuses_a_sunspec_inverter_the_ems_would_refuse(tmp_path, change, code):
    _write_devices(tmp_path, [dict(_ZENDURE), dict(_SUNSPEC)])

    prepared = _apply(tmp_path, lambda draft: draft["devices"][1].update(change))

    assert prepared["status"] != "ok"
    assert code in json.dumps(prepared)

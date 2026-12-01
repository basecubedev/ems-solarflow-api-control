# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the EMS says about the built-in broker it does not own, and about the mapping.

The EMS only reads: ``config/mqtt/broker.json`` for the switch and the mapping's
status file for its devices. Each finding is a warning with a stable code.
"""

import configparser
import json
import os
from pathlib import Path

import pytest

from appliance.config import (
    DEFAULT_MQTT_BROKER_CONTAINER,
    DEFAULT_MQTT_MAPPING_CONTAINER,
    ApplianceConfig,
)
from admin.mqtt_broker import BROKER_SERVICE, MAPPING_SERVICE
from ems.backup import collect_config_backup_files
from ems.diagnostics import diagnose_builtin_mqtt
from ems.zendure_mqtt.builtin_broker import (
    BUILTIN_BROKER_STATES,
    BUILTIN_PROFILE_REF,
    broker_enabled,
    builtin_broker_root_causes,
    builtin_broker_view,
    builtin_broker_refs,
    builtin_profile_refs,
    builtin_profile_users,
    mapping_status_path,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.mqtt,
]

ROOT = Path(__file__).resolve().parents[1]
USES_BROKER = {
    "devices": [
        {"name": "Balkon", "type": "external_mqtt", "mqtt": {"broker_ref": BUILTIN_PROFILE_REF}},
        {"name": "Off", "enabled": False, "type": "external_mqtt", "mqtt": {"broker_ref": BUILTIN_PROFILE_REF}},
        {"name": "Elsewhere", "type": "zendure_mqtt", "mqtt": {"broker_ref": "local"}},
    ],
    "grid_meter": {"type": "mqtt", "mqtt": {"broker_ref": BUILTIN_PROFILE_REF, "topic": "meter/power"}},
}


@pytest.fixture
def dirs(tmp_path):
    config_dir, data_dir = tmp_path / "config", tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    return config_dir, data_dir


def _broker(config_dir, **document):
    path = config_dir / "mqtt" / "broker.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, **document}), encoding="utf-8")


def _status(data_dir, devices, age=0):
    path = Path(mapping_status_path(data_dir))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, "devices": devices}), encoding="utf-8")
    if age:
        stamp = path.stat().st_mtime - age
        os.utime(path, (stamp, stamp))


def _codes(config, dirs):
    return [cause["code"] for cause in builtin_broker_root_causes(config, *dirs)]


def test_no_broker_file_is_off_and_an_unreadable_one_is_unknown(dirs):
    config_dir, _ = dirs
    assert broker_enabled(config_dir) is False

    (config_dir / "mqtt").mkdir()
    (config_dir / "mqtt" / "broker.json").write_text("{", encoding="utf-8")
    assert broker_enabled(config_dir) is None


def test_the_users_of_the_built_in_profile_are_named():
    assert builtin_profile_users(USES_BROKER) == ["Balkon", "grid meter"]


def test_a_profile_reaches_the_built_in_broker_by_its_account_or_by_its_name_alone():
    config = {"zendure_mqtt": {"brokers": {
        "ems-mqtt": {"host": "192.168.1.110", "port": 1883},
        "bridge": {"host": "192.168.1.110", "port": 1883, "credentials_ref": "ems-mqtt"},
        "home": {"host": "10.0.0.5", "port": 1883, "credentials_ref": "home"},
    }}}
    assert builtin_profile_refs(config) == {"ems-mqtt", "bridge"}

    config["zendure_mqtt"]["brokers"]["ems-mqtt"]["credentials_ref"] = "someone"
    assert builtin_profile_refs(config) == {"bridge"}

    config["zendure_mqtt"]["brokers"]["ems-mqtt"] = {"host": "10.0.0.5", "port": 1883, "username": "me", "password": "pw"}
    assert builtin_profile_refs(config) == {"bridge"}


def test_the_forecast_publishing_to_the_built_in_broker_is_one_of_its_users(dirs):
    config_dir, data_dir = dirs
    config = {**USES_BROKER, "forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}
    (data_dir / "runtime-state.json").write_text(json.dumps({"forecast": {"publish": {"enabled": True, "broker": BUILTIN_PROFILE_REF}}}), encoding="utf-8")
    _broker(config_dir, enabled=False)

    assert builtin_profile_users(config, config_dir) == ["Balkon", "grid meter", "forecast"]
    (cause,) = builtin_broker_root_causes(config, config_dir, data_dir)
    assert "forecast" in cause["message"]

    (data_dir / "runtime-state.json").write_text(json.dumps({"forecast": {"publish": {"enabled": False, "broker": BUILTIN_PROFILE_REF}}}), encoding="utf-8")
    assert builtin_profile_users(config, config_dir) == ["Balkon", "grid meter"]

    (data_dir / "runtime-state.json").write_text(json.dumps({"forecast": {"enabled": False, "publish": {"enabled": True, "broker": BUILTIN_PROFILE_REF}}}), encoding="utf-8")
    assert builtin_profile_users(config, config_dir) == ["Balkon", "grid meter"]


def test_a_forecast_publishing_to_someone_s_own_broker_of_the_reserved_name_is_not_a_user(dirs):
    config_dir, data_dir = dirs
    own = {"zendure_mqtt": {"brokers": {BUILTIN_PROFILE_REF: {"host": "10.0.0.5", "port": 1883, "username": "me", "password": "pw"}}}}
    config = {**own, "forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}
    (data_dir / "runtime-state.json").write_text(json.dumps({"forecast": {"publish": {"enabled": True, "broker": BUILTIN_PROFILE_REF}}}), encoding="utf-8")

    assert builtin_profile_users(config, config_dir) == []
    assert builtin_broker_refs(config) == set()
    assert builtin_broker_refs({}) == {BUILTIN_PROFILE_REF}


def test_a_stopped_broker_that_devices_use_is_a_warning(dirs):
    _broker(dirs[0], enabled=False)

    (cause,) = builtin_broker_root_causes(USES_BROKER, *dirs)

    assert cause["code"] == "mqtt_broker_stopped_in_use"
    assert cause["severity"] == "warning"
    assert "Balkon" in cause["message"] and "grid meter" in cause["message"]


def test_a_broker_nobody_uses_is_no_finding_on_or_off(dirs):
    assert _codes({}, dirs) == []
    _broker(dirs[0], enabled=True)
    assert _codes({}, dirs) == []


def test_a_silent_mapped_device_is_named_with_its_reason(dirs):
    _status(dirs[1], [
        {"id": "balkon", "enabled": True, "publishing": False, "reason": "stale"},
        {"id": "keller", "enabled": True, "publishing": True, "broker_ref": "iobroker"},
        {"id": "aus", "enabled": False, "publishing": False, "reason": "disabled"},
    ])

    (cause,) = builtin_broker_root_causes({}, *dirs)

    assert cause["code"] == "mqtt_mapping_device_silent"
    assert cause["message"] == "Not published: balkon (stale)."


def test_a_mapping_that_stopped_reporting_is_one_finding(dirs):
    _status(dirs[1], [{"id": "balkon", "enabled": True, "publishing": True}], age=600)

    (cause,) = builtin_broker_root_causes({}, *dirs)

    assert cause["code"] == "mqtt_mapping_device_silent"
    assert "10 minutes" in cause["message"]


def test_published_devices_the_ems_has_no_profile_for_are_a_warning(dirs):
    _broker(dirs[0], enabled=True)
    _status(dirs[1], [{"id": "balkon", "enabled": True, "publishing": True, "broker_ref": BUILTIN_PROFILE_REF}])

    assert _codes({}, dirs) == ["mqtt_broker_profile_missing"]
    with_profile = {"zendure_mqtt": {"brokers": {BUILTIN_PROFILE_REF: {"host": "192.0.2.1"}}}}
    assert _codes(with_profile, dirs) == []


def test_the_diagnosis_turns_each_finding_into_a_warning_and_a_root_cause(dirs):
    config_dir, data_dir = dirs
    _broker(config_dir, enabled=False)
    checks = []

    report = diagnose_builtin_mqtt(
        checks, USES_BROKER, str(config_dir / "config.json"), str(data_dir / "runtime-state.json")
    )

    assert report["enabled"] is False
    assert [cause["code"] for cause in report["root_causes"]] == ["mqtt_broker_stopped_in_use"]
    assert [(check["section"], check["level"], check["code"]) for check in checks] == [
        ("config", "warning", "mqtt_broker_stopped_in_use")
    ]


def test_a_config_backup_carries_the_broker_and_mapping_files(dirs):
    config_dir, _ = dirs
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    _broker(config_dir, enabled=True)
    (config_dir / "mqtt" / "mappings.json").write_text('{"schema_version": 1, "devices": []}', encoding="utf-8")

    included, _skipped = collect_config_backup_files(
        {}, base_dir=str(config_dir.parent), config_path=str(config_dir / "config.json")
    )

    kinds = {entry["kind"]: entry for entry in included}
    assert kinds["mqtt_broker_config"]["arcname"] == "config/mqtt/broker.json"
    assert kinds["mqtt_mapping_config"]["arcname"] == "config/mqtt/mappings.json"
    assert not kinds["mqtt_broker_config"]["sensitive"]


def test_the_appliance_watches_the_containers_the_admin_starts():
    shipped = configparser.ConfigParser()
    shipped.read(ROOT / "packaging" / "appliance" / "config" / "appliance.conf", encoding="utf-8")

    assert (DEFAULT_MQTT_BROKER_CONTAINER, DEFAULT_MQTT_MAPPING_CONTAINER) == (BROKER_SERVICE, MAPPING_SERVICE)
    assert ApplianceConfig().managed_containers[-2:] == (BROKER_SERVICE, MAPPING_SERVICE)
    assert shipped["appliance"]["mqtt_broker_container"] == BROKER_SERVICE
    assert shipped["appliance"]["mqtt_mapping_container"] == MAPPING_SERVICE


def test_a_profile_discovery_minted_counts_as_the_built_in_one_by_its_account():
    config = {
        "zendure_mqtt": {"brokers": {"local_mqtt_x": {"host": "192.0.2.10", "credentials_ref": "ems-mqtt"}}},
        "devices": [{"name": "Balkon", "type": "external_mqtt", "mqtt": {"broker_ref": "local_mqtt_x"}}],
    }

    assert builtin_profile_users(config) == ["Balkon"]


def _ems_status(data_dir, brokers, *, written_at):
    (data_dir / "zendure-mqtt-status.json").write_text(
        json.dumps({"written_at": written_at, "status": {"brokers": brokers}}), encoding="utf-8"
    )


def test_the_view_says_off_unknown_or_on_as_the_admin_switched_it(dirs):
    config_dir, data_dir = dirs
    assert builtin_broker_view({}, *dirs)["state"] == "off"

    _broker(config_dir, enabled=True)
    view = builtin_broker_view({}, *dirs)
    assert (view["state"], view["users"], view["ems_connected"]) == ("on", [], None)

    (config_dir / "mqtt" / "broker.json").write_text("{", encoding="utf-8")
    assert builtin_broker_view({}, *dirs)["state"] == "unknown"


def test_connected_is_what_the_ems_reports_for_the_profile_and_only_while_fresh(dirs):
    config_dir, data_dir = dirs
    _broker(config_dir, enabled=True)
    config = {
        "zendure_mqtt": {"brokers": {"local_mqtt_x": {"host": "192.0.2.10", "credentials_ref": "ems-mqtt"}}},
        "devices": [{"name": "Balkon", "type": "external_mqtt", "mqtt": {"broker_ref": "local_mqtt_x"}}],
    }
    other = {"broker_ref": "local", "connected": True}

    _ems_status(data_dir, [other, {"broker_ref": "local_mqtt_x", "connected": True}], written_at=1000.0)
    assert builtin_broker_view(config, *dirs, now=1060.0)["state"] == "connected"
    assert builtin_broker_view(config, *dirs, now=1200.0)["state"] == "on"

    _ems_status(data_dir, [other, {"broker_ref": "local_mqtt_x", "connected": False}], written_at=1000.0)
    view = builtin_broker_view(config, *dirs, now=1060.0)
    assert (view["state"], view["users"]) == ("not_connected", ["Balkon"])

    _ems_status(data_dir, [other], written_at=1000.0)
    assert builtin_broker_view(config, *dirs, now=1060.0)["state"] == "on"


def test_the_view_counts_mapped_and_published_devices(dirs):
    _status(dirs[1], [{"id": "a", "publishing": True}, {"id": "b", "publishing": False}])

    view = builtin_broker_view({}, *dirs)

    assert (view["mapped_devices"], view["publishing_devices"]) == (2, 1)


def test_every_state_the_view_can_take_is_listed():
    assert BUILTIN_BROKER_STATES == ("off", "on", "connected", "not_connected", "unknown")


def test_emsctl_status_carries_the_broker_line(tmp_path, capsys):
    import emsctl

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")
    _broker(config_dir, enabled=True)
    runtime = tmp_path / "data" / "runtime-state.json"

    code = emsctl.main(["--config", str(config_dir / "config.json"), "--runtime-state", str(runtime), "status"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["builtin_mqtt_broker"]["state"] == "on"


def test_the_dashboard_maintenance_status_carries_the_broker_line(tmp_path):
    from dashboard.maintenance import maintenance_status

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.json").write_text("{}", encoding="utf-8")

    status = maintenance_status(str(config_dir / "config.json"), str(tmp_path))

    assert status["builtin_mqtt_broker"]["state"] == "off"


def test_the_dashboard_lists_the_same_states():
    source = (ROOT / "frontend" / "dashboard-modern" / "src" / "lib" / "status.js").read_text(encoding="utf-8")
    listed = source.split("export const MQTT_BROKER_STATES = Object.freeze([", 1)[1].split("]", 1)[0]

    assert tuple(part.strip().strip('"') for part in listed.split(",")) == BUILTIN_BROKER_STATES


def test_an_external_device_on_a_second_broker_is_a_finding_while_the_ems_status_is_fresh(tmp_path):
    from ems.paths import ZENDURE_MQTT_STATUS_FILENAME
    from ems.zendure_mqtt.builtin_broker import second_source_causes

    status = tmp_path / ZENDURE_MQTT_STATUS_FILENAME
    second = {"device_id": "balkon", "read_from": "house", "also_on": "garden"}
    status.write_text(json.dumps({"written_at": 1000.0, "status": {"second_sources": [second, {"device_id": 3}]}}), encoding="utf-8")

    fresh = second_source_causes(tmp_path, now=1010.0)
    stale = second_source_causes(tmp_path, now=5000.0)

    assert [cause["code"] for cause in fresh] == ["external_device_second_source"]
    assert "balkon" in fresh[0]["message"] and "garden" in fresh[0]["message"]
    assert stale == []

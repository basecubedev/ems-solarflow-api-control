# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import sys
import copy
import ipaddress
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from dashboard import sqlite_store
from ems import backup
from ems import config as cfg
from ems.config import (
    CONFIG_UPGRADE_DEFAULTS,
    DASHBOARD_DEFAULTS,
    ENERGY_SAVINGS_DEFAULTS,
    MISSING_KEY_SYSTEM_DEFAULTS,
    OUTPUT_CONTROL_DEFAULTS,
    SIMULATION_SYSTEM_OVERRIDES,
    SYSTEM_DEFAULTS,
    WINTER_DEFAULTS,
)
from ems.retired_defaults import DEFAULTS_REVISION

pytestmark = [
    pytest.mark.config,
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]


def without_comment_keys(values):
    return {
        key: value
        for key, value in values.items()
        if not key.startswith("_comment")
    }


def snapshot_config_module():
    names = [
        name for name in dir(cfg)
        if name.isupper() or name in ("ARGS", "BASE_DIR", "CONFIG")
    ]
    return {name: getattr(cfg, name) for name in names}


def restore_config_module(snapshot):
    for name, value in snapshot.items():
        setattr(cfg, name, value)


def test_config_template_output_control_matches_code_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert (
        without_comment_keys(template["system"]["output_control"])
        == OUTPUT_CONTROL_DEFAULTS
    )


def test_config_template_winter_matches_code_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert without_comment_keys(template["winter"]) == WINTER_DEFAULTS


def template_system():
    template = json.loads(Path("config/config.template.json").read_text())
    system = without_comment_keys(template["system"])
    system["output_control"] = without_comment_keys(system["output_control"])
    return system


def test_config_template_system_matches_code_defaults():
    assert template_system() == SYSTEM_DEFAULTS


def test_a_live_config_without_a_key_runs_the_template_value():
    """Only the fail-closed switches keep a value of their own, and the runtime-state path, which a config without it leaves open."""

    loaded = cfg.apply_runtime_config_defaults({})
    template = json.loads(Path("config/config.template.json").read_text())

    differing = {key: loaded["system"][key] for key in template_system() if loaded["system"][key] != template_system()[key]}
    storage = {
        key: loaded["storage"][key]
        for key in template["storage"]
        if not key.startswith("_") and loaded["storage"][key] != template["storage"][key]
    }

    assert differing == MISSING_KEY_SYSTEM_DEFAULTS
    assert differing == {"dry_run": True, "allow_state_reconciliation_writes": False}
    assert storage == cfg.MISSING_KEY_STORAGE_DEFAULTS == {"runtime_state_path": None}


def test_a_simulation_switches_every_write_off_and_keeps_the_other_defaults():
    live = cfg.default_runtime_config()["system"]
    simulation = cfg.default_safe_config()["system"]

    assert {key for key in live if simulation[key] != live[key]} <= set(SIMULATION_SYSTEM_OVERRIDES)
    assert simulation["simulation_mode"] is True
    assert simulation["dry_run"] is True
    assert not any(
        simulation[gate]
        for gate in (
            "allow_hardware_writes",
            "allow_mqtt_local_control_writes",
            "allow_mqtt_zendure_control_writes",
            "allow_state_reconciliation_writes",
        )
    )


def test_a_loaded_config_without_the_tuning_keys_runs_the_template_values(tmp_path):
    snapshot = snapshot_config_module()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"config_upgrade": {"on_startup": "disabled"}, "system": {}, "devices": []}))
    try:
        cfg.initialize(
            SimpleNamespace(config=str(path), dry_run=False, simulate=False, replay=None, self_test=False),
            str(ROOT),
        )

        assert cfg.SOC_RECONCILE_INTERVAL == 10
        assert cfg.PV_CHARGE_BALANCE_DEADBAND_PERCENT == 1.0
        assert cfg.PV_CHARGE_BALANCE_STRENGTH == 0.7
        assert cfg.MIN_OUTPUT_LIMIT == 10
        assert cfg.LOG_LEVEL == "info"
        assert cfg.DRY_RUN is True
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is False
    finally:
        restore_config_module(snapshot)


def test_an_unreadable_tuning_value_runs_the_template_value(tmp_path):
    snapshot = snapshot_config_module()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "config_upgrade": {"on_startup": "disabled"},
        "system": {
            "pv_charge_balance_deadband_percent": "wide",
            "pv_charge_balance_full_bias_percent": "high",
            "pv_charge_balance_strength": "strong",
            "min_output_limit": "low",
        },
        "devices": [],
    }))
    try:
        cfg.initialize(
            SimpleNamespace(config=str(path), dry_run=False, simulate=False, replay=None, self_test=False),
            str(ROOT),
        )

        assert cfg.PV_CHARGE_BALANCE_DEADBAND_PERCENT == 1.0
        assert cfg.PV_CHARGE_BALANCE_FULL_BIAS_PERCENT == 15.0
        assert cfg.PV_CHARGE_BALANCE_STRENGTH == 0.7
        assert cfg.MIN_OUTPUT_LIMIT == 10
    finally:
        restore_config_module(snapshot)


def test_every_surface_names_the_same_shared_password_file():
    from admin import auth as admin_auth
    from dashboard import auth as dashboard_auth

    assert DASHBOARD_DEFAULTS["auth_file"] == dashboard_auth.DEFAULT_AUTH_FILE
    assert admin_auth.SHARED_AUTH_HINT == dashboard_auth.DEFAULT_AUTH_FILE


def test_backup_and_statistics_defaults_are_the_template_values():
    template = json.loads(Path("config/config.template.json").read_text())

    assert backup.DEFAULT_DASHBOARD_AUTH_PATH == template["dashboard"]["auth_file"]
    assert backup.DEFAULT_DASHBOARD_CERT_PATH == template["dashboard"]["ssl_cert_file"]
    assert backup.DEFAULT_DASHBOARD_KEY_PATH == template["dashboard"]["ssl_key_file"]
    assert backup.DEFAULT_DASHBOARD_DB_PATH == template["storage"]["history_database_path"]
    assert backup.DEFAULT_INFLUX_SECRET_PATH == template["influxdb"]["secret_file"]
    assert backup.DEFAULT_STATE_DB_PATH == template["storage"]["state_database_path"]
    assert sqlite_store.DEFAULT_ENERGY_SAVINGS == without_comment_keys(template["energy_savings"])


def test_config_template_dashboard_matches_code_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert without_comment_keys(template["dashboard"]) == DASHBOARD_DEFAULTS


def test_dashboard_defaults_include_session_settings_and_the_log_settings_are_diagnostics():
    assert DASHBOARD_DEFAULTS["session_idle_timeout_seconds"] == 1800
    assert DASHBOARD_DEFAULTS["session_absolute_max_seconds"] == 43200
    assert not {"log_buffer_lines", "log_redaction"} & set(DASHBOARD_DEFAULTS)
    assert "log_level" not in cfg.SYSTEM_DEFAULTS
    assert cfg.DIAGNOSTICS_DEFAULTS == {
        "log_level": "info",
        "log_buffer_lines": 5000,
        "log_redaction": False,
        "frost_recorder": True,
    }


NO_FLOW_LINKS = {"solar": "", "battery": "", "grid": "", "home": ""}


def test_dashboard_flow_links_default_to_none_and_keep_web_addresses_only():
    assert "flow_links" not in DASHBOARD_DEFAULTS
    assert cfg.normalize_dashboard_config({})["flow_links"] == NO_FLOW_LINKS
    links = cfg.normalize_dashboard_config(
        {
            "flow_links": {
                "solar": "http://opendtu.local",
                "battery": "http://",
                "grid": "HTTPS://192.168.1.40/status",
                "home": ["http://x"],
            }
        }
    )["flow_links"]
    assert links == {"solar": "http://opendtu.local", "battery": "", "grid": "HTTPS://192.168.1.40/status", "home": ""}
    assert cfg.dashboard_flow_links("http://x") == NO_FLOW_LINKS
    assert cfg.dashboard_flow_links({"grid": "http://[::1"})["grid"] == ""


def test_dashboard_remember_open_sections_defaults_off_and_reads_a_switch_as_the_ems_does():
    assert DASHBOARD_DEFAULTS["remember_open_sections"] is False
    assert cfg.normalize_dashboard_config({})["remember_open_sections"] is False
    assert cfg.normalize_dashboard_config({"remember_open_sections": True})["remember_open_sections"] is True
    assert cfg.normalize_dashboard_config({"remember_open_sections": "on"})["remember_open_sections"] is True
    assert cfg.normalize_dashboard_config({"remember_open_sections": "maybe"})["remember_open_sections"] is False


def test_dashboard_animation_mode_default_and_normalization():
    assert DASHBOARD_DEFAULTS["animation_mode"] == "normal"
    # Valid values pass through (case/space-insensitive); invalid -> normal.
    assert cfg.normalize_dashboard_config({"animation_mode": "reduced"})["animation_mode"] == "reduced"
    assert cfg.normalize_dashboard_config({"animation_mode": " OFF "})["animation_mode"] == "off"
    assert cfg.normalize_dashboard_config({"animation_mode": "bogus"})["animation_mode"] == "normal"
    assert cfg.normalize_dashboard_config({})["animation_mode"] == "normal"


def test_config_template_energy_savings_matches_code_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert without_comment_keys(template["energy_savings"]) == ENERGY_SAVINGS_DEFAULTS


def test_config_template_standalone_live_control_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert "ha" not in template
    assert template["grid_meter"]["type"] == "shelly"
    assert isinstance(template["grid_meter"]["ip"], str)
    assert template["grid_meter"]["ip"]
    # The deprecated top-level "shelly" block has been removed; the grid meter
    # is configured solely under grid_meter.
    assert "shelly" not in template
    removed_key = "chan" + "nel"
    assert removed_key not in template["grid_meter"]
    assert template["system"]["dry_run"] is False
    assert template["system"]["allow_hardware_writes"] is True
    # All three write gates default on: whether a transport actually writes is
    # decided by its configuration presence (API key, broker host, devices).
    assert template["system"]["allow_mqtt_local_control_writes"] is True
    assert template["system"]["allow_mqtt_zendure_control_writes"] is True
    assert template["system"]["allow_state_reconciliation_writes"] is True
    assert template["system"]["reconcile_smart_mode"] is True


def test_config_template_zendure_mqtt_has_no_enabled_key():
    template = json.loads(Path("config/config.template.json").read_text())

    # The telemetry feature is always on; whether a broker runs is decided by
    # configuration presence (host / credentials), not by an opt-in flag.
    assert "enabled" not in template["zendure_mqtt"]


def test_config_template_uses_persisted_data_paths():
    template = json.loads(Path("config/config.template.json").read_text())

    docker_only_flag = "_config" + "_initialized"
    assert docker_only_flag not in json.dumps(template)
    assert template["storage"]["runtime_state_path"] == "data/runtime-state.json"
    assert template["storage"]["history_database_path"] == "data/ems_dashboard.sqlite"
    assert template["storage"]["state_database_path"] == "data/ems_state.sqlite"
    assert "live_dir" not in template["storage"]
    assert "runtime_state_path" not in template["system"]
    assert "database_path" not in template["dashboard"]
    assert "state_database_path" not in template["battery_full_charge_assist"]


def test_config_template_contains_startup_upgrade_defaults():
    template = json.loads(Path("config/config.template.json").read_text())

    assert without_comment_keys(template["config_upgrade"]) == CONFIG_UPGRADE_DEFAULTS


def test_config_template_comments_are_readable_values():
    template = json.loads(Path("config/config.template.json").read_text())
    failures = []

    def walk(value, path):
        if isinstance(value, dict):
            for key, item in value.items():
                child_path = f"{path}.{key}" if path else key
                if key.startswith("_comment"):
                    if isinstance(item, str):
                        comment_lines = [item]
                    elif (
                        isinstance(item, list)
                        and item
                        and all(isinstance(line, str) for line in item)
                    ):
                        comment_lines = item
                    else:
                        failures.append(f"{child_path}: invalid comment value")
                        continue
                    too_long = [line for line in comment_lines if len(line) > 88]
                    if too_long:
                        failures.append(f"{child_path}: line too long")
                walk(item, child_path)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(template, "")
    assert failures == []


def test_config_renderer_keeps_comment_arrays_multiline():
    layout = cfg._extract_template_layout(
        '{\n'
        '  "_comment": [\n'
        '    "Short sentence one.",\n'
        '    "Short sentence two."\n'
        '  ],\n'
        '  "months": [1, 2, 3]\n'
        '}'
    )
    text = cfg.render_config_json(
        {
            "_comment": ["Short sentence one.", "Short sentence two."],
            "months": [1, 2, 3],
        },
        layout,
    )

    assert (
        '  "_comment": [\n'
        '    "Short sentence one.",\n'
        '    "Short sentence two."\n'
        '  ],'
    ) in text
    assert '  "months": [1, 2, 3]' in text


def write_comment_refresh_template(tmp_path):
    template = {
        "system": {
            "_comment": ["Current system comment."],
            "_comment_mode": "Current mode comment.",
            "enabled": False,
            "max_soc": 90,
        },
        "devices": [{
            "name": "WR1",
            "ip": "192.168.1.100",
            "sn": "YOUR_SN",
            "_comment_soc": ["Current SOC comment."],
            "max_soc": 100,
        }],
    }
    (tmp_path / "config.template.json").write_text(json.dumps(template))
    return template


def test_template_comment_differences_detects_outdated_comments(tmp_path):
    write_comment_refresh_template(tmp_path)
    user = {
        "system": {
            "_comment": "Old system comment.",
            "_comment_custom": "User-owned comment.",
            "enabled": True,
            "max_soc": 80,
        },
        "devices": [{
            "name": "REAL",
            "ip": "192.0.2.1",
            "sn": "REAL_SN",
            "_comment_soc": "Old SOC comment.",
            "max_soc": 95,
        }],
    }

    differences = cfg.template_comment_differences(user, base_dir=str(tmp_path))

    assert [item["path"] for item in differences] == [
        "system._comment",
        "devices[0]._comment_soc",
    ]


def test_refresh_template_comments_preserves_values_and_unknown_keys(tmp_path):
    template = write_comment_refresh_template(tmp_path)
    user = {
        "system": {
            "_comment": "Old system comment.",
            "_comment_custom": "User-owned comment.",
            "enabled": True,
            "max_soc": 80,
            "my_custom_key": True,
        },
        "devices": [{
            "name": "REAL",
            "ip": "192.0.2.1",
            "sn": "REAL_SN",
            "_comment_soc": "Old SOC comment.",
            "_comment_custom": "Keep device note.",
            "max_soc": 95,
        }],
    }

    refreshed, items = cfg.refresh_template_comments(user, base_dir=str(tmp_path))

    assert [item["path"] for item in items] == [
        "system._comment",
        "devices[0]._comment_soc",
    ]
    assert refreshed["system"]["_comment"] == template["system"]["_comment"]
    assert refreshed["devices"][0]["_comment_soc"] == ["Current SOC comment."]
    assert refreshed["system"]["enabled"] is True
    assert refreshed["system"]["max_soc"] == 80
    assert refreshed["system"]["my_custom_key"] is True
    assert refreshed["system"]["_comment_custom"] == "User-owned comment."
    assert refreshed["devices"][0]["name"] == "REAL"
    assert refreshed["devices"][0]["ip"] == "192.0.2.1"
    assert refreshed["devices"][0]["sn"] == "REAL_SN"
    assert refreshed["devices"][0]["max_soc"] == 95
    assert refreshed["devices"][0]["_comment_custom"] == "Keep device note."
    assert "_comment_mode" not in refreshed["system"]


def test_config_upgrade_plan_adds_missing_comment_entries(tmp_path):
    write_comment_refresh_template(tmp_path)
    user = {
        "system": {
            "_comment": ["Current system comment."],
            "enabled": True,
            "max_soc": 80,
        },
        "devices": [],
    }

    plan = cfg.build_config_upgrade_plan(
        user,
        base_dir=str(tmp_path),
        migrations={},
        latest_schema=1,
    )

    assert any(
        item["path"] == "system._comment_mode"
        for item in plan["comment_add"]
    )


def base_minimal_config():
    return {
        "ha": {
            "enabled": False,
            "control_enabled": False,
            "url": "",
            "token": "",
        },
        "system": {
            "enabled": True,
            "dry_run": False,
            "simulation_mode": False,
            "allow_hardware_writes": True,
            "allow_state_reconciliation_writes": True,
            "reconcile_smart_mode": True,
            "max_total_power": 800,
            "max_device_power": 800,
            "deadband": 10,
            "loop_interval": 5,
        },
        "devices": [],
        "grid_meter": {
            "type": "shelly",
            "ip": "192.168.1.50",
        },
    }


def minimal_upgrade_config():
    return {
        "_comment": "keep user top comment",
        "ha": {
            "_comment": "keep user ha comment",
            "enabled": True,
            "custom_ha_key": "kept",
        },
        "system": {
            "enabled": True,
            "dry_run": False,
            "max_total_power": 1234,
            "max_device_power": 900,
            "deadband": 10,
            "loop_interval": 5,
        },
        "devices": [
            {
                "name": "USER",
                "ip": "192.0.2.20",
                "sn": "USER_SN",
            }
        ],
        "grid_meter": {
            "type": "shelly",
            "ip": "192.168.1.50",
        },
        "unknown_top": {
            "nested": True,
        },
    }


def upgrade(values):
    return cfg.build_config_upgrade_plan(values)["upgraded_config"]


def test_config_template_upgrade_preserves_existing_comments():
    user = minimal_upgrade_config()

    result = upgrade(user)

    assert result["_comment"] == "keep user top comment"
    assert result["ha"]["_comment"] == "keep user ha comment"


def test_config_template_upgrade_adds_missing_template_comments():
    result = upgrade(minimal_upgrade_config())

    assert "_comment_docs" in result
    assert "_comment" in result["dashboard"]
    assert "_comment_animation_mode" in result["dashboard"]


def test_release_write_gate_defaults_are_the_single_authoritative_source():
    # The template, the catalog default template and the runtime canonical
    # constant must all agree on the release write-gate defaults, so they never
    # drift out of sync.
    import ems.config as cfg
    from ems.config_catalog import build_default_template

    canonical = cfg.RELEASE_WRITE_GATE_DEFAULTS
    assert canonical == {
        "allow_hardware_writes": True,
        "allow_mqtt_local_control_writes": True,
        "allow_mqtt_zendure_control_writes": True,
        "allow_marstek_control_writes": False,
        "allow_anker_control_writes": False,
    }
    file_template = json.loads(Path("config/config.template.json").read_text())
    catalog_template = build_default_template()
    for key, value in canonical.items():
        assert file_template["system"][key] is value
        assert catalog_template["system"][key] is value


def test_upgrade_fills_missing_write_gates_with_canonical_defaults():
    # A normal user config missing the write-gate keys receives the canonical
    # release defaults (all enabled) from the single authoritative template.
    result = upgrade(minimal_upgrade_config())
    assert result["system"]["allow_hardware_writes"] is True
    assert result["system"]["allow_mqtt_local_control_writes"] is True
    assert result["system"]["allow_mqtt_zendure_control_writes"] is True


def test_upgrade_preserves_explicitly_disabled_write_gates():
    # An explicit user choice must never disappear during config upgrade.
    user = minimal_upgrade_config()
    user["system"]["allow_mqtt_local_control_writes"] = False
    user["system"]["allow_hardware_writes"] = False
    result = upgrade(user)
    assert result["system"]["allow_mqtt_local_control_writes"] is False
    assert result["system"]["allow_hardware_writes"] is False
    # Unspecified gates still receive the canonical default.
    assert result["system"]["allow_mqtt_zendure_control_writes"] is True


def test_config_template_upgrade_does_not_add_sample_devices():
    user = minimal_upgrade_config()
    user.pop("devices")

    result = upgrade(user)

    assert result["devices"] == []


def test_a_config_upgraded_without_a_meter_is_held_until_one_is_entered():
    user = minimal_upgrade_config()
    user.pop("grid_meter")

    result = upgrade(user)

    assert "grid_meter.ip" in cfg.template_placeholder_paths(result)


def test_the_upgrade_keeps_the_meter_address_the_config_names():
    user = minimal_upgrade_config()
    user["grid_meter"] = {"type": "shelly", "ip": "192.0.2.30"}

    assert upgrade(user)["grid_meter"]["ip"] == "192.0.2.30"


def test_config_template_upgrade_preserves_user_devices():
    user = minimal_upgrade_config()

    result = upgrade(user)

    assert result["devices"][0]["name"] == user["devices"][0]["name"]
    assert result["devices"][0]["ip"] == user["devices"][0]["ip"]
    assert result["devices"][0]["sn"] == user["devices"][0]["sn"]


def test_config_template_upgrade_preserves_user_values():
    result = upgrade(minimal_upgrade_config())

    assert result["ha"]["enabled"] is True
    assert result["system"]["max_total_power"] == 1234
    assert result["system"]["dry_run"] is False


def test_config_template_upgrade_preserves_unknown_keys():
    result = upgrade(minimal_upgrade_config())

    assert result["unknown_top"] == {"nested": True}
    assert result["ha"]["custom_ha_key"] == "kept"


def test_config_template_upgrade_adds_missing_template_keys():
    result = upgrade(minimal_upgrade_config())

    assert result["dashboard"]["animation_mode"] == "normal"
    assert result["influxdb"]["raw_write_interval_seconds"] == 0
    assert result["storage"]["state_database_path"] == "data/ems_state.sqlite"
    assert "runtime_state_path" not in result["storage"]
    assert "ac_charge_power" not in result["battery_full_charge_assist"]


def test_config_template_upgrade_uses_legacy_shelly_ip_for_grid_meter():
    result = upgrade(minimal_upgrade_config())

    assert result["grid_meter"]["type"] == "shelly"
    assert result["grid_meter"]["ip"] == "192.168.1.50"
    assert "_comment" in result["grid_meter"]


def test_config_template_upgrade_sets_schema_version():
    result = upgrade(minimal_upgrade_config())

    assert result["config_schema_version"] == cfg.LATEST_CONFIG_SCHEMA_VERSION


def test_config_template_upgrade_is_idempotent():
    result = upgrade(minimal_upgrade_config())
    second_plan = cfg.build_config_upgrade_plan(result)

    assert second_plan["changed"] is False
    assert second_plan["upgraded_config"] == result


def test_config_template_upgrade_adds_device_defaults():
    user = minimal_upgrade_config()
    user["devices"][0].pop("max_power", None)

    plan = cfg.build_config_upgrade_plan(user)
    result = plan["upgraded_config"]

    assert result["devices"][0]["max_power"] == 800
    assert any(item["path"] == "devices[0].max_power" for item in plan["add"])


def test_config_template_upgrade_adds_device_comments():
    user = minimal_upgrade_config()
    user["devices"][0].pop("_comment_smart_mode", None)
    user["devices"][0].pop("_comment_soc", None)

    plan = cfg.build_config_upgrade_plan(user)
    result = plan["upgraded_config"]

    assert "_comment_smart_mode" in result["devices"][0]
    assert "_comment_soc" in result["devices"][0]
    paths = {item["path"] for item in plan["comment_add"]}
    assert "devices[0]._comment_smart_mode" in paths
    assert "devices[0]._comment_soc" in paths


def test_config_template_upgrade_never_overwrites_device_identity():
    user = minimal_upgrade_config()
    user["devices"][0].update({
        "name": "REAL",
        "ip": "192.0.2.44",
        "sn": "REAL_SN",
    })

    result = upgrade(user)

    assert result["devices"][0]["name"] == "REAL"
    assert result["devices"][0]["ip"] == "192.0.2.44"
    assert result["devices"][0]["sn"] == "REAL_SN"


def test_config_template_upgrade_does_not_fill_missing_device_identity():
    user = minimal_upgrade_config()
    user["devices"] = [{"max_power": 500}]

    result = upgrade(user)

    assert "name" not in result["devices"][0]
    assert "ip" not in result["devices"][0]
    assert "sn" not in result["devices"][0]
    assert result["devices"][0]["max_power"] == 500


def test_config_template_upgrade_preserves_unknown_device_keys():
    user = minimal_upgrade_config()
    user["devices"][0]["custom_device_key"] = "kept"

    result = upgrade(user)

    assert result["devices"][0]["custom_device_key"] == "kept"


def test_config_template_upgrade_preserves_invalid_device_items():
    user = minimal_upgrade_config()
    user["devices"] = ["invalid"]

    result = upgrade(user)

    assert result["devices"] == ["invalid"]


def test_config_upgrade_render_uses_device_template_layout():
    user = minimal_upgrade_config()
    user["devices"][0].update({
        "pv_kwp": 2.5,
        "battery_kwh": 1.92,
        "custom_device_key": "kept",
    })
    user["devices"][0].pop("_comment_smart_mode", None)
    user["devices"][0].pop("_comment_soc", None)

    plan = cfg.build_config_upgrade_plan(user)
    text = cfg.render_config_json(
        plan["upgraded_config"],
        plan["template_layout"],
    )
    parsed = json.loads(text)
    device = parsed["devices"][0]

    assert device["pv_kwp"] == 2.5
    assert device["battery_kwh"] == 1.92
    assert device["custom_device_key"] == "kept"
    assert (
        '      "sn": "USER_SN",\n\n'
        '      "_comment_smart_mode": [\n'
        '        "Use smart_mode=1 for runtime/RAM mode.",'
    ) in text
    assert (
        '      "battery_kwh": 1.92,\n'
        '      "unused_pv_inputs": [],\n\n'
        '      "_comment_ac_directions": [\n'
        '        "Which AC directions EMS may command on this device.",'
    ) in text
    assert (
        '      "max_charge_power_w": 0,\n\n'
        '      "_comment_soc": [\n'
        '        "Battery SOC limits in percent.",'
    ) in text
    assert text.index('"custom_device_key"') > text.index('"max_soc"')


def test_config_upgrade_render_does_not_fill_missing_device_identity():
    user = minimal_upgrade_config()
    user["devices"] = [{"max_power": 500}]

    plan = cfg.build_config_upgrade_plan(user)
    text = cfg.render_config_json(
        plan["upgraded_config"],
        plan["template_layout"],
    )
    device = json.loads(text)["devices"][0]

    assert "name" not in device
    assert "ip" not in device
    assert "sn" not in device
    assert "YOUR_SN" not in text


def test_config_upgrade_render_blank_lines_are_template_driven(tmp_path):
    template_text = Path("config/config.template.json").read_text()
    template_text = template_text.replace(
        '      "max_power": 800,\n'
        '      "pv_kwp": 1.0,',
        '      "max_power": 800,\n\n'
        '      "pv_kwp": 1.0,',
        1,
    )
    (tmp_path / "config.template.json").write_text(template_text)
    user = minimal_upgrade_config()
    user["devices"][0]["pv_kwp"] = 2.5

    plan = cfg.build_config_upgrade_plan(user, base_dir=str(tmp_path))
    text = cfg.render_config_json(
        plan["upgraded_config"],
        plan["template_layout"],
    )

    assert '      "max_power": 800,\n\n      "pv_kwp": 2.5,' in text
    assert json.loads(text)["devices"][0]["pv_kwp"] == 2.5


def test_config_upgrade_render_uses_first_template_device_shape(tmp_path):
    needle = (
        '      "max_power": 800,\n'
        '      "pv_kwp": 1.0,'
    )
    template_text = Path("config/config.template.json").read_text()
    first = template_text.index(needle)
    second = template_text.index(needle, first + len(needle))
    template_text = (
        template_text[:second]
        + '      "max_power": 800,\n\n'
        '      "pv_kwp": 1.0,'
        + template_text[second + len(needle):]
    )
    (tmp_path / "config.template.json").write_text(template_text)
    user = minimal_upgrade_config()
    user["devices"] = [
        {"name": "A", "ip": "192.0.2.1", "sn": "A_SN", "pv_kwp": 1.5},
        {"name": "B", "ip": "192.0.2.2", "sn": "B_SN", "pv_kwp": 2.5},
    ]

    plan = cfg.build_config_upgrade_plan(user, base_dir=str(tmp_path))
    text = cfg.render_config_json(
        plan["upgraded_config"],
        plan["template_layout"],
    )

    assert '      "max_power": 800,\n      "pv_kwp": 2.5,' in text
    assert '      "max_power": 800,\n\n      "pv_kwp": 2.5,' not in text


def test_missing_config_schema_version_is_treated_as_schema_1():
    assert cfg.read_config_schema_version(minimal_upgrade_config()) == 1


def test_config_schema_migrations_run_serially():
    calls = []

    def one_to_two(config, changes):
        calls.append((1, 2))
        config["one"] = True
        return config

    def two_to_three(config, changes):
        calls.append((2, 3))
        config["two"] = config["one"]
        return config

    result, steps = cfg.run_config_schema_migrations(
        {"system": {}, "devices": []},
        migrations={
            (1, 2): ("one", one_to_two),
            (2, 3): ("two", two_to_three),
        },
        latest_schema=3,
    )

    assert calls == [(1, 2), (2, 3)]
    assert [(step["from"], step["to"]) for step in steps] == [(1, 2), (2, 3)]
    assert result["config_schema_version"] == 3
    assert result["two"] is True


def test_config_schema_migration_starts_at_existing_schema():
    calls = []

    def two_to_three(config, changes):
        calls.append((2, 3))
        return config

    result, steps = cfg.run_config_schema_migrations(
        {"config_schema_version": 2},
        migrations={(2, 3): ("two", two_to_three)},
        latest_schema=3,
    )

    assert calls == [(2, 3)]
    assert [(step["from"], step["to"]) for step in steps] == [(2, 3)]
    assert result["config_schema_version"] == 3


def test_config_schema_latest_runs_no_schema_migrations():
    result, steps = cfg.run_config_schema_migrations(
        {"config_schema_version": 3, "user": "kept"},
        migrations={},
        latest_schema=3,
    )

    assert steps == []
    assert result["user"] == "kept"
    assert result["config_schema_version"] == 3


def test_config_schema_future_version_aborts():
    with pytest.raises(cfg.ConfigUpgradeError, match="newer EMS version"):
        cfg.run_config_schema_migrations(
            {"config_schema_version": 999},
            latest_schema=3,
        )


def test_config_schema_missing_intermediate_migration_aborts():
    with pytest.raises(cfg.ConfigUpgradeError, match="missing config schema migration"):
        cfg.run_config_schema_migrations(
            {"config_schema_version": 1},
            migrations={(2, 3): ("two", lambda config, changes: config)},
            latest_schema=3,
        )


def test_existing_values_change_only_with_explicit_migration():
    def two_to_three(config, changes):
        old = config["battery_full_charge_assist"]["ac_charge_power"]
        config["battery_full_charge_assist"]["ac_charge_power"] = 600
        changes.append({
            "path": "battery_full_charge_assist.ac_charge_power",
            "old_value": old,
            "value": 600,
        })
        return config

    user = minimal_upgrade_config()
    user["config_schema_version"] = 2
    user["battery_full_charge_assist"] = {"ac_charge_power": 200}

    plan = cfg.build_config_upgrade_plan(
        user,
        migrations={(2, 3): ("battery assist", two_to_three)},
        latest_schema=3,
    )

    assert plan["upgraded_config"]["battery_full_charge_assist"]["ac_charge_power"] == 600
    assert plan["schema_migrations"][0]["changes"] == [{
        "path": "battery_full_charge_assist.ac_charge_power",
        "old_value": 200,
        "value": 600,
    }]


def test_write_config_json_atomic_preserves_existing_permissions(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}")
    path.chmod(0o600)

    cfg.write_config_json_atomic(str(path), {"ok": True})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"ok": True}


def test_write_config_json_atomic_creates_restrictive_file(tmp_path):
    path = tmp_path / "config.json"

    cfg.write_config_json_atomic(str(path), {"ok": True})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"ok": True}


def initialize_config_from_dict(tmp_path, values):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(values))
    args = SimpleNamespace(
        config=str(config_path),
        dry_run=False,
        simulate=False,
        replay=None,
        self_test=False,
    )
    cfg.initialize(args, str(tmp_path))


def test_grid_meter_defaults_to_shelly_compatible_safe_config():
    safe_config = cfg.default_safe_config()

    assert safe_config["grid_meter"] == {"type": "shelly", "ip": ""}
    assert "shelly" not in safe_config


def test_runtime_load_applies_release_gate_defaults_in_memory(tmp_path):
    snapshot = snapshot_config_module()
    values = {
        "system": {
            "enabled": True,
            "max_total_power": 800,
            "max_device_power": 800,
            "deadband": 10,
        },
        "devices": [],
        "grid_meter": {"type": "shelly", "ip": "192.168.1.77"},
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        # Missing safety mode keys stay conservative (dry_run on)...
        assert cfg.DRY_RUN is True
        assert cfg.SIMULATION_MODE is False
        # ...but a normal config missing the three output write-gate keys
        # resolves them to the release defaults (all on), matching what the
        # template and config upgrade would produce.
        assert cfg.ALLOW_HARDWARE_WRITES is True
        assert cfg.ALLOW_MQTT_LOCAL_CONTROL_WRITES is True
        assert cfg.ALLOW_MQTT_ZENDURE_CONTROL_WRITES is True
        # The state-reconciliation gate is not part of the release write-gate
        # trio and keeps its conservative missing-key default.
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is False
        assert cfg.LOOP_INTERVAL == 5
        assert cfg.GRID_METER_CONFIG == {
            "type": "shelly",
            "ip": "192.168.1.77",
        }
    finally:
        restore_config_module(snapshot)


def normal_config_without_write_gates():
    """A realistic normal live-control config that predates the gate keys."""

    return {
        "config_upgrade": {"on_startup": "check"},
        "system": {
            "enabled": True,
            "dry_run": False,
            "simulation_mode": False,
            "max_total_power": 1600,
            "max_device_power": 800,
            "deadband": 10,
            "loop_interval": 5,
        },
        "devices": [
            {"name": "WR1", "ip": "192.0.2.20", "sn": "SN123", "max_power": 800}
        ],
        "grid_meter": {"type": "shelly", "ip": "192.0.2.50"},
    }


def test_normal_config_missing_gates_resolves_release_defaults_without_rewrite(
    tmp_path,
):
    snapshot = snapshot_config_module()
    config_path = tmp_path / "config.json"
    original_text = json.dumps(normal_config_without_write_gates())
    config_path.write_text(original_text)
    args = SimpleNamespace(
        config=str(config_path),
        dry_run=False,
        simulate=False,
        replay=None,
        self_test=False,
    )

    try:
        cfg.initialize(args, str(tmp_path))

        assert cfg.DRY_RUN is False
        assert cfg.SIMULATION_MODE is False
        assert cfg.ALLOW_HARDWARE_WRITES is True
        assert cfg.ALLOW_MQTT_LOCAL_CONTROL_WRITES is True
        assert cfg.ALLOW_MQTT_ZENDURE_CONTROL_WRITES is True
        # check mode reports only: the user's file is never rewritten to obtain
        # the effective defaults.
        assert config_path.read_text() == original_text
    finally:
        restore_config_module(snapshot)


def test_explicitly_disabled_gate_stays_false_at_runtime(tmp_path):
    snapshot = snapshot_config_module()
    values = normal_config_without_write_gates()
    values["system"]["allow_mqtt_local_control_writes"] = False

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.ALLOW_MQTT_LOCAL_CONTROL_WRITES is False
        # The other, unspecified gates still resolve to the release defaults.
        assert cfg.ALLOW_HARDWARE_WRITES is True
        assert cfg.ALLOW_MQTT_ZENDURE_CONTROL_WRITES is True
    finally:
        restore_config_module(snapshot)


def test_safe_config_paths_keep_all_write_gates_disabled(tmp_path):
    for gate in (
        "allow_hardware_writes",
        "allow_mqtt_local_control_writes",
        "allow_mqtt_zendure_control_writes",
        "allow_state_reconciliation_writes",
    ):
        assert cfg.default_safe_config()["system"][gate] is False

    # A missing config under --simulate loads the explicit safe defaults, not
    # the release defaults.
    args = SimpleNamespace(
        config=str(tmp_path / "does-not-exist.json"),
        dry_run=False,
        simulate=True,
        replay=None,
        self_test=False,
    )
    loaded = cfg.load_config(args, str(tmp_path))
    assert loaded["system"]["allow_hardware_writes"] is False
    assert loaded["system"]["allow_mqtt_local_control_writes"] is False
    assert loaded["system"]["allow_mqtt_zendure_control_writes"] is False
    assert loaded["system"]["simulation_mode"] is True


def test_upgrade_and_runtime_load_resolve_equivalent_gate_values(tmp_path):
    # The same old normal config must resolve the same effective gate values
    # whether the upgrade is applied to the file or the runtime loads it as-is.
    user = {
        "system": {
            "enabled": True,
            "dry_run": False,
            "simulation_mode": False,
            "max_total_power": 1234,
            "max_device_power": 900,
            "deadband": 10,
            "loop_interval": 5,
        },
        "devices": [{"name": "USER", "ip": "192.0.2.20", "sn": "USER_SN"}],
        "shelly": {"ip": "192.0.2.50"},
    }
    upgraded = upgrade(copy.deepcopy(user))

    effective = {}
    snapshot = snapshot_config_module()
    try:
        for label, values in (("runtime", user), ("upgraded", upgraded)):
            initialize_config_from_dict(tmp_path, values)
            effective[label] = {
                "allow_hardware_writes": cfg.ALLOW_HARDWARE_WRITES,
                "allow_mqtt_local_control_writes": cfg.ALLOW_MQTT_LOCAL_CONTROL_WRITES,
                "allow_mqtt_zendure_control_writes": (
                    cfg.ALLOW_MQTT_ZENDURE_CONTROL_WRITES
                ),
                "allow_marstek_control_writes": cfg.ALLOW_MARSTEK_CONTROL_WRITES,
                "allow_anker_control_writes": cfg.ALLOW_ANKER_CONTROL_WRITES,
            }
    finally:
        restore_config_module(snapshot)

    assert effective["runtime"] == effective["upgraded"]
    assert effective["runtime"] == cfg.RELEASE_WRITE_GATE_DEFAULTS


def test_runtime_load_does_not_rewrite_config_file(tmp_path):
    snapshot = snapshot_config_module()
    values = {
        "system": {
            "enabled": True,
            "max_total_power": 800,
            "max_device_power": 800,
            "deadband": 10,
        },
        "devices": [],
    }
    config_path = tmp_path / "config.json"
    original_text = json.dumps(values)
    config_path.write_text(original_text)
    args = SimpleNamespace(
        config=str(config_path),
        dry_run=False,
        simulate=False,
        replay=None,
        self_test=False,
    )

    try:
        cfg.initialize(args, str(tmp_path))

        assert config_path.read_text() == original_text
    finally:
        restore_config_module(snapshot)


def prepare_startup_upgrade_fixture(tmp_path, values=None):
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(values or minimal_upgrade_config()))
    return config_path


def test_startup_config_upgrade_check_reports_without_writing(tmp_path):
    """A missing key is reported, never written: the EMS fills it in memory."""

    values = minimal_upgrade_config()
    values["config_defaults_revision"] = DEFAULTS_REVISION
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    original_text = config_path.read_text()
    messages = []

    raw = cfg.perform_startup_config_upgrade(
        json.loads(original_text),
        str(config_path),
        str(tmp_path),
        emit_message=lambda level, message: messages.append((level, message)),
    )

    assert raw == json.loads(original_text)
    assert config_path.read_text() == original_text
    assert any("Config upgrade available:" in message for _, message in messages)
    assert any(
        "emsctl.py config upgrade --dry-run" in message
        for _, message in messages
    )


def test_startup_config_upgrade_disabled_skips_check_and_write(tmp_path):
    values = minimal_upgrade_config()
    values["config_upgrade"] = {"on_startup": "disabled"}
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    original_text = config_path.read_text()
    messages = []

    raw = cfg.perform_startup_config_upgrade(
        values,
        str(config_path),
        str(tmp_path),
        emit_message=lambda level, message: messages.append((level, message)),
    )

    assert raw == values
    assert config_path.read_text() == original_text
    assert messages == []


def test_startup_config_upgrade_apply_backs_up_writes_and_reloads(tmp_path):
    values = minimal_upgrade_config()
    values["config_upgrade"] = {
        "on_startup": "apply",
        "backup_before_apply": True,
        "backup_failure_policy": "continue_without_upgrade",
    }
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    backups = []
    original_write = cfg.write_config_json_atomic

    def fake_backup(raw_config, path, base_dir):
        backups.append((copy.deepcopy(raw_config), path, base_dir))
        return str(tmp_path / "backup.tar.gz")

    def write_with_disk_marker(path, data, *, layout=None):
        marked = copy.deepcopy(data)
        marked["disk_reload_marker"] = "from-disk"
        original_write(path, marked, layout=layout)

    try:
        cfg.write_config_json_atomic = write_with_disk_marker
        raw = cfg.perform_startup_config_upgrade(
            values,
            str(config_path),
            str(tmp_path),
            backup_factory=fake_backup,
            emit_message=lambda level, message: None,
        )
    finally:
        cfg.write_config_json_atomic = original_write

    written = json.loads(config_path.read_text())
    assert backups
    assert written["config_schema_version"] == cfg.LATEST_CONFIG_SCHEMA_VERSION
    assert written["config_upgrade"]["on_startup"] == "apply"
    assert written["disk_reload_marker"] == "from-disk"
    assert raw["disk_reload_marker"] == "from-disk"


def test_startup_config_upgrade_apply_skips_when_backup_fails(tmp_path):
    values = minimal_upgrade_config()
    values["config_upgrade"] = {"on_startup": "apply"}
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    original_text = config_path.read_text()
    messages = []

    def fail_backup(raw_config, path, base_dir):
        raise RuntimeError("backup boom")

    raw = cfg.perform_startup_config_upgrade(
        values,
        str(config_path),
        str(tmp_path),
        backup_factory=fail_backup,
        emit_message=lambda level, message: messages.append((level, message)),
    )

    assert raw == values
    assert config_path.read_text() == original_text
    assert any(
        "Config auto-upgrade skipped because backup failed" in message
        for _, message in messages
    )


def test_startup_config_upgrade_invalid_mode_falls_back_to_check(tmp_path):
    values = minimal_upgrade_config()
    values["config_defaults_revision"] = DEFAULTS_REVISION
    values["config_upgrade"] = {"on_startup": "something-else"}
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    original_text = config_path.read_text()
    messages = []

    raw = cfg.perform_startup_config_upgrade(
        values,
        str(config_path),
        str(tmp_path),
        emit_message=lambda level, message: messages.append((level, message)),
    )

    assert raw == values
    assert config_path.read_text() == original_text
    assert any(
        "Invalid config_upgrade.on_startup" in message
        for _, message in messages
    )
    assert any("Config upgrade available:" in message for _, message in messages)


def test_startup_config_upgrade_invalid_backup_policy_falls_back(tmp_path):
    values = minimal_upgrade_config()
    values["config_upgrade"] = {
        "on_startup": "apply",
        "backup_before_apply": True,
        "backup_failure_policy": "fail_startup",
    }
    config_path = prepare_startup_upgrade_fixture(tmp_path, values)
    messages = []

    raw = cfg.perform_startup_config_upgrade(
        values,
        str(config_path),
        str(tmp_path),
        backup_factory=lambda raw_config, path, base_dir: str(
            tmp_path / "backup.tar.gz"
        ),
        emit_message=lambda level, message: messages.append((level, message)),
    )

    assert raw["config_upgrade"]["backup_failure_policy"] == "fail_startup"
    assert json.loads(config_path.read_text())["config_schema_version"] == 3
    assert any(
        "Invalid config_upgrade.backup_failure_policy" in message
        for _, message in messages
    )


def test_runtime_load_preserves_user_values(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["system"]["dry_run"] = False
    values["system"]["allow_hardware_writes"] = True
    values["system"]["allow_state_reconciliation_writes"] = True

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DRY_RUN is False
        assert cfg.ALLOW_HARDWARE_WRITES is True
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is True
    finally:
        restore_config_module(snapshot)


def test_runtime_load_forces_safe_mode_for_template_placeholders(tmp_path, caplog):
    snapshot = snapshot_config_module()
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    values = json.loads((ROOT / "config" / "config.template.json").read_text())

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.SYSTEM_ENABLED is False
        assert cfg.DRY_RUN is True
        assert cfg.ALLOW_HARDWARE_WRITES is False
        # Placeholder safety must keep forcing every gate off even though the
        # template now ships all three gates enabled.
        assert cfg.ALLOW_MQTT_LOCAL_CONTROL_WRITES is False
        assert cfg.ALLOW_MQTT_ZENDURE_CONTROL_WRITES is False
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is False
        assert "Config still contains template placeholder values" in caplog.text
        assert "devices[0].sn" in caplog.text
    finally:
        restore_config_module(snapshot)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("example.com", True),
        ("https://example.com/api", True),
        ("https://api.example.com/api", True),
        ("notexample.com", False),
        ("https://notexample.com/api", False),
        ("Zendure/sensor/YOUR_D0_SERIAL/totalPower", True),
        ("[2001:db8::1]", False),
        ("meter[1]/SENSOR", False),
        ("http://admin:pa[ss@192.0.2.5/cm?cmnd=Status%2010", False),
    ],
)
def test_template_placeholder_url_detection_uses_hostname(value, expected):
    assert cfg.is_template_placeholder_value(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("[2001:db8::1]", False),
        ("192.0.2.100", False),
        ("[192.0.2.100", True),
        ("[not-an-address]", True),
        ("http://[::1", True),
    ],
)
def test_an_address_nothing_can_parse_is_held_like_a_placeholder(value, expected):
    """It raised out of startup; a device or broker address like it reaches nothing."""

    assert cfg.is_template_placeholder_value(value, address=True) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("[::ffff:198.51.100.100]", True),
        ("::ffff:198.51.100.50", True),
        ("::ffff:192.168.1.100", False),
    ],
)
def test_a_template_address_written_as_ipv4_mapped_ipv6_is_still_held(value, expected):
    assert cfg.is_template_placeholder_value(value, address=True) is expected


def test_the_implicit_default_broker_is_named_by_the_key_that_holds_it():
    config = {
        "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN1"}],
        "grid_meter": {
            "type": "mqtt",
            "mqtt": {"broker_ref": "default", "topic": "meter/power"},
        },
        "zendure_mqtt": {"host": "198.51.100.100"},
    }

    assert cfg.template_placeholder_paths(config) == ["zendure_mqtt.host"]


def test_a_tasmota_meter_given_by_address_names_the_address_field():
    config = {
        "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN1"}],
        "grid_meter": {"type": "tasmota_http", "ip": "198.51.100.50", "power_path": "a.b"},
    }

    assert cfg.template_placeholder_paths(config) == ["grid_meter.ip"]


@pytest.mark.parametrize("address", ["192.168.1.50", "192.168.1.100", "192.168.1.101"])
def test_a_device_on_an_address_the_template_once_used_is_not_held(address):
    """The first DHCP lease of many routers; the device behind it is real."""

    config = {
        "devices": [{"name": "WR1", "ip": address, "sn": "SN1"}],
        "grid_meter": {"type": "shelly", "ip": address},
    }

    assert cfg.template_placeholder_paths(config) == []


def test_every_address_the_template_ships_is_a_documentation_address_and_is_held():
    from ems.config_catalog import (
        TEMPLATE_DEVICE_LIMIT,
        build_default_template,
        get_config_catalog,
    )

    documentation = [
        ipaddress.ip_network(block)
        for block in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")
    ]
    templates = (
        json.loads((ROOT / "config" / "config.template.json").read_text()),
        get_config_catalog()["template"],
        build_default_template(device_count=TEMPLATE_DEVICE_LIMIT),
    )
    addresses = [
        address
        for template in templates
        for address in [template["grid_meter"]["ip"]]
        + [device["ip"] for device in template["devices"]]
    ]

    for address in addresses:
        value = ipaddress.ip_address(address)
        block = next((block for block in documentation if value in block), None)
        assert block is not None, address
        assert value not in (block.network_address, block.broadcast_address), address
        assert cfg.is_template_placeholder_value(address, address=True), address


def test_a_blank_tasmota_url_falls_back_to_the_address_as_the_client_does():
    config = {
        "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN1"}],
        "grid_meter": {"type": "tasmota_http", "url": "  ", "ip": "192.0.2.5", "power_path": "a"},
    }

    assert cfg.template_placeholder_paths(config) == []


def test_a_config_nested_past_the_recursion_limit_cannot_be_judged():
    deep = node = {}
    for _ in range(sys.getrecursionlimit() * 2):
        node["a"] = {}
        node = node["a"]

    assert cfg.stored_config_placeholder_paths(deep) is None
    assert cfg.config_control_flags(deep)["dry_run"] is False
    assert cfg.resolve_config_write_gate(deep, "api").allowed is False


def test_a_device_label_survives_the_serial_redaction():
    from ems.diagnostics import diagnose_redact_text

    config = {
        "devices": [{"name": "Garage Ost", "ip": "192.0.2.20", "sn": "YOUR_SN"}],
        "grid_meter": {"type": "shelly", "ip": "192.0.2.50"},
    }
    text = ", ".join(cfg.stored_config_placeholder_fields(config))

    assert diagnose_redact_text(text) == text == "Garage Ost: devices[0].sn"


def _stored(**overrides):
    values = json.loads((ROOT / "config" / "config.template.json").read_text())
    values["grid_meter"]["ip"] = "192.0.2.50"
    values["devices"] = [{**values["devices"][0], "ip": "192.0.2.100", "sn": "REAL_SN"}]
    for key, value in overrides.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    return values


@pytest.mark.parametrize(
    "values",
    [
        pytest.param(_stored(), id="configured"),
        pytest.param(_stored(grid_meter=None), id="no-grid-meter"),
        pytest.param(_stored(system=None), id="no-system-block"),
        pytest.param(
            _stored(system={"dry_run": "false", "allow_hardware_writes": True}),
            id="quoted-dry-run",
        ),
        pytest.param(
            _stored(devices=[{"name": "WR1", "ip": "192.0.2.100", "sn": ""}]), id="empty-serial"
        ),
    ],
)
def test_the_stored_config_projection_matches_what_the_loader_runs_with(tmp_path, values):
    """Diagnose and the Admin state what EMS does once it has loaded the file."""

    snapshot = snapshot_config_module()
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    flags = cfg.config_control_flags(values)
    gate = cfg.resolve_config_write_gate(values, "api")
    placeholders = cfg.stored_config_placeholder_paths(values)
    try:
        initialize_config_from_dict(tmp_path, values)

        assert flags["enabled"] is cfg.SYSTEM_ENABLED
        assert flags["dry_run"] is cfg.DRY_RUN
        assert gate.allowed is cfg.control_writes_allowed("api")
        assert bool(placeholders) is bool(cfg.template_placeholder_paths(cfg.CONFIG))
    finally:
        restore_config_module(snapshot)


def test_an_address_nothing_can_parse_keeps_ems_in_safe_mode(tmp_path):
    """It raised out of startup, which under Docker is a restart loop."""

    snapshot = snapshot_config_module()
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    values = json.loads((ROOT / "config" / "config.template.json").read_text())
    values["grid_meter"]["ip"] = "192.0.2.50"
    values["devices"] = [{**values["devices"][0], "ip": "[192.0.2.100", "sn": "REAL_SN"}]

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DRY_RUN is True
        assert cfg.ALLOW_HARDWARE_WRITES is False
    finally:
        restore_config_module(snapshot)


def test_runtime_load_keeps_live_mode_after_required_values_are_configured(tmp_path):
    snapshot = snapshot_config_module()
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    values = json.loads((ROOT / "config" / "config.template.json").read_text())
    values["grid_meter"]["ip"] = "192.0.2.50"
    values["devices"] = [{
        **values["devices"][0],
        "ip": "192.0.2.100",
        "sn": "REAL_SN",
    }]
    values["system"]["enabled"] = True
    values["system"]["dry_run"] = False
    values["system"]["allow_hardware_writes"] = True
    values["system"]["allow_state_reconciliation_writes"] = True

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.SYSTEM_ENABLED is True
        assert cfg.DRY_RUN is False
        assert cfg.ALLOW_HARDWARE_WRITES is True
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is True
    finally:
        restore_config_module(snapshot)


def test_shelly_grid_meter_config_preserves_channels(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "shelly",
        "ip": "192.168.1.50",
        "channels": ["A", "C"],
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.GRID_METER_CONFIG == {
            "type": "shelly",
            "ip": "192.168.1.50",
            "channels": ["a", "c"],
        }
    finally:
        restore_config_module(snapshot)


def test_shelly_3em_gen1_grid_meter_config_preserves_channels(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "shelly_3em_gen1",
        "ip": "192.168.1.50",
        "channels": ["A", "C"],
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.GRID_METER_CONFIG == {
            "type": "shelly_3em_gen1",
            "ip": "192.168.1.50",
            "channels": ["a", "c"],
        }
    finally:
        restore_config_module(snapshot)


def test_shelly_grid_meter_config_rejects_channels_string(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "shelly",
        "ip": "192.168.1.50",
        "channels": "c",
    }

    try:
        with pytest.raises(ValueError, match="grid_meter.channels must be a list"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_shelly_grid_meter_config_rejects_empty_channel_entry(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "shelly",
        "ip": "192.168.1.50",
        "channels": ["c", ""],
    }

    try:
        with pytest.raises(
            ValueError,
            match="grid_meter.channels must not contain empty values",
        ):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_tasmota_grid_meter_config_preserves_url_ip_and_power_path(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "tasmota_http",
        "url": "http://192.168.1.70/cm?cmnd=Status%2010",
        "ip": "192.168.1.71",
        "power_path": "StatusSNS.SM.16_7_0",
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.GRID_METER_CONFIG == {
            "type": "tasmota_http",
            "url": "http://192.168.1.70/cm?cmnd=Status%2010",
            "ip": "192.168.1.71",
            "power_path": "StatusSNS.SM.16_7_0",
        }
    finally:
        restore_config_module(snapshot)


def test_mqtt_grid_meter_config_preserves_and_normalizes_fields(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "MQTT",
        "host": "mqtt.local",
        "port": "1883",
        "username": "user",
        "password": "secret",
        "topic": "Zendure/sensor/SN/totalPower",
        "payload_format": "Number",
        "max_age_seconds": "15",
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.GRID_METER_CONFIG == {
            "type": "mqtt",
            "mqtt": {
                "host": "mqtt.local",
                "port": 1883,
                "username": "user",
                "password": "secret",
                "topic": "Zendure/sensor/SN/totalPower",
                "payload_format": "number",
                "max_age_seconds": 15,
                "tls": False,
                "tls_insecure": False,
            },
        }
    finally:
        restore_config_module(snapshot)


def test_zendure_smartmeter_d0_grid_meter_config_uses_mqtt_backend(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "host": "mqtt.local",
            "port": "1883",
            "username": "user",
            "password": "secret",
            "topic": "Zendure/sensor/SN/totalPower",
            "payload_format": "Number",
            "max_age_seconds": "10",
        },
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.GRID_METER_CONFIG == {
            "type": "zendure_smartmeter_d0",
            "mqtt": {
                "host": "mqtt.local",
                "port": 1883,
                "username": "user",
                "password": "secret",
                "topic": "Zendure/sensor/SN/totalPower",
                "payload_format": "number",
                "max_age_seconds": 10,
                "tls": False,
                "tls_insecure": False,
            },
        }
    finally:
        restore_config_module(snapshot)


def test_d0_grid_meter_resolves_broker_ref_connection(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "broker_ref": "local_mqtt",
            "topic": "Zendure/sensor/SN/totalPower",
            "payload_format": "number",
            "max_age_seconds": 15,
        },
    }
    values["zendure_mqtt"] = {
        "enabled": True,
        "brokers": {
            "local_mqtt": {
                "enabled": True,
                "source": "local_mqtt",
                "host": "10.0.0.9",
                "port": 8883,
                "tls": True,
                "username": "user",
                "password": "secret",
            }
        },
    }

    try:
        initialize_config_from_dict(tmp_path, values)
        mqtt = cfg.GRID_METER_CONFIG["mqtt"]
        # The broker profile owns the connection; the grid-meter block owns topic.
        assert mqtt["host"] == "10.0.0.9"
        assert mqtt["port"] == 8883
        assert mqtt["tls"] is True
        assert mqtt["username"] == "user"
        assert mqtt["password"] == "secret"
        assert mqtt["topic"] == "Zendure/sensor/SN/totalPower"
        # The broker password is never persisted back into the grid_meter block
        # on disk (only merged into runtime settings).
        assert "password" not in cfg.CONFIG["grid_meter"]["mqtt"]
    finally:
        restore_config_module(snapshot)


def test_d0_grid_meter_broker_ref_ignores_legacy_top_level_enabled(tmp_path):
    # The telemetry feature is always on: a legacy ``zendure_mqtt.enabled:
    # false`` must not block resolving an otherwise enabled broker profile.
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "broker_ref": "local_mqtt",
            "topic": "Zendure/sensor/SN/totalPower",
        },
    }
    values["zendure_mqtt"] = {
        "enabled": False,
        "brokers": {
            "local_mqtt": {
                "enabled": True,
                "source": "local_mqtt",
                "host": "10.0.0.9",
                "port": 1883,
            }
        },
    }

    try:
        initialize_config_from_dict(tmp_path, values)
        mqtt = cfg.GRID_METER_CONFIG["mqtt"]
        assert mqtt["host"] == "10.0.0.9"
        assert mqtt["port"] == 1883
    finally:
        restore_config_module(snapshot)


def test_d0_grid_meter_unknown_broker_ref_is_rejected(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "broker_ref": "does_not_exist",
            "topic": "Zendure/sensor/SN/totalPower",
        },
    }
    values["zendure_mqtt"] = {"enabled": True, "brokers": {}}

    try:
        with pytest.raises(ValueError, match="not a configured"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_d0_grid_meter_disabled_broker_ref_is_rejected(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "broker_ref": "local_mqtt",
            "topic": "Zendure/sensor/SN/totalPower",
        },
    }
    values["zendure_mqtt"] = {
        "enabled": True,
        "brokers": {
            "local_mqtt": {
                "enabled": False,
                "source": "local_mqtt",
                "host": "10.0.0.9",
                "port": 1883,
            }
        },
    }

    try:
        with pytest.raises(ValueError, match="disabled"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_d0_grid_meter_broker_ref_with_inline_host_conflicts(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "broker_ref": "local_mqtt",
            "host": "10.0.0.1",
            "topic": "Zendure/sensor/SN/totalPower",
        },
    }
    values["zendure_mqtt"] = {
        "enabled": True,
        "brokers": {
            "local_mqtt": {
                "enabled": True,
                "source": "local_mqtt",
                "host": "10.0.0.9",
                "port": 1883,
            }
        },
    }

    try:
        with pytest.raises(ValueError, match="inlines connection"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_zendure_smartmeter_d0_grid_meter_rejects_incomplete_mqtt_config(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {"host": "mqtt.local"},
    }

    try:
        with pytest.raises(ValueError, match="grid_meter.mqtt.topic"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_zendure_smartmeter_d0_grid_meter_rejects_json_payload(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "host": "mqtt.local",
            "topic": "Zendure/sensor/SN/totalPower",
            "payload_format": "json",
            "value_path": "power.total",
        },
    }

    try:
        with pytest.raises(ValueError, match="payload_format number"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_mqtt_grid_meter_config_requires_host_and_topic(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "mqtt",
        "host": "",
        "topic": "",
    }

    try:
        with pytest.raises(ValueError, match="grid_meter.mqtt.host"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_mqtt_grid_meter_config_rejects_unknown_payload_format(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["grid_meter"] = {
        "type": "mqtt",
        "host": "mqtt.local",
        "topic": "meter/grid",
        "payload_format": "xml",
    }

    try:
        with pytest.raises(ValueError, match="payload_format"):
            initialize_config_from_dict(tmp_path, values)
    finally:
        restore_config_module(snapshot)


def test_safe_session_timeout_parsing():
    # explicit positive value preserved
    assert cfg.safe_session_timeout(900, 1800) == 900
    assert cfg.safe_session_timeout("600", 1800) == 600
    # 0 is a deliberate "disabled / infinite" opt-in and is preserved
    assert cfg.safe_session_timeout(0, 1800) == 0
    # negative typo must fall back to the secure default, never silently disable
    assert cfg.safe_session_timeout(-5, 1800) == 1800
    # invalid / missing values fall back to the default
    assert cfg.safe_session_timeout("nope", 1800) == 1800
    assert cfg.safe_session_timeout(None, 43200) == 43200
    # an infinite or not-a-number value falls back too, instead of raising
    for value in ("inf", "-inf", "Infinity", "nan", float("inf"), float("nan"), 1e999):
        assert cfg.safe_session_timeout(value, 1800) == 1800, value


def test_dashboard_config_missing_keys_fall_back_to_defaults(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["dashboard"] = {
        "enabled": True,
        "host": "127.0.0.1",
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DASHBOARD_CONFIG["host"] == "127.0.0.1"
        assert cfg.DASHBOARD_CONFIG["session_idle_timeout_seconds"] == 1800
        assert cfg.DASHBOARD_CONFIG["session_absolute_max_seconds"] == 43200
        assert cfg.DIAGNOSTICS_CONFIG["log_buffer_lines"] == 5000
        assert cfg.DIAGNOSTICS_CONFIG["log_redaction"] is False
        assert cfg.LOG_LEVEL == "info"
    finally:
        restore_config_module(snapshot)


def test_dashboard_session_timeout_zero_is_accepted(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["dashboard"] = {
        "session_idle_timeout_seconds": 0,
        "session_absolute_max_seconds": 0,
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DASHBOARD_CONFIG["session_idle_timeout_seconds"] == 0
        assert cfg.DASHBOARD_CONFIG["session_absolute_max_seconds"] == 0
    finally:
        restore_config_module(snapshot)


def test_dashboard_infinite_session_timeout_falls_back_and_loads(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["dashboard"] = {
        "session_idle_timeout_seconds": "inf",
        "session_absolute_max_seconds": float("inf"),
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DASHBOARD_CONFIG["session_idle_timeout_seconds"] == 1800
        assert cfg.DASHBOARD_CONFIG["session_absolute_max_seconds"] == 43200
    finally:
        restore_config_module(snapshot)


def test_dashboard_negative_session_timeout_falls_back_to_defaults(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["dashboard"] = {
        "session_idle_timeout_seconds": -1,
        "session_absolute_max_seconds": -20,
    }

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.DASHBOARD_CONFIG["session_idle_timeout_seconds"] == 1800
        assert cfg.DASHBOARD_CONFIG["session_absolute_max_seconds"] == 43200
    finally:
        restore_config_module(snapshot)


@pytest.mark.parametrize("enabled", [False, "false", 0])
def test_a_device_switched_off_in_the_config_keeps_no_placeholder_and_forces_no_safe_mode(enabled):
    """The template's second device left in place but switched off is never read, so it holds nothing back."""

    config = {
        "system": {"enabled": True, "dry_run": False, "allow_hardware_writes": True},
        "devices": [
            {"name": "WR1", "ip": "192.0.2.21", "sn": "SN1"},
            {"name": "WR2", "ip": None, "sn": "YOUR_SN", "enabled": enabled},
        ],
        "grid_meter": {"type": "shelly", "ip": "192.0.2.10"},
    }

    assert cfg.template_placeholder_paths(config) == []
    assert cfg.apply_template_placeholder_safety(config) is config

    config["devices"][1]["enabled"] = True
    assert cfg.template_placeholder_paths(config) == ["devices[1].ip", "devices[1].sn"]
    assert cfg.apply_template_placeholder_safety(config)["system"]["dry_run"] is True


def test_the_log_settings_an_older_config_keeps_in_system_and_dashboard_run_from_diagnostics(tmp_path):
    snapshot = snapshot_config_module()
    values = base_minimal_config()
    values["system"] = {**values.get("system", {}), "log_level": "WARNING"}
    values["dashboard"] = {"enabled": True, "log_buffer_lines": 300, "log_redaction": "yes"}

    try:
        initialize_config_from_dict(tmp_path, values)

        assert cfg.LOG_LEVEL == "warning"
        assert cfg.DIAGNOSTICS_CONFIG["log_buffer_lines"] == 300
        assert cfg.DIAGNOSTICS_CONFIG["log_redaction"] is True
        assert not {"log_buffer_lines", "log_redaction"} & set(cfg.DASHBOARD_CONFIG)
    finally:
        restore_config_module(snapshot)


def test_the_log_settings_move_into_diagnostics_and_one_diagnostics_names_stays():
    from ems.diagnostics_section import rewrite_diagnostics_keys

    config = {
        "system": {"log_level": "debug", "dry_run": False},
        "dashboard": {"log_buffer_lines": 300, "log_redaction": True, "port": 8080},
        "diagnostics": {"log_redaction": False},
    }

    rewritten, changes = rewrite_diagnostics_keys(config)

    assert rewritten["system"] == {"dry_run": False}
    assert rewritten["dashboard"] == {"port": 8080}
    assert rewritten["diagnostics"] == {"log_redaction": False, "log_level": "debug", "log_buffer_lines": 300}
    assert changes == [
        'system.log_level -> diagnostics.log_level ("debug")',
        "dashboard.log_buffer_lines -> diagnostics.log_buffer_lines (300)",
        "dashboard.log_redaction removed; diagnostics.log_redaction kept",
    ]
    assert config["system"]["log_level"] == "debug"
    assert rewrite_diagnostics_keys({"system": {"dry_run": False}}) == ({"system": {"dry_run": False}}, [])


def test_the_config_upgrade_moves_the_log_settings_and_offers_none_of_them_as_new():
    plan = cfg.build_config_upgrade_plan({"system": {"log_level": "debug"}, "dashboard": {"log_redaction": True}}, None)

    assert plan["upgraded_config"]["diagnostics"]["log_level"] == "debug"
    assert plan["upgraded_config"]["diagnostics"]["log_redaction"] is True
    assert "log_level" not in plan["upgraded_config"]["system"]
    added = [item["path"] for item in plan["add"]]
    assert "diagnostics.log_level" not in added and "diagnostics.log_redaction" not in added
    assert "diagnostics.log_buffer_lines" in added
    assert [item["value"] for item in plan["migrate"] if item["path"] == "diagnostics"] == [
        'system.log_level -> diagnostics.log_level ("debug")',
        "dashboard.log_redaction -> diagnostics.log_redaction (true)",
    ]


def test_emsctl_get_names_a_log_setting_an_older_config_still_holds_and_where():
    from ems import settings_cli

    config = {"system": {"log_level": "debug"}, "dashboard": {"log_redaction": True}, "diagnostics": {"log_redaction": False}}

    level = settings_cli.describe("diagnostics.log_level", {}, config)
    redaction = settings_cli.describe("diagnostics.log_redaction", {}, config)
    buffer = settings_cli.describe("diagnostics.log_buffer_lines", {}, config)

    assert (level["value"], level["held_under"]) == ("debug", "system.log_level")
    assert redaction["value"] is False and "held_under" not in redaction
    assert buffer["shown"] == "(not set)" and "held_under" not in buffer


@pytest.mark.parametrize(
    ("extra", "level", "buffer", "redaction"),
    [
        ({}, "info", 5000, False),
        ({"diagnostics": None}, "info", 5000, False),
        ({"diagnostics": "verbose"}, "info", 5000, False),
        ({"diagnostics": {}}, "info", 5000, False),
        ({"diagnostics": {"log_level": 5, "log_buffer_lines": "many", "log_redaction": "maybe", "frost_recorder": "x", "frost_recorder_location": 3}}, "info", 5000, False),
        ({"diagnostics": {"log_level": "verbose"}}, "info", 5000, False),
        ({"diagnostics": {"log_level": " Warning "}}, "warning", 5000, False),
        ({"system": {"log_level": "DEBUG"}, "dashboard": {"log_buffer_lines": 300, "log_redaction": "on"}}, "debug", 300, True),
    ],
    ids=["no_section", "null", "text", "empty", "wrong_types", "unknown_level", "spelled_level", "older_keys"],
)
def test_a_hand_kept_config_starts_with_the_diagnostics_defaults_for_whatever_it_lacks(tmp_path, extra, level, buffer, redaction):
    from ems import frost_recorder

    snapshot = snapshot_config_module()
    values = {**base_minimal_config(), **extra}

    try:
        initialize_config_from_dict(tmp_path, values)

        assert (cfg.LOG_LEVEL, cfg.DIAGNOSTICS_CONFIG["log_buffer_lines"], cfg.DIAGNOSTICS_CONFIG["log_redaction"]) == (level, buffer, redaction)
        placed = cfg.frost_placement(None)
        assert placed.enabled is True and placed.private is True
        assert placed.path == frost_recorder.ram_dir(cfg.runtime_state_path()) / "frost-trace.jsonl"
    finally:
        restore_config_module(snapshot)


@pytest.mark.parametrize(
    ("section", "enabled"),
    [(None, True), ("x", True), ("NULL", True), ({"frost_recorder": "no", "frost_recorder_location": 7}, False)],
    ids=["missing", "text", "null", "spelled"],
)
def test_a_hand_kept_runtime_state_runs_the_recorder_on_and_in_ram_for_whatever_it_lacks(tmp_path, section, enabled):
    from ems import runtime_state

    snapshot = snapshot_config_module()
    try:
        initialize_config_from_dict(tmp_path, base_minimal_config())
        data = {"system": {"enabled": True}}
        if section is not None:
            data["diagnostics"] = None if section == "NULL" else section
        path = tmp_path / "runtime-state.json"
        path.write_text(json.dumps(data))
        state = runtime_state.RuntimeState(str(path), runtime_state.build_runtime_defaults([]))
        state.load_if_changed(force=True)

        placed = cfg.frost_placement(state)

        assert placed.enabled is enabled
        assert placed.private is True and placed.path.parent.name.startswith("ems-solarflow-")
    finally:
        restore_config_module(snapshot)


def test_a_started_ems_keeps_the_frost_place_an_earlier_build_left_in_the_runtime_state_until_storage_names_one(tmp_path):
    from ems import frost_recorder, runtime_state

    snapshot = snapshot_config_module()
    try:
        initialize_config_from_dict(tmp_path, base_minimal_config())
        path = tmp_path / "runtime-state.json"
        path.write_text(json.dumps({"diagnostics": {"frost_recorder": True, "frost_recorder_location": "disk"}}))
        state = runtime_state.RuntimeState(str(path), runtime_state.build_runtime_defaults([]))
        state.load_if_changed(force=True)

        assert cfg.frost_trace_location(state) == "disk"
        assert cfg.frost_placement(state).path == Path(cfg.runtime_state_path()).parent / "diagnostics" / "frost-trace.jsonl"

        initialize_config_from_dict(tmp_path, {**base_minimal_config(), "storage": {"frost_trace_location": "ram"}})
        assert cfg.frost_trace_location(state) == "ram"
        assert cfg.frost_placement(state).path == frost_recorder.ram_dir(cfg.runtime_state_path()) / "frost-trace.jsonl"
    finally:
        restore_config_module(snapshot)

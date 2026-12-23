# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from pathlib import Path
import subprocess
import sys

import pytest

from ems.config import (
    BATTERY_CARE_DEFAULTS,
    BATTERY_FULL_CHARGE_ASSIST_DEFAULTS,
    WINTER_DEFAULTS,
)
from ems.config_catalog import (
    GRID_METER_KNOWN_MQTT_KEYS,
    GRID_METER_KNOWN_TOP_KEYS,
    STEPPER_BAR_RANGES,
    STEPPER_WITHOUT_BAR,
    build_default_template,
    get_config_catalog,
    get_config_feature_field_index,
    get_config_feature_sections,
    grid_meter_variant_field_spec,
    render_default_template,
)

pytestmark = [
    pytest.mark.config,
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "config" / "config.template.json"
GENERATOR = ROOT / "tools" / "build_config_template.py"


def _template_paths(value, path=""):
    if isinstance(value, dict):
        result = set()
        for key, child in value.items():
            if key.startswith("_comment"):
                continue
            child_path = f"{path}.{key}" if path else key
            result.update(_template_paths(child, child_path))
        return result
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return _template_paths(value[0], f"{path}[]")
    return {path}


def test_committed_template_matches_catalog_output():
    assert TEMPLATE.read_text(encoding="utf-8") == render_default_template()


def test_generator_check_passes_on_committed_tree():
    result = subprocess.run(
        [sys.executable, str(GENERATOR), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_catalog_covers_every_non_comment_template_path():
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    assert _template_paths(template) <= set(get_config_feature_field_index())


def test_catalog_contains_all_supported_grid_meter_variants():
    variants = get_config_catalog()["grid_meter_variants"]
    assert set(variants) == {
        "shelly",
        "shelly_3em_gen1",
        "ecotracker",
        "homewizard_p1",
        "powerfox_poweropti",
        "dsmr_p1_tcp",
        "zendure_grid_meter_http",
        "zendure_smartmeter_3ct_http",
        "zendure_smartmeter_d0_http",
        "tasmota_http",
        "e3dc_modbus",
        "sunspec_modbus",
        "huawei_sun2000_modbus",
        "sungrow_sh_modbus",
        "carlo_gavazzi_em24_modbus",
        "victron_gx_modbus",
        "smart_me_modbus",
        "iammeter_wem3080t_modbus",
        "wibeee_modbus",
        "tibber_pulse_bridge",
        "zendure_smartmeter_d0",
        "mqtt",
    }
    assert variants["zendure_grid_meter_http"]["fields"] == ("grid_meter.ip",)
    assert variants["zendure_smartmeter_3ct_http"]["fields"] == ("grid_meter.ip",)
    assert variants["zendure_smartmeter_d0_http"]["fields"] == ("grid_meter.ip",)


def test_catalog_splits_zendure_d0_by_transport():
    # The D0 model is reachable two ways. Both entries share the same hardware
    # model but differ by connection type, and neither leaks into the other's
    # config surface: the HTTP entry is IP-only, the MQTT entry is broker-only.
    variants = get_config_catalog()["grid_meter_variants"]

    d0_http = variants["zendure_smartmeter_d0_http"]
    d0_mqtt = variants["zendure_smartmeter_d0"]

    # User-facing labels name the model and distinguish the connection path.
    assert "D0" in d0_http["label"]
    assert "Local API" in d0_http["label"]
    assert "D0" in d0_mqtt["label"]
    # The HTTP D0 must never be presented or aliased as a 3CT.
    assert "3CT" not in d0_http["label"]

    # HTTP D0 needs an IP/host; MQTT D0 needs the broker/topic fields.
    assert d0_http["fields"] == ("grid_meter.ip",)
    assert any(field.startswith("grid_meter.mqtt.") for field in d0_mqtt["fields"])
    assert not any(field == "grid_meter.ip" for field in d0_mqtt["fields"])

    # The 3CT HTTP meter keeps its distinct local-API identity.
    assert "3CT" in variants["zendure_smartmeter_3ct_http"]["label"]
    assert "Local API" in variants["zendure_smartmeter_3ct_http"]["label"]


def test_grid_meter_type_sets_are_derived_from_the_catalog():
    # Admin (setup preview + maintenance) must not keep its own hand-maintained
    # grid-meter type lists: both derive from the single catalog source so a new
    # variant becomes selectable/validatable everywhere by editing the catalog.
    from ems.config_catalog import grid_meter_types, http_grid_meter_types
    from admin.config_preview import _GRID_TYPE_CHOICES
    from admin.maintenance_config import _HOST_GRID_METER_TYPES

    assert grid_meter_types() == set(get_config_catalog()["grid_meter_variants"])
    assert _GRID_TYPE_CHOICES == grid_meter_types()
    assert _HOST_GRID_METER_TYPES == http_grid_meter_types()

    http = http_grid_meter_types()
    # Both Zendure local-API meters and the generic HTTP type need an ip/host.
    assert {
        "zendure_smartmeter_3ct_http",
        "zendure_smartmeter_d0_http",
        "zendure_grid_meter_http",
    } <= http
    # MQTT meters carry no HTTP endpoint.
    assert not (http & {"zendure_smartmeter_d0", "mqtt"})


@pytest.mark.parametrize("grid_type", sorted(get_config_catalog()["grid_meter_variants"]))
def test_every_grid_meter_variant_has_a_model_name_and_a_setup_assistant_entry(grid_type):
    from ems.config import grid_meter_model_transport
    from ems.config_init import SUPPORTED_GRID_METER_TYPES

    assert grid_meter_model_transport(grid_type) != (None, None)
    assert grid_type in SUPPORTED_GRID_METER_TYPES


def test_every_setup_assistant_meter_type_is_a_catalogue_variant():
    from ems.config_init import SUPPORTED_GRID_METER_TYPES

    assert set(SUPPORTED_GRID_METER_TYPES) <= set(get_config_catalog()["grid_meter_variants"])


def test_grid_meter_variant_field_spec_zendure_d0_http():
    # The HTTP D0 shares the flat http ip/port key surface (no mqtt block),
    # exactly like the 3CT and generic Zendure local-HTTP meters.
    d0_http = grid_meter_variant_field_spec("zendure_smartmeter_d0_http")
    assert d0_http["keys"] == frozenset({"type", "ip", "port"})
    assert d0_http["mqtt_keys"] == frozenset()
    assert grid_meter_variant_field_spec("zendure_smartmeter_3ct_http")["keys"] == (
        d0_http["keys"]
    )


def test_grid_meter_variant_field_spec_matches_v070_catalog():
    # HTTP variants carry the shared ip/port plus their own fields.
    assert grid_meter_variant_field_spec("zendure_smartmeter_3ct_http")["keys"] == (
        frozenset({"type", "ip", "port"})
    )
    assert grid_meter_variant_field_spec("tasmota_http")["keys"] == frozenset(
        {"type", "ip", "port", "url", "power_path", "export_path"}
    )
    assert grid_meter_variant_field_spec("shelly")["keys"] == frozenset(
        {"type", "ip", "port", "channels"}
    )
    assert grid_meter_variant_field_spec("e3dc_modbus")["keys"] == frozenset(
        {"type", "ip", "port", "unit_id"}
    )
    assert grid_meter_variant_field_spec("homewizard_p1")["keys"] == frozenset(
        {"type", "ip", "port", "serial", "token", "pairing_name"}
    )
    assert grid_meter_variant_field_spec("powerfox_poweropti")["keys"] == frozenset(
        {"type", "ip", "port", "token"}
    )
    assert grid_meter_variant_field_spec("dsmr_p1_tcp")["keys"] == frozenset({"type", "ip", "port"})
    assert grid_meter_variant_field_spec("sunspec_modbus")["keys"] == frozenset({"type", "ip", "port", "unit_id"})
    assert grid_meter_variant_field_spec("tibber_pulse_bridge")["keys"] == frozenset(
        {"type", "ip", "port", "node_id", "credentials_ref"}
    )
    # MQTT variants carry only the mqtt block; D0 excludes value_path.
    d0 = grid_meter_variant_field_spec("zendure_smartmeter_d0")
    assert d0["keys"] == frozenset({"type", "mqtt"})
    assert "value_path" not in d0["mqtt_keys"]
    assert "topic" in d0["mqtt_keys"]
    assert "value_path" in grid_meter_variant_field_spec("mqtt")["mqtt_keys"]
    # Unknown types are not spec'd.
    assert grid_meter_variant_field_spec("does_not_exist") is None
    # The known-key unions only contain real variant fields.
    assert GRID_METER_KNOWN_TOP_KEYS == frozenset(
        {
            "ip",
            "port",
            "channels",
            "url",
            "power_path",
            "export_path",
            "mqtt",
            "unit_id",
            "serial",
            "token",
            "pairing_name",
            "node_id",
            "credentials_ref",
        }
    )
    assert "value_path" in GRID_METER_KNOWN_MQTT_KEYS


def test_catalog_defines_local_api_inverter_connection():
    variants = get_config_catalog()["inverter_connection_variants"]

    assert set(variants) == {"zendure_local_api"}
    assert variants["zendure_local_api"]["default_port"] == 80
    assert variants["zendure_local_api"]["manual_setup"] is True


def test_default_template_order_and_legacy_ha_defaults():
    template = build_default_template()
    assert list(template) == [
        "_comment",
        "_comment_docs",
        "config_schema_version",
        "config_defaults_revision",
        "config_upgrade",
        "system",
        "grid_meter",
        "_comment_devices",
        "devices",
        "zendure_mqtt",
        "winter",
        "battery_care",
        "battery_full_charge_assist",
        "ac_charge_control",
        "energy_savings",
        "dashboard",
        "diagnostics",
        "influxdb",
        "storage",
        "forecast",
        "auto_update",
        "cleanup",
    ]
    assert not (ROOT / "config.template.json").exists()


def test_device_count_is_configurable():
    devices = build_default_template(device_count=3)["devices"]
    assert [device["name"] for device in devices] == ["INV_1", "INV_2", "INV_3"]
    assert [device["ip"] for device in devices] == [
        "198.51.100.100",
        "198.51.100.101",
        "198.51.100.102",
    ]


def test_a_device_count_the_template_range_cannot_address_is_refused():
    assert build_default_template(device_count=155)["devices"][-1]["ip"] == "198.51.100.254"
    with pytest.raises(ValueError):
        build_default_template(device_count=156)


# The core control-tuning knobs are promoted to primary (normal) so operators
# can tune them without opening Advanced settings; the remaining output-control
# smoothing/bypass fields stay expert. All of them keep control_stability risk.
PROMOTED_CONTROL_FIELDS = {
    "system.max_total_power",
    "system.loop_interval",
    "system.deadband",
    "system.output_control.target_deadband_w",
    "system.output_control.ramp_up_w_per_cycle",
    "system.output_control.ramp_down_w_per_cycle",
    "system.output_control.device_ramp_up_w_per_cycle",
    "system.output_control.device_ramp_down_w_per_cycle",
}


def test_control_tuning_is_expert_and_ha_is_deprecated():
    fields = get_config_feature_field_index()
    tuning = {
        path: field
        for path, field in fields.items()
        if path.startswith("system.output_control.")
    }
    assert tuning
    promoted_oc = PROMOTED_CONTROL_FIELDS & set(tuning)
    assert promoted_oc
    # Promoted output-control fields are primary; the rest stay expert.
    assert all(tuning[path]["level"] == "normal" for path in promoted_oc)
    assert all(
        field["level"] == "expert"
        for path, field in tuning.items()
        if path not in PROMOTED_CONTROL_FIELDS
    )
    # Every output-control tuning knob keeps its control-stability risk.
    assert all(field["risk"] == "control_stability" for field in tuning.values())


@pytest.mark.parametrize(
    ("block", "defaults"),
    [
        ("winter", WINTER_DEFAULTS),
        ("battery_care", BATTERY_CARE_DEFAULTS),
        ("battery_full_charge_assist", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS),
    ],
)
def test_template_and_code_defaults_agree_for_every_feature_key(block, defaults):
    fields = get_config_feature_field_index()
    catalogued = {
        key: fields[f"{block}.{key}"]["default"]
        for key in defaults
        if "default" in fields.get(f"{block}.{key}", {})
    }

    assert catalogued
    assert catalogued == {key: defaults[key] for key in catalogued}


def test_the_assist_charges_at_600_w_when_the_config_names_no_power():
    assert BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["ac_charge_power"] == 600


# --- the safety axis the Maintenance console navigates by -------------------
# Admin must not decide which settings are safety-relevant: that is a property
# of the configuration, so the catalog names it and the console reads it.

# "On" means allowed here.
SAFETY_GATE_PATHS = {
    "system.enabled",
    "system.allow_hardware_writes",
    "system.allow_mqtt_local_control_writes",
    "system.allow_mqtt_zendure_control_writes",
    "system.allow_marstek_control_writes",
    "system.allow_anker_control_writes",
    "system.allow_state_reconciliation_writes",
}

# "On" means blocked here — the opposite polarity, so its own group.
SAFETY_HOLD_PATHS = {
    "system.dry_run",
    "system.simulation_mode",
}

ENVELOPE_PATHS = {
    "system.max_total_power",
    "system.max_device_power",
    "system.min_output_limit",
}


def _system_section():
    section = next(
        item
        for item in get_config_feature_sections("maintenance")
        if item["id"] == "system"
    )
    return section


def _group_by_id(section, group_id):
    return next(
        (group for group in section.get("groups", []) if group["id"] == group_id),
        None,
    )


def test_the_write_gates_are_one_named_catalog_group():
    """Every switch that decides whether EMS may write is addressable at once."""

    section = _system_section()
    group = _group_by_id(section, "safety_gates")
    assert group is not None, "system section has no safety_gates group"
    members = {
        field["path"]
        for field in section["fields"]
        if field.get("group") == "safety_gates"
    }
    assert members == SAFETY_GATE_PATHS


def test_the_physical_envelope_is_its_own_named_group():
    section = _system_section()
    group = _group_by_id(section, "limits")
    assert group is not None, "system section has no limits group"
    members = {
        field["path"] for field in section["fields"] if field.get("group") == "limits"
    }
    assert members == ENVELOPE_PATHS


def test_the_switches_that_hold_ems_back_are_their_own_group():
    """Mixed polarity in one list is a comprehension hazard on a safety panel.

    "Allow hardware writes" on means EMS writes; "Dry run" on means it writes
    nothing. Rendered as one list of seven checkboxes, the same gesture means
    opposite things, so the two polarities are two groups.
    """

    section = _system_section()
    group = _group_by_id(section, "safety_holds")
    assert group is not None, "system section has no safety_holds group"
    members = {
        field["path"]
        for field in section["fields"]
        if field.get("group") == "safety_holds"
    }
    assert members == SAFETY_HOLD_PATHS
    assert not (SAFETY_GATE_PATHS & SAFETY_HOLD_PATHS)


def test_the_safety_groups_are_not_hidden_behind_a_disclosure():
    """A gate the owner cannot find is a gate they cannot check."""

    section = _system_section()
    for group_id in ("safety_gates", "safety_holds", "limits"):
        assert _group_by_id(section, group_id)["level"] == "normal"


def test_the_safety_groups_do_not_relevel_the_fields_themselves():
    """Guided Setup partitions on field level; re-levelling here would move it.

    The group is a second, independent axis: system.allow_* must not become
    always-visible for a first-time installer.
    """

    fields = get_config_feature_field_index()
    for path in (SAFETY_GATE_PATHS | SAFETY_HOLD_PATHS) - {
        "system.enabled",
        "system.dry_run",
    }:
        assert fields[path]["level"] == "advanced"
    assert fields["system.enabled"]["level"] == "normal"
    assert fields["system.dry_run"]["level"] == "normal"


def test_no_setting_belongs_to_two_groups_at_once():
    """One owner per field, so a tabbed console can render each exactly once."""

    for section in get_config_feature_sections("maintenance"):
        known = {group["id"] for group in section.get("groups", [])}
        for field in section["fields"]:
            group = field.get("group")
            if group is None:
                continue
            assert group in known, f"{field['path']} names an undeclared group"


def test_diagnose_reads_the_assist_defaults_the_ems_charges_with():
    from ems import diagnostics

    assert diagnostics.BATTERY_FULL_CHARGE_ASSIST_DEFAULTS is BATTERY_FULL_CHARGE_ASSIST_DEFAULTS


def _number_fields(value):
    if isinstance(value, dict):
        if value.get("type") in ("number", "integer") and value.get("path") and not value.get("options"):
            yield value
        for item in value.values():
            yield from _number_fields(item)
    elif isinstance(value, list):
        for item in value:
            yield from _number_fields(item)


def test_every_number_is_decided_a_bar_or_none():
    fields = {field["path"]: field for field in _number_fields(get_config_catalog())}
    bars = set(STEPPER_BAR_RANGES)
    assert sorted(set(fields) - bars - STEPPER_WITHOUT_BAR) == []
    assert sorted((bars | STEPPER_WITHOUT_BAR) - set(fields)) == []
    assert sorted(bars & STEPPER_WITHOUT_BAR) == []


def test_a_bar_lies_within_the_bounds_the_field_enforces():
    for field in _number_fields(get_config_catalog()):
        if field["path"] not in STEPPER_BAR_RANGES:
            assert "scale" not in field, field["path"]
            continue
        low, high = field["scale"]
        assert low < high, field["path"]
        assert field.get("min") is None or low >= field["min"], field["path"]
        assert field.get("max") is None or high <= field["max"], field["path"]
        assert field.get("default") is None or low <= field["default"] <= high, field["path"]


def test_a_count_of_devices_is_a_whole_number():
    fields = {field["path"]: field for field in _number_fields(get_config_catalog())}

    assert fields["ac_charge_control.surplus_export_devices"]["type"] == "integer"

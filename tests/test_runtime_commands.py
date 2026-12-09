# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every runtime-state edit takes one path.

emsctl, the dashboard, the Admin's config->runtime mirror and the scheduler
change operator values only through ``ems.runtime_commands``. emsctl used to
load, merge and save the file on its own: a change saved between its read and
its write was lost, and its switches skipped the validators.
"""

import ast
import json
import threading
import os
import logging
from pathlib import Path

import pytest

import emsctl
from ems import runtime_commands
from ems.runtime_commands import (
    DEVICE_COMMANDS,
    DEVICE_FIELDS,
    SECTION_COMMANDS,
    SYSTEM_COMMANDS,
    RuntimeWriteError,
    apply_device_update,
    build_validation_context,
    command_values,
    run_command,
)
from ems.runtime_state import RuntimeState
from tests._emsctl_test_helpers import write_config

pytestmark = [pytest.mark.contract, pytest.mark.config]

ROOT = Path(__file__).resolve().parents[1]

COMMANDS = [
    ("system", None, "enable", None),
    ("system", None, "disable", None),
    ("system", None, "max-power", "600"),
    ("system", None, "loop-interval", "7"),
    ("system", None, "min-output-limit", "40"),
    ("device", "WR1", "enable", None),
    ("device", "WR1", "disable", None),
    ("device", "WR1", "max-power", "500"),
    ("device", "WR1", "offgrid", "eco"),
    ("device", "WR1", "pv-priority-factor", "1.3"),
    ("device", "WR1", "ac-mode", "input"),
    ("device", "WR1", "ac-mode", "output"),
    ("device", "WR1", "ac-charge", "off"),
    ("device", "WR1", "ac-charge-power", "300"),
    ("device", "WR1", "ac-charge-power", "max"),
    ("winter", None, "enable", None),
    ("winter", None, "disable", None),
    ("ac-charge", None, "enable", None),
    ("ac-charge", None, "disable", None),
]


def _install(tmp_path):
    config_path = tmp_path / "config.json"
    write_config(config_path)
    runtime_path = tmp_path / "runtime-state.json"
    assert _emsctl(tmp_path, "status") == 0
    return json.loads(config_path.read_text()), runtime_path


def _emsctl(tmp_path, *argv):
    return emsctl.main(
        [
            "--config",
            str(tmp_path / "config.json"),
            "--runtime-state",
            str(tmp_path / "runtime-state.json"),
            *argv,
        ]
    )


def _argv(command, device, action, value):
    return [command, *([device] if device else []), action, *([value] if value else [])]


def test_every_runtime_edit_emsctl_offers_is_a_command_of_the_one_path():
    parser = emsctl.build_parser()

    assert tuple(emsctl.SYSTEM_ACTIONS) == tuple(SYSTEM_COMMANDS)
    assert tuple(emsctl.DEVICE_ACTIONS) == tuple(DEVICE_COMMANDS)
    for command in ("winter", "ac-charge"):
        for action in SECTION_COMMANDS:
            assert parser.parse_args([command, action]).action == action
    assert set(emsctl.RUNTIME_COMMAND_SCOPES.values()) == {
        "system",
        "device",
        *(set(runtime_commands.SECTION_FIELDS) - runtime_commands.SUBSECTIONS),
    }


def test_every_command_sets_a_whitelisted_key():
    fields = {
        "system": runtime_commands.SYSTEM_FIELDS,
        "device": runtime_commands.WRITABLE_DEVICE_FIELDS,
    }
    for scope, table in (("system", SYSTEM_COMMANDS), ("device", DEVICE_COMMANDS)):
        for action, command in table.items():
            assert command.key in fields[scope], (scope, action)
    for section, section_fields in runtime_commands.SECTION_FIELDS.items():
        if section in runtime_commands.SUBSECTIONS:
            continue
        for action, command in runtime_commands.SECTION_COMMAND_TABLES.get(section, SECTION_COMMANDS).items():
            assert command.key in section_fields, (section, action)


@pytest.mark.parametrize("command,device,action,value", COMMANDS)
def test_emsctl_and_the_dashboard_save_the_same_values_for_a_command(
    tmp_path, command, device, action, value
):
    config, runtime_path = _install(tmp_path)
    dashboard_path = tmp_path / "dashboard-runtime-state.json"
    dashboard_path.write_bytes(runtime_path.read_bytes())

    assert _emsctl(tmp_path, *_argv(command, device, action, value)) == 0

    scope = emsctl.RUNTIME_COMMAND_SCOPES[command]
    dashboard = RuntimeState(str(dashboard_path), {"devices": {}})
    dashboard.load_if_changed(force=True)
    payload = command_values(scope, action, value)
    context = build_validation_context(config)
    if scope == "system":
        runtime_commands.apply_system_update(dashboard, payload, context, source="dashboard")
    elif scope == "device":
        apply_device_update(dashboard, device, payload, context, source="dashboard")
    else:
        runtime_commands.apply_section_update(dashboard, scope, payload, context, source="dashboard")

    by_emsctl = json.loads(runtime_path.read_text())
    by_dashboard = json.loads(dashboard_path.read_text())
    if action == "ac-mode":
        assert by_emsctl["devices"]["WR1"].pop("runtime_role_reason") == "emsctl"
        assert by_dashboard["devices"]["WR1"].pop("runtime_role_reason") == "dashboard"
    assert by_emsctl == by_dashboard


def test_emsctl_keeps_a_change_saved_between_its_read_and_its_write(tmp_path, monkeypatch):
    """Interleaving: emsctl reads the file, the EMS saves a field, emsctl saves."""

    _, runtime_path = _install(tmp_path)
    limits = emsctl.runtime_limits

    def limits_once_the_ems_has_saved(config):
        ems = RuntimeState(str(runtime_path), {"devices": {}})
        ems.load_if_changed(force=True)
        ems.update_device("WR1", {"max_power": 500})
        return limits(config)

    monkeypatch.setattr(emsctl, "runtime_limits", limits_once_the_ems_has_saved)

    assert _emsctl(tmp_path, "device", "WR1", "pv-priority-factor", "1.3") == 0

    device = json.loads(runtime_path.read_text())["devices"]["WR1"]
    assert device["max_power"] == 500
    assert device["pv_priority_factor"] == 1.3


def test_an_ac_role_left_at_ac_input_is_clearable_once_the_device_is_on_mqtt(tmp_path):
    """``ac_output`` stops nothing, so neither tool refuses it over MQTT;
    refusing it would strand a role set while the device was on the local API."""

    config_path = tmp_path / "config.json"
    write_config(config_path)
    config = json.loads(config_path.read_text())
    config["devices"][0].update(
        {
            "type": "zendure_mqtt",
            "capabilities": {"write_output_limit": True},
            "mqtt": {"broker_ref": "home", "device_id": "D1"},
        }
    )
    config_path.write_text(json.dumps(config))
    assert _emsctl(tmp_path, "status") == 0
    runtime_path = tmp_path / "runtime-state.json"
    stale = json.loads(runtime_path.read_text())
    stale["devices"]["WR1"]["runtime_role"] = "ac_input"
    runtime_path.write_text(json.dumps(stale))
    context = build_validation_context(config)
    dashboard = RuntimeState(str(runtime_path), {"devices": {}})
    dashboard.load_if_changed(force=True)

    apply_device_update(dashboard, "WR1", {"runtime_role": "ac_output"}, context, source="dashboard")
    assert dashboard.snapshot()["devices"]["WR1"]["runtime_role"] == "ac_output"

    with pytest.raises(RuntimeWriteError, match="connected over MQTT"):
        apply_device_update(dashboard, "WR1", {"runtime_role": "ac_input"}, context, source="dashboard")
    assert _emsctl(tmp_path, "device", "WR1", "ac-mode", "output") == 0
    assert json.loads(runtime_path.read_text())["devices"]["WR1"]["runtime_role"] == "ac_output"


@pytest.mark.parametrize("source", ["emsctl", "dashboard", "admin", "schedule"])
def test_the_caller_is_recorded_with_the_ac_role_and_logged(tmp_path, caplog, source):
    config, runtime_path = _install(tmp_path)
    runtime_state = RuntimeState(str(runtime_path), {"devices": {}})
    runtime_state.load_if_changed(force=True)

    with caplog.at_level(logging.INFO):
        run_command(
            runtime_state,
            "device",
            "ac-mode",
            "input",
            device="WR1",
            validation_context=build_validation_context(config),
            source=source,
        )

    assert runtime_state.snapshot()["devices"]["WR1"]["runtime_role_reason"] == source
    logged = [record.getMessage() for record in caplog.records]
    assert any(
        "event=runtime_values_updated" in line
        and f"source={source}" in line
        and "device=WR1" in line
        and "runtime_role=ac_input" in line
        for line in logged
    ), logged


@pytest.mark.parametrize(
    "scope,action,value,message",
    [
        ("system", "enable", "1", "does not take a value"),
        ("system", "max-power", None, "requires a value"),
        ("system", "max-power", " ", "requires a value"),
        ("device", "ac-mode", "sideways", "value must be 'output' or 'input'"),
        ("device", "ac-charge", "maybe", "value must be 'on' or 'off'"),
        ("device", "reboot", None, "unknown device command reboot"),
        ("ha", "enable", None, "unsupported runtime scope ha"),
    ],
)
def test_a_malformed_command_is_refused_before_anything_is_read(scope, action, value, message):
    with pytest.raises(RuntimeWriteError, match=message):
        command_values(scope, action, value)


def test_emsctl_names_the_command_a_refusal_belongs_to(tmp_path, capsys):
    _, runtime_path = _install(tmp_path)
    before = runtime_path.read_bytes()

    assert _emsctl(tmp_path, "device", "WR1", "max-power", "801") != 0

    assert "device WR1 max-power: max_power must be between 0 and 800" in capsys.readouterr().err
    assert runtime_path.read_bytes() == before


def _production_modules():
    yield ROOT / "emsctl.py"
    yield ROOT / "ems-solarflow-api-control.py"
    for package in ("ems", "dashboard", "admin"):
        yield from sorted((ROOT / package).rglob("*.py"))


WRITERS = {
    "update_device": {"ems/runtime_state.py", "ems/runtime_commands.py"},
    "update_configured_device": {"ems/runtime_commands.py"},
    "update_section": {"ems/runtime_state.py", "ems/runtime_commands.py"},
    "set_device": {"ems/runtime_state.py", "ems/simulation.py"},
}


def test_nothing_outside_the_command_path_changes_runtime_values():
    """``simulation.py`` toggles a device in its self-test's own runtime state."""

    found = set()
    for path in _production_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in WRITERS
            ):
                found.add((node.func.attr, path.relative_to(ROOT).as_posix()))

    assert sorted(
        (name, where) for name, where in found if where not in WRITERS[name]
    ) == []


@pytest.mark.parametrize(
    "name",
    ["load_runtime_state", "merge_defaults", "save_atomic", "update_system", "update_device", "set_bool_section"],
)
def test_emsctl_keeps_no_runtime_reader_or_writer_of_its_own(name):
    assert not hasattr(emsctl, name)


@pytest.mark.parametrize("configured", [0, -5, True, "x", None])
def test_a_device_without_an_own_ceiling_is_limited_by_the_installations(configured):
    """The EMS caps such a device at system.max_device_power (device_power_ceiling); the runtime writer takes the same limit."""

    context = build_validation_context({"system": {"max_device_power": 800}, "devices": [{"name": "WR1", "max_power": configured}]})

    assert context["device_max_power"]["WR1"] == 800


def test_the_catalogue_bounds_the_pv_priority_as_the_runtime_writer_does():
    from ems.config_catalog import get_config_feature_field_index

    field = get_config_feature_field_index()["devices[].pv_priority_factor"]

    assert field["max"] == DEVICE_FIELDS["pv_priority_factor"][1][1]


@pytest.mark.parametrize("configured", [0, None])
def test_a_config_without_a_device_ceiling_takes_the_ems_default(configured):
    """emsctl validates against config.json as saved, where an old one may lack system.max_device_power."""

    from ems.config import default_runtime_config

    context = build_validation_context({"devices": [{"name": "WR1", "max_power": configured}]})

    assert context["device_max_power"]["WR1"] == default_runtime_config()["system"]["max_device_power"]


def test_the_admin_form_offers_each_operating_value_the_range_the_writer_accepts():
    """The Admin saves an operating value through the writer; a wider form range, or a fraction the writer refuses, makes the save fail."""

    from ems.config_catalog import _SECTIONS

    fields = {field["path"]: field for section in _SECTIONS for field in section.get("fields", [])}
    paths = sorted(runtime_commands.OPERATION_SETTING_PATHS) + [
        f"devices[].{key}" for key in sorted(runtime_commands.OPERATION_DEVICE_KEYS)
    ]
    checked = 0
    for path in paths:
        scope, key = path.rsplit(".", 1)
        if scope == "system":
            value_type, rule = runtime_commands.SYSTEM_FIELDS[key]
        elif scope == "devices[]":
            value_type, rule = runtime_commands.WRITABLE_DEVICE_FIELDS[key]
        else:
            value_type, rule = runtime_commands.SECTION_FIELDS[scope][key]
        if value_type in ("int", "float") and path in fields:
            assert (fields[path].get("min"), fields[path].get("max")) == rule, path
            assert fields[path]["type"] == {"int": "integer", "float": "number"}[value_type], path
            checked += 1
    assert checked >= 10


@pytest.mark.parametrize(
    "months,accepted",
    [
        ([11, 12, 1], [11, 12, 1]),
        (["11", 12, 12], [11, 12]),
        ("11, 12, 1", [11, 12, 1]),
        ("11 12", [11, 12]),
        ("", None),
        ("winter", None),
        ([], None),
        ([13], None),
        ([0], None),
        ([True], None),
        ([1.5], None),
        (None, None),
    ],
)
def test_the_winter_months_are_a_list_of_months_each_once(months, accepted):
    if accepted is None:
        with pytest.raises(RuntimeWriteError, match="months"):
            runtime_commands.validate_section_values("winter", {"months": months})
    else:
        assert runtime_commands.validate_section_values("winter", {"months": months}) == {"months": accepted}


@pytest.mark.parametrize("source", ["admin", "dashboard", "emsctl", "schedule"])
def test_the_winter_plan_is_written_from_any_source_as_it_has_no_copy_in_the_config(tmp_path, source):
    """The runtime state is the winter plan's only home, so no source is held back."""

    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    runtime_commands.apply_section_update(state, "winter", {"enabled": False}, source=source)
    runtime_commands.apply_section_update(state, "winter", {"months": [11, 12]}, source=source)

    assert state.data["winter"]["months"] == [11, 12]
    assert state.data["winter"]["enabled"] is False


def test_the_writer_accepts_exactly_the_offgrid_modes_the_ems_can_write():
    from ems.config import OFFGRID_SOCKET_MODES

    assert set(runtime_commands.OFFGRID_SOCKET_MODES) == set(OFFGRID_SOCKET_MODES)
    assert runtime_commands.field_specs()["devices"]["offgrid_socket_mode"]["options"] == ["off", "eco", "standard"]


def test_the_limits_carry_each_runtime_field_as_the_writer_checks_it():
    fields = runtime_commands.effective_limits()["fields"]

    assert fields["system"]["loop_interval"] == {"type": "int", "min": 1, "max": 3600, "scale": [1, 30]}
    assert fields["devices"]["pv_priority_factor"] == {"type": "float", "min": 0.01, "max": 100.0, "scale": [0.01, 3]}
    assert fields["devices"]["runtime_role"]["options"] == ["ac_output", "ac_input"]
    assert set(fields["sections"]) == set(runtime_commands.SECTION_FIELDS)


def test_catalogue_runtime_defaults_leave_out_installation_values():
    from ems.config_catalog import get_config_feature_field_index

    index = get_config_feature_field_index()
    expected = {
        "system": (
            "loop_interval",
            "min_output_limit",
            "grid_target_discharge_w",
            "grid_target_charge_w",
            "deadband",
            "pv_charge_balance_strength",
            "pv_charge_balance_deadband_percent",
            "pv_charge_balance_full_bias_percent",
            "soc_reconcile_interval",
        ),
        "devices": ("pv_priority_factor",),
        "system.output_control": tuple(
            key
            for key, (kind, _rule) in runtime_commands.SECTION_FIELDS["system.output_control"].items()
            if kind in ("int", "float")
        ),
        "ac_charge_control": (
            "charge_start_w",
            "charge_hysteresis_w",
            "entry_confirm_cycles",
            "entry_window_cycles",
            "max_charge_entries_per_hour",
            "exit_confirm_cycles",
            "exit_import_w",
            "min_device_charge_w",
            "hold_charge_w",
            "surplus_export_devices",
            "surplus_export_min_headroom_percent",
            "surplus_export_hold_minutes",
        ),
        "battery_care": (
            "summer_full_points",
            "winter_full_points",
            "pv_only_points",
            "min_discharge_w",
            "pv_margin_percent",
            "pv_margin_min_w",
        ),
        "winter": ("summer_min_soc", "winter_min_soc", "ramp_step_percent", "adjust_hour"),
        "battery_full_charge_assist": ("interval_days", "assist_window_days", "assist_start_soc", "ac_charge_power"),
        "forecast": (
            "history_days",
            "level_full_probability",
            "level_unlikely_probability",
            "level_surplus_kwh",
            "surplus_window_w",
        ),
        "forecast.publish": ("interval_seconds",),
    }
    prefixes = {
        "system": "system", "devices": "devices[]", "battery_care": "battery_care", "winter": "winter",
        "battery_full_charge_assist": "battery_full_charge_assist",
        "system.output_control": "system.output_control", "ac_charge_control": "ac_charge_control",
        "forecast": "forecast", "forecast.publish": "forecast.publish",
    }
    assert runtime_commands.catalogue_runtime_defaults() == {
        scope: {key: index[f"{prefixes[scope]}.{key}"]["default"] for key in keys}
        for scope, keys in expected.items()
    }
    for path in ("system.max_total_power", "devices[].max_power"):
        assert index[path]["installation_value"] is True, path
    examples = {path for path, field in index.items() if field.get("example_default")}
    assert examples == {"grid_meter.ip", "devices[].name", "devices[].ip", "devices[].sn"}
    assert all(index[path]["installation_value"] for path in examples)


def test_an_installation_setting_names_the_fallback_the_ems_runs():
    from ems.config import apply_runtime_config_defaults
    from ems.config_catalog import get_config_feature_field_index

    fallback = apply_runtime_config_defaults({})
    named = {
        path: field["default"]
        for path, field in get_config_feature_field_index().items()
        if field.get("installation_value") and not field.get("example_default") and not path.startswith("devices[]")
    }
    assert named
    for path, default in named.items():
        section, key = path.split(".", 1)
        assert fallback[section][key] == default, path


def test_catalogue_runtime_defaults_travel_with_the_limits_and_cannot_be_changed_through_them():
    limits = runtime_commands.attach_limits({"system": {}}, None)["_limits"]
    assert limits["catalogue_defaults"] == runtime_commands.catalogue_runtime_defaults()
    limits["catalogue_defaults"]["system"]["min_output_limit"] = 0
    assert runtime_commands.catalogue_runtime_defaults()["system"]["min_output_limit"] == 10


def test_the_validation_context_follows_a_config_saved_while_the_ems_runs(tmp_path):
    """The Admin console applies system.max_total_power live; a context built once kept the old limit."""

    import json

    from ems.runtime_commands import LiveValidationContext

    path = tmp_path / "config.json"
    config = {"system": {"max_total_power": 800}, "devices": [{"name": "WR1", "max_power": 600}]}
    path.write_text(json.dumps(config), encoding="utf-8")
    live = LiveValidationContext(str(path), config)

    assert live()["system_max_total_power"] == 800
    path.write_text(json.dumps({**config, "system": {"max_total_power": 1600}}), encoding="utf-8")
    assert live()["system_max_total_power"] == 1600
    assert live()["device_max_power"]["WR1"] == 600

    path.write_text("{ not json", encoding="utf-8")
    assert live()["system_max_total_power"] == 1600
    path.unlink()
    assert live()["system_max_total_power"] == 1600


def test_the_dashboard_asks_a_live_validation_context_for_its_current_limits():
    from dashboard.server import DashboardHTTPServer

    server = DashboardHTTPServer.__new__(DashboardHTTPServer)
    answers = iter([{"system_max_total_power": 800}, {"system_max_total_power": 1600}])
    server.runtime_validation = lambda: next(answers)

    assert server.runtime_validation["system_max_total_power"] == 800
    assert server.runtime_validation["system_max_total_power"] == 1600
    server.runtime_validation = {"system_max_total_power": 900}
    assert server.runtime_validation == {"system_max_total_power": 900}


def _live_context(tmp_path, config):
    import json

    from ems.runtime_commands import LiveValidationContext

    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path, LiveValidationContext(str(path), config)


def test_a_saved_transport_switch_does_not_let_an_mqtt_device_take_an_ac_role_before_the_restart(tmp_path):
    """Over MQTT the EMS cannot switch acMode; the device stays on MQTT until the EMS restarts."""

    import json

    mqtt = {"name": "WR1", "type": "zendure_mqtt", "max_power": 800, "mqtt": {"device_id": "abc"}}
    config = {"system": {"max_total_power": 800}, "devices": [mqtt]}
    path, live = _live_context(tmp_path, config)
    assert live()["ac_role_unsupported"] == ["WR1"]

    switched = {"name": "WR1", "ip": "192.0.2.10", "sn": "SN", "max_power": 800}
    path.write_text(json.dumps({**config, "system": {"max_total_power": 900}, "devices": [switched]}), encoding="utf-8")

    assert live()["system_max_total_power"] == 900
    assert live()["ac_role_unsupported"] == ["WR1"]
    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.validate_device_values("WR1", {"runtime_role": "ac_input"}, live())


def test_only_the_limits_the_admin_applies_live_follow_the_file(tmp_path):
    import json

    config = {
        "system": {"max_total_power": 800, "max_device_power": 600},
        "devices": [{"name": "WR1", "max_power": 700}, {"name": "WR2"}],
    }
    path, live = _live_context(tmp_path, config)
    changed = {
        "system": {"max_total_power": 1600, "max_device_power": 1200},
        "devices": [{"name": "WR1", "max_power": 750}, {"name": "WR2"}, {"name": "WR3", "max_power": 500}],
    }
    path.write_text(json.dumps(changed), encoding="utf-8")

    context = live()
    assert context["system_max_total_power"] == 1600
    assert context["min_output_limit_max"] == 1600
    assert context["device_max_power"] == {"WR1": 750, "WR2": 1200}
    assert context["fallback_device_max_power"] == 600


def test_the_live_limits_are_the_ones_the_admin_applies_without_a_restart():
    """Paired with the Admin's applies_live and live_device_paths: a limit that follows the file must apply live there."""

    from admin.config_runtime_overlap import applies_live, live_device_paths

    devices = [{"name": "WR1", "ip": "192.0.2.10", "sn": "S1", "max_power": 700}, {"name": "WR2", "ip": "192.0.2.11", "sn": "S2"}]
    before = {"system": {"max_total_power": 800, "max_device_power": 600}, "devices": devices}
    after = {**before, "system": {"max_total_power": 800, "max_device_power": 1200}}
    runtime = {"WR1": {"identity": "S1"}, "WR2": {"identity": "S2"}}

    assert applies_live("system.max_total_power")
    assert applies_live("devices[0].max_power", before)
    assert "devices[1].max_power" in live_device_paths(before, after, runtime)
    assert "devices[0].max_power" not in live_device_paths(before, after, runtime)


def test_the_ems_hands_the_live_context_itself_to_every_reader():
    """A snapshot taken at start, ``LiveValidationContext(...)()``, would freeze the limits again."""

    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    built = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "runtime_validation" for target in node.targets)
    ]
    assert len(built) == 1
    assert isinstance(built[0].value, ast.Call) and getattr(built[0].value.func, "id", "") == "LiveValidationContext"
    called = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "runtime_validation"
    ]
    assert called == []
    handed = [
        keyword.arg for node in ast.walk(tree) if isinstance(node, ast.Call)
        for keyword in node.keywords
        if isinstance(keyword.value, ast.Name) and keyword.value.id == "runtime_validation"
    ]
    assert sorted(handed) == ["power_limits", "runtime_validation", "validation_context", "validation_context"]


def test_every_runtime_number_carries_its_decided_bar():
    from ems.config_catalog import STEPPER_BAR_RANGES, STEPPER_WITHOUT_BAR

    bars = {**STEPPER_BAR_RANGES, **runtime_commands.RUNTIME_BAR_RANGES}
    specs = runtime_commands.field_specs()
    numbers = [(f"system.{key}", spec) for key, spec in specs["system"].items()]
    numbers += [(f"devices[].{key}", spec) for key, spec in specs["devices"].items()]
    numbers += [(f"{section}.{key}", spec) for section, fields in specs["sections"].items() for key, spec in fields.items()]
    numbers = [(path, spec) for path, spec in numbers if spec["type"] in ("int", "float", "int_or_max")]
    assert "devices[].ac_charge_power_w" in dict(numbers)
    for path, spec in numbers:
        assert path in bars or path in STEPPER_WITHOUT_BAR, path
        assert spec.get("scale") == (list(bars[path]) if path in bars else None), path


def test_a_runtime_only_bar_names_a_runtime_number_no_catalogue_field_describes():
    from ems.config_catalog import STEPPER_BAR_RANGES, STEPPER_WITHOUT_BAR

    rules = {f"devices[].{key}": rule for key, rule in {**runtime_commands.DEVICE_FIELDS, **runtime_commands.DEVICE_AC_FIELDS}.items()}
    rules.update({f"system.{key}": rule for key, rule in runtime_commands.SYSTEM_FIELDS.items()})
    rules.update({f"{section}.{key}": rule for section, fields in runtime_commands.SECTION_FIELDS.items() for key, rule in fields.items()})
    assert runtime_commands.RUNTIME_BAR_RANGES
    for path, (low, high) in runtime_commands.RUNTIME_BAR_RANGES.items():
        assert path not in STEPPER_BAR_RANGES and path not in STEPPER_WITHOUT_BAR, path
        value_type, (minimum, maximum) = rules[path]
        assert value_type in ("int", "float", "int_or_max"), path
        assert minimum <= low < high <= maximum, path


def test_the_forecast_is_switched_on_only_where_influxdb_is_and_off_anywhere(tmp_path):
    """Every writer's validation context says whether InfluxDB is on; one that does not say is refused."""

    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)
    without = runtime_commands.build_validation_context({"influxdb": {"enabled": False}})

    with pytest.raises(runtime_commands.RuntimeWriteError, match="forecast needs influxdb"):
        runtime_commands.apply_section_update(state, "forecast", {"enabled": True}, without, source="dashboard")
    with pytest.raises(runtime_commands.RuntimeWriteError, match="forecast needs influxdb"):
        runtime_commands.apply_section_update(state, "forecast", {"enabled": True}, None, source="dashboard")
    runtime_commands.apply_section_update(state, "forecast", {"enabled": False, "latitude": 52.52}, without, source="dashboard")
    runtime_commands.apply_section_update(
        state, "forecast", {"enabled": True}, runtime_commands.build_validation_context({}), source="admin"
    )

    assert state.data["forecast"]["enabled"] is True
    assert state.data["forecast"]["latitude"] == 52.52


@pytest.mark.parametrize(("key", "value", "held"), [
    ("latitude", "52.52", 52.52),
    ("latitude", None, None),
    ("latitude", "", None),
    ("longitude", -122.4, -122.4),
])
def test_a_coordinate_is_a_number_on_the_globe_or_none(key, value, held):
    assert runtime_commands.validate_section_values("forecast", {key: value}) == {key: held}


@pytest.mark.parametrize(("key", "value"), [("latitude", 91), ("longitude", -180.5), ("latitude", True), ("latitude", "north")])
def test_a_coordinate_off_the_globe_is_refused(key, value):
    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.validate_section_values("forecast", {key: value})


def test_a_broker_name_keeps_its_case_and_an_empty_one_means_none():
    assert runtime_commands.validate_section_values("forecast.publish", {"broker": " Home Broker "}) == {"broker": "Home Broker"}
    assert runtime_commands.validate_section_values("forecast.publish", {"broker": ""}) == {"broker": None}
    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.validate_section_values("forecast.publish", {"broker": 7})


def test_every_required_section_is_one_each_writer_and_the_console_can_tell_on_or_off():
    """SECTION_REQUIRES is read by the runtime service, the Admin's save and the console's switches: walked here."""

    from ems.config_catalog import SECTION_REQUIRES, get_config_feature_sections

    sections = {section["id"]: section for section in get_config_feature_sections()}
    assert SECTION_REQUIRES
    for section, needed in SECTION_REQUIRES.items():
        assert runtime_commands.SECTION_FIELDS[section]["enabled"] == ("bool", None)
        assert sections[section]["requires"] == {"section": needed, "path": sections[needed]["enabled_path"]}
        assert {"section": section, "path": sections[section]["enabled_path"]} in sections[needed]["required_by"]
        assert needed in runtime_commands.build_validation_context({needed: {"enabled": True}})["sections_on"]
        assert needed not in runtime_commands.build_validation_context({needed: {"enabled": False}})["sections_on"]


def test_the_dashboard_tells_whether_influxdb_is_on_from_the_config_as_saved_now(tmp_path):
    """Saved off in the Admin without a restart: the forecast is not switched on under it."""

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"influxdb": {"enabled": True}}), encoding="utf-8")
    context = runtime_commands.LiveValidationContext(str(config_path), json.loads(config_path.read_text(encoding="utf-8")))
    assert "influxdb" in context()["sections_on"]

    config_path.write_text(json.dumps({"influxdb": {"enabled": False}, "system": {}}), encoding="utf-8")
    os.utime(config_path, ns=(1, 1))
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    assert "influxdb" not in context()["sections_on"]
    with pytest.raises(runtime_commands.RuntimeWriteError, match="forecast needs influxdb"):
        runtime_commands.apply_section_update(state, "forecast", {"enabled": True}, context(), source="dashboard")


@pytest.mark.parametrize(("held", "payload"), [
    ({"level_full_probability": 0.6}, {"level_unlikely_probability": 0.7}),
    ({}, {"level_full_probability": 0.15}),
    ({}, {"level_unlikely_probability": 0.6, "level_full_probability": 0.6}),
])
def test_day_level_chances_that_would_cross_are_refused(tmp_path, held, payload):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)
    if held:
        runtime_commands.apply_section_update(state, "forecast", held, source="admin")

    with pytest.raises(runtime_commands.RuntimeWriteError, match="must stay below"):
        runtime_commands.apply_section_update(state, "forecast", payload, source="dashboard")


def test_the_served_runtime_leaves_out_only_the_place(tmp_path):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)
    runtime_commands.apply_section_update(
        state, "forecast", {"latitude": 52.52, "longitude": 13.4, "place_name": "Berlin, Land Berlin, DE", "history_days": 90}, source="admin"
    )

    served = runtime_commands.runtime_payload(state)

    assert not {"latitude", "longitude", "place_name"} & set(served["forecast"])
    assert served["forecast"]["history_days"] == 90
    assert state.data["forecast"]["latitude"] == 52.52
    assert state.data["forecast"]["place_name"] == "Berlin, Land Berlin, DE"


@pytest.mark.parametrize(("given", "kept"), [(" https://nominatim.example.org/search ", "https://nominatim.example.org/search"), ("", None), (None, None)])
def test_the_postal_code_search_takes_an_http_address_and_an_empty_one_means_openstreetmap_s(tmp_path, given, kept):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    runtime_commands.apply_section_update(state, "forecast", {"nominatim_url": given, "nominatim_enabled": False}, source="admin")

    assert state.data["forecast"]["nominatim_url"] == kept
    assert state.data["forecast"]["nominatim_enabled"] is False


@pytest.mark.parametrize("given", ["nominatim.example.org", "ftp://example.org", 42, "https://" + "a" * 260])
def test_the_postal_code_search_refuses_anything_but_an_http_address(tmp_path, given):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.apply_section_update(state, "forecast", {"nominatim_url": given}, source="admin")


@pytest.mark.parametrize(("given", "kept"), [(" Paris, Île-de-France, FR ", "Paris, Île-de-France, FR"), ("", None), (None, None)])
def test_the_place_s_name_is_kept_trimmed_and_an_empty_one_clears_it(tmp_path, given, kept):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    runtime_commands.apply_section_update(state, "forecast", {"place_name": given}, source="admin")

    assert state.data["forecast"]["place_name"] == kept


@pytest.mark.parametrize(
    ("write", "kept"),
    [
        ({"latitude": 48.9}, None),
        ({"longitude": 2.35}, None),
        ({"latitude": 48.8534, "longitude": 2.3488}, "Paris, Île-de-France, FR"),
        ({"latitude": 50.0, "place_name": "Frankfurt, Hessen, DE"}, "Frankfurt, Hessen, DE"),
        ({"history_days": 90}, "Paris, Île-de-France, FR"),
    ],
)
def test_a_coordinate_that_moves_the_place_clears_its_name_unless_the_write_names_it(tmp_path, write, kept):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)
    runtime_commands.apply_section_update(
        state, "forecast", {"latitude": 48.8534, "longitude": 2.3488, "place_name": "Paris, Île-de-France, FR"}, source="admin"
    )

    runtime_commands.apply_section_update(state, "forecast", write, source="emsctl")

    assert state.data["forecast"]["place_name"] == kept


def test_the_update_log_names_a_private_value_without_showing_it(tmp_path, caplog):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    with caplog.at_level(logging.INFO):
        runtime_commands.apply_section_update(
            state, "forecast", {"latitude": 52.3989, "longitude": 13.0657, "place_name": "Potsdam, Brandenburg, DE", "history_days": 90}, source="admin"
        )

    line = next(record.getMessage() for record in caplog.records if "runtime_values_updated" in record.getMessage())
    assert "history_days=90" in line
    assert "place_name=" in line and "latitude=" in line
    assert "Potsdam" not in line and "52.3989" not in line and "13.0657" not in line


def test_a_place_name_longer_than_a_name_is_refused(tmp_path):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)

    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.apply_section_update(state, "forecast", {"place_name": "x" * 129}, source="admin")


def test_a_day_level_chance_is_checked_against_the_other_as_it_stands(tmp_path):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"devices": {}})
    state.load_if_changed(force=True)
    runtime_commands.apply_section_update(state, "forecast", {"level_full_probability": 0.9}, source="admin")

    runtime_commands.apply_section_update(state, "forecast", {"level_unlikely_probability": 0.7}, source="dashboard")

    assert state.data["forecast"]["level_unlikely_probability"] == 0.7


def test_a_coordinate_is_offered_with_the_globes_bounds():
    forecast = runtime_commands.field_specs()["sections"]["forecast"]

    assert forecast["latitude"] == {"type": "coordinate", "min": -90.0, "max": 90.0}
    assert forecast["longitude"] == {"type": "coordinate", "min": -180.0, "max": 180.0}


def test_a_day_level_chance_is_checked_against_the_other_as_it_stands_on_disk_not_as_a_writer_last_read_it(tmp_path):
    """Interleaving: writer A reads the file, writer B lowers the good day's chance, A raises the poor day's past it."""

    path = str(tmp_path / "runtime-state.json")
    first = RuntimeState(path, {"devices": {}})
    first.load_if_changed(force=True)
    runtime_commands.apply_section_update(first, "forecast", {"level_unlikely_probability": 0.1, "level_full_probability": 0.6}, source="admin")
    second = RuntimeState(path, {"devices": {}})
    second.load_if_changed(force=True)
    runtime_commands.apply_section_update(second, "forecast", {"level_full_probability": 0.15}, source="admin")
    assert first.data["forecast"]["level_full_probability"] == 0.6

    with pytest.raises(runtime_commands.RuntimeWriteError, match="must stay below"):
        runtime_commands.apply_section_update(first, "forecast", {"level_unlikely_probability": 0.3}, source="dashboard")

    stored = json.loads(open(path, encoding="utf-8").read())["forecast"]
    assert (stored["level_unlikely_probability"], stored["level_full_probability"]) == (0.1, 0.15)


def test_a_runtime_state_without_its_own_section_writer_is_checked_under_its_lock_too():
    """The service's fallback for a state object that only offers ``data`` and ``lock``."""

    class Held:
        def __init__(self):
            self.lock = threading.Lock()
            self.data = {"forecast": {"level_full_probability": 0.4}}
            self.saved = 0

        def save_atomic(self):
            self.saved += 1

    state = Held()

    with pytest.raises(runtime_commands.RuntimeWriteError, match="must stay below"):
        runtime_commands.apply_section_update(state, "forecast", {"level_unlikely_probability": 0.5}, source="dashboard")

    assert state.data["forecast"] == {"level_full_probability": 0.4}
    runtime_commands.apply_section_update(state, "forecast", {"level_unlikely_probability": 0.3}, source="dashboard")
    assert state.data["forecast"]["level_unlikely_probability"] == 0.3

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The control tuning is an operating value, run from the next cycle on.

Deadbands, ramps, the load filter, the allocation switches and the AC charging
thresholds live in ``runtime-state.json`` (docs/developer/settings-operation-store.md):
the first live start moves them out of ``config.json``, the Admin console
changes them, and the EMS takes a change in its next cycle. The limits stay
installation.
"""

import logging

import pytest

from ems import config as cfg
from ems import diagnostics
from ems import runtime_commands
from ems.controller import EMSController
from ems.runtime_commands import OPERATION_SETTING_PATHS, OUTPUT_CONTROL_SECTION, RuntimeWriteError
from ems.runtime_state import RuntimeState, build_runtime_defaults, merge_runtime_defaults
from tests.test_write_gates import RuntimeStateStub, ShellyStub, device

pytestmark = [pytest.mark.unit, pytest.mark.config, pytest.mark.power_control]

TUNED_GLOBALS = (
    "DEADBAND",
    "OUTPUT_CONTROL_CONFIG",
    "REDISTRIBUTE_CLAMPED_POWER",
    "PV_KWP_WEIGHTING",
    "PV_CHARGE_BALANCE_ENABLED",
    "PV_CHARGE_BALANCE_DEADBAND_PERCENT",
    "PV_CHARGE_BALANCE_FULL_BIAS_PERCENT",
    "PV_CHARGE_BALANCE_STRENGTH",
    "BATTERY_KWH_WEIGHTING",
    "SOC_RECONCILE_INTERVAL",
    "AC_CHARGE_CONTROL_CONFIG",
)
LIMITS = (
    "ac_charge_control.max_total_charge_power_w",
    "ac_charge_control.surplus_export_limit_w",
    "ac_charge_control.surplus_export_limit_seconds",
)


@pytest.fixture
def started(monkeypatch):
    """The EMS as a start with the shipped defaults leaves it; every tuned global restored afterwards."""

    for name in TUNED_GLOBALS:
        monkeypatch.setattr(cfg, name, getattr(cfg, name))
    monkeypatch.setattr(cfg, "CONFIG", cfg.default_runtime_config())
    cfg.install_control_tuning(cfg.control_tuning(cfg.CONFIG["system"], cfg.CONFIG.get("ac_charge_control")))


def _controller(data):
    runtime_state = RuntimeStateStub()
    runtime_state.data = data
    return EMSController(devices=[device("WR1")], shelly=ShellyStub(0), sleep_enabled=False, runtime_state=runtime_state)


def test_the_tuning_is_operating_and_the_limits_stay_installation():
    assert {
        "system.deadband",
        "system.pv_kwp_weighting",
        "system.soc_reconcile_interval",
        "system.output_control.median_window",
        "system.output_control.ramp_up_w_per_cycle",
        "ac_charge_control.charge_start_w",
        "ac_charge_control.surplus_export_hold_minutes",
    } <= OPERATION_SETTING_PATHS
    assert OPERATION_SETTING_PATHS.isdisjoint(LIMITS)
    assert {f"system.output_control.{key}" for key in cfg.OUTPUT_CONTROL_DEFAULTS} <= OPERATION_SETTING_PATHS


def test_a_change_the_runtime_state_holds_runs_from_the_next_cycle(started):
    data = {
        "system": {"deadband": 7, "output_control": {"ramp_up_w_per_cycle": 120}},
        "ac_charge_control": {"charge_start_w": 220},
    }
    controller = _controller(data)

    controller.run_live_control_tuning()

    assert cfg.DEADBAND == 7
    assert cfg.OUTPUT_CONTROL_CONFIG["ramp_up_w_per_cycle"] == 120
    assert cfg.ac_charge_control_int("charge_start_w") == 220

    data["system"]["output_control"]["ramp_up_w_per_cycle"] = 80
    data["system"]["pv_kwp_weighting"] = False
    data["ac_charge_control"]["entry_confirm_cycles"] = 9
    controller.run_live_control_tuning()

    assert cfg.OUTPUT_CONTROL_CONFIG["ramp_up_w_per_cycle"] == 80
    assert cfg.PV_KWP_WEIGHTING is False
    assert cfg.ac_charge_control_int("entry_confirm_cycles") == 9
    assert cfg.DEADBAND == 7


def test_the_dead_time_after_a_direction_change_runs_from_the_runtime_state(started):
    data = {"system": {"output_control": {}}}
    controller = _controller(data)
    assert controller.direction_change_dead_time_s() == 10

    data["system"]["output_control"]["direction_change_dead_time_seconds"] = 3.5
    controller.run_live_control_tuning()

    assert controller.direction_change_dead_time_s() == 3.5

    data["system"]["output_control"]["direction_change_dead_time_seconds"] = 0
    controller.run_live_control_tuning()

    assert controller.direction_change_dead_time_s() == 0


class _Regulating(Exception):
    pass


def test_run_once_takes_the_change_before_it_regulates(started, monkeypatch):
    data = {"system": {"output_control": {"load_deadband_w": 8}}}
    controller = _controller(data)
    data["system"]["output_control"]["load_deadband_w"] = 33
    seen = []

    def close_cycle(deadband):
        seen.append(deadband)
        raise _Regulating

    monkeypatch.setattr(controller.write_dead_time, "close_cycle", close_cycle)

    with pytest.raises(_Regulating):
        controller.run_once()

    assert seen == [33.0]


def test_a_value_the_runtime_state_does_not_hold_stays_as_the_ems_runs_it(started, monkeypatch):
    monkeypatch.setattr(cfg, "DEADBAND", 13)
    monkeypatch.setattr(cfg, "OUTPUT_CONTROL_CONFIG", {**cfg.OUTPUT_CONTROL_CONFIG, "ramp_up_w_per_cycle": 70})
    controller = _controller({"system": {"output_control": {"median_window": 3}}})

    controller.run_live_control_tuning()

    assert cfg.DEADBAND == 13
    assert cfg.OUTPUT_CONTROL_CONFIG["ramp_up_w_per_cycle"] == 70
    assert cfg.OUTPUT_CONTROL_CONFIG["median_window"] == 3


def test_a_value_held_in_a_form_the_ems_cannot_read_is_not_taken(started):
    controller = _controller({
        "system": {"deadband": "ten", "output_control": {"median_window": "two", "ema_alpha": 0.5}},
        "ac_charge_control": {"charge_hysteresis_w": None},
    })

    controller.run_live_control_tuning()

    assert cfg.DEADBAND == cfg.SYSTEM_DEFAULTS["deadband"]
    assert cfg.OUTPUT_CONTROL_CONFIG["median_window"] == cfg.OUTPUT_CONTROL_DEFAULTS["median_window"]
    assert cfg.OUTPUT_CONTROL_CONFIG["ema_alpha"] == 0.5
    assert cfg.ac_charge_control_int("charge_hysteresis_w") == cfg.AC_CHARGE_CONTROL_DEFAULTS["charge_hysteresis_w"]


def test_the_ac_charging_switch_keeps_its_own_reader(started):
    controller = _controller({"ac_charge_control": {"enabled": False, "charge_start_w": 300}})

    controller.run_live_control_tuning()

    assert cfg.AC_CHARGE_CONTROL_CONFIG["enabled"] is cfg.AC_CHARGE_CONTROL_DEFAULTS["enabled"]
    assert cfg.ac_charge_control_enabled(controller.runtime_state) is False
    assert cfg.ac_charge_control_int("charge_start_w") == 300


def test_the_load_filter_keeps_its_newest_readings_when_its_window_changes(started):
    data = {"system": {"output_control": {"median_window": 4}}}
    controller = _controller(data)
    controller.run_live_control_tuning()
    controller.load_history.extend([1, 2, 3, 4])

    data["system"]["output_control"]["median_window"] = 2
    controller.run_live_control_tuning()

    assert controller.load_history.maxlen == 2
    assert list(controller.load_history) == [3, 4]

    data["system"]["output_control"]["median_window"] = 5
    controller.run_live_control_tuning()

    assert controller.load_history.maxlen == 5
    assert list(controller.load_history) == [3, 4]


def test_an_unchanged_tuning_is_neither_installed_nor_logged_again(started, caplog):
    caplog.set_level(logging.INFO)
    data = {"system": {"output_control": {"median_window": 3}}}
    controller = _controller(data)
    controller.run_live_control_tuning()
    history = controller.load_history
    caplog.clear()

    controller.run_live_control_tuning()

    assert controller.load_history is history
    assert "control_tuning_changed" not in caplog.text


def test_a_change_names_what_it_changed(started, caplog):
    caplog.set_level(logging.INFO)
    data = {"system": {"output_control": {}}}
    controller = _controller(data)
    data["system"]["deadband"] = 9
    data["system"]["output_control"]["ema_alpha"] = 0.4

    controller.run_live_control_tuning()

    assert "event=control_tuning_changed" in caplog.text
    assert "deadband,output_control.ema_alpha" in caplog.text


def test_a_collapsed_charge_band_is_warned_about_once_not_every_cycle(started, caplog):
    caplog.set_level(logging.WARNING)
    data = {"ac_charge_control": {"charge_start_w": 100, "charge_hysteresis_w": 0}}
    controller = _controller(data)

    controller.run_live_control_tuning()
    controller.run_live_control_tuning()

    assert caplog.text.count("ac_charge_band_collapsed") == 1


def test_a_new_runtime_state_starts_with_the_tuning_the_ems_runs(started):
    defaults = build_runtime_defaults([])

    assert defaults["system"]["deadband"] == cfg.DEADBAND
    assert defaults["system"]["output_control"]["median_window"] == cfg.OUTPUT_CONTROL_CONFIG["median_window"]
    assert set(defaults["system"]["output_control"]) == set(runtime_commands.SECTION_FIELDS[OUTPUT_CONTROL_SECTION])
    assert defaults["ac_charge_control"]["charge_start_w"] == cfg.AC_CHARGE_CONTROL_CONFIG["charge_start_w"]
    assert "max_total_charge_power_w" not in defaults["ac_charge_control"]
    assert "surplus_export_limit_w" not in defaults["ac_charge_control"]


def test_a_runtime_state_holding_part_of_the_output_control_keeps_the_rest_from_its_defaults(started):
    merged = merge_runtime_defaults(
        {"system": {"output_control": {"median_window": 6}}},
        build_runtime_defaults([]),
    )

    output_control = merged["system"]["output_control"]
    assert output_control["median_window"] == 6
    assert output_control["ramp_up_w_per_cycle"] == cfg.OUTPUT_CONTROL_CONFIG["ramp_up_w_per_cycle"]


def test_the_writer_writes_a_nested_setting_into_its_place(tmp_path):
    state = RuntimeState(str(tmp_path / "runtime-state.json"), {"system": {"enabled": True}, "devices": {}})
    state.load_if_changed(force=True)

    runtime_commands.apply_section_update(state, OUTPUT_CONTROL_SECTION, {"median_window": 4}, source="admin")

    assert state.data["system"]["output_control"]["median_window"] == 4
    assert state.data["system"]["enabled"] is True
    assert "system.output_control" not in state.data


@pytest.mark.parametrize(
    "section, key, value",
    [
        (OUTPUT_CONTROL_SECTION, "median_window", 0),
        (OUTPUT_CONTROL_SECTION, "ema_alpha", 1.5),
        (OUTPUT_CONTROL_SECTION, "filter_method", "mean"),
        ("ac_charge_control", "entry_confirm_cycles", 0),
        ("ac_charge_control", "surplus_export_devices", 5),
    ],
)
def test_the_writer_refuses_a_value_outside_the_form_s_range(section, key, value):
    with pytest.raises(RuntimeWriteError):
        runtime_commands.validate_section_values(section, {key: value})


def test_the_writer_refuses_a_limit_through_the_operation_store():
    with pytest.raises(RuntimeWriteError, match="unknown field"):
        runtime_commands.validate_section_values("ac_charge_control", {"max_total_charge_power_w": 1000})


def test_the_start_moves_the_nested_tuning_out_of_the_config_and_keeps_the_limits_there():
    raw = {
        "system": {"deadband": 2, "output_control": {"_comment_output_control": ["kept"], "median_window": 2}},
        "ac_charge_control": {"charge_start_w": 150, "max_total_charge_power_w": 2000},
    }
    runtime = {
        "system": {"deadband": 2, "output_control": {"median_window": 3}},
        "ac_charge_control": {"charge_start_w": 150},
    }

    remaining, moved, dropped = cfg._without_operating_values(raw, runtime)

    assert remaining["system"] == {"output_control": {"_comment_output_control": ["kept"]}}
    assert remaining["ac_charge_control"] == {"max_total_charge_power_w": 2000}
    assert set(moved) == {"system.deadband", "system.output_control.median_window", "ac_charge_control.charge_start_w"}
    assert dropped == [("system.output_control.median_window", 2, 3)]


def test_the_config_upgrade_never_adds_a_moved_tuning_value_back():
    stripped = cfg.without_operating_values({"system": {"output_control": {"median_window": 2, "_comment_output_control": []}}})

    assert stripped == {"system": {"output_control": {"_comment_output_control": []}}}


def test_a_config_with_its_nested_tuning_moved_out_is_the_one_the_setup_prepared():
    original = {"system": {"loop_interval": 5, "output_control": {"median_window": 2}}}

    assert cfg.only_operating_values_removed(original, {"system": {"loop_interval": 5, "output_control": {}}})
    assert not cfg.only_operating_values_removed(original, {"system": {"loop_interval": 5, "output_control": {"median_window": 3}}})


def test_diagnose_reads_the_telemetry_window_the_ems_runs():
    config = {"system": {"output_control": {"telemetry_max_age_seconds": 10}}}
    runtime = {"system": {"output_control": {"telemetry_max_age_seconds": 25}}}

    assert diagnostics.diagnose_telemetry_window(config, runtime) == 25.0
    assert diagnostics.diagnose_telemetry_window(config, {}) == 10.0
    assert diagnostics.diagnose_telemetry_window({}, {"system": {"output_control": {"telemetry_max_age_seconds": "x"}}}) == 10.0


def test_the_controller_starts_with_the_tuning_a_restart_finds_in_the_runtime_state(started):
    controller = _controller({"system": {"deadband": 6, "output_control": {"median_window": 3}}})

    assert controller.load_history.maxlen == 3
    assert cfg.DEADBAND == 6


def test_a_value_set_aside_the_runtime_state_stays_until_the_runtime_state_changes(started, monkeypatch):
    data = {"system": {"deadband": 6}}
    controller = _controller(data)
    monkeypatch.setattr(cfg, "SOC_RECONCILE_INTERVAL", 0)

    controller.run_live_control_tuning()

    assert cfg.SOC_RECONCILE_INTERVAL == 0

    data["system"]["deadband"] = 8
    controller.run_live_control_tuning()

    assert cfg.DEADBAND == 8


def test_a_value_set_aside_a_held_one_stays_while_the_runtime_state_holds_the_same(started, monkeypatch):
    controller = _controller({"system": {"deadband": 6}})
    monkeypatch.setattr(cfg, "DEADBAND", 13)

    controller.run_live_control_tuning()

    assert cfg.DEADBAND == 13


def test_the_load_filter_starts_empty_when_it_is_switched_back_on(started):
    data = {"system": {"output_control": {"filter_enabled": True, "median_window": 5, "ema_alpha": 1.0}}}
    controller = _controller(data)
    for _ in range(5):
        controller.filter_output_control_load(600.0)

    data["system"]["output_control"]["filter_enabled"] = False
    controller.run_live_control_tuning()
    for _ in range(50):
        controller.filter_output_control_load(0.0)
    data["system"]["output_control"]["filter_enabled"] = True
    controller.run_live_control_tuning()

    assert controller.filter_output_control_load(0.0) == 0.0


def test_a_window_too_large_for_any_deque_is_held_at_the_limit(started):
    from ems.controller import LOAD_FILTER_WINDOW_LIMIT

    controller = _controller({"system": {"output_control": {"median_window": 10**20}}})

    assert controller.load_history.maxlen == LOAD_FILTER_WINDOW_LIMIT


def test_the_first_reconciliation_after_a_start_waits_for_no_interval(started):
    controller = _controller({"system": {"soc_reconcile_interval": 60}})

    assert controller.soc_reconcile_counter == 60


def test_the_tuning_a_start_finds_is_not_logged_as_a_change(started, caplog):
    caplog.set_level(logging.INFO)

    _controller({"system": {"deadband": 9}})

    assert cfg.DEADBAND == 9
    assert "control_tuning_changed" not in caplog.text


def test_diagnose_names_the_load_filter_the_ems_runs():
    config = {"system": {"output_control": {"filter_enabled": False}}}
    runtime = {"system": {"output_control": {"filter_enabled": True, "median_window": 3}}}

    assert diagnostics.diagnose_load_filter_smooths(config, runtime) is True
    assert diagnostics.diagnose_load_filter_smooths(config, {}) is False


def test_diagnose_reads_the_deadband_the_ems_runs():
    snapshot = diagnostics.diagnose_control_snapshot(
        {"system": {"output_control": {"load_deadband_w": 5}}},
        {"system": {"output_control": {"load_deadband_w": 40}}},
        {"control": {"filtered_load_w": 30}},
        "/nonexistent/runtime-state.json",
    )

    assert snapshot["deadband_active"] is True

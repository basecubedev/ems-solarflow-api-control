# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The full-charge assist's settings are operating values, read every cycle.

They live in ``runtime-state.json`` alone (docs/developer/settings-operation-store.md):
the first live start moves them out of ``config.json``, the Admin console
changes them, and the EMS takes a change in its next cycle. The state database
stays installation.
"""

from types import SimpleNamespace

import pytest

from ems import config as cfg
from ems import runtime_commands
from ems.controller import EMSController
from ems.runtime_commands import OPERATION_SETTING_PATHS, RuntimeWriteError
from tests.test_write_gates import RuntimeStateStub, ShellyStub, device

pytestmark = [pytest.mark.unit, pytest.mark.config]

PLAN = ("enabled", "interval_days", "assist_window_days", "assist_start_soc", "force_time", "ac_charge_power", "enable_ac_charge_mode")


def test_the_plan_is_an_operating_value_and_the_database_stays_installation():
    assert {f"battery_full_charge_assist.{key}" for key in PLAN} <= OPERATION_SETTING_PATHS
    assert "battery_full_charge_assist.state_database_path" not in OPERATION_SETTING_PATHS


def test_the_controller_runs_the_runtime_state_s_plan_and_takes_a_change_in_its_next_cycle(monkeypatch):
    monkeypatch.setattr(cfg, "BATTERY_FULL_CHARGE_ASSIST_CONFIG", cfg.normalize_battery_full_charge_assist_config({}))
    runtime_state = RuntimeStateStub()
    runtime_state.data = {"battery_full_charge_assist": {"enabled": True, "force_time": "15:30", "ac_charge_power": 400}}
    controller = EMSController(devices=[device("WR1")], shelly=ShellyStub(0), sleep_enabled=False, runtime_state=runtime_state)

    assert controller.full_charge_assist_config()["force_time"] == "15:30"
    assert controller.full_charge_assist_config()["ac_charge_power"] == 400

    runtime_state.data["battery_full_charge_assist"].update({"enabled": False, "interval_days": 14})

    assert controller.full_charge_assist_enabled() is False
    assert controller.full_charge_assist_config()["interval_days"] == 14


def test_a_time_the_runtime_state_holds_unreadably_gives_way_to_the_config_s(monkeypatch):
    monkeypatch.setattr(cfg, "BATTERY_FULL_CHARGE_ASSIST_CONFIG", cfg.normalize_battery_full_charge_assist_config({"force_time": "13:00"}))
    held = SimpleNamespace(data={"battery_full_charge_assist": {"force_time": "noon", "interval_days": 21, "state_database_path": "/x.sqlite"}})

    settings = cfg.full_charge_assist_settings(held)

    assert settings["force_time"] == "13:00"
    assert settings["interval_days"] == 21
    assert settings["state_database_path"] == "data/ems_state.sqlite"


@pytest.mark.parametrize("value, stored", [("07:05", "07:05"), ("7:05", "07:05"), (" 23:59 ", "23:59")])
def test_the_writer_takes_a_time_of_day(value, stored):
    assert runtime_commands.validate_section_values("battery_full_charge_assist", {"force_time": value})["force_time"] == stored


@pytest.mark.parametrize("value", ["24:00", "12:60", "7:5", "noon", "", None, 1230, "12:30:00"])
def test_the_writer_refuses_anything_but_a_time_of_day(value):
    with pytest.raises(RuntimeWriteError, match="HH:MM"):
        runtime_commands.validate_section_values("battery_full_charge_assist", {"force_time": value})


@pytest.mark.parametrize("key, value", [("interval_days", 0), ("interval_days", 91), ("assist_window_days", 31), ("assist_start_soc", 101), ("ac_charge_power", 2401)])
def test_the_writer_refuses_a_value_outside_the_form_s_range(key, value):
    with pytest.raises(RuntimeWriteError):
        runtime_commands.validate_section_values("battery_full_charge_assist", {key: value})


def test_the_start_moves_the_plan_out_of_the_config_and_keeps_the_database_there():
    raw = {"battery_full_charge_assist": {"enabled": True, "interval_days": 14, "force_time": "12:00", "state_database_path": "data/s.sqlite"}}
    runtime = {"battery_full_charge_assist": {"enabled": True, "interval_days": 21, "force_time": "12:00"}}

    remaining, moved, dropped = cfg._without_operating_values(raw, runtime)

    assert remaining["battery_full_charge_assist"] == {"state_database_path": "data/s.sqlite"}
    assert {"battery_full_charge_assist.interval_days", "battery_full_charge_assist.force_time"} <= set(moved)
    assert ("battery_full_charge_assist.interval_days", 14, 21) in dropped


def test_diagnose_reports_the_plan_the_ems_runs():
    from ems.diagnostics import diagnose_battery_full_charge_assist_report

    config = {"battery_full_charge_assist": {"enabled": True, "force_time": "14:00", "state_database_path": "/nonexistent/s.sqlite"}}
    runtime = {"system": {"enabled": True}, "battery_full_charge_assist": {"enabled": False, "force_time": "10:15"}}

    report = diagnose_battery_full_charge_assist_report(config, runtime)

    assert report["force_time"] == "10:15"
    assert report["enabled"] is False


@pytest.mark.parametrize("value", ["²:00", "1²:00", "٣:00"])
def test_the_writer_refuses_digits_of_other_scripts_as_a_write_error(value):
    with pytest.raises(RuntimeWriteError, match="HH:MM"):
        runtime_commands.validate_section_values("battery_full_charge_assist", {"force_time": value})


def test_the_start_keeps_the_config_s_time_where_the_runtime_state_holds_one_it_cannot_read():
    raw = {"battery_full_charge_assist": {"force_time": "16:00", "interval_days": 14}}
    runtime = {"battery_full_charge_assist": {"force_time": "noon", "interval_days": 14}}

    remaining, moved, _dropped = cfg._without_operating_values(raw, runtime)

    assert remaining["battery_full_charge_assist"] == {"force_time": "16:00"}
    assert "battery_full_charge_assist.force_time" not in moved


def test_emsctl_seeds_a_runtime_state_from_a_config_whose_time_it_cannot_read():
    import emsctl

    seeded = emsctl.runtime_defaults({"battery_full_charge_assist": {"force_time": "25:00", "interval_days": 14}, "devices": []})

    assert seeded["battery_full_charge_assist"]["force_time"] == "14:00"
    assert seeded["battery_full_charge_assist"]["interval_days"] == 14
    assert "state_database_path" not in seeded["battery_full_charge_assist"]


def test_the_ems_seed_leaves_the_state_database_out():
    from ems.runtime_state import build_runtime_defaults

    assert "state_database_path" not in build_runtime_defaults([], [])["battery_full_charge_assist"]


def _running_assist(tmp_path):
    from datetime import datetime, timezone

    from ems.state_store import BatteryFullChargeStateStore
    from tests.test_battery_full_charge_assist import controller_for, device as assist_device

    dev = assist_device(max_soc=90)
    dev.session.post.return_value = SimpleNamespace(status_code=200)
    store = BatteryFullChargeStateStore(str(tmp_path / "ems_state.sqlite"))
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    store.mark_assist_started("WR1", now, ac_charge_mode=True)
    store.update_device_state("WR1", now, ac_input_request_pending=False, ac_mode_restore_pending=True)
    controller = controller_for(dev, store)
    controller.runtime_state = RuntimeStateStub()
    return dev, store, controller


def test_an_assist_switched_off_in_the_runtime_state_ends_and_restores_in_the_next_cycle(tmp_path):
    from tests.test_battery_full_charge_assist import configure_assist, posted_properties, run_controller_once, state

    dev, store, controller = _running_assist(tmp_path)
    controller.runtime_state.data = {"battery_full_charge_assist": {"enabled": False}}

    with configure_assist(enabled=True):
        run_controller_once(controller, state(soc=85, max_soc=100, ac_mode=1, ac_status=2), writes_allowed=True)

    assert {"acMode": 2} in posted_properties(dev)
    assert store.get_device_state("WR1")["full_charge_assist_active"] is False


def test_the_assist_reads_the_plan_the_cycle_began_with_until_the_next_cycle(tmp_path):
    from tests.test_battery_full_charge_assist import configure_assist, run_controller_once, state

    dev, store, controller = _running_assist(tmp_path)
    controller.runtime_state.data = {"battery_full_charge_assist": {"enabled": True, "force_time": "00:00"}}

    with configure_assist(enabled=True):
        run_controller_once(controller, state(soc=85, max_soc=100, ac_mode=1, ac_status=2), writes_allowed=True)
        controller.runtime_state.data["battery_full_charge_assist"]["force_time"] = "23:59"

        assert controller.full_charge_assist_config()["force_time"] == "00:00"

        run_controller_once(controller, state(soc=85, max_soc=100, ac_mode=1, ac_status=2), writes_allowed=True)

        assert controller.full_charge_assist_config()["force_time"] == "23:59"


def test_the_admin_shows_the_time_the_ems_runs_where_the_runtime_state_holds_one_it_cannot_read():
    from admin.config_runtime_overlap import compute_overlap_provenance

    config = {"battery_full_charge_assist": {"force_time": "16:00"}, "devices": []}

    unreadable = compute_overlap_provenance(config, {"battery_full_charge_assist": {"force_time": "noon"}})
    readable = compute_overlap_provenance(config, {"battery_full_charge_assist": {"force_time": "7:05"}})

    assert unreadable["battery_full_charge_assist.force_time"]["effective_value"] == "16:00"
    assert readable["battery_full_charge_assist.force_time"]["effective_value"] == "07:05"

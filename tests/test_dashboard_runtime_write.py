# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from ems.runtime_commands import (
    RuntimeWriteError,
    apply_device_update,
    apply_system_update,
    build_validation_context,
    effective_limits,
)
from ems.runtime_state import RuntimeState

pytestmark = [
    pytest.mark.integration,
]


def test_runtime_write_uses_config_aware_power_limits(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1200,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {
                "WR1": {
                    "enabled": True,
                    "max_power": 800,
                    "offgrid_socket_mode": "off",
                    "pv_priority_factor": 1.0,
                }
            },
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {
            "system": {
                "max_total_power": 1200,
                "max_total_power_limit": 1200,
                "max_device_power": 900,
            },
            "devices": [
                {
                    "name": "WR1",
                    "max_power": 800,
                }
            ],
        },
        runtime_state,
    )

    with pytest.raises(RuntimeWriteError, match="max_total_power must be between 0 and 1200"):
        apply_system_update(runtime_state, {"max_total_power": 5000}, context, source="dashboard")

    with pytest.raises(RuntimeWriteError, match="max_power must be between 0 and 800"):
        apply_device_update(runtime_state, "WR1", {"max_power": 1200}, context, source="dashboard")

    apply_system_update(runtime_state, {"max_total_power": 1000}, context, source="dashboard")
    apply_device_update(runtime_state, "WR1", {"max_power": 700}, context, source="dashboard")
    assert runtime_state.snapshot()["system"]["max_total_power"] == 1000
    assert runtime_state.snapshot()["devices"]["WR1"]["max_power"] == 700


def test_lowering_system_power_does_not_lower_later_edit_ceiling(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1600,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {},
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {"system": {"max_total_power": 1600, "max_total_power_limit": 1600}},
        runtime_state,
    )

    apply_system_update(runtime_state, {"max_total_power": 800}, context, source="dashboard")
    apply_system_update(runtime_state, {"max_total_power": 1600}, context, source="dashboard")

    assert runtime_state.snapshot()["system"]["max_total_power"] == 1600
    assert effective_limits(context)["system"]["max_total_power"] == 1600


def test_lowering_system_power_does_not_lower_min_output_limit_ceiling(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1600,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {},
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {"system": {"max_total_power": 1600, "max_total_power_limit": 1600}},
        runtime_state,
    )

    apply_system_update(runtime_state, {"max_total_power": 800}, context, source="dashboard")
    apply_system_update(runtime_state, {"min_output_limit": 1600}, context, source="dashboard")

    snapshot = runtime_state.snapshot()
    assert snapshot["system"]["max_total_power"] == 800
    assert snapshot["system"]["min_output_limit"] == 1600
    assert effective_limits(context)["system"]["min_output_limit"] == 1600


def test_lowering_device_power_does_not_lower_device_ceiling(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1600,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {
                "WR1": {
                    "enabled": True,
                    "max_power": 800,
                    "offgrid_socket_mode": "off",
                    "pv_priority_factor": 1.0,
                }
            },
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {
            "system": {"max_device_power": 800},
            "devices": [{"name": "WR1", "max_power": 800}],
        },
        runtime_state,
    )

    apply_device_update(runtime_state, "WR1", {"max_power": 400}, context, source="dashboard")
    apply_device_update(runtime_state, "WR1", {"max_power": 800}, context, source="dashboard")

    assert runtime_state.snapshot()["devices"]["WR1"]["max_power"] == 800
    assert effective_limits(context)["devices"]["WR1"] == 800


def test_runtime_numeric_limits_reject_invalid_high_and_low_values(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1600,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {
                "WR1": {
                    "enabled": True,
                    "max_power": 800,
                    "offgrid_socket_mode": "off",
                    "pv_priority_factor": 1.0,
                }
            },
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {
            "system": {
                "max_total_power_limit": 5000,
                "max_device_power": 800,
            },
            "devices": [{"name": "WR1", "max_power": 800}],
        },
        runtime_state,
    )

    invalid_system_updates = [
        ({"max_total_power": 5001}, "max_total_power must be between 0 and 5000"),
        ({"loop_interval": 0}, "loop_interval must be between 1 and 3600"),
        ({"loop_interval": 3601}, "loop_interval must be between 1 and 3600"),
    ]
    for payload, message in invalid_system_updates:
        with pytest.raises(RuntimeWriteError, match=message):
            apply_system_update(runtime_state, payload, context, source="dashboard")

    invalid_device_updates = [
        ({"max_power": 801}, "max_power must be between 0 and 800"),
        ({"pv_priority_factor": 0}, "pv_priority_factor must be between 0.01 and 100"),
        ({"pv_priority_factor": 101}, "pv_priority_factor must be between 0.01 and 100"),
    ]
    for payload, message in invalid_device_updates:
        with pytest.raises(RuntimeWriteError, match=message):
            apply_device_update(runtime_state, "WR1", payload, context, source="dashboard")


def test_runtime_write_limit_fallback_uses_configured_system_max(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 800,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {},
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {"system": {"max_total_power": 800}},
        runtime_state,
    )
    limits = effective_limits(context)

    with pytest.raises(RuntimeWriteError, match="max_total_power must be between 0 and 800"):
        apply_system_update(runtime_state, {"max_total_power": 801}, context, source="dashboard")
    apply_system_update(runtime_state, {"max_total_power": 800}, context, source="dashboard")

    assert runtime_state.snapshot()["system"]["max_total_power"] == 800
    assert limits["system"]["max_total_power"] == 800
    assert limits["system"]["min_output_limit"] == 800


def test_explicit_runtime_hard_limit_can_exceed_configured_system_max(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {
                "enabled": True,
                "max_total_power": 800,
                "loop_interval": 5,
                "min_output_limit": 35,
            },
            "winter": {"enabled": False},
            "devices": {},
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {"system": {"max_total_power": 800, "max_total_power_limit": 1200}},
        runtime_state,
    )

    apply_system_update(runtime_state, {"max_total_power": 1200}, context, source="dashboard")

    assert runtime_state.snapshot()["system"]["max_total_power"] == 1200
    assert effective_limits(context)["system"]["max_total_power"] == 1200


def test_runtime_write_limit_fallback_is_conservative():
    """Without a configured device ceiling a device gets the one the EMS applies, not the generic total."""

    from ems.config import default_runtime_config

    limits = effective_limits(build_validation_context())
    assert limits["system"]["max_total_power"] == 5000
    assert limits["fallback_device_max_power"] == default_runtime_config()["system"]["max_device_power"]


def test_runtime_state_dashboard_updates_are_thread_safe(tmp_path, monkeypatch):
    """The protected interleaving: eight dashboard threads write the same
    section at the same instant, ten times over; no write is refused or
    fails, the file stays a valid state, and the file and the memory end on
    the same written value.

    The threads queue on the file's flock, which they poll rather than wait
    for in turn, so on a slow runner one thread could wait longer than a
    strict write's two seconds and be refused as busy (main's CI). That bound
    is not what this test measures, so it is lifted here, for the barrier as
    well; a write refused behind another process's lock has its own tests."""

    bound = 60.0
    writers, rounds = 8, 10
    monkeypatch.setattr("ems.runtime_state.LOCK_TIMEOUT_SECONDS", bound)
    path = tmp_path / "runtime-state.json"
    runtime_state = RuntimeState(
        str(path),
        {
            "system": {
                "enabled": True,
                "max_total_power": 1200,
                "loop_interval": 5,
                "min_output_limit": 0,
            },
            "winter": {"enabled": False},
            "devices": {},
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(runtime_state=runtime_state)

    values = range(100, 100 + 10 * writers * rounds, 10)
    together = threading.Barrier(writers)

    def update(value):
        together.wait(timeout=bound)
        apply_system_update(runtime_state, {"max_total_power": value}, context, source="dashboard")

    with ThreadPoolExecutor(max_workers=writers) as pool:
        list(pool.map(update, values))

    payload = json.loads(path.read_text())
    assert isinstance(payload["system"]["max_total_power"], int)
    assert payload["system"]["max_total_power"] in values
    assert runtime_state.data["system"]["max_total_power"] == payload["system"]["max_total_power"]


def test_a_configured_limit_above_5000_w_is_the_limit(tmp_path):
    """Three 2400 W units: the EMS card must still accept its own config."""

    context = build_validation_context(
        {
            "system": {"max_total_power": 7200},
            "devices": [{"name": "WR1", "max_power": 2400}],
        }
    )
    limits = effective_limits(context)
    assert limits["system"]["max_total_power"] == 7200
    assert limits["devices"]["WR1"] == 2400


def _ac_runtime(tmp_path):
    runtime_state = RuntimeState(
        str(tmp_path / "runtime-state.json"),
        {
            "system": {"enabled": True, "max_total_power": 800, "loop_interval": 5},
            "winter": {"enabled": False},
            "devices": {
                "WR1": {"enabled": True, "max_power": 800},
                "CLOUD": {"enabled": True, "max_power": 800},
            },
        },
    )
    runtime_state.load_or_create()
    context = build_validation_context(
        {
            "devices": [
                {"name": "WR1", "max_power": 800, "ip": "192.0.2.10"},
                {
                    "name": "CLOUD",
                    "type": "zendure_mqtt",
                    "capabilities": {"write_output_limit": True},
                    "mqtt": {"broker_ref": "cloud", "device_id": "D1"},
                },
            ]
        },
        runtime_state,
    )
    return runtime_state, context


def test_the_dashboard_sets_the_ac_role_and_charge_power_like_emsctl(tmp_path):
    runtime_state, context = _ac_runtime(tmp_path)

    result = apply_device_update(
        runtime_state,
        "WR1",
        {"runtime_role": "ac_input", "ac_charge_power_w": 600},
        context,
        source="dashboard",
    )

    assert result["state"]["runtime_role"] == "ac_input"
    assert result["state"]["runtime_role_reason"] == "dashboard"
    assert result["state"]["ac_charge_power_w"] == 600


@pytest.mark.parametrize("cleared", [None, "", "max", " MAX "])
def test_a_cleared_charge_power_goes_back_to_the_device_maximum(tmp_path, cleared):
    runtime_state, context = _ac_runtime(tmp_path)
    apply_device_update(
        runtime_state, "WR1", {"ac_charge_power_w": 600}, context, source="dashboard"
    )

    result = apply_device_update(
        runtime_state, "WR1", {"ac_charge_power_w": cleared}, context, source="dashboard"
    )

    assert result["state"]["ac_charge_power_w"] is None
    assert runtime_state.snapshot()["devices"]["WR1"]["ac_charge_power_w"] is None


@pytest.mark.parametrize(
    "payload",
    [{"runtime_role": "ac_input"}, {"ac_charge_power_w": 300}],
)
def test_the_ac_role_is_refused_for_an_mqtt_device(tmp_path, payload):
    runtime_state, context = _ac_runtime(tmp_path)

    with pytest.raises(RuntimeWriteError, match="connected over MQTT"):
        apply_device_update(runtime_state, "CLOUD", payload, context, source="dashboard")
    assert "runtime_role" not in runtime_state.snapshot()["devices"]["CLOUD"]
    assert effective_limits(context)["ac_role_unsupported"] == ["CLOUD"]


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"runtime_role": "reserved"}, "must be one of"),
        ({"ac_charge_power_w": 99999}, "between 0 and 5000"),
        ({"ac_charge_power_w": 300.5}, "must be a whole number"),
        ({"ac_charge_power_w": "maximum"}, "must be a whole number or max"),
        ({"ac_charge_power_w": False}, "must be a whole number or max"),
    ],
)
def test_ac_values_are_validated(tmp_path, payload, message):
    runtime_state, context = _ac_runtime(tmp_path)
    with pytest.raises(RuntimeWriteError, match=message):
        apply_device_update(runtime_state, "WR1", payload, context, source="dashboard")

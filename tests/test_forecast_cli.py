# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What emsctl and diagnose say about the forecast, and that the control never reads it.

Both read the forecast's status file beside the runtime state and change
nothing. The control loop does not import the forecast at all: a forecast
that is wrong, late or broken cannot move a single write.
"""

import json
import subprocess
import sys
import time
from argparse import Namespace

import pytest

from ems import diagnostics
from ems.forecast import cli
from ems.file_io import atomic_write_bytes
from ems.paths import resolve_forecast_status_path

pytestmark = pytest.mark.unit


def _status(issued_at=None, state="ok", problems=None):
    snapshot = None
    if issued_at is not None:
        snapshot = {
            "issued_at": issued_at,
            "zone": "Europe/Berlin",
            "status": {"weather_at": issued_at},
            "attribution": "Weather data by Open-Meteo.com, CC BY 4.0, processed by the EMS",
            "days": [
                {
                    "date": "2026-06-15",
                    "coarse": False,
                    "level": 3,
                    "sky": "clear",
                    "pv_kwh": {"p10": 7.0, "p50": 8.2, "p90": 9.1},
                    "load_kwh": {"p10": 6.0, "p50": 7.5, "p90": 9.0},
                    "battery_full_at": {"p10": 1781514000, "p50": 1781517600, "p90": 1781521200},
                    "battery_full_probability": 0.92,
                    "surplus_window": {"start": 1781514000, "end": 1781532000},
                    "export_window": None,
                },
                {"date": "2026-06-16", "coarse": False, "level": 0, "sky": "overcast", "pv_kwh": {"p10": 1.0, "p50": 2.0, "p90": 3.0}, "load_kwh": None, "battery_full_probability": 0.05},
                {"date": "2026-06-17", "coarse": True, "level": 1, "sky": "mixed", "pv_kwh": {"p10": 3.0, "p50": 4.0, "p90": 6.0}},
            ],
        }
    return {"schema_version": 1, "state": state, "problems": problems or {}, "snapshot": snapshot}


def test_the_terminal_view_names_today_tomorrow_and_the_rough_days():
    text = cli.render_text(_status(issued_at=1781506800))

    assert "Forecast: ok, issued 2026-06-15 09:00" in text
    assert "Today 2026-06-15: PV 8.2 kWh (7.0-9.1), load 7.5 kWh (6.0-9.0), level excellent" in text
    assert "battery full 12:00 (chance 92 %), surplus window 11:00-16:00, export window -" in text
    assert "Tomorrow 2026-06-16: PV 2.0 kWh (1.0-3.0), load -, level poor" in text
    assert "2026-06-17 (rough): PV 4.0 kWh (3.0-6.0), sky mixed, level fair" in text
    assert text.endswith("Weather data by Open-Meteo.com, CC BY 4.0, processed by the EMS")


def test_the_terminal_view_says_why_there_is_nothing_yet():
    assert "no status yet" in cli.render_text(None)
    text = cli.render_text(_status(state="location_missing", problems={"forecast_weather_failed": "weather_timeout"}))
    assert text.splitlines() == ["Forecast: location_missing", "  problem: forecast_weather_failed (weather_timeout)"]


def test_the_terminal_view_says_where_publishing_failed():
    status = {**_status(issued_at=1781506800), "publish": {"broker": "garage", "connected": False, "last_publish_at": None, "error": "forecast_publish_broker_unknown"}}

    assert cli.render_text(status).splitlines()[1] == "  MQTT publishing to 'garage' failed: forecast_publish_broker_unknown"
    status["publish"] = {"broker": None, "connected": False, "last_publish_at": None, "error": "forecast_publish_broker_missing"}
    assert cli.render_text(status).splitlines()[1] == "  MQTT publishing failed: forecast_publish_broker_missing"
    status["publish"] = {"broker": "ems-mqtt", "connected": True, "last_publish_at": 1781506800, "error": None}
    assert "MQTT" not in cli.render_text(status)


def test_emsctl_forecast_reads_the_status_file_in_the_live_directory(tmp_path):
    runtime = tmp_path / "runtime-state.json"
    atomic_write_bytes(resolve_forecast_status_path(runtime), json.dumps(_status(issued_at=1781506800)).encode("utf-8"))
    printed = []

    assert cli.handle_forecast_command(Namespace(json=True), runtime, out=printed.append) == 0

    assert json.loads(printed[0])["snapshot"]["days"][0]["level"] == 3


def test_emsctl_forecast_says_the_forecast_is_off_rather_than_show_its_last_one(tmp_path):
    """Switched off at runtime, the worker stops and its status file stays; the switch is read as the EMS reads it."""

    runtime = tmp_path / "runtime-state.json"
    atomic_write_bytes(resolve_forecast_status_path(runtime), json.dumps(_status(issued_at=1781506800)).encode("utf-8"))
    runtime.write_text(json.dumps({"forecast": {"enabled": False}}), encoding="utf-8")
    config = {"forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}
    printed = []

    assert cli.handle_forecast_command(Namespace(json=False), runtime, config, out=printed.append) == 0
    assert cli.handle_forecast_command(Namespace(json=True), runtime, config, out=printed.append) == 0
    runtime.write_text(json.dumps({"forecast": {"enabled": True}}), encoding="utf-8")
    assert cli.handle_forecast_command(Namespace(json=True), runtime, config, out=printed.append) == 0

    assert printed[0].startswith("Forecast: switched off")
    assert json.loads(printed[1]) == {"enabled": False}
    assert json.loads(printed[2])["snapshot"]["days"][0]["level"] == 3


def test_emsctl_forecast_reads_the_switch_from_the_last_good_copy_of_a_torn_runtime_state(tmp_path):
    from ems.runtime_state import last_good_runtime_state_path

    runtime = tmp_path / "runtime-state.json"
    atomic_write_bytes(resolve_forecast_status_path(runtime), json.dumps(_status(issued_at=1781506800)).encode("utf-8"))
    runtime.write_text("{ torn", encoding="utf-8")
    with open(last_good_runtime_state_path(str(runtime)), "w", encoding="utf-8") as handle:
        json.dump({"forecast": {"enabled": True}, "devices": {}}, handle)
    printed = []

    assert cli.handle_forecast_command(Namespace(json=True), runtime, {}, out=printed.append) == 0

    assert json.loads(printed[0])["snapshot"]["days"][0]["level"] == 3


def test_diagnose_reads_a_torn_runtime_state_from_its_last_good_copy(tmp_path):
    from ems.runtime_state import last_good_runtime_state_path

    runtime = tmp_path / "runtime-state.json"
    runtime.write_text("{ torn", encoding="utf-8")
    with open(last_good_runtime_state_path(str(runtime)), "w", encoding="utf-8") as handle:
        json.dump({"forecast": {"enabled": True, "latitude": None}, "devices": {}}, handle)

    assert _checks({"forecast": {"enabled": False}}, runtime) == [("warning", "forecast_location_missing")]


def test_diagnose_names_day_level_chances_that_cross(tmp_path):
    runtime = tmp_path / "runtime-state.json"
    runtime.write_text(json.dumps({"forecast": {"enabled": True, "level_unlikely_probability": 0.7}}), encoding="utf-8")
    config = {"forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4, "level_full_probability": 0.5}}

    assert ("warning", "forecast_levels_crossed") in _checks(config, runtime)

    runtime.write_text(json.dumps({"forecast": {"enabled": True, "level_unlikely_probability": "0.7"}}), encoding="utf-8")
    assert ("warning", "forecast_levels_crossed") not in _checks(config, runtime)


def _checks(config, runtime=None, now=None):
    checks = []
    diagnostics.diagnose_forecast(checks, config, runtime, now=now)
    return [(check["level"], check["code"]) for check in checks]


def test_diagnose_says_nothing_while_the_forecast_is_off():
    assert _checks({"forecast": {"enabled": False}}) == []
    assert _checks({}) == []


def test_diagnose_names_what_the_forecast_lacks():
    assert _checks({"forecast": {"enabled": True}, "influxdb": {"enabled": False}}) == [("warning", "forecast_influx_required")]
    assert _checks({"forecast": {"enabled": True, "latitude": None, "longitude": 13.4}}) == [("warning", "forecast_location_missing")]


def test_diagnose_reads_the_forecast_as_the_ems_does_from_the_runtime_state(tmp_path):
    runtime = tmp_path / "runtime-state.json"
    runtime.write_text(json.dumps({"forecast": {"enabled": True, "latitude": None}}), encoding="utf-8")

    assert _checks({"forecast": {"enabled": False, "latitude": 52.5, "longitude": 13.4}}, runtime) == [("warning", "forecast_location_missing")]

    runtime.write_text(json.dumps({"forecast": {"enabled": False}}), encoding="utf-8")
    assert _checks({"forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}, runtime) == []


def test_diagnose_reads_the_status_file(tmp_path):
    runtime = tmp_path / "runtime-state.json"
    config = {"forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}
    path = resolve_forecast_status_path(runtime)
    path.parent.mkdir()
    now = time.time()

    assert _checks(config, runtime) == [("warning", "forecast_status_missing")]

    path.write_text(json.dumps(_status(issued_at=now - 600)), encoding="utf-8")
    assert _checks(config, runtime, now=now) == [("ok", "forecast_ok")]

    path.write_text(json.dumps(_status(issued_at=now - 3 * 3600, state="weather_stale", problems={"forecast_weather_failed": "weather_timeout"})), encoding="utf-8")
    assert _checks(config, runtime, now=now) == [
        ("warning", "forecast_problem"),
        ("warning", "forecast_weather_stale"),
        ("warning", "forecast_stale"),
    ]

    path.write_text(json.dumps(_status(state="learning")), encoding="utf-8")
    assert _checks(config, runtime, now=now) == [("warning", "forecast_not_ready")]

    failed = {"broker": "garage", "connected": False, "last_publish_at": None, "error": "refused_5"}
    path.write_text(json.dumps({**_status(issued_at=now - 600), "publish": failed}), encoding="utf-8")
    assert _checks(config, runtime, now=now) == [("warning", "forecast_publish_failed"), ("ok", "forecast_ok")]


def test_the_control_never_imports_the_forecast():
    probe = (
        "import sys; import ems.controller, ems.target_control, ems.ac_charge_control, ems.zendure.power_command; "
        "print(sorted(name for name in sys.modules if name.startswith('ems.forecast')))"
    )

    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=120, check=True)

    assert result.stdout.strip() == "[]"


def test_a_support_bundle_never_carries_the_installations_place():
    redacted = diagnostics.diagnose_redact_value({"forecast": {"enabled": True, "latitude": 52.52, "longitude": 13.41}})

    assert redacted == {"forecast": {"enabled": True, "latitude": "<redacted>", "longitude": "<redacted>"}}


def test_the_terminal_view_names_the_weather_models_and_until_when_each_was_used():
    status = _status(issued_at=1781506800)
    status["snapshot"]["status"]["weather_models"] = [
        {"model": "meteofrance_arome_france", "name": "Météo-France AROME", "km": 2.5, "start": 1781506800, "end": 1781701200},
        {"model": "best_match", "name": "Open-Meteo best match", "km": None, "start": 1781701200, "end": 1782079200},
    ]

    text = cli.render_text(status)

    assert "  weather: Météo-France AROME (2.5 km) until 2026-06-17 15:00, then Open-Meteo best match" in text.splitlines()


def test_the_terminal_view_leaves_out_the_weather_models_an_older_status_does_not_name():
    assert "weather:" not in cli.render_text(_status(issued_at=1781506800))

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``emsctl forecast``: the running EMS's last forecast, read from its status file.

Read-only: it reads ``forecast-status.json`` in the EMS's live directory and
changes nothing.

Import-side-effect-free.
"""

import argparse
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ems.paths import BASE_DIR, configured_forecast_status_path

LEVEL_WORDS = {0: "poor", 1: "fair", 2: "good", 3: "excellent"}


def add_forecast_parser(subparsers, formatter_class):
    parser = subparsers.add_parser(
        "forecast",
        help="Show the last PV, consumption and battery forecast, or switch the forecast.",
        description=(
            "Without an action, the forecast the running EMS issued last: today, tomorrow and "
            "the week, with the chance of a full battery and the day level. enable and disable "
            "switch it; the EMS follows within seconds, without a restart. It is switched on "
            "only while InfluxDB is; its place and settings are set in the Admin console."
        ),
        epilog="""\
Examples:
  python3 emsctl.py forecast
  python3 emsctl.py forecast --json
  python3 emsctl.py forecast disable
""",
        formatter_class=formatter_class,
    )
    parser.add_argument("action", nargs="?", choices=["enable", "disable"], help="One of: enable, disable.")
    parser.add_argument("value", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", help="Print the status file as JSON.")
    return parser


def _zone(name):
    try:
        return ZoneInfo(name) if name else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _clock(epoch, zone):
    if epoch is None:
        return "-"
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).astimezone(zone).strftime("%H:%M")


def _when(epoch, zone):
    if epoch is None:
        return "-"
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).astimezone(zone).strftime("%Y-%m-%d %H:%M")


def _kwh(values):
    if not values or values.get("p50") is None:
        return "-"
    return f"{values['p50']:.1f} kWh ({values['p10']:.1f}-{values['p90']:.1f})"


def _window(window, zone):
    if not window:
        return "-"
    return f"{_clock(window['start'], zone)}-{_clock(window['end'], zone)}"


def _weather_models(runs, zone):
    """``AROME (2.5 km) until …, then …``: the models the forecast's weather came from, in time order."""

    parts = []
    for index, run in enumerate(runs):
        km = f" ({run['km']:g} km)" if run.get("km") else ""
        until = f" until {_when(run.get('end'), zone)}" if index < len(runs) - 1 else ""
        parts.append(f"{run.get('name') or run.get('model')}{km}{until}")
    return ", then ".join(parts)


def render_text(status):
    """The status as lines for a terminal."""

    if not isinstance(status, dict):
        return "Forecast: no status yet (the EMS writes one once the forecast runs)."
    snapshot = status.get("snapshot")
    lines = [f"Forecast: {status.get('state', 'unknown')}"]
    problems = status.get("problems") or {}
    for event, reason in sorted(problems.items()):
        lines.append(f"  problem: {event} ({reason})")
    publishing = status.get("publish")
    if isinstance(publishing, dict) and publishing.get("error"):
        target = f" to {publishing['broker']!r}" if publishing.get("broker") else ""
        lines.append(f"  MQTT publishing{target} failed: {publishing['error']}")
    if not snapshot:
        return "\n".join(lines)
    zone = _zone(snapshot.get("zone"))
    weather_at = (snapshot.get("status") or {}).get("weather_at")
    lines[0] += f", issued {_when(snapshot.get('issued_at'), zone)}, weather {_when(weather_at, zone)}"
    runs = (snapshot.get("status") or {}).get("weather_models") or []
    if runs:
        lines.append(f"  weather: {_weather_models(runs, zone)}")
    for index, day in enumerate(snapshot.get("days") or []):
        name = "Today" if index == 0 else ("Tomorrow" if index == 1 else day["date"])
        coarse = " (rough)" if day.get("coarse") else ""
        level = LEVEL_WORDS.get(day.get("level"), "-")
        if index >= 2:
            lines.append(f"{name}{coarse}: PV {_kwh(day.get('pv_kwh'))}, sky {day.get('sky') or '-'}, level {level}")
            continue
        lines.append(f"{name} {day['date']}: PV {_kwh(day.get('pv_kwh'))}, load {_kwh(day.get('load_kwh'))}, level {level}")
        full = day.get("battery_full_at") or {}
        probability = day.get("battery_full_probability")
        chance = "-" if probability is None else f"{round(probability * 100)} %"
        lines.append(
            f"  battery full {_clock(full.get('p50'), zone)} (chance {chance}), "
            f"surplus window {_window(day.get('surplus_window'), zone)}, export window {_window(day.get('export_window'), zone)}"
        )
    lines.append(snapshot.get("attribution", ""))
    return "\n".join(line for line in lines if line)


def read_status(runtime_path, config=None):
    """The status the running EMS wrote to its live directory (``config``'s ``storage.live_dir``, else ``live/`` beside the runtime state)."""

    path = configured_forecast_status_path(config, runtime_path, BASE_DIR)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def handle_forecast_command(args, runtime_path, config=None, out=print):
    """Print the last forecast, or, while the forecast is switched off (read as the EMS reads it), that it is."""

    if config is not None:
        from ems.config import forecast_over
        from ems.runtime_state import read_runtime_data

        settings = forecast_over(config.get("forecast") if isinstance(config, dict) else None, read_runtime_data(runtime_path))
        if not settings["enabled"]:
            if getattr(args, "json", False):
                out(json.dumps({"enabled": False}, indent=2, sort_keys=True))
            else:
                out("Forecast: switched off (python3 emsctl.py forecast enable, or the Admin console).")
            return 0
    status = read_status(runtime_path, config)
    if getattr(args, "json", False):
        out(json.dumps(status, indent=2, sort_keys=True))
    else:
        out(render_text(status))
    return 0

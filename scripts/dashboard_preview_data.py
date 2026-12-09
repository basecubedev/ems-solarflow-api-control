# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deterministic, non-secret synthetic data for the dashboard preview server.

Served by ``scripts/serve_dashboard_preview.py``, which the dashboard browser
suites and the documentation captures in
``tests/e2e-dashboard/capture-docs.spec.ts`` run against, so the live preview
and the screenshots render identical synthetic state.

Everything here is hand-built constant data. No real Zendure/Shelly/MQTT/cloud
access, no secrets, no SQLite history, and no runtime-state files are touched.
"""

import math
import time
from urllib.parse import unquote

from ems.energy_channels import ENERGY_CHANNELS
from ems.runtime_commands import catalogue_runtime_defaults, effective_limits

SCENARIOS = (
    "normal",
    "ac-charging",
    "firmware-status",
    "offline-device",
    "auth-readonly",
    "write-mode",
    "consumers",
    "many-consumers",
)
DEFAULT_SCENARIO = "normal"



FROZEN_TIMESTAMP = "2026-06-17T12:00:00+00:00"


def _timestamp(now=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now))


def _num(value):
    return float(value) if isinstance(value, (int, float)) else 0.0


def _device(name, **over):
    """Build one device payload with every firmware-status field populated.

    Field names and value conventions match the real dashboard telemetry
    payload (dashboard/telemetry.py) so the frontend renders them identically.
    """

    base = {
        "online": True,
        "enabled": True,
        "soc": 60,
        "min_soc": 15,
        "max_soc": 100,
        "pv_input_w": 600,
        "output_w": 400,
        "battery_power_w": 200,
        "pack_input_w": 0,
        "pack_output_w": 200,
        "target_w": 400,
        "allocated_target_w": 400,
        "output_limit_w": 400,
        "temperature_c": 24.5,
        "voltage_v": 52.4,
        "rssi": -58,
        "heat_state": 0,
        "low_temp": 0,
        "derate": 0,
        "error_flag": 0,
        "charge_avail_w": 1200,
        "discharge_avail_w": 1200,
        "remain_minutes": 180,
        # Firmware status enums (see ZenSDK properties + dashboard helpers).
        "soc_limit": 0,
        "pack_state": 1,
        "fault_level": 0,
        "smart_mode": 0,
        "grid_off_mode": 0,
        "ac_mode": 2,
        "ac_status": 1,
        "dc_status": 1,
        "grid_state": 1,
        "soc_status": 0,
        "pack_num": 1,
        "input_limit_w": 0,
        "ac_charge_w": 0,
        "hardware": {"pv": True, "battery": True},
    }
    base.update(over)
    if "pv_inputs_w" not in over:
        base["pv_inputs_w"] = _pv_inputs(base["pv_input_w"])
    base["name"] = name
    return base


def _pv_inputs(total):
    """A device's solar spread over its first two inputs, so the inputs add up to the total."""

    if not isinstance(total, (int, float)) or isinstance(total, bool):
        return [None, None, None, None]
    first = round(total / 2)
    return [first, total - first, 0, 0]


# The measured window of the synthetic installation: the channels started on
# 2026-09-12, so everything longer than a week is only partly covered and the
# best day lies before them entirely. That is what the preview is for -- the
# unknown cases have to be visible somewhere.
_PREVIEW_CHANNEL_SINCE = "2026-09-12"
_PREVIEW_CHANNEL_UNTIL = "2026-09-26"
_PREVIEW_WINDOW_KWH = {
    "grid_import": 28.9,
    "grid_export": 1.7,
    "battery_charge": 20.9,
    "battery_discharge": 17.6,
    "pv_yield": 48.6,
    "home_consumption": 70.2,
}


def _channels(**kwh_by_id):
    return {
        channel.id: {
            "wh": round(float(kwh_by_id.get(channel.id, 0.0)) * 1000, 3),
            "kwh": float(kwh_by_id.get(channel.id, 0.0)),
        }
        for channel in ENERGY_CHANNELS
    }


def _uncovered(state="none"):
    return {channel.id: state for channel in ENERGY_CHANNELS}


def _energy_entry(
    kwh,
    savings,
    *,
    channels=None,
    coverage=None,
    self_sufficiency=None,
    **extra,
):
    entry = {
        "inverter_output_kwh": kwh,
        "inverter_output_wh": round(kwh * 1000, 3),
        "savings_value": savings,
        "channels": channels if channels is not None else _channels(),
        "coverage": coverage if coverage is not None else {},
        "ratios": {"self_sufficiency": self_sufficiency},
    }
    entry.update(extra)
    return entry


def _energy_stats():
    return {
        "enabled": True,
        "currency": "EUR",
        "price_per_kwh": 0.35,
        "channel_meta": [
            {
                "id": channel.id,
                "label": channel.label,
                "unit": "Wh",
                "since": _PREVIEW_CHANNEL_SINCE,
                "until": _PREVIEW_CHANNEL_UNTIL,
            }
            for channel in ENERGY_CHANNELS
        ],
        "today": _energy_entry(
            3.2,
            1.12,
            channels=_channels(
                grid_import=2.6,
                grid_export=0.1,
                battery_charge=2.1,
                battery_discharge=1.2,
                pv_yield=4.4,
                home_consumption=5.7,
            ),
            self_sufficiency=0.544,
            peak_output_w=742,
        ),
        "yesterday": _energy_entry(
            4.2,
            1.47,
            channels=_channels(
                grid_import=2.1,
                grid_export=0.2,
                battery_charge=2.4,
                battery_discharge=1.4,
                pv_yield=5.6,
                home_consumption=6.1,
            ),
            self_sufficiency=0.656,
            peak_output_w=780,
        ),
        "last_7_days": _energy_entry(
            18.4,
            6.44,
            channels=_channels(
                grid_import=14.8,
                grid_export=0.9,
                battery_charge=10.8,
                battery_discharge=9.1,
                pv_yield=25.1,
                home_consumption=32.3,
            ),
            self_sufficiency=0.542,
        ),
        "last_4_weeks": _energy_entry(
            72.1,
            25.24,
            channels=_channels(**_PREVIEW_WINDOW_KWH),
            coverage=_uncovered("partial"),
        ),
        "last_12_months": _energy_entry(
            520.0,
            182.0,
            channels=_channels(**_PREVIEW_WINDOW_KWH),
            coverage=_uncovered("partial"),
        ),
        "best_day": _energy_entry(
            8.4,
            2.94,
            coverage=_uncovered(),
            date="2026-06-14",
        ),
        "monthly_current_year": [
            {
                "month": month,
                "label": label,
                **_energy_entry(
                    kwh,
                    round(kwh * 0.35, 2),
                    channels=(
                        _channels(**_PREVIEW_WINDOW_KWH) if month == 9 else None
                    ),
                    coverage=_uncovered("partial" if month == 9 else "none"),
                ),
            }
            for month, label, kwh in (
                (1, "Jan", 22.4),
                (2, "Feb", 31.2),
                (3, "Mar", 43.8),
                (4, "Apr", 58.5),
                (5, "May", 76.6),
                (6, "Jun", 84.2),
                (7, "Jul", 91.8),
                (8, "Aug", 88.4),
                (9, "Sep", 66.9),
                (10, "Oct", 44.5),
                (11, "Nov", 0.0),
                (12, "Dec", 0.0),
            )
        ],
        "yearly": [
            {
                "year": 2025,
                **_energy_entry(320.0, 112.0, coverage=_uncovered()),
            },
            {
                "year": 2026,
                **_energy_entry(
                    840.0,
                    294.0,
                    channels=_channels(**_PREVIEW_WINDOW_KWH),
                    coverage=_uncovered("partial"),
                ),
            },
        ],
        "lifetime": _energy_entry(
            2070.0,
            724.5,
            channels=_channels(**_PREVIEW_WINDOW_KWH),
            coverage=_uncovered("partial"),
        ),
    }


def _control_explain(devices, *, requested_total_w=800, max_total_power_w=800):
    device_explain = {}
    for name, dev in devices.items():
        target = _num(dev.get("target_w"))
        device_explain[name] = {
            "device": name,
            "online": bool(dev.get("online", True)),
            "pv_input_w": _num(dev.get("pv_input_w")),
            "output_w": _num(dev.get("output_w")),
            "output_limit_w": _num(dev.get("output_limit_w")),
            "soc": _num(dev.get("soc")),
            "min_soc": dev.get("min_soc", 15),
            "max_soc": dev.get("max_soc", 100),
            "max_output_w": 800,
            "pv_only_limit_w": _num(dev.get("pv_input_w")) - 20,
            "base_weight": 1,
            "effective_weight": 1.0,
            "pv_priority_factor": 1.0,
            "charge_balance_multiplier": 1.0,
            "raw_target_w": target,
            "allocated_target_w": _num(dev.get("allocated_target_w")),
            "effective_target_w": target,
            "adjustment_delta_w": 0,
            "decision_reason": "pv_first_allocation",
            "write_decision": "send" if dev.get("online", True) else "skip",
            "write_reason": "output_limit_update" if dev.get("online", True) else "ac_inactive",
            "deadband_reference_w": target,
            "command_target_w": target,
            "limiting_reason": "",
            "capability_reason": "pv_evidence",
        }
    return {
        "mode": "pv_first",
        "filtered_load_w": requested_total_w,
        "requested_total_w": requested_total_w,
        "effective_target_total_w": requested_total_w,
        "allocated_target_total_w": requested_total_w,
        "commanded_total_w": requested_total_w,
        "max_total_power_w": max_total_power_w,
        "min_output_limit_w": 0,
        "deadband_w": 5,
        "devices": device_explain,
        "limits": [
            {
                "name": "System output limit",
                "active": True,
                "value": f"{max_total_power_w} W",
                "reason": "output is capped at the configured system limit",
            }
        ],
        "notes": ["Preview mode uses synthetic, non-secret telemetry."],
    }


def _rules(devices):
    offline = [name for name, dev in devices.items() if not dev.get("online", True)]
    soc_limited = [name for name, dev in devices.items() if dev.get("soc_limit")]
    return {
        "ems_enabled": {"active": True, "reason": "preview control loop active"},
        "soc_limit_active": {
            "active": bool(soc_limited),
            "reason": ", ".join(soc_limited) if soc_limited else "no device reports a SOC limit",
        },
        "pv_priority_balancing": {
            "active": True,
            "reason": "per-device PV priority preview",
        },
        "battery_balancing": {
            "active": True,
            "reason": "devices share the configured system limit",
        },
        "offline_devices": {
            "active": bool(offline),
            "reason": ", ".join(offline) if offline else "all devices online",
        },
    }


def _ac_switches(devices):
    """The AC switches as the preview's runtime state sets them (:func:`_runtime`): charging off, discharging on."""

    names = list(devices)
    return {
        "devices": names,
        "charge": {"enabled": False, "devices": []},
        "discharge": {"devices": names},
    }


def _snapshot(devices, *, grid_power_w=0, max_total_power_w=800):
    pv = sum(_num(d.get("pv_input_w")) for d in devices.values())
    out = sum(_num(d.get("output_w")) for d in devices.values())
    charge = sum(_num(d.get("ac_charge_w")) for d in devices.values())
    batt = sum(_num(d.get("battery_power_w")) for d in devices.values())
    socs = [
        _num(d.get("soc"))
        for d in devices.values()
        if isinstance(d.get("soc"), (int, float))
    ]
    average_soc = round(sum(socs) / len(socs), 1) if socs else 0
    home_load = max(0.0, out - charge + grid_power_w)
    return {
        "timestamp": _timestamp(),
        "pv_total_w": round(pv, 1),
        "inverter_output_w": round(out, 1),
        "inverter_charge_w": round(charge, 1),
        "home_load_w": round(home_load, 1),
        "grid_power_w": grid_power_w,
        "battery_power_w": round(batt, 1),
        "average_soc": average_soc,
        "controller": {
            "enabled": True,
            "max_total_power_w": max_total_power_w,
            "min_output_limit_w": 0,
            "allocated_target_total_w": round(out, 1),
            "effective_target_total_w": round(out, 1),
            "commanded_total_w": round(out, 1),
            "filtered_load_w": round(home_load, 1),
            "night_min_soc_idle": False,
        },
        "rules": _rules(devices),
        "ac_switches": _ac_switches(devices),
        "energy_stats": _energy_stats(),
        "control_explain": _control_explain(
            devices, requested_total_w=int(round(out)) or max_total_power_w,
            max_total_power_w=max_total_power_w,
        ),
        "devices": devices,
    }


def _devices_for(scenario):
    if scenario == "ac-charging":
        # The feature's own picture: one device exports PV surplus, a second,
        # battery-only AC device absorbs it, and the meter lands on zero. This
        # is the only state in which the grid -> inverter pipe is drawn.
        return {
            "WR1": _device(
                "WR1", soc=82, pv_input_w=1400, output_w=800, battery_power_w=560,
                pack_output_w=580, pack_input_w=20, target_w=800,
                allocated_target_w=800, output_limit_w=800, pack_num=2,
            ),
            "WR2": _device(
                "WR2", soc=34, pv_input_w=0, pv_inputs_w=[0, 0, 0, 0],
                output_w=0, ac_charge_w=600, battery_power_w=600,
                pack_output_w=600, pack_input_w=0, target_w=-600,
                allocated_target_w=-600, output_limit_w=0, input_limit_w=600,
                ac_mode=1, ac_status=2, dc_status=1, pack_num=2,
                remain_minutes=None,
            ),
        }

    if scenario == "firmware-status":
        # Mixed firmware values across devices so every readable label plus the
        # unknown-value fallback can be checked at a glance.
        return {
            # AC output active / Max-SoC reached / Discharging / DC output / grid up
            "WR1": _device(
                "WR1", soc=100, pv_input_w=100, output_w=320, battery_power_w=-220,
                pack_output_w=0, pack_input_w=220, target_w=320, output_limit_w=320,
                ac_mode=2, ac_status=1, soc_limit=1, pack_state=2, dc_status=2,
                grid_state=1, soc_status=0, pack_num=1, grid_off_mode=0,
            ),
            # AC charge active / Normal / Charging / DC input / calibrating
            "WR2": _device(
                "WR2", soc=99, pv_input_w=0, output_w=0, battery_power_w=280,
                pack_input_w=0, pack_output_w=280, ac_charge_w=280, target_w=-280,
                allocated_target_w=-280, output_limit_w=0,
                ac_mode=1, ac_status=2, soc_limit=0, pack_state=1, dc_status=1,
                grid_state=1, soc_status=1, pack_num=2, input_limit_w=300,
                grid_off_mode=1,
            ),
            # AC output standby / Min-SoC protection / Standby / DC standby / grid down
            "WR3": _device(
                "WR3", soc=15, pv_input_w=0, output_w=0, battery_power_w=0,
                pack_output_w=0, target_w=0, output_limit_w=0,
                ac_mode=2, ac_status=0, soc_limit=2, pack_state=0, dc_status=0,
                grid_state=0, soc_status=0, pack_num=1, grid_off_mode=2,
            ),
            # Unknown firmware values -> "Unknown ... (value X)"
            "WR4": _device(
                "WR4", soc=50, pv_input_w=300, output_w=150, battery_power_w=140,
                target_w=150, output_limit_w=150,
                ac_mode=9, ac_status=9, soc_limit=7, pack_state=5, dc_status=4,
                grid_state=3, soc_status=4, pack_num=1,
            ),
        }

    if scenario == "offline-device":
        return {
            "WR1": _device(
                "WR1", soc=64, pv_input_w=1100, output_w=480, battery_power_w=600,
                pack_output_w=620, pack_input_w=20, target_w=480, output_limit_w=480,
            ),
            # Offline / stale device with intentionally missing telemetry.
            "WR2": _device(
                "WR2", online=False, soc=None, pv_input_w=None, output_w=None,
                battery_power_w=None, pack_output_w=None, pack_input_w=None,
                target_w=0, output_limit_w=0, fault_level=2, ac_mode=2, ac_status=0,
                dc_status=0, grid_state=0, pack_state=0, remain_minutes=None,
                voltage_v=None, temperature_c=None,
            ),
        }

    # normal / auth-readonly / write-mode share a healthy two-device system.
    return {
        "WR1": _device(
            "WR1", soc=62, pv_input_w=1200, output_w=320, battery_power_w=880,
            pack_output_w=900, pack_input_w=20, target_w=320, output_limit_w=320,
        ),
        "WR2": _device(
            "WR2", soc=57, pv_input_w=650, output_w=480, battery_power_w=170,
            pack_output_w=200, pack_input_w=30, target_w=480, output_limit_w=480,
            ac_mode=2, ac_status=1, dc_status=1,
        ),
    }


def _runtime(devices):
    runtime_devices = {}
    for name in devices:
        runtime_devices[name] = {
            "enabled": True,
            "max_power": 800,
            "offgrid_socket_mode": "off",
            "pv_priority_factor": 1.0,
            "ac_charge_enabled": False,
            "ac_discharge_enabled": True,
        }
    return {
        "system": {
            "enabled": True,
            "max_total_power": 800,
            "loop_interval": 5,
            "min_output_limit": 0,
            "grid_target_discharge_w": 0,
            "grid_target_charge_w": 0,
        },
        "winter": {"enabled": False},
        "diagnostics": {"frost_recorder": True, "frost_recorder_location": "ram"},
        "ac_charge_control": {"enabled": False},
        "devices": runtime_devices,
        "_limits": {
            **effective_limits(),
            "devices": {name: 800 for name in devices},
            "fallback_device_max_power": 800,
            "device_settings_offered": preview_device_settings(devices),
            "catalogue_defaults": catalogue_runtime_defaults(),
        },
    }


def preview_device_settings(devices):
    """The first inverter has a light and a fan, as a SolarFlow 800 Pro 2 does."""

    names = list(devices)
    return {name: ["light", "fan"] if index == 0 else [] for index, name in enumerate(names)}


def _lerp_curve(hour, points):
    """Piecewise-linear interpolation over sorted ``(hour, value)`` control
    points, clamped at both ends. Deterministic helper for the SoC profile."""
    if hour <= points[0][0]:
        return points[0][1]
    if hour >= points[-1][0]:
        return points[-1][1]
    for i in range(1, len(points)):
        h0, v0 = points[i - 1]
        h1, v1 = points[i]
        if hour <= h1:
            t = (hour - h0) / (h1 - h0) if h1 > h0 else 0.0
            return v0 + (v1 - v0) * t
    return points[-1][1]


def _history(snapshot, points=96, now=None):
    """Synthetic but lively ~24h history (15-min steps) for the preview charts.

    Models how the EMS keeps the **grid meter** near zero: while a source is
    available (PV by day, or a charged battery), it balances the house load via
    solar/battery so the grid line just wobbles around ~-5 W. Only when **both**
    PV is absent **and** the battery is empty (a pre-dawn window here, after the
    overnight discharge drains the pack) does the grid rise up to the full home
    load -- because no energy source is feeding in, the meter must cover
    everything. Battery, inverter output and SoC follow the same balance, and the
    grid series is derived from it (grid = home - pv + battery). Fully
    deterministic (no RNG) so the live preview and screenshots stay reproducible.
    """

    # SoC drains overnight (battery serving the house), bottoms out empty in the
    # pre-dawn hours, then recharges from the PV surplus and plateaus midday.
    soc_curve = [
        (0.0, 30.0), (2.5, 12.0), (4.0, 5.0), (5.5, 5.0), (8.0, 45.0),
        (12.0, 84.0), (15.5, 96.0), (20.0, 84.0), (24.0, 32.0),
    ]

    items = []
    step = 900  # 15 minutes
    span = points * step
    now = time.time() if now is None else now
    for index in range(points):
        frac = index / (points - 1) if points > 1 else 0.0
        hour = frac * 24.0
        # PV: bell over daylight (~05:30-20:30) with two ripple frequencies to
        # mimic passing clouds.
        daylight = max(0.0, math.sin(math.pi * min(1.0, max(0.0, (hour - 5.5) / 15.0))))
        clouds = 1.0 - 0.30 * max(0.0, math.sin(index * 0.8)) - 0.14 * max(0.0, math.sin(index * 2.3))
        pv = max(0.0, 2100.0 * daylight * clouds)
        # Home load: fairly steady base + morning(~07:30) and evening(~19:00)
        # bumps + a gentle ripple so the "home level" reads as a clear line.
        morning = math.exp(-((hour - 7.5) ** 2) / 3.0)
        evening = math.exp(-((hour - 19.0) ** 2) / 5.0)
        home = 480.0 + 180.0 * morning + 240.0 * evening + 45.0 * math.sin(index * 0.7)
        home = max(360.0, home)
        # SoC profile (independent design curve, qualitatively tracks the flows).
        soc = max(5.0, min(100.0, _lerp_curve(hour, soc_curve) + 1.5 * math.sin(index * 0.5)))

        # A source is "available" when PV is producing or the battery still holds
        # charge. With no source the meter must carry the whole house.
        source_available = pv > 30.0 or soc > 10.0
        if source_available:
            # EMS balances PV + battery to the load: the grid meter only wobbles
            # around ~-5 W (between roughly -10 and +10 W).
            grid = -2.0 + 5.0 * math.sin(index * 0.7) + 3.0 * math.sin(index * 1.9 + 0.6)
            grid = max(-10.0, min(10.0, grid))
        else:
            # No PV and an empty battery: the grid rises to the full home load
            # (PV, if any, shaves a little off it).
            grid = home - pv
        # Battery follows from the same energy balance (positive == charging).
        battery = grid - home + pv
        # Inverter output = house load served locally; drops to 0 when the meter
        # is covering everything (grid == home), capped at the system limit.
        output = max(0.0, min(800.0, home - max(0.0, grid)))
        items.append(
            {
                **snapshot,
                "timestamp": time.strftime(
                    "%Y-%m-%dT%H:%M:%S+00:00",
                    time.gmtime(now - (span - index * step)),
                ),
                "pv_total_w": round(pv, 1),
                "inverter_output_w": round(output, 1),
                "home_load_w": round(home, 1),
                "battery_power_w": round(battery, 1),
                "grid_power_w": round(grid, 1),
                "average_soc": round(soc, 2),
            }
        )
    return items


_PREVIEW_BATTERY_STATES = ("heat_state", "low_temp", "ac_input", "winter_hold", "derate", "error_flag")
_PREVIEW_BATTERY_VALUES = (
    "device_temp", "device_voltage", "min_soc", "winter_target", "charge_avail", "discharge_avail", "input_limit",
    "pack_temp_max", "cell_low",
)
PREVIEW_WINTER_DEVICE_SERIES = ("pv", "ac_charge", "battery", "output", "soc")
_PREVIEW_SUNRISE, _PREVIEW_SUNSET, _PREVIEW_HOLD_END = 7.5, 16.5, 9.5
_PREVIEW_HEAT_START, _PREVIEW_HEAT_END = 7.0, 7.4
_PREVIEW_PACK_SERIES = (
    "pack_temp", "pack_soc", "pack_voltage", "pack_current", "pack_power", "cell_min", "cell_max", "cell_spread",
)


def preview_battery_series(series):
    """Whether the preview answers ``series`` as one of the Analytics batteries view's."""

    kind, _, pack = str(series).partition(":")
    if kind in _PREVIEW_PACK_SERIES:
        return pack.isdigit() and 1 <= int(pack) <= 16
    return not pack and series in _PREVIEW_BATTERY_STATES + _PREVIEW_BATTERY_VALUES


def preview_device_series(series):
    """``(series, device)`` the preview answers for a ``<series>@<device>`` id, or None.

    The device's own line of a battery or winter series; the device's name is
    percent-encoded as the dashboard sends it.
    """

    base, separator, device = str(series).rpartition("@")
    if not separator or not device:
        return None
    if not (preview_battery_series(base) or base in PREVIEW_WINTER_DEVICE_SERIES):
        return None
    return base, unquote(device)


def preview_battery_value(series, hour):
    """A cold winter day for the Analytics batteries view, by the hour of the day in UTC.

    The packs fall below 0 °C after midnight, and the device derates while
    they are too cold, until it heats them from the grid before sunrise
    (``_preview_cold_temp``). Winter mode holds the device's output for the
    battery from sunrise until its charge is back at the minimum
    (``_preview_winter_device_value``). The packs discharge through the night and charge from the
    morning, about 320 W at most. Each further pack runs 0.7 °C warmer, its
    cells 10 mV lower, its charge 8 points lower and its power a tenth less.
    Deterministic, like the rest of the preview's history.
    """

    kind, _, pack = series.partition(":")
    if kind in PREVIEW_WINTER_DEVICE_SERIES:
        return _preview_winter_device_value(kind, hour)
    offset = int(pack) - 1 if pack else 0
    temp = _preview_cold_temp(hour)
    cold = temp < 0.0
    if kind == "pack_temp":
        return round(temp + 0.7 * offset, 1)
    if kind == "pack_temp_max":
        return round(temp + 0.7, 1)
    if kind == "pack_soc":
        return round(min(100.0, max(0.0, 55.0 + 25.0 * math.sin(2 * math.pi * (hour - 10.0) / 24.0) - 8.0 * offset)))
    if kind in ("cell_min", "cell_max"):
        low = 3.22 + 0.06 * math.sin(2 * math.pi * (hour - 13.0) / 24.0) - 0.01 * offset
        return round(low + (0.02 if kind == "cell_max" else 0.0), 3)
    if kind == "cell_spread":
        return 0.02
    if kind == "cell_low":
        return round(3.21 + 0.06 * math.sin(2 * math.pi * (hour - 13.0) / 24.0), 3)
    flow = round(320.0 * math.sin(2 * math.pi * (hour - 7.0) / 24.0) * (1.0 - 0.1 * offset))
    if kind == "pack_power":
        return flow
    if kind == "pack_voltage":
        return round(15 * (3.22 + 0.06 * math.sin(2 * math.pi * (hour - 13.0) / 24.0)) - 0.15 * offset, 2)
    if kind == "pack_current":
        return round(flow / 48.0, 1)
    values = {
        "heat_state": int(_PREVIEW_HEAT_START <= hour < _PREVIEW_HEAT_END),
        "low_temp": int(cold),
        "ac_input": 0,
        "winter_hold": int(_preview_winter_held(hour)),
        "derate": int(cold),
        "error_flag": 0,
        "device_temp": round(_preview_night_temp(hour) + 9.0, 1),
        "device_voltage": round(15 * (3.23 + 0.06 * math.sin(2 * math.pi * (hour - 13.0) / 24.0)), 2),
        "min_soc": 15,
        "winter_target": 25,
        "charge_avail": 0 if cold else 1200,
        "discharge_avail": 1200,
        "input_limit": 0,
    }
    return values[kind]


def _preview_cold_temp(hour):
    """The first pack's temperature on the batteries view's cold day, by the hour of the day in UTC.

    Below 0 °C from about 01:35 UTC until the device heats the packs from
    07:00 to 07:24, as measured on a real device, to 6 °C; they settle
    at 4.5 °C and warm with the day from 13:00.
    """

    night = _preview_night_temp(hour)
    if hour < _PREVIEW_HEAT_START or hour > 13.0:
        return round(night, 1)
    if hour < _PREVIEW_HEAT_END:
        start = _preview_night_temp(_PREVIEW_HEAT_START)
        return round(start + (6.0 - start) * (hour - _PREVIEW_HEAT_START) / (_PREVIEW_HEAT_END - _PREVIEW_HEAT_START), 1)
    return round(max(night, 4.5, 6.0 - 7.5 * (hour - _PREVIEW_HEAT_END)), 1)


def _preview_night_temp(hour):
    """The cold day's air the packs follow while nothing heats them, about 2.5 °C ± 4 °C, warmest at 17:00 UTC."""

    return 2.5 + 4.0 * math.sin(2 * math.pi * (hour - 11.0) / 24.0)


def _preview_winter_soc(hour):
    """The battery's state of charge on the batteries view's cold day, in whole percent."""

    points = (
        (0.0, 15.0), (_PREVIEW_HEAT_START, 12.0), (_PREVIEW_SUNRISE, 12.0), (_PREVIEW_HOLD_END, 15.0),
        (_PREVIEW_SUNSET, 40.0), (17.0, 40.0), (24.0, 15.0),
    )
    for (start, low), (end, high) in zip(points, points[1:]):
        if start <= hour <= end:
            return round(low + (high - low) * (hour - start) / (end - start))
    return 15


def _preview_winter_held(hour):
    """Whether winter mode holds the output for the battery: from sunrise until the charge is back at the minimum, as ``ems.winter_reserve`` ends it."""

    return _PREVIEW_SUNRISE < hour < 12.0 and _preview_winter_soc(hour) < 15


def _preview_winter_device_value(kind, hour):
    """The device on the batteries view's cold day, by the hour of the day in UTC.

    The battery's charge fell below its minimum overnight and its packs
    below 0 °C. Before the sun comes up the device heats them with about
    80 W from the grid, which it reports as AC charging and as the battery's
    charge while the charge stays where it is, as measured on a real device.
    From sunrise at 07:30 winter mode holds the device's
    output for the battery, as ``ems.winter_reserve`` does, and the sun
    charges it, none of it from the grid, until its charge is back at the
    minimum at about 09:10, when the hold ends and the device gives power to
    the house. The battery feeds the house through the evening.
    """

    sun = 650.0 * math.sin(math.pi * (hour - _PREVIEW_SUNRISE) / (_PREVIEW_SUNSET - _PREVIEW_SUNRISE))
    sun = max(0.0, sun) if _PREVIEW_SUNRISE <= hour <= _PREVIEW_SUNSET else 0.0
    heating = _PREVIEW_HEAT_START <= hour < _PREVIEW_HEAT_END
    held = _preview_winter_held(hour)
    pv = round(sun)
    if held or not (pv or hour >= 17.0):
        output = 0
    else:
        output = min(pv, 300) if pv else 150
    if kind == "pv":
        return pv
    if kind == "output":
        return output
    if kind in ("battery", "ac_charge") and heating:
        return 80
    if kind == "battery":
        return pv - output
    if kind == "ac_charge":
        return 0
    return _preview_winter_soc(hour)


# Four metered consumers, by history key: the flow names the two drawing most.
_PREVIEW_CONSUMERS = {
    "washer": ("Washing machine", 420.0),
    "fridge": ("Fridge", 85.0),
    "office": ("Office", 60.0),
    "dishwasher": ("Dishwasher", 0.0),
}
# Each consumer's share of a period's home use, and the share of that it drew
# from the grid; the rest of the house stays unmeasured.
_PREVIEW_CONSUMER_SHARES = {
    "washer": (0.16, 0.22),
    "fridge": (0.09, 0.45),
    "office": (0.12, 0.30),
    "dishwasher": (0.07, 0.25),
}
# The preview's home use per month this year, for the consumers' months.
_PREVIEW_MONTH_HOME_KWH = (312.0, 284.0, 266.0, 231.0, 208.0, 196.0, 201.0, 207.0, 222.0, 251.0, 21.0, 0.0)
# A freezer that was removed in spring: its values stay in the long periods.
_PREVIEW_FORMER = ("freezer", "Freezer", 0.04, 0.35)
# The many-consumers scenario: a house that meters thirty things.
_MANY_CONSUMERS = (
    ("Heat pump", 1240.0), ("Wallbox", 920.0), ("Sauna", 0.0), ("Oven", 410.0),
    ("Washing machine", 380.0), ("Dryer", 260.0), ("Dishwasher", 0.0),
    ("Water heater", 180.0), ("Pool pump", 150.0), ("Fridge", 85.0),
    ("Freezer", 70.0), ("Server rack", 64.0), ("Office", 60.0), ("TV", 48.0),
    ("Ventilation", 36.0), ("Aquarium", 31.0), ("Router", 12.0),
    ("Sound system", 9.0), ("Game console", 0.0), ("Pond pump", 42.0),
    ("Garden lights", 0.0), ("Garage door", 3.0), ("E-bike", 0.0),
    ("Bathroom heater", 0.0), ("Workshop", 0.0), ("Coffee machine", 2.0),
    ("Kettle", 0.0), ("Toaster", 0.0), ("Microwave", 1.0), ("Hob", 0.0),
)


def _consumer_readings(home_w, hour=12.0, index=1, many=False):
    """The consumers at one moment: the washer runs late morning, the fridge cycles, the office works days."""

    if many:
        powers = {
            f"c{number:02d}": (name, watts * (0.8 + 0.2 * ((index + number) % 3)))
            for number, (name, watts) in enumerate(_MANY_CONSUMERS)
        }
    else:
        powers = {
            "washer": ("Washing machine", 420.0 if 9.5 <= hour <= 11.5 or hour == 12.0 else 2.0),
            "fridge": ("Fridge", 85.0 if index % 3 else 0.0),
            "office": ("Office", 60.0 if 8.0 <= hour <= 18.0 else 4.0),
            "dishwasher": ("Dishwasher", 0.0 if hour == 12.0 else (1100.0 if 20.0 <= hour <= 21.0 else 0.0)),
        }
    measured = sum(value for _name, value in powers.values())
    return (
        {key: {"name": name, "online": True, "power_w": round(value, 1)} for key, (name, value) in powers.items()},
        round(measured, 1),
        round(max(0.0, home_w - measured), 1),
    )


def _with_consumers(scenario, many=False):
    """The normal scenario with metered consumers, live, in the history and in every period."""

    snapshot = scenario["snapshot"]
    if many:
        snapshot["home_load_w"] = 5200.0
        snapshot["grid_power_w"] = round(5200.0 - (snapshot.get("inverter_output_w") or 0.0), 1)
    consumers, total, other = _consumer_readings(snapshot["home_load_w"], many=many)
    snapshot.update({"consumers": consumers, "consumer_total_w": total, "home_other_w": other})
    stats = snapshot["energy_stats"]
    price = stats["price_per_kwh"]
    today = _PREVIEW_CHANNEL_UNTIL
    rated = sum(watts for _name, watts in _MANY_CONSUMERS)
    shares = (
        {f"c{number:02d}": (0.8 * max(watts, 4.0) / rated, 0.3) for number, (_name, watts) in enumerate(_MANY_CONSUMERS)}
        if many
        else dict(_PREVIEW_CONSUMER_SHARES)
    )
    def split(home, former=False, scale=1.0):
        entries = [(key, consumers[key]["name"], share, grid_share, today) for key, (share, grid_share) in shares.items()]
        if former and not many:
            key, name, share, grid_share = _PREVIEW_FORMER
            entries.append((key, name, share, grid_share, "2026-04-12"))
        drawn = {}
        for number, (key, name, share, grid_share, last_date) in enumerate(entries):
            kwh = round(home * share * (scale if number % 2 else 1.0), 3)
            grid = round(kwh * grid_share, 3)
            drawn[key] = {
                "name": name,
                "last_date": last_date,
                "kwh": kwh,
                "grid_kwh": grid,
                "own_kwh": round(kwh - grid, 3),
                "cost": round(grid * price, 4),
                "saved": round((kwh - grid) * price, 4),
            }
        return drawn

    for period in ("today", "yesterday", "last_7_days", "last_4_weeks", "last_12_months", "lifetime"):
        home = stats[period]["channels"]["home_consumption"]["kwh"]
        stats[period]["consumers"] = split(home, former=period in ("last_12_months", "lifetime"))
    # The house's use per month of the year so far, the measured one where
    # the month has it: more in winter, the current month only begun; the
    # freezer drew until spring. The year adds its months up.
    year_total = {}
    for item in stats["monthly_current_year"]:
        measured = ((item.get("channels") or {}).get("home_consumption") or {}).get("kwh") or 0.0
        home = measured or _PREVIEW_MONTH_HOME_KWH[item["month"] - 1]
        item["consumers"] = split(home, former=item["month"] <= 4, scale=1.4 if item["month"] in (1, 2, 12) else 0.8)
        for key, value in item["consumers"].items():
            total = year_total.setdefault(key, {**value, "kwh": 0.0, "grid_kwh": 0.0, "own_kwh": 0.0, "cost": 0.0, "saved": 0.0})
            for field in ("kwh", "grid_kwh", "own_kwh", "cost", "saved"):
                total[field] = round(total[field] + value[field], 4)
    last_year = split(1310.0)
    for item in stats["yearly"]:
        item["consumers"] = year_total if item["year"] == 2026 else last_year
    # The long periods hold what the months and the years hold.
    lifetime = {key: dict(value) for key, value in year_total.items()}
    for key, value in last_year.items():
        total = lifetime.setdefault(key, {**value, "kwh": 0.0, "grid_kwh": 0.0, "own_kwh": 0.0, "cost": 0.0, "saved": 0.0})
        for field in ("kwh", "grid_kwh", "own_kwh", "cost", "saved"):
            total[field] = round(total[field] + value[field], 4)
    stats["last_12_months"]["consumers"] = year_total
    stats["lifetime"]["consumers"] = lifetime
    stats["consumer_peak_day"] = {"date": "2026-01-18", "consumers": split(14.2)}
    for index, item in enumerate(scenario["history"]):
        hour = 24.0 * index / max(1, len(scenario["history"]) - 1)
        if many:
            item["home_load_w"] = round(item["home_load_w"] + 4400.0, 1)
        consumers, total, other = _consumer_readings(item["home_load_w"], hour + 0.001, index, many=many)
        item.update({"consumers": consumers, "consumer_total_w": total, "home_other_w": other})
    return scenario


def _auth(scenario):
    if scenario == "write-mode":
        return {
            "auth_configured": True,
            "authenticated": True,
            "csrf_token": "preview-csrf-token",
            "write_mode_available": True,
            "write_mode_active": True,
        }
    if scenario == "auth-readonly":
        return {
            "auth_configured": True,
            "authenticated": False,
            "csrf_token": None,
            "write_mode_available": True,
            "write_mode_active": False,
        }
    return {
        "auth_configured": False,
        "authenticated": False,
        "csrf_token": None,
        "write_mode_available": False,
        "write_mode_active": False,
    }


# The profiles /api/diagnose answers, as dashboard/server.py names them.
DIAGNOSE_PROFILES = ("install", "deep", "hardware", "control", "control_quality")

_DIAGNOSE_OK_CHECKS = {"install": 14, "deep": 22, "hardware": 18, "control": 9, "control_quality": 11}


def diagnose_report(scenario, profile="hardware", now=None):
    """The preview's report for one diagnose profile.

    Every profile reads the environment and the config. The two that probe the
    devices (deep, hardware) carry the hardware section with WR2's timeout, the
    others that look at the installation carry the dashboard database's gap,
    and the control profiles look at the control loop instead. In the
    offline-device scenario WR2's silence is an error where a profile probes it
    and a warning where the control loop only leaves it out.
    """

    offline = scenario == "offline-device"
    control = profile in ("control", "control_quality")
    sections = [
        {"id": "environment", "title": "Environment", "status": "ok", "warnings": [], "errors": []},
        {"id": "config", "title": "Config", "status": "ok", "warnings": [], "errors": []},
    ]
    warnings = []
    errors = []
    root_causes = []

    if profile in ("deep", "hardware"):
        hardware = {
            "id": "hardware",
            "title": "Hardware",
            "status": "warning",
            "warnings": ["Zendure device WR2 read-only probe failed: TimeoutError"],
            "errors": [],
        }
        if offline:
            hardware["status"] = "error"
            hardware["errors"] = ["Zendure device WR2 is offline (no telemetry)."]
            errors.append("Zendure device WR2 is offline.")
            root_causes.append(
                {
                    "code": "device_offline",
                    "severity": "error",
                    "title": "Device offline",
                    "message": "WR2 did not respond to the read-only telemetry probe.",
                    "suggested_next_check": "Verify WR2 power, network, and local HTTP API access.",
                }
            )
        sections.append(hardware)

    if control:
        loop = {"id": "control", "title": "Control", "status": "ok", "warnings": [], "errors": []}
        if offline:
            loop["status"] = "warning"
            loop["warnings"] = ["WR2 sends no telemetry and gets no share of the target."]
            warnings.append("WR2 is left out of the distribution while it is offline.")
            root_causes.append(
                {
                    "code": "device_offline",
                    "severity": "warning",
                    "title": "Device offline",
                    "message": "WR2 sends no telemetry, so the EMS shares the target among the devices that answer.",
                    "suggested_next_check": "Verify WR2 power, network, and local HTTP API access.",
                }
            )
        sections.append(loop)
    else:
        sections.append(
            {
                "id": "dashboard",
                "title": "Dashboard",
                "status": "warning",
                "warnings": ["SQLite table snapshots latest row is older than 1 hour"],
                "errors": [],
            }
        )
        warnings.append("Dashboard database has no recent energy rows.")
        root_causes.append(
            {
                "code": "dashboard_data_gap",
                "severity": "warning",
                "title": "Dashboard data gap",
                "message": "The dashboard database is reachable, but recent telemetry rows are sparse.",
                "suggested_next_check": "Check the EMS loop and dashboard write interval.",
            }
        )

    if profile in ("deep", "hardware"):
        warnings.append("WR2 read-only probe returned a transient timeout.")

    states = [section["status"] for section in sections]
    status = "error" if "error" in states else "warning" if "warning" in states else "ok"
    return {
        "schema_version": 1,
        "profile": profile,
        "status": status,
        "diagnosis": {
            "version": 1,
            "timestamp": _timestamp(now),
            "status": status,
            "metrics": {
                "ok": _DIAGNOSE_OK_CHECKS[profile],
                "warning": len(warnings),
                "error": len(errors),
                "devices": 2,
            },
            "warnings": warnings,
            "errors": errors,
            "root_causes": root_causes,
            "sections": sections,
        },
    }


def _logs(scenario):
    lines = [
        (1, "INFO", "ems.startup event=startup dry_run=false simulation=false dashboard=true"),
        (2, "INFO", "dashboard_started host=127.0.0.1 port=8767 https=false"),
        (3, "INFO", "control_cycle filtered_load_w=792 target_total_w=800 commanded_total_w=800"),
        (4, "DEBUG", "allocation device=WR1 pv_input_w=1200 target_w=320 decision=deadband"),
        (5, "DEBUG", "allocation device=WR2 pv_input_w=650 target_w=480 decision=send"),
        (6, "WARNING", "diagnose hardware probe timeout device=WR2 endpoint=/properties/report"),
        (7, "INFO", "event=dashboard_log_level_changed level=DEBUG"),
        (8, "INFO", "runtime_state_saved path=data/runtime-state.json"),
        (9, "INFO", "control_cycle filtered_load_w=804 target_total_w=800 commanded_total_w=800"),
        (10, "INFO", "grid_meter_recovered type=shelly power_w=804"),
    ]
    if scenario == "offline-device":
        lines.append((11, "ERROR", "device_probe_failed device=WR2 reason=timeout endpoint=/properties/report"))
        lines.append((12, "WARNING", "device_marked_offline device=WR2 missed_cycles=4"))
    return lines


def scale_devices(devices, count):
    """Return exactly ``count`` devices, cycling the scenario's own shapes.

    Benchmarks need a device count as an independent variable; the per-device
    render cost is what scales. Values are nudged per copy so no two devices are
    byte-identical, which would let a renderer dedupe work a real install has.
    """

    if count is None or count <= 0:
        return devices
    names = list(devices)
    if not names:
        return devices

    scaled = {}
    for index in range(count):
        source = devices[names[index % len(names)]]
        name = f"WR{index + 1}"
        copy = dict(source)
        copy["name"] = name
        for field, step in (("soc", 3), ("pv_input_w", 40), ("output_w", 15)):
            if isinstance(copy.get(field), (int, float)):
                copy[field] = copy[field] + step * index
        copy["pv_inputs_w"] = _pv_inputs(copy.get("pv_input_w"))
        scaled[name] = copy
    return scaled


def build_scenario(scenario=DEFAULT_SCENARIO, device_count=None, freeze_timestamp=False, now=None):
    """Return all synthetic preview payloads for one scenario."""

    if scenario not in SCENARIOS:
        raise ValueError(
            f"unknown scenario {scenario!r}; choose one of {', '.join(SCENARIOS)}"
        )

    devices = scale_devices(_devices_for(scenario), device_count)
    for name, offered in preview_device_settings(devices).items():
        if offered:
            devices[name]["settings"] = {
                "light": {"label": "Light", "reported": "On", "desired": None, "reported_value": "on", "desired_value": None},
                "fan": {"label": "Fan", "reported": "Auto", "desired": None, "reported_value": "auto", "desired_value": None},
            }
    # Grid is held very close to zero (-5 W) to show the EMS regulating tightly
    # against the house load; an offline device breaks that balance.
    grid_power_w = 120 if scenario == "offline-device" else -5
    # 800 W out, 600 W charged, 200 W house: the meter reads zero.
    if scenario == "ac-charging":
        grid_power_w = 0
    snapshot = _snapshot(devices, grid_power_w=grid_power_w)
    # An unchanging timestamp is the A/B partner for the de-duplication work:
    # the server keeps sending, and a correct client stops re-rendering.
    if freeze_timestamp:
        snapshot["timestamp"] = FROZEN_TIMESTAMP
    built = {
        "name": scenario,
        "snapshot": snapshot,
        "runtime": _runtime(devices),
        "history": _history(snapshot, now=now),
        "auth": _auth(scenario),
        "diagnose": diagnose_report(scenario, now=now),
        "logs": _logs(scenario),
    }
    if scenario in ("consumers", "many-consumers"):
        return _with_consumers(built, many=scenario == "many-consumers")
    return built

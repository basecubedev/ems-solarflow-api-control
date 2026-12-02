# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one path every runtime-state edit takes.

emsctl, the dashboard, the Admin's config->runtime mirror and the scheduler
change operator values only through these commands and writers: one whitelist,
one set of validators, one writer that re-reads the file before it saves.
"""

import copy
import functools
import json
import logging
import math
import os
import re
import threading
from dataclasses import dataclass

from ems import device_settings
from ems.config import (
    BATTERY_CARE_MAX_PERCENT,
    BATTERY_CARE_MAX_POINTS,
    BATTERY_CARE_MAX_WATTS,
    FORECAST_BOUNDS,
    FORECAST_DEFAULTS,
    GRID_TARGET_MAX_W,
    section_at,
)
from ems.config import OFFGRID_SOCKET_MODES as FIRMWARE_OFFGRID_SOCKET_MODES
from ems.config_catalog import SECTION_REQUIRES, STEPPER_BAR_RANGES
from ems.logging_utils import log_event
from ems.winter_policies import MAX_RAISE_ABOVE_SOC


OFFGRID_SOCKET_MODES = tuple(reversed(FIRMWARE_OFFGRID_SOCKET_MODES))
GENERIC_MAX_POWER_W = 5000
DEVICE_MAXIMUM = "max"

SYSTEM_FIELDS = {
    "enabled": ("bool", None),
    "max_total_power": ("int", (0, GENERIC_MAX_POWER_W)),
    "loop_interval": ("int", (1, 3600)),
    "min_output_limit": ("int", (0, GENERIC_MAX_POWER_W)),
    "grid_target_discharge_w": ("int", (-GRID_TARGET_MAX_W, GRID_TARGET_MAX_W)),
    "grid_target_charge_w": ("int", (-GRID_TARGET_MAX_W, GRID_TARGET_MAX_W)),
    "deadband": ("int", (0, 500)),
    "redistribute_clamped_power": ("bool", None),
    "pv_kwp_weighting": ("bool", None),
    "battery_kwh_weighting": ("bool", None),
    "pv_charge_balance_enabled": ("bool", None),
    "pv_charge_balance_strength": ("float", (0.0, 1.0)),
    "pv_charge_balance_deadband_percent": ("float", (0.0, 100.0)),
    "pv_charge_balance_full_bias_percent": ("float", (0.0, 100.0)),
    "soc_reconcile_interval": ("int", (1, 3600)),
}

OUTPUT_CONTROL_SECTION = "system.output_control"

DEVICE_FIELDS = {
    "enabled": ("bool", None),
    "max_power": ("int", (0, GENERIC_MAX_POWER_W)),
    "offgrid_socket_mode": ("enum", OFFGRID_SOCKET_MODES),
    "pv_priority_factor": ("float", (0.01, 100.0)),
    # Stopping a device drawing from the grid must not need a restart.
    "ac_charge_enabled": ("bool", None),
    "ac_discharge_enabled": ("bool", None),
}

DEVICE_AC_FIELDS = {
    "runtime_role": ("enum", ("ac_output", "ac_input")),
    "ac_charge_power_w": ("int_or_max", (0, GENERIC_MAX_POWER_W)),
}

RUNTIME_BAR_RANGES = {
    "devices[].ac_charge_power_w": (0, 2400),
}

DEVICE_SETTING_FIELDS = {
    setting.key: ("setting", setting.words) for setting in device_settings.SETTINGS
}

WRITABLE_DEVICE_FIELDS = {**DEVICE_FIELDS, **DEVICE_AC_FIELDS, **DEVICE_SETTING_FIELDS}

TIME_OF_DAY = re.compile(r"([0-9]{1,2}):([0-9]{2})")

SECTION_FIELDS = {
    "winter": {
        "enabled": ("bool", None),
        "months": ("month_list", (1, 12)),
        "summer_min_soc": ("int", (0, 100)),
        "winter_min_soc": ("int", (0, 100)),
        "ramp_step_percent": ("int", (1, MAX_RAISE_ABOVE_SOC)),
        "adjust_hour": ("int", (0, 23)),
    },
    OUTPUT_CONTROL_SECTION: {
        "load_deadband_w": ("int", (0, 500)),
        "target_deadband_w": ("int", (0, 500)),
        "filter_enabled": ("bool", None),
        "filter_method": ("enum", ("median_ema",)),
        "median_window": ("int", (1, 60)),
        "ema_alpha": ("float", (0.0, 1.0)),
        "sign_change_fast_response_enabled": ("bool", None),
        "sign_change_threshold_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "sign_change_filter_reset_factor": ("float", (0.0, 10.0)),
        "ramp_enabled": ("bool", None),
        "ramp_up_w_per_cycle": ("int", (0, GENERIC_MAX_POWER_W)),
        "ramp_down_w_per_cycle": ("int", (0, GENERIC_MAX_POWER_W)),
        "device_ramp_enabled": ("bool", None),
        "device_ramp_up_w_per_cycle": ("int", (0, GENERIC_MAX_POWER_W)),
        "device_ramp_down_w_per_cycle": ("int", (0, GENERIC_MAX_POWER_W)),
        "large_import_bypass_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "large_export_bypass_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "bypass_ramp_multiplier": ("float", (0.0, 10.0)),
        "telemetry_max_age_seconds": ("float", (0.0, 600.0)),
        "stale_telemetry_ramp_factor": ("float", (0.0, 1.0)),
        "write_dead_time_seconds": ("float", (0.0, 10.0)),
        "direction_change_dead_time_seconds": ("float", (0.0, 10.0)),
    },
    "ac_charge_control": {
        "enabled": ("bool", None),
        "charge_start_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "charge_hysteresis_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "entry_confirm_cycles": ("int", (1, 100)),
        "entry_window_cycles": ("int", (1, 100)),
        "exit_confirm_cycles": ("int", (1, 100)),
        "exit_import_w": ("int", (0, GENERIC_MAX_POWER_W)),
        "min_device_charge_w": ("int", (1, 1000)),
        "hold_charge_w": ("int", (1, 500)),
        "max_charge_entries_per_hour": ("int", (1, 120)),
        "surplus_export_devices": ("int", (0, 4)),
        "surplus_export_min_headroom_percent": ("int", (0, 100)),
        "surplus_export_hold_minutes": ("int", (0, 1440)),
    },
    "battery_care": {
        "enabled": ("bool", None),
        "summer_full_points": ("int", (0, BATTERY_CARE_MAX_POINTS)),
        "winter_full_points": ("int", (0, BATTERY_CARE_MAX_POINTS)),
        "pv_only_points": ("int", (0, BATTERY_CARE_MAX_POINTS)),
        "min_discharge_w": ("int", (0, BATTERY_CARE_MAX_WATTS)),
        "pv_margin_percent": ("int", (0, BATTERY_CARE_MAX_PERCENT)),
        "pv_margin_min_w": ("int", (0, BATTERY_CARE_MAX_WATTS)),
    },
    "battery_full_charge_assist": {
        "enabled": ("bool", None),
        "interval_days": ("int", (1, 90)),
        "assist_window_days": ("int", (0, 30)),
        "assist_start_soc": ("int", (0, 100)),
        "force_time": ("time", None),
        "ac_charge_power": ("int", (0, 2400)),
        "enable_ac_charge_mode": ("bool", None),
    },
    "forecast": {
        "enabled": ("bool", None),
        "latitude": ("coordinate", 90.0),
        "longitude": ("coordinate", 180.0),
        "place_name": ("name_or_none", None),
        "nominatim_enabled": ("bool", None),
        "nominatim_url": ("url_or_none", None),
        "history_days": ("int", FORECAST_BOUNDS["history_days"]),
        "level_full_probability": ("float", FORECAST_BOUNDS["level_full_probability"]),
        "level_unlikely_probability": ("float", FORECAST_BOUNDS["level_unlikely_probability"]),
        "level_surplus_kwh": ("float", FORECAST_BOUNDS["level_surplus_kwh"]),
        "surplus_window_w": ("int", FORECAST_BOUNDS["surplus_window_w"]),
    },
    "forecast.publish": {
        "enabled": ("bool", None),
        "broker": ("name_or_none", None),
        "interval_seconds": ("int", FORECAST_BOUNDS["publish.interval_seconds"]),
    },
}

SUBSECTIONS = frozenset(name for name in SECTION_FIELDS if "." in name)
CAP_PAIRED_SYSTEM_KEYS = frozenset({"max_total_power"})
INSTALLATION_DEVICE_KEYS = frozenset({"enabled", "max_power"})
OPERATION_SETTING_PATHS = frozenset(
    {f"system.{key}" for key in SYSTEM_FIELDS if key not in CAP_PAIRED_SYSTEM_KEYS}
    | {f"{section}.{key}" for section, fields in SECTION_FIELDS.items() for key in fields}
)
OPERATION_DEVICE_KEYS = frozenset(key for key in DEVICE_FIELDS if key not in INSTALLATION_DEVICE_KEYS)


class RuntimeWriteError(ValueError):
    pass


@dataclass(frozen=True)
class RuntimeCommand:
    """An emsctl-named edit: the key it sets and the value, fixed or given."""

    key: str
    value: object = None
    choices: tuple = ()


SYSTEM_COMMANDS = {
    "enable": RuntimeCommand("enabled", True),
    "disable": RuntimeCommand("enabled", False),
    "max-power": RuntimeCommand("max_total_power"),
    "loop-interval": RuntimeCommand("loop_interval"),
    "min-output-limit": RuntimeCommand("min_output_limit"),
    "grid-target-discharge": RuntimeCommand("grid_target_discharge_w"),
    "grid-target-charge": RuntimeCommand("grid_target_charge_w"),
}

DEVICE_COMMANDS = {
    "enable": RuntimeCommand("enabled", True),
    "disable": RuntimeCommand("enabled", False),
    "max-power": RuntimeCommand("max_power"),
    "offgrid": RuntimeCommand("offgrid_socket_mode"),
    "pv-priority-factor": RuntimeCommand("pv_priority_factor"),
    "ac-mode": RuntimeCommand(
        "runtime_role", choices=(("output", "ac_output"), ("input", "ac_input"))
    ),
    "ac-charge": RuntimeCommand("ac_charge_enabled", choices=(("on", True), ("off", False))),
    "ac-discharge": RuntimeCommand("ac_discharge_enabled", choices=(("on", True), ("off", False))),
    "ac-charge-power": RuntimeCommand("ac_charge_power_w"),
    **{
        setting.command: RuntimeCommand(setting.key)
        for setting in device_settings.SETTINGS
    },
}

SECTION_COMMANDS = {
    "enable": RuntimeCommand("enabled", True),
    "disable": RuntimeCommand("enabled", False),
}

SECTION_COMMAND_TABLES = {
    "battery_care": {
        **SECTION_COMMANDS,
        "summer-full": RuntimeCommand("summer_full_points"),
        "winter-full": RuntimeCommand("winter_full_points"),
        "pv-only": RuntimeCommand("pv_only_points"),
        "min-discharge": RuntimeCommand("min_discharge_w"),
        "pv-margin": RuntimeCommand("pv_margin_percent"),
        "pv-margin-min": RuntimeCommand("pv_margin_min_w"),
    },
}

EMSCTL_SCOPES = {
    "system": "system",
    "device": "device",
    "winter": "winter",
    "ac-charge": "ac_charge_control",
    "battery-care": "battery_care",
    "full-charge-assist": "battery_full_charge_assist",
    "forecast": "forecast",
}


def emsctl_line(scope, action, value=None, *, device=None):
    """The emsctl command line that runs ``action`` in ``scope``."""

    command = next((name for name, named in EMSCTL_SCOPES.items() if named == scope), None)
    if command is None:
        raise RuntimeWriteError(f"unsupported runtime scope {scope}")
    words = ["emsctl", command, *([device] if device else []), action]
    if value is not None:
        words.append(str(value))
    return " ".join(words)


def runtime_command(scope, action):
    """The command ``action`` names in ``scope``: system, device or a section."""

    if scope == "system":
        table = SYSTEM_COMMANDS
    elif scope == "device":
        table = DEVICE_COMMANDS
    elif scope in SECTION_FIELDS and scope not in SUBSECTIONS:
        table = SECTION_COMMAND_TABLES.get(scope, SECTION_COMMANDS)
    else:
        raise RuntimeWriteError(f"unsupported runtime scope {scope}")
    if action not in table:
        raise RuntimeWriteError(f"unknown {scope} command {action}")
    return table[action]


def command_values(scope, action, value=None):
    """The runtime values a command sets, before validation."""

    command = runtime_command(scope, action)
    if command.value is not None:
        if value is not None:
            raise RuntimeWriteError("does not take a value")
        return {command.key: command.value}
    if value is None or (isinstance(value, str) and not value.strip()):
        raise RuntimeWriteError("requires a value")
    if not command.choices:
        return {command.key: value}
    choices = dict(command.choices)
    word = str(value).strip().lower()
    if word not in choices:
        allowed = " or ".join(repr(choice) for choice in choices)
        raise RuntimeWriteError(f"value must be {allowed}")
    return {command.key: choices[word]}


def validate_command(scope, action, value=None, *, device=None, validation_context=None):
    """The values a command would save, validated, without saving them."""

    payload = command_values(scope, action, value)
    if scope == "system":
        return validate_system_values(payload, validation_context)
    if scope == "device":
        return validate_device_values(device, payload, validation_context)
    return validate_section_values(scope, payload)


def run_command(
    runtime_state, scope, action, value=None, *, device=None, validation_context=None, source
):
    """Validate and save one command; ``source`` names the caller."""

    return run_commands(
        runtime_state, scope, ((action, value),), device=device,
        validation_context=validation_context, source=source,
    )


def run_commands(runtime_state, scope, commands, *, device=None, validation_context=None, source):
    """Validate several commands of one scope together and save them in one write.

    All or nothing: a refused value leaves every other one unwritten.
    """

    payload = {}
    for action, value in commands:
        payload.update(command_values(scope, action, value))
    if scope == "system":
        return apply_system_update(runtime_state, payload, validation_context, source=source)
    if scope == "device":
        return apply_device_update(
            runtime_state, device, payload, validation_context, source=source
        )
    return apply_section_update(
        runtime_state, scope, payload, validation_context, source=source
    )


PRIVATE_RUNTIME_VALUES = (("forecast", "latitude"), ("forecast", "longitude"), ("forecast", "place_name"))
"""Runtime values the dashboard never serves: the installation's place and its name, which only the Admin console shows."""


def public_update(result):
    """A section write's answer as the dashboard sends it: without ``PRIVATE_RUNTIME_VALUES``."""

    answer = copy.deepcopy(result) if isinstance(result, dict) else {}
    for section, key in PRIVATE_RUNTIME_VALUES:
        block = section_at(answer, section)
        if isinstance(block, dict):
            block.pop(key, None)
    return answer


def runtime_payload(runtime_state):
    """The runtime state as the dashboard serves it, signed out too: without ``PRIVATE_RUNTIME_VALUES``."""

    if runtime_state is None:
        return {}
    snapshot = getattr(runtime_state, "snapshot", None)
    if callable(snapshot):
        payload = snapshot()
    else:
        data = getattr(runtime_state, "data", None)
        payload = copy.deepcopy(data) if isinstance(data, dict) else {}
    for section, key in PRIVATE_RUNTIME_VALUES:
        block = section_at(payload, section) if isinstance(payload, dict) else None
        if isinstance(block, dict):
            block.pop(key, None)
    return payload


def apply_system_update(runtime_state, payload, validation_context=None, *, source):
    values = _validate_payload(
        payload,
        _system_fields(validation_context),
    )
    section = _update_section(runtime_state, "system", values)
    _log_update(source, "system", values)
    return {"system": section}


def apply_section_update(
    runtime_state, section_name, payload, validation_context=None, *, source
):
    """Write validated values into a runtime section such as ``winter``."""

    if section_name not in SECTION_FIELDS:
        raise RuntimeWriteError(f"unsupported runtime section {section_name}")
    values = _validate_payload(payload, SECTION_FIELDS[section_name])
    refuse_without_required(section_name, values, validation_context)

    def check(held):
        refuse_crossed_levels(section_name, values, held)
        forget_moved_place_name(section_name, values, held)

    section = _update_section(runtime_state, section_name, values, check=check)
    _log_update(source, section_name, values)
    return {section_name: section}


def forget_moved_place_name(section_name, values, held):
    """A coordinate that moves the forecast's place clears the name the place search gave it, unless the write names the place itself.

    ``held`` is the section as it stands; ``values`` gains ``place_name: None``.
    """

    if section_name != "forecast" or "place_name" in values:
        return
    held = held if isinstance(held, dict) else {}
    if any(key in values and values[key] != held.get(key) for key in ("latitude", "longitude")):
        values["place_name"] = None


def apply_device_update(
    runtime_state, device_name, payload, validation_context=None, *, source
):
    values = validate_device_values(device_name, payload, validation_context)
    if "runtime_role" in values:
        values["runtime_role_reason"] = source
    try:
        device = _update_device(runtime_state, device_name, values)
    except KeyError as exc:
        raise RuntimeWriteError(str(exc).strip("'")) from exc
    except ValueError as exc:
        raise RuntimeWriteError(str(exc)) from exc
    _log_update(source, "device", values, device=device_name)
    return {"device": device_name, "state": device}


def apply_configured_device_update(
    runtime_state, name, identity, payload, validation_context=None, *, source
):
    """apply_device_update for a device as config names it, by name and serial.

    The runtime entry is the one the device owns by the EMS's start rule, found
    under the file lock, so a rename or a name swap that the running EMS has not
    loaded yet still reaches the device it means. The values are validated
    against the config's device, whose name the validation context carries.
    """

    values = validate_device_values(name, payload, validation_context)
    if "runtime_role" in values:
        values["runtime_role_reason"] = source
    try:
        entry_name, device = runtime_state.update_configured_device(name, identity, values)
    except KeyError as exc:
        raise RuntimeWriteError(str(exc).strip("'")) from exc
    except ValueError as exc:
        raise RuntimeWriteError(str(exc)) from exc
    _log_update(source, "device", values, device=entry_name)
    return {"device": entry_name, "state": device}


def create_configured_device(runtime_state, name, identity, values, validation_context=None, *, source):
    """Give a device a save adds its runtime entry ``values`` (ems.runtime_devices.new_runtime_entry); return the entry's name.

    Validated as apply_configured_device_update validates a change, against
    the config being saved; the serial is stamped as ``identity``. Written
    under the file lock by RuntimeState.create_configured_device, which
    names the cases it refuses; an entry the device owns by its name alone
    is one, since the next start gives that entry its own values.
    """

    payload = {key: value for key, value in values.items() if key != "identity"}
    checked = validate_device_values(name, payload, validation_context)
    if "runtime_role" in checked:
        checked["runtime_role_reason"] = source
    if identity is not None:
        checked["identity"] = identity
    try:
        entry_name = runtime_state.create_configured_device(name, identity, checked)
    except ValueError as exc:
        raise RuntimeWriteError(str(exc)) from exc
    if entry_name is None:
        raise RuntimeWriteError(f"runtime entry {name} changed since the review; reload and review again")
    _log_update(source, "device", checked, device=entry_name)
    return entry_name


def _log_update(source, scope, values, device=None):
    where = {"device": device} if device else {}
    private = {key for section, key in PRIVATE_RUNTIME_VALUES if section == scope}
    log_event(
        logging.INFO,
        "runtime_values_updated",
        source=source,
        scope=scope,
        changed=",".join(
            f"{key}={'<private>' if key in private and values[key] is not None else values[key]}" for key in sorted(values)
        ),
        **where,
    )


def refuse_without_required(section_name, values, validation_context):
    """Refuse switching on a section whose installation section is off (``SECTION_REQUIRES``).

    The forecast learns from InfluxDB and keeps its weather there, so it is
    switched on only while ``influxdb.enabled`` holds in the config the
    validation context was built from; a context that does not say refuses.
    """

    needed = SECTION_REQUIRES.get(section_name)
    if needed is None or values.get("enabled") is not True:
        return
    switched_on = validation_context.get("sections_on") if isinstance(validation_context, dict) else None
    if not isinstance(switched_on, (set, frozenset, list, tuple)) or needed not in switched_on:
        raise RuntimeWriteError(f"{section_name} needs {needed}: switch on {needed} first")


FORECAST_LEVEL_PAIR = ("level_unlikely_probability", "level_full_probability")


def refuse_crossed_levels(section_name, values, held=None):
    """Refuse forecast day levels whose chances cross: a poor day's chance stays below a good day's.

    Checked where ``values`` name either; ``held`` is the section as it
    stands, and a chance neither holds as a number reads as its default.
    """

    if section_name != "forecast" or not set(FORECAST_LEVEL_PAIR) & set(values):
        return
    held = held if isinstance(held, dict) else {}

    def chance(key):
        value = values.get(key, held.get(key))
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else FORECAST_DEFAULTS[key]

    unlikely, full = (chance(key) for key in FORECAST_LEVEL_PAIR)
    if unlikely >= full:
        raise RuntimeWriteError(f"level_unlikely_probability ({unlikely}) must stay below level_full_probability ({full})")


def validate_system_values(payload, validation_context=None):
    """Validated ``system`` values; the one rule set every runtime writer uses."""

    return _validate_payload(payload, _system_fields(validation_context))


def validate_section_values(section_name, payload):
    """Validated values for a runtime section such as ``winter``."""

    if section_name not in SECTION_FIELDS:
        raise RuntimeWriteError(f"unsupported runtime section {section_name}")
    return _validate_payload(payload, SECTION_FIELDS[section_name])


def validate_device_values(device_name, payload, validation_context=None):
    """Validated per-device values, including the AC role, charge power and settings.

    AC charging is refused for a device the EMS cannot switch: over MQTT the
    acMode is not reconciled, so ``ac_input`` would only stop output
    regulation and leave the device feeding in at its last limit. A device
    setting is refused there too: over MQTT the EMS writes none.
    """

    if isinstance(payload, dict) and not ac_role_supported(
        device_name, validation_context
    ):
        refused = sorted(
            key
            for key in set(payload) & set(DEVICE_AC_FIELDS)
            if not _back_to_ac_output(key, payload[key])
        )
        if refused:
            raise RuntimeWriteError(
                f"{refused[0]} is not available for {device_name}: it is "
                "connected over MQTT, where the EMS cannot switch the AC mode"
            )
        refused = sorted(
            key
            for key in set(payload) & set(DEVICE_SETTING_FIELDS)
            if not _unmanaged(payload[key])
        )
        if refused:
            raise RuntimeWriteError(
                f"{refused[0]} is not available for {device_name}: it is "
                "connected over MQTT, where the EMS writes no device settings"
            )
    return _validate_payload(payload, writable_fields("devices", device=device_name, validation_context=validation_context))


def writable_fields(scope, *, device=None, validation_context=None):
    """The kind and rule of each value a scope holds, as the writer checks it.

    ``system``, a section of ``SECTION_FIELDS``, or ``devices`` for one
    ``device``; the limits a config sets (the total, a device's power) are
    taken from ``validation_context``.
    """

    if scope == "system":
        return _system_fields(validation_context)
    if scope == "devices":
        return {
            **_device_fields(device, validation_context),
            **DEVICE_AC_FIELDS,
            **DEVICE_SETTING_FIELDS,
        }
    if scope not in SECTION_FIELDS:
        raise RuntimeWriteError(f"unsupported runtime section {scope}")
    return dict(SECTION_FIELDS[scope])


def _unmanaged(value):
    """Handing a setting back to the device writes nothing, so it is never refused."""

    return value is None or str(value).strip().lower() == device_settings.UNMANAGED


def _back_to_ac_output(key, value):
    """``ac_output`` is the default and stops nothing, so it is never refused:
    a role left at ``ac_input`` from before a move to MQTT must be clearable."""

    return key == "runtime_role" and str(value or "").strip().lower() == "ac_output"


def ac_role_supported(device_name, validation_context=None):
    context = validation_context if isinstance(validation_context, dict) else {}
    return device_name not in set(context.get("ac_role_unsupported") or ())


class LiveValidationContext:
    """The validation context with the live limits re-read when ``config.json`` changes; call it for the current one.

    The Admin console applies ``system.max_total_power`` and the output limit
    of each device the EMS runs -- its own, or the fallback for one without --
    without a restart. A context built once at start kept refusing what the
    new limit allows and kept naming the old limit. Those limits follow the
    file, and so does whether InfluxDB is switched on, which the forecast's
    switch needs (``SECTION_REQUIRES``): everything else stays what the EMS started with, which devices
    it runs and which of them cannot take an AC role among it, because a saved
    transport switch only takes effect at the restart. A config that cannot be
    read keeps the last limits.
    """

    def __init__(self, config_path, config, runtime_state=None):
        from ems.file_io import file_signature

        self._path = config_path
        self._runtime_state = runtime_state
        self._lock = threading.Lock()
        self._signature = self._stat(file_signature)
        self._started = build_validation_context(config, runtime_state)
        self._context = self._started

    def _stat(self, signature):
        try:
            return signature(os.stat(self._path))
        except (OSError, TypeError, ValueError):
            return None

    def __call__(self):
        from ems.config import apply_runtime_config_defaults
        from ems.file_io import file_signature

        with self._lock:
            signature = self._stat(file_signature)
            if signature is not None and signature != self._signature:
                try:
                    with open(self._path, encoding="utf-8") as handle:
                        loaded = json.load(handle)
                except (OSError, ValueError):
                    return self._context
                if isinstance(loaded, dict):
                    self._context = self._with_live_limits(apply_runtime_config_defaults(loaded))
                    self._signature = signature
            return self._context

    def _with_live_limits(self, config):
        started = self._started
        fresh = build_validation_context(config, self._runtime_state)
        return {
            **started,
            "sections_on": fresh["sections_on"],
            "system_max_total_power": fresh["system_max_total_power"],
            "min_output_limit_max": fresh["min_output_limit_max"],
            "device_max_power": {
                name: fresh["device_max_power"].get(name, limit)
                for name, limit in started["device_max_power"].items()
            },
        }


def build_validation_context(config=None, runtime_state=None):
    from ems.config import default_runtime_config, device_power_ceiling, resolve_influxdb_config
    from ems.zendure_mqtt.config_entries import is_mqtt_telemetry_device_config

    config = config if isinstance(config, dict) else {}
    system = config.get("system", {}) if isinstance(config.get("system"), dict) else {}
    devices = config.get("devices", []) if isinstance(config.get("devices"), list) else []
    defaults = getattr(runtime_state, "defaults", None)
    defaults = defaults if isinstance(defaults, dict) else {}
    default_devices = defaults.get("devices", {}) if isinstance(defaults.get("devices"), dict) else {}

    configured_system_max = _safe_int(
        system.get("max_total_power"),
        GENERIC_MAX_POWER_W,
        minimum=0,
    )
    system_max = _safe_int(
        system.get("max_total_power_limit", configured_system_max),
        configured_system_max,
        minimum=0,
    )
    min_output_max = _safe_int(
        system.get("min_output_limit_max", system.get("max_total_power_limit")),
        system_max,
        minimum=0,
    )

    device_limits = {}
    for name, device in default_devices.items():
        if isinstance(device, dict):
            device_limits[name] = _safe_int(
                device.get("max_power"),
                GENERIC_MAX_POWER_W,
                minimum=0,
            )

    max_device_fallback = _safe_int(
        system.get("max_device_power"),
        default_runtime_config()["system"]["max_device_power"],
        minimum=0,
    )
    for device in devices:
        if not isinstance(device, dict) or not device.get("name"):
            continue
        name = device["name"]
        device_limits[name] = _safe_int(
            device_power_ceiling(device.get("max_power", max_device_fallback), max_device_fallback),
            max_device_fallback,
            minimum=0,
        )

    return {
        "system_max_total_power": system_max,
        "min_output_limit_max": min_output_max,
        "device_max_power": device_limits,
        "fallback_device_max_power": max_device_fallback,
        "ac_role_unsupported": sorted(
            device["name"]
            for device in devices
            if isinstance(device, dict)
            and device.get("name")
            and is_mqtt_telemetry_device_config(device)
        ),
        "sections_on": frozenset({"influxdb"} if resolve_influxdb_config(config)["enabled"] else ()),
    }


def switch_defaults(defaults):
    """The value the EMS reads a runtime switch as, where config decides it, from the runtime defaults.

    A stored value that is no word ``safe_bool`` knows reads as this: the system
    switch as ``system.enabled``, a device's AC charging as its entry's
    ``ac_charge_enabled``. Every other switch falls back to a fixed value.
    """

    defaults = defaults if isinstance(defaults, dict) else {}
    system = defaults.get("system") if isinstance(defaults.get("system"), dict) else {}
    devices = defaults.get("devices") if isinstance(defaults.get("devices"), dict) else {}
    return {
        "system": {"enabled": bool(system.get("enabled", True))},
        "devices": {
            name: {"ac_charge_enabled": bool(entry.get("ac_charge_enabled", True))}
            for name, entry in devices.items()
            if isinstance(entry, dict)
        },
    }


def attach_limits(payload, validation_context, offered_settings=None, defaults=None):
    """The runtime payload with its bounds, each device's settings, the catalogue's defaults and the switch defaults."""

    result = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    result["_limits"] = effective_limits(validation_context)
    result["_limits"]["device_settings_offered"] = dict(offered_settings or {})
    result["_limits"]["catalogue_defaults"] = catalogue_runtime_defaults()
    result["_limits"]["switch_defaults"] = switch_defaults(defaults)
    return result


def field_specs():
    """Each runtime field's kind, range and choices as the writer checks them, for a form to offer the same.

    A number the settings catalogue draws as a bar carries that bar's range as
    ``scale`` (``STEPPER_BAR_RANGES``), so the dashboard draws the same bar as
    the Admin console; a number only the runtime state holds takes its bar
    from ``RUNTIME_BAR_RANGES``. It is a display range, never a limit.
    """

    return {
        "system": {key: _field_spec(*rule, path=f"system.{key}") for key, rule in SYSTEM_FIELDS.items()},
        "devices": {
            key: _field_spec(*rule, path=f"devices[].{key}")
            for key, rule in {**DEVICE_FIELDS, **DEVICE_AC_FIELDS}.items()
        },
        "sections": {
            section: {key: _field_spec(*rule, path=f"{section}.{key}") for key, rule in fields.items()}
            for section, fields in SECTION_FIELDS.items()
        },
    }


def _field_spec(value_type, rule, path=None):
    spec = {"type": value_type}
    if value_type == "enum":
        spec["options"] = list(rule)
    elif value_type == "coordinate":
        spec["min"], spec["max"] = -rule, rule
    elif isinstance(rule, tuple) and len(rule) == 2:
        spec["min"], spec["max"] = rule
    bar = STEPPER_BAR_RANGES.get(path) or RUNTIME_BAR_RANGES.get(path)
    if bar:
        spec["scale"] = list(bar)
    return spec


def effective_limits(validation_context=None):
    context = validation_context if isinstance(validation_context, dict) else {}
    return {
        "system": {
            "max_total_power": _safe_int(
                context.get("system_max_total_power"),
                GENERIC_MAX_POWER_W,
                minimum=0,
            ),
            "min_output_limit": _safe_int(
                context.get("min_output_limit_max"),
                GENERIC_MAX_POWER_W,
                minimum=0,
            ),
            "grid_target_discharge_w": GRID_TARGET_MAX_W,
            "grid_target_charge_w": GRID_TARGET_MAX_W,
        },
        "devices": dict(context.get("device_max_power") or {}),
        "fallback_device_max_power": _safe_int(
            context.get("fallback_device_max_power"),
            GENERIC_MAX_POWER_W,
            minimum=0,
        ),
        "ac_charge_power_max": DEVICE_AC_FIELDS["ac_charge_power_w"][1][1],
        "ac_role_unsupported": list(context.get("ac_role_unsupported") or ()),
        "device_settings": device_settings.catalogue(),
        "fields": field_specs(),
    }


def catalogue_runtime_defaults():
    """The settings catalogue's default of each numeric runtime value.

    Keyed like the runtime payload: ``system``, ``devices`` (one set for every
    device) and the sections. A value the catalogue marks as an installation
    value, such as the total or a device's power, has none: its default is the
    template's example, not this installation's.
    """

    return {scope: dict(values) for scope, values in _catalogue_runtime_defaults().items()}


@functools.lru_cache(maxsize=1)
def _catalogue_runtime_defaults():
    from ems.config_catalog import get_config_feature_field_index

    index = get_config_feature_field_index()
    tables = {
        "system": ("system", SYSTEM_FIELDS),
        "devices": ("devices[]", DEVICE_FIELDS),
        **{name: (name, fields) for name, fields in SECTION_FIELDS.items()},
    }
    defaults = {}
    for scope, (prefix, fields) in tables.items():
        values = {}
        for key, (kind, _bounds) in fields.items():
            field = index.get(f"{prefix}.{key}", {})
            default = field.get("default")
            if kind not in ("int", "float") or field.get("installation_value"):
                continue
            if isinstance(default, (int, float)) and not isinstance(default, bool):
                values[key] = default
        if values:
            defaults[scope] = values
    return defaults


def _runtime_section(runtime_state, section_name):
    if runtime_state is None:
        raise RuntimeWriteError("runtime state is not available")

    data = getattr(runtime_state, "data", None)
    if not isinstance(data, dict):
        raise RuntimeWriteError("runtime state is not available")

    section = section_at(data, section_name, create=True)
    if section is None:
        raise RuntimeWriteError(f"runtime section {section_name} must be an object")
    return section


def _update_section(runtime_state, section_name, values, check=None):
    """Write ``values`` into a section under the runtime state's lock; ``check`` sees the section as it stands there first."""

    updater = getattr(runtime_state, "update_section", None)
    if callable(updater):
        try:
            return updater(section_name, values, check) if check is not None else updater(section_name, values)
        except ValueError as exc:
            raise RuntimeWriteError(str(exc)) from exc

    lock = getattr(runtime_state, "lock", None)
    if lock is None:
        return _update_section_unlocked(runtime_state, section_name, values, check)
    with lock:
        return _update_section_unlocked(runtime_state, section_name, values, check)


def _update_section_unlocked(runtime_state, section_name, values, check=None):
    section = _runtime_section(runtime_state, section_name)
    if check is not None:
        check(copy.deepcopy(section))
    section.update(values)
    result = copy.deepcopy(section)
    _save(runtime_state)
    return result


def _update_device(runtime_state, device_name, values):
    updater = getattr(runtime_state, "update_device", None)
    if callable(updater):
        return updater(device_name, values)

    lock = getattr(runtime_state, "lock", None)
    if lock is None:
        return _update_device_unlocked(runtime_state, device_name, values)
    with lock:
        return _update_device_unlocked(runtime_state, device_name, values)


def _update_device_unlocked(runtime_state, device_name, values):
    devices = _runtime_section(runtime_state, "devices")
    if device_name not in devices:
        known = ", ".join(sorted(devices)) or "(none)"
        raise RuntimeWriteError(f"unknown device {device_name}; known devices: {known}")

    device = devices[device_name]
    if not isinstance(device, dict):
        raise RuntimeWriteError(f"device {device_name} runtime state must be an object")

    device.update(values)
    result = copy.deepcopy(device)
    _save(runtime_state)
    return result


def _validate_payload(payload, fields):
    if not isinstance(payload, dict):
        raise RuntimeWriteError("request body must be a JSON object")

    if not payload:
        raise RuntimeWriteError("request body must contain at least one field")

    unknown = sorted(set(payload) - set(fields))
    if unknown:
        raise RuntimeWriteError(f"unknown field: {unknown[0]}")

    return {
        key: _validate_value(key, payload[key], *fields[key])
        for key in payload
    }


def _system_fields(validation_context):
    limits = effective_limits(validation_context)
    fields = dict(SYSTEM_FIELDS)
    fields["max_total_power"] = ("int", (0, limits["system"]["max_total_power"]))
    fields["min_output_limit"] = ("int", (0, limits["system"]["min_output_limit"]))
    return fields


def _device_fields(device_name, validation_context):
    limits = effective_limits(validation_context)
    fields = dict(DEVICE_FIELDS)
    device_limits = limits["devices"]
    max_power = _safe_int(
        device_limits.get(device_name),
        limits["fallback_device_max_power"],
        minimum=0,
    )
    fields["max_power"] = ("int", (0, max_power))
    return fields


def _validate_value(key, value, value_type, rule):
    if value_type == "bool":
        if not isinstance(value, bool):
            raise RuntimeWriteError(f"{key} must be a boolean")
        return value

    if value_type == "int":
        return _validated_int(key, value, rule, "an integer")

    if value_type == "int_or_max":
        if means_device_maximum(value):
            return None
        return _validated_int(key, value, rule, f"an integer or {DEVICE_MAXIMUM}")

    if value_type == "float":
        if isinstance(value, bool):
            raise RuntimeWriteError(f"{key} must be numeric")
        try:
            parsed = float(value)
        except (TypeError, ValueError) as exc:
            raise RuntimeWriteError(f"{key} must be numeric") from exc
        if not math.isfinite(parsed):
            raise RuntimeWriteError(f"{key} must be finite")
        minimum, maximum = rule
        if parsed < minimum or parsed > maximum:
            raise RuntimeWriteError(f"{key} must be between {minimum} and {maximum}")
        return parsed

    if value_type == "enum":
        normalized = str(value or "").strip().lower()
        if normalized not in rule:
            allowed = ", ".join(rule)
            raise RuntimeWriteError(f"{key} must be one of: {allowed}")
        return normalized

    if value_type == "month_list":
        return _validated_months(key, value, rule)

    if value_type == "time":
        return _validated_time(key, value)

    if value_type == "coordinate":
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return _validate_value(key, value, "float", (-rule, rule))

    if value_type == "name_or_none":
        if value is None:
            return None
        if not isinstance(value, str) or len(value.strip()) > 128:
            raise RuntimeWriteError(f"{key} must be a name or empty")
        return value.strip() or None

    if value_type == "url_or_none":
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or len(value.strip()) > 256 or not value.strip().startswith(("https://", "http://")):
            raise RuntimeWriteError(f"{key} must be an http(s) address or empty")
        return value.strip()

    if value_type == "setting":
        if _unmanaged(value):
            return None
        normalized = str(value).strip().lower() if not isinstance(value, bool) else ""
        if normalized not in rule:
            allowed = ", ".join((*rule, device_settings.UNMANAGED))
            raise RuntimeWriteError(f"{key} must be one of: {allowed}")
        return normalized

    raise RuntimeWriteError(f"unsupported validator for {key}")


def _validated_time(key, value):
    """A local time of day as ``HH:MM``, written with two digits each."""

    match = TIME_OF_DAY.fullmatch(value.strip()) if isinstance(value, str) else None
    if match and int(match.group(1)) <= 23 and int(match.group(2)) <= 59:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    raise RuntimeWriteError(f"{key} must be a time of day as HH:MM")


def _validated_months(key, value, rule):
    """At least one month, each a whole number of the year once, in the order given.

    A list, or text with the months apart by commas or spaces, as the Admin's
    text field sends them.
    """

    if isinstance(value, str):
        value = value.replace(",", " ").split()
    if not isinstance(value, list) or not value:
        raise RuntimeWriteError(f"{key} must be a list of at least one month")
    first, last = rule
    months = []
    for item in value:
        month = _validated_int(key, item, rule, f"a list of months {first} to {last}")
        if month not in months:
            months.append(month)
    return months


def _validated_int(key, value, rule, kind):
    if isinstance(value, bool):
        raise RuntimeWriteError(f"{key} must be {kind}")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeWriteError(f"{key} must be {kind}") from exc
    if parsed != value and not (isinstance(value, str) and value.strip() == str(parsed)):
        raise RuntimeWriteError(f"{key} must be {kind}")
    minimum, maximum = rule
    if parsed < minimum or parsed > maximum:
        raise RuntimeWriteError(f"{key} must be between {minimum} and {maximum}")
    return parsed


def means_device_maximum(value):
    """Whether an AC charge power ``value`` asks for the device's maximum: none, empty or ``max``."""

    return value is None or (
        isinstance(value, str) and value.strip().lower() in ("", DEVICE_MAXIMUM)
    )


def _save(runtime_state):
    save = getattr(runtime_state, "save_atomic", None)
    if not callable(save):
        raise RuntimeWriteError("runtime state cannot be saved")
    save()


def _safe_int(value, default, minimum=None, maximum=None):
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        parsed = int(default)
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed

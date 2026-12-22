# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guided first-run config assistant."""

import copy
import getpass
import json
import os
import sys
from dataclasses import dataclass

import requests

from ems import config as config_mod
from ems import storage as storage_mod
from ems import value_rules
from ems.mqtt_control.zendure_profiles import resolve_hardware_profile
from ems.runtime_commands import OPERATION_DEVICE_KEYS
from ems.config_catalog import device_common_defaults, grid_meter_port_carries_over, grid_meter_variant_field_spec
from ems.read_only_devices import (
    AHOYDTU_HTTP_DEVICE_TYPE,
    HUAWEI_SUN2000_DEVICE_TYPE,
    SUNGROW_DEVICE_TYPE,
    VICTRON_GX_DEVICE_TYPE,
    APSYSTEMS_EZ1_DEVICE_TYPE,
    E3DC_MODBUS_DEVICE_TYPE,
    OPENDTU_HTTP_DEVICE_TYPE,
    SUNSPEC_MODBUS_DEVICE_TYPE,
    device_config_type,
    is_read_only_device_config,
)
from ems.influx_setup import DOCKER_FIRST_SECRET_FILE
from ems.paths import resolve_template_path
from ems.zendure_mqtt.config_entries import config_entry_enabled

READ_ONLY_DEVICE_LABELS = {
    E3DC_MODBUS_DEVICE_TYPE: "E3/DC",
    OPENDTU_HTTP_DEVICE_TYPE: "OpenDTU",
    SUNSPEC_MODBUS_DEVICE_TYPE: "SunSpec inverter",
    AHOYDTU_HTTP_DEVICE_TYPE: "AhoyDTU",
    APSYSTEMS_EZ1_DEVICE_TYPE: "APsystems EZ1",
    HUAWEI_SUN2000_DEVICE_TYPE: "Huawei SUN2000",
    SUNGROW_DEVICE_TYPE: "Sungrow",
    VICTRON_GX_DEVICE_TYPE: "Victron GX",
}

GRID_METER_CHOICES = (
    ("shelly", "Shelly Pro 3EM / Shelly Plus/Pro Gen2/Gen3"),
    ("shelly_3em_gen1", "Shelly 3EM Gen1"),
    ("ecotracker", "EcoTracker"),
    (
        config_mod.HOMEWIZARD_P1_GRID_METER_TYPE,
        "HomeWizard P1 Meter (paired by pressing its button)",
    ),
    (
        config_mod.POWERFOX_GRID_METER_TYPE,
        "powerfox poweropti (local API, needs powerfox PRO)",
    ),
    (
        config_mod.DSMR_P1_TCP_GRID_METER_TYPE,
        "DSMR P1 telegrams over TCP (P1-to-WiFi gateway, ser2net)",
    ),
    (
        config_mod.ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE,
        "Zendure Grid Meter via local HTTP (D0 / Smart Meter 3CT)",
    ),
    ("tasmota_http", "Tasmota HTTP / SmartMeter reader"),
    (
        config_mod.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE,
        "Zendure SmartMeter D0 via MQTT",
    ),
    ("mqtt", "Generic MQTT grid meter"),
    (
        config_mod.E3DC_MODBUS_GRID_METER_TYPE,
        "E3/DC storage system via Modbus TCP (read-only)",
    ),
    (
        config_mod.SUNSPEC_MODBUS_GRID_METER_TYPE,
        "SunSpec meter via Modbus TCP (Fronius, Kostal; read-only)",
    ),
    *(
        (profile.meter_type, f"{profile.label} via Modbus TCP (read-only)")
        for profile in config_mod.MODBUS_METER_PROFILES.values()
    ),
    (
        config_mod.TIBBER_PULSE_GRID_METER_TYPE,
        "Tibber Pulse IR bridge (experimental; save its password in the Admin Console)",
    ),
)
# Backward-compatible grid-meter types accepted from an existing config but not
# offered as a new interactive menu choice. The 3CT and D0 HTTP types share the
# generic local-HTTP client; the generic menu choice covers new setups while
# these keep an existing typed config round-tripping instead of resetting to
# Shelly.
_LEGACY_GRID_METER_TYPES = (
    config_mod.ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE,
    config_mod.ZENDURE_SMARTMETER_D0_HTTP_GRID_METER_TYPE,
)
SUPPORTED_GRID_METER_TYPES = (
    tuple(value for value, _ in GRID_METER_CHOICES) + _LEGACY_GRID_METER_TYPES
)

SECRET_KEYS = {
    "token",
    "password",
    "passwd",
    "secret",
    "client_secret",
    "app_key",
    "api_key",
    "apikey",
    "username",
    "client_id",
}


class ConfigInitError(ValueError):
    """Raised for setup input or planning errors."""


def _zendure_d0_serial_from_topic(topic):
    return config_mod.zendure_smartmeter_d0_serial_from_topic(topic)


def _load_template(base_dir):
    path = resolve_template_path(base_dir=base_dir)
    with open(path) as f:
        return json.load(f)


def _is_template_config(config, base_dir):
    if not isinstance(config, dict):
        return False
    try:
        return config == _load_template(base_dir)
    except (OSError, json.JSONDecodeError):
        return False


def classify_config(config, config_exists, base_dir):
    if not config_exists:
        return "missing"
    if _is_template_config(config, base_dir):
        return "template"
    return "edited"


def _read_line(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return None


def _format_default(default):
    if default is None:
        return ""
    if isinstance(default, bool):
        return "Y/n" if default else "y/N"
    return str(default)


def _usable_default(default, *, required, allow_placeholder_default):
    if (
        required
        and not allow_placeholder_default
        and config_mod.is_template_placeholder_value(default)
    ):
        return None
    return default


def ask_text(
    label,
    default=None,
    *,
    required=False,
    noninteractive=False,
    allow_placeholder_default=False,
):
    default = _usable_default(
        default,
        required=required,
        allow_placeholder_default=allow_placeholder_default,
    )
    if noninteractive:
        if required and (default is None or str(default).strip() == ""):
            raise ConfigInitError(f"{label} is required")
        return "" if default is None else str(default)

    suffix = f" [{_format_default(default)}]" if default is not None else ""
    while True:
        value = _read_line(f"{label}{suffix}: ")
        if value is None:
            raise ConfigInitError("input aborted")
        if value == "" and default is not None:
            value = str(default)
        if not required or value.strip():
            return value.strip()
        print("Please enter a value.")


def ask_secret_text(
    label,
    default=None,
    *,
    required=False,
    noninteractive=False,
    allow_placeholder_default=False,
):
    default = _usable_default(
        default,
        required=required,
        allow_placeholder_default=allow_placeholder_default,
    )
    if noninteractive:
        if required and (default is None or str(default).strip() == ""):
            raise ConfigInitError(f"{label} is required")
        return "" if default is None else str(default)

    configured = default is not None and str(default).strip() != ""
    state = "configured, press Enter to keep" if configured else "not set"
    prompt = f"{label} [{state}]: "
    while True:
        try:
            value = getpass.getpass(prompt)
        except EOFError:
            raise ConfigInitError("input aborted") from None
        if value == "" and configured:
            value = str(default)
        if not required or value.strip():
            return value.strip()
        print("Please enter a value.")


def ask_confirm(label, default=True, *, noninteractive=False):
    if noninteractive:
        return bool(default)

    suffix = " [Y/n]" if default else " [y/N]"
    while True:
        value = _read_line(f"{label}{suffix} ")
        if value is None:
            raise ConfigInitError("input aborted")
        value = value.strip().lower()
        if not value:
            return bool(default)
        if value in ("y", "yes", "j", "ja"):
            return True
        if value in ("n", "no", "nein"):
            return False
        print("Please answer yes or no.")


def ask_int(
    label,
    default,
    *,
    minimum=0,
    maximum=None,
    noninteractive=False,
    allow_placeholder_default=False,
):
    return _ask_checked(
        label,
        default,
        {"type": "integer", "min": minimum, "max": maximum},
        noninteractive=noninteractive,
        allow_placeholder_default=allow_placeholder_default,
    )


def ask_float(
    label,
    default,
    *,
    minimum=0.0,
    noninteractive=False,
    allow_placeholder_default=False,
):
    return float(
        _ask_checked(
            label,
            default,
            {"type": "number", "min": minimum},
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_default,
        )
    )


def _bounds(name):
    """``ask_int``'s bounds for a connection value, as config loading keeps them (``value_rules.CONNECTION_RULES``)."""

    rule = value_rules.CONNECTION_RULES[name]
    return {"minimum": rule["min"], "maximum": rule["max"]}


def _ask_checked(label, default, rule, *, noninteractive, allow_placeholder_default):
    """An answer read by ``rule`` (``ems.value_rules``), the check every settings form runs.

    Asked again until it fits; refused when nobody is there to ask.
    """

    while True:
        raw = ask_text(
            label,
            default,
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_default,
        )
        checked = value_rules.check({**rule, "required": True}, raw)
        if checked.problem is None:
            return checked.value
        if noninteractive:
            raise ConfigInitError(f"{label} {checked.problem.text()}")
        print(f"{label} {checked.problem.text()}; please enter another value.")


def _ask_optional(label, default, rule, *, noninteractive):
    """An answer read by ``rule`` that may be no value: ``-`` or an empty answer without a default.

    Asked again until it fits; refused when nobody is there to ask.
    """

    default = default if isinstance(default, str) and default.strip() else None
    while True:
        raw = ask_text(label, default, noninteractive=noninteractive)
        if value_rules.is_empty(raw) or value_rules.trimmed(raw) == "-":
            return None
        checked = value_rules.check(rule, raw)
        if checked.problem is None:
            return checked.value
        if noninteractive:
            raise ConfigInitError(f"{label} {checked.problem.text()}")
        print(f"{label} {checked.problem.text()}; please enter another value.")


def _set_or_drop(config, path, value):
    """``value`` at ``path`` (section, key); without a value the key goes, and a section it leaves empty."""

    section, key = path
    block = config.get(section)
    if value is not None:
        config.setdefault(section, {})[key] = value
        return
    if isinstance(block, dict):
        block.pop(key, None)
        if not block:
            config.pop(section, None)


def _host_zone_name():
    """The host's zone as the EMS would take it: the one the Admin console left in data/, else this process's."""

    from ems.paths import BASE_DIR, resolve_data_dir
    from ems.scheduler import local_zone
    from ems.time_zone import read_host_zone

    host = read_host_zone(resolve_data_dir(base_dir=BASE_DIR))
    if host:
        return host
    zone = local_zone()
    return getattr(zone, "key", None) or str(zone)


def _whole_number_text(value, default):
    """A stored ``502.0`` is the answer ``502``; anything else is asked as given."""

    if value is None or value == "":
        return default
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def ask_grid_meter(
    existing,
    *,
    noninteractive=False,
    allow_placeholder_defaults=False,
):
    existing = existing if isinstance(existing, dict) else {}
    current_type = str(existing.get("type") or "shelly").strip().lower()
    if current_type not in SUPPORTED_GRID_METER_TYPES:
        current_type = "shelly"

    if noninteractive:
        meter_type = current_type
    else:
        print()
        print("Which grid meter do you use?")
        for index, (_, label) in enumerate(GRID_METER_CHOICES, start=1):
            print(f"{index}) {label}")
        # Legacy types (e.g. the 3CT HTTP alias) are not menu entries, so their
        # default points at the generic local-HTTP choice instead.
        menu_types = [value for value, _ in GRID_METER_CHOICES]
        default_type = (
            current_type
            if current_type in menu_types
            else config_mod.ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE
        )
        default_index = menu_types.index(default_type) + 1
        while True:
            raw = ask_text("Choice", str(default_index), required=True)
            if raw.isdigit() and 1 <= int(raw) <= len(GRID_METER_CHOICES):
                meter_type = GRID_METER_CHOICES[int(raw) - 1][0]
                break
            print("Please enter one of the listed numbers.")

    result = copy.deepcopy(existing)
    result["type"] = meter_type
    if meter_type != current_type and not grid_meter_port_carries_over(
        current_type, meter_type
    ):
        result.pop("port", None)
    if meter_type != current_type:
        for key in (*config_mod.HOMEWIZARD_P1_PAIRING_KEYS, "unit_id"):
            result.pop(key, None)
    if meter_type in config_mod.MQTT_GRID_METER_TYPES:
        mqtt_settings = config_mod.grid_meter_mqtt_settings(result)
        existing_password = mqtt_settings.pop("password", None)
        mqtt_settings["host"] = ask_text(
            "MQTT broker host",
            mqtt_settings.get("host") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        mqtt_settings["port"] = ask_int(
            "MQTT broker port",
            mqtt_settings.get("port", 1883),
            **_bounds("port"),
            noninteractive=noninteractive,
        )
        mqtt_settings["username"] = ask_text(
            "MQTT username (optional)",
            mqtt_settings.get("username") or "",
            noninteractive=noninteractive,
        )
        mqtt_settings["password"] = ask_secret_text(
            "MQTT password (optional)",
            existing_password,
            noninteractive=noninteractive,
        )

        if meter_type == config_mod.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE:
            serial_default = _zendure_d0_serial_from_topic(
                mqtt_settings.get("topic")
            )
            serial = ask_text(
                "Zendure SmartMeter D0 serial number",
                serial_default,
                required=not mqtt_settings.get("topic"),
                noninteractive=noninteractive,
                allow_placeholder_default=allow_placeholder_defaults,
            )
            generated_topic = (
                config_mod.zendure_smartmeter_d0_topic(serial)
                if serial
                else mqtt_settings.get("topic", "")
            )
            if noninteractive:
                topic = mqtt_settings.get("topic") or generated_topic
            elif ask_confirm(
                f"Use generated MQTT topic {generated_topic}?",
                True,
                noninteractive=noninteractive,
            ):
                topic = generated_topic
            else:
                topic = ask_text(
                    "Custom MQTT power topic",
                    mqtt_settings.get("topic") or generated_topic,
                    required=True,
                    noninteractive=noninteractive,
                    allow_placeholder_default=allow_placeholder_defaults,
                )
            mqtt_settings["topic"] = topic
            payload_format = "number"
            for key in ("value_path", "export_value_path", "value_scale"):
                mqtt_settings.pop(key, None)
        else:
            mqtt_settings["topic"] = ask_text(
                "MQTT power topic",
                mqtt_settings.get("topic") or "",
                required=True,
                noninteractive=noninteractive,
                allow_placeholder_default=allow_placeholder_defaults,
            )
            payload_format = ask_text(
                "MQTT payload format (number/json)",
                mqtt_settings.get("payload_format") or "number",
                required=True,
                noninteractive=noninteractive,
            ).strip().lower()
            if payload_format not in ("number", "json"):
                if noninteractive:
                    raise ConfigInitError("MQTT payload format must be number or json")
                print("Unknown payload format, using number.")
                payload_format = "number"
            mqtt_settings["payload_format"] = payload_format
            if payload_format == "json":
                mqtt_settings["value_path"] = ask_text(
                    "MQTT JSON value path",
                    mqtt_settings.get("value_path") or "",
                    required=True,
                    noninteractive=noninteractive,
                    allow_placeholder_default=allow_placeholder_defaults,
                )
                export_value_path = ask_text(
                    "MQTT JSON export value path (optional, subtracted)",
                    mqtt_settings.get("export_value_path") or "",
                    noninteractive=noninteractive,
                    allow_placeholder_default=allow_placeholder_defaults,
                )
                if export_value_path:
                    mqtt_settings["export_value_path"] = export_value_path
                else:
                    mqtt_settings.pop("export_value_path", None)
            else:
                mqtt_settings.pop("value_path", None)
                mqtt_settings.pop("export_value_path", None)
            while True:
                scale = ask_text(
                    "MQTT value scale to W (1 for W, 1000 for kW, -1 to turn the sign)",
                    str(mqtt_settings.get("value_scale") or 1),
                    required=True,
                    noninteractive=noninteractive,
                )
                try:
                    mqtt_settings["value_scale"] = config_mod.mqtt_grid_meter_value_scale({"value_scale": scale})
                    break
                except ValueError as exc:
                    if noninteractive:
                        raise ConfigInitError(str(exc)) from exc
                    print(f"{exc}; please enter another value.")
            if mqtt_settings["value_scale"] == 1:
                mqtt_settings.pop("value_scale")
        mqtt_settings["payload_format"] = payload_format
        mqtt_settings["max_age_seconds"] = ask_int(
            "MQTT max value age in seconds",
            mqtt_settings.get("max_age_seconds", 15),
            minimum=1,
            noninteractive=noninteractive,
        )
        result["mqtt"] = mqtt_settings
        for key in (
            "ip",
            "url",
            "power_path",
            "export_path",
            "channels",
            "host",
            "port",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
            "max_age_seconds",
            "unit_id",
            *config_mod.HOMEWIZARD_P1_PAIRING_KEYS,
            *config_mod.TIBBER_PULSE_BRIDGE_KEYS,
        ):
            result.pop(key, None)
    elif meter_type == config_mod.E3DC_MODBUS_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "E3/DC IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["port"] = ask_int(
            "E3/DC Modbus TCP port",
            _whole_number_text(result.get("port"), config_mod.E3DC_MODBUS_DEFAULT_PORT),
            **_bounds("port"),
            noninteractive=noninteractive,
        )
        result["unit_id"] = ask_int(
            "E3/DC Modbus unit ID",
            _whole_number_text(result.get("unit_id"), config_mod.E3DC_MODBUS_DEFAULT_UNIT_ID),
            **_bounds("modbus_unit_id"),
            noninteractive=noninteractive,
        )
        for key in (
            "url",
            "power_path",
            "export_path",
            "channels",
            "host",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
            "max_age_seconds",
            "mqtt",
            *config_mod.HOMEWIZARD_P1_PAIRING_KEYS,
            *config_mod.TIBBER_PULSE_BRIDGE_KEYS,
        ):
            result.pop(key, None)
        try:
            config_mod.e3dc_modbus_grid_meter_settings(result)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type == config_mod.TIBBER_PULSE_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "Tibber bridge IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["credentials_ref"] = ask_text(
            "Bridge password reference (the id under its name in the Admin Console)",
            result.get("credentials_ref") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["node_id"] = ask_int(
            "Pulse node (reading head) on the bridge",
            _whole_number_text(result.get("node_id"), config_mod.TIBBER_PULSE_DEFAULT_NODE_ID),
            **_bounds("pulse_node_id"),
            noninteractive=noninteractive,
        )
        _keep_variant_keys(result, meter_type)
        try:
            config_mod.tibber_pulse_grid_meter_settings(result)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type == config_mod.HOMEWIZARD_P1_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "HomeWizard P1 Meter IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        for key in (
            "url",
            "power_path",
            "export_path",
            "channels",
            "host",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
            "max_age_seconds",
            "unit_id",
            "mqtt",
            *config_mod.TIBBER_PULSE_BRIDGE_KEYS,
        ):
            result.pop(key, None)
        try:
            config_mod.homewizard_p1_grid_meter_settings(result)
            paired = True
        except ValueError:
            paired = False
        if noninteractive:
            if not paired:
                raise ConfigInitError(
                    "HomeWizard P1 Meter is not paired; run 'emsctl config init' "
                    "interactively and press the meter's button when asked"
                )
        elif not paired or ask_confirm("Pair the P1 Meter again? Its current token stops working at once", False):
            result.update(
                pair_homewizard_p1(result["ip"], port=result.get("port"), name=result.get("pairing_name"))
            )
    elif meter_type == config_mod.POWERFOX_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "powerfox poweropti IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["token"] = ask_secret_text(
            "poweropti API key (the device ID on its label)",
            result.get("token") or "",
            required=True,
            noninteractive=noninteractive,
        )
        _keep_variant_keys(result, meter_type)
        try:
            config_mod.powerfox_grid_meter_settings(result)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type in config_mod.MODBUS_METER_PROFILES:
        profile = config_mod.MODBUS_METER_PROFILES[meter_type]
        result["ip"] = ask_text(
            f"{profile.label} IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["port"] = ask_int(
            "Modbus TCP port",
            _whole_number_text(result.get("port"), profile.port),
            **_bounds("port"),
            noninteractive=noninteractive,
        )
        result["unit_id"] = ask_int(
            "Modbus unit ID",
            _whole_number_text(result.get("unit_id"), profile.unit_id),
            **_bounds("modbus_unit_id"),
            noninteractive=noninteractive,
        )
        _keep_variant_keys(result, meter_type)
        try:
            config_mod.modbus_profile_grid_meter_settings(result, meter_type)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type == config_mod.SUNSPEC_MODBUS_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "SunSpec device IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["port"] = ask_int(
            "SunSpec Modbus TCP port",
            _whole_number_text(result.get("port"), config_mod.E3DC_MODBUS_DEFAULT_PORT),
            **_bounds("port"),
            noninteractive=noninteractive,
        )
        result["unit_id"] = ask_int(
            "SunSpec meter unit ID (Fronius inverter: 200)",
            _whole_number_text(result.get("unit_id"), config_mod.E3DC_MODBUS_DEFAULT_UNIT_ID),
            **_bounds("modbus_unit_id"),
            noninteractive=noninteractive,
        )
        _keep_variant_keys(result, meter_type)
        try:
            config_mod.sunspec_modbus_grid_meter_settings(result)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type == config_mod.DSMR_P1_TCP_GRID_METER_TYPE:
        result["ip"] = ask_text(
            "P1 bridge IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result["port"] = ask_int(
            "P1 bridge TCP port",
            _whole_number_text(result.get("port"), None),
            **_bounds("port"),
            noninteractive=noninteractive,
        )
        _keep_variant_keys(result, meter_type)
        try:
            config_mod.dsmr_p1_tcp_grid_meter_settings(result)
        except ValueError as exc:
            raise ConfigInitError(str(exc)) from exc
    elif meter_type == "tasmota_http":
        current_url = result.get("url") or result.get("ip") or ""
        value = ask_text(
            "Tasmota HTTP URL or IP",
            current_url,
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        if value.startswith("http://") or value.startswith("https://"):
            result["url"] = value
            result.pop("ip", None)
        else:
            result["ip"] = value
            result.pop("url", None)
        result["power_path"] = ask_text(
            "Tasmota power path",
            result.get("power_path") or "StatusSNS.SML.Power_curr",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        export_path = ask_text(
            "Tasmota export power path (optional, subtracted)",
            result.get("export_path") or "",
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        if export_path:
            result["export_path"] = export_path
        else:
            result.pop("export_path", None)
        for key in (
            "host",
            "port",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
            "max_age_seconds",
            "unit_id",
            "channels",
            "mqtt",
            *config_mod.HOMEWIZARD_P1_PAIRING_KEYS,
            *config_mod.TIBBER_PULSE_BRIDGE_KEYS,
        ):
            result.pop(key, None)
    else:
        result["ip"] = ask_text(
            "Grid meter IP address",
            result.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        result.pop("url", None)
        result.pop("power_path", None)
        result.pop("export_path", None)
        for key in (
            "host",
            "port",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
            "max_age_seconds",
            "unit_id",
            "mqtt",
            *config_mod.HOMEWIZARD_P1_PAIRING_KEYS,
            *config_mod.TIBBER_PULSE_BRIDGE_KEYS,
        ):
            result.pop(key, None)
    return result


def _keep_variant_keys(result, meter_type):
    keys = grid_meter_variant_field_spec(meter_type)["keys"]
    for key in [key for key in result if key not in keys]:
        result.pop(key)


def pair_homewizard_p1(host, *, port=None, name=None):
    """Pair the P1 Meter at ``host`` by its button under this installation's name.

    Returns the serial, the token and the name; a stored name is kept, so
    pairing again replaces only this installation's own pairing.
    """

    from ems import homewizard

    port = _whole_number_text(port, config_mod.HOMEWIZARD_P1_DEFAULT_PORT)
    problem = value_rules.problem_of({**value_rules.CONNECTION_RULES["port"], "required": True}, port)
    if not isinstance(port, int) or problem:
        rule = value_rules.CONNECTION_RULES["port"]
        raise ConfigInitError(f"HomeWizard P1 Meter port must be {rule['min']}..{rule['max']}, got {port!r}")
    name = homewizard.pairing_name(name)
    api = homewizard.HomeWizardP1Api(host, port=port, timeout=5.0)
    print("Press the button on the HomeWizard P1 Meter now; waiting up to 60 s.")
    try:
        token = homewizard.pair_until_pressed(api, name)
    except homewizard.HomeWizardError as exc:
        raise ConfigInitError(f"HomeWizard P1 Meter pairing failed: {exc}") from exc
    finally:
        api.close()
    print(f"Paired with P1 Meter {api.connected_serial}.")
    return {"serial": api.connected_serial, "token": token, "pairing_name": name}


DEVICE_PROBE_TIMEOUT_SECONDS = 3.0


class DeviceProbeError(Exception):
    """A device that did not answer as a Zendure local API."""


@dataclass(frozen=True)
class DeviceIdentity:
    """What a device's own report names: its serial number, its product and the catalogue model that product is."""

    serial: str | None
    product: str | None
    model: str | None


def at_terminal():
    """Whether a person answers at a terminal.

    Only then does the assistant read the devices it is told about, offer a
    connection test and ask for the dashboard password; answers piped in, as
    a script or a test gives them, get none of that.
    """

    return sys.stdin.isatty()


def read_device_identity(host, *, timeout=DEVICE_PROBE_TIMEOUT_SECONDS):
    """One read of a Zendure device's ``/properties/report``: the serial number and product it reports.

    Read only. Raises DeviceProbeError with the reason where the address
    answers nothing, or nothing a Zendure local API answers.
    """

    try:
        response = requests.get(f"http://{host}/properties/report", timeout=timeout)
    except requests.RequestException as exc:
        raise DeviceProbeError(f"no answer ({exc.__class__.__name__})") from exc
    if response.status_code != 200:
        raise DeviceProbeError(f"HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise DeviceProbeError("the answer is no JSON") from exc
    properties = data.get("properties") if isinstance(data, dict) else None
    if not isinstance(properties, dict):
        raise DeviceProbeError("the answer is no Zendure device report")
    serial = _first_text(data.get("sn"), properties.get("sn"))
    product = _first_text(data.get("product"), properties.get("product"))
    profile = resolve_hardware_profile(product) if product else None
    return DeviceIdentity(serial, product, profile.display_label if profile else None)


def identity_text(identity):
    """A device's identity as one line: its catalogue model, else the product the catalogue does not list."""

    if identity.model:
        text = identity.model
    elif identity.product:
        text = f"product {identity.product!r}, which the hardware catalogue does not list (docs/user/supported-setups.md)"
    else:
        text = "a Zendure device that names no product"
    return f"{text}, serial {identity.serial}" if identity.serial else f"{text}, no serial number reported"


def probe_device(host):
    """Read a device's identity for the assistant and say what was found; None where it did not answer."""

    try:
        identity = read_device_identity(host)
    except DeviceProbeError as exc:
        print(f"  Could not read the device at {host}: {exc}. Enter its serial number by hand.")
        return None
    print(f"  Found {identity_text(identity)}.")
    return identity


def _first_text(*values):
    return next((str(value).strip() for value in values if isinstance(value, str) and value.strip()), None)


def _device_defaults(template_config):
    devices = template_config.get("devices")
    if isinstance(devices, list) and devices and isinstance(devices[0], dict):
        return copy.deepcopy(devices[0])
    common = device_common_defaults()
    return {
        "name": "WR1",
        "ip": "",
        "sn": "",
        **{
            key: common[key]
            for key in ("smart_mode", "max_power", "pv_kwp", "pv_priority_factor", "battery_kwh", "min_soc", "max_soc")
        },
    }


def ask_devices(
    existing_devices,
    template_config,
    *,
    noninteractive=False,
    allow_placeholder_defaults=False,
    installed=False,
    probe=False,
    kept=(),
):
    """The local-API inverters, asked one by one; ``kept`` entries are named, not asked.

    ``kept`` are the entries config init leaves as they are (apply_answers):
    switched off, or over MQTT. A new inverter takes a name none of
    them holds.
    """

    existing_devices = [
        item for item in existing_devices
        if isinstance(item, dict)
    ] if isinstance(existing_devices, list) else []
    taken = {str(item.get("name")) for item in kept if isinstance(item, dict) and item.get("name")}
    if taken:
        print(f"Kept as they are (switched off or over MQTT): {', '.join(sorted(taken))}.")
    default_count = len(existing_devices) if existing_devices or taken else 1
    count = ask_int(
        "How many Zendure inverters on the local API?" if taken else "How many Zendure inverters do you have?",
        default_count,
        minimum=0 if taken else 1,
        noninteractive=noninteractive,
    )
    template_device = _device_defaults(template_config)
    devices = []

    for index in range(count):
        current = copy.deepcopy(template_device)
        current["name"] = _free_device_name(index + 1, taken)
        if index < len(existing_devices):
            if installed:
                for key in OPERATION_DEVICE_KEYS:
                    current.pop(key, None)
            current.update(copy.deepcopy(existing_devices[index]))
        current.setdefault("name", f"WR{index + 1}")
        common = device_common_defaults()
        for key in ("max_power", "pv_kwp", "battery_kwh", "min_soc", "max_soc"):
            current.setdefault(key, common[key])

        display = index + 1
        current["name"] = ask_text(
            f"Device {display} name",
            current.get("name") or f"WR{display}",
            required=True,
            noninteractive=noninteractive,
        )
        current["ip"] = ask_text(
            f"Device {display} IP",
            current.get("ip") or "",
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        serial = current.get("sn") or ""
        identity = probe_device(current["ip"]) if probe else None
        if identity is not None and identity.serial:
            if serial and serial != identity.serial and not config_mod.is_template_placeholder_value(serial):
                print(f"  The config holds serial {serial}; the device reports {identity.serial}.")
            serial = identity.serial
        current["sn"] = ask_text(
            f"Device {display} serial number",
            serial,
            required=True,
            noninteractive=noninteractive,
            allow_placeholder_default=allow_placeholder_defaults,
        )
        current["max_power"] = ask_int(
            f"Device {display} max output power",
            current.get("max_power", 800),
            minimum=0,
            noninteractive=noninteractive,
        )
        current["pv_kwp"] = ask_float(
            "PV size connected to this device in kWp",
            current.get("pv_kwp", 1.0),
            minimum=0.0,
            noninteractive=noninteractive,
        )
        current["battery_kwh"] = ask_float(
            "Battery size in kWh",
            current.get("battery_kwh", device_common_defaults()["battery_kwh"]),
            minimum=0.0,
            noninteractive=noninteractive,
        )
        current["min_soc"] = ask_int(
            "Minimum SOC",
            current.get("min_soc", 15),
            minimum=0,
            noninteractive=noninteractive,
        )
        current["max_soc"] = ask_int(
            "Maximum SOC",
            current.get("max_soc", 100),
            minimum=0,
            noninteractive=noninteractive,
        )
        devices.append(current)
        taken.add(str(current["name"]))

    return devices


def _free_device_name(number, taken):
    """``WR<number>``, or the next number whose name no other entry holds."""

    while f"WR{number}" in taken:
        number += 1
    return f"WR{number}"


def _asked_in_place(existing, asked, answers):
    """``existing`` with each asked entry replaced by its answer, in order, the rest kept where it stands.

    An asked entry beyond the answers is dropped (fewer inverters); answers
    beyond the asked entries follow at the end (more).
    """

    answers = list(answers)
    merged = []
    position = 0
    for item in existing:
        if any(item is entry for entry in asked):
            if position < len(answers):
                merged.append(answers[position])
            position += 1
        elif isinstance(item, dict):
            merged.append(item)
    return merged + answers[position:]


def ask_read_only_devices(existing, grid_meter, *, noninteractive=False):
    """Keep configured read-only devices and offer the E3/DC meter as one.

    A read-only device is never asked Zendure questions: it has no serial and
    no limits, and the EMS never controls it. The offer is made only when the
    grid meter is an E3/DC, whose connection it then reuses; nothing is added
    unasked.
    """

    kept = [copy.deepcopy(item) for item in existing if isinstance(item, dict)]
    meter_is_e3dc = (
        str(grid_meter.get("type") or "").strip().lower()
        == config_mod.E3DC_MODBUS_GRID_METER_TYPE
    )
    if kept or noninteractive or not meter_is_e3dc:
        return kept

    print()
    if not ask_confirm(
        "Also show the E3/DC as its own read-only device "
        "(PV, battery, inverter, grid)?",
        default=True,
    ):
        return []
    device = {
        "name": ask_text("E3/DC device name", "E3/DC", required=True),
        "type": E3DC_MODBUS_DEVICE_TYPE,
        "ip": ask_text("E3/DC IP address", grid_meter.get("ip") or "", required=True),
        "port": ask_int(
            "E3/DC Modbus TCP port",
            _whole_number_text(grid_meter.get("port"), config_mod.E3DC_MODBUS_DEFAULT_PORT),
            **_bounds("port"),
        ),
        "unit_id": ask_int(
            "E3/DC Modbus unit ID",
            _whole_number_text(
                grid_meter.get("unit_id"), config_mod.E3DC_MODBUS_DEFAULT_UNIT_ID
            ),
            **_bounds("modbus_unit_id"),
        ),
    }
    try:
        config_mod.e3dc_modbus_device_settings(device)
    except ValueError as exc:
        raise ConfigInitError(str(exc)) from exc
    return [device]


def _asks(installed, block, key, operation_in_runtime=False):
    """Whether config init asks for an operating value.

    On a fresh config, or where the installed one still holds it; never once
    a runtime state holds the operating values, which the EMS then runs
    instead of anything config.json says.
    """

    return not operation_in_runtime and (not installed or key in block)


def forecast_switched_on(config_path, config, runtime_path=None):
    """Whether the installation's forecast is on as the next EMS start reads it.

    The switch of the runtime state that start keeps (ems.runtime_state.kept_runtime_state)
    over the config's; ``runtime_path`` where the caller names that state, else
    the config's own.
    """

    from ems.runtime_state import kept_runtime_state, runtime_state_path_for_config

    section = config.get("forecast") if isinstance(config, dict) else None
    path = runtime_path or runtime_state_path_for_config(config_path, config)
    return config_mod.forecast_over(section, kept_runtime_state(path, config_path))["enabled"]


def apply_system_basics(
    config, *, noninteractive=False, installed=False, operation_in_runtime=False, forecast_on=False
):
    """The basic answers; while the forecast is on, InfluxDB stays as it is (``SECTION_REQUIRES``)."""

    system = config.setdefault("system", {})
    dashboard = config.setdefault("dashboard", {})
    winter = config.setdefault("winter", {})
    assist = config.setdefault("battery_full_charge_assist", {})
    influxdb = config.setdefault("influxdb", {})

    system["max_total_power"] = ask_int(
        "Maximum total output power",
        system.get("max_total_power", 800),
        minimum=0,
        noninteractive=noninteractive,
    )
    if _asks(installed, system, "min_output_limit", operation_in_runtime):
        system["min_output_limit"] = ask_int(
            "Minimum output limit",
            system.get("min_output_limit", config_mod.SYSTEM_DEFAULTS["min_output_limit"]),
            minimum=0,
            noninteractive=noninteractive,
        )
    if _asks(installed, system, "enabled", operation_in_runtime):
        system["enabled"] = ask_confirm(
            "EMS control enabled on startup?",
            bool(system.get("enabled", True)),
            noninteractive=noninteractive,
        )
    dashboard["enabled"] = ask_confirm(
        "Dashboard enabled?",
        bool(dashboard.get("enabled", True)),
        noninteractive=noninteractive,
    )
    _set_or_drop(
        config,
        ("system", "timezone"),
        _ask_optional(
            f"Time zone ('-': the host's, now {_host_zone_name()})",
            system.get("timezone"),
            {"type": "time_zone"},
            noninteractive=noninteractive,
        ),
    )
    _set_or_drop(
        config,
        ("storage", "live_dir"),
        _ask_optional(
            "Live files directory ('-': live/ beside the runtime state, data/live; a RAM directory such as "
            "/run/ems-solarflow spares the SD card)",
            (config.get("storage") or {}).get("live_dir") if isinstance(config.get("storage"), dict) else None,
            {"type": "text"},
            noninteractive=noninteractive,
        ),
    )
    live_dir = (config.get("storage") or {}).get("live_dir") if isinstance(config.get("storage"), dict) else None
    if not storage_mod.live_dir_in_data(live_dir):
        print("The live files directory is outside data/: the Admin console cannot read it there, and under Docker it stays in the container.")
    if _asks(installed, winter, "enabled", operation_in_runtime):
        winter["enabled"] = ask_confirm(
            "Winter mode enabled?",
            bool(winter.get("enabled", config_mod.WINTER_DEFAULTS["enabled"])),
            noninteractive=noninteractive,
        )
    if _asks(installed, assist, "enabled", operation_in_runtime):
        assist["enabled"] = ask_confirm(
            "Battery full-charge assist enabled?",
            bool(assist.get("enabled", False)),
            noninteractive=noninteractive,
        )
    if not all(
        _asks(installed, block, key, operation_in_runtime)
        for block, key in ((system, "enabled"), (system, "min_output_limit"), (winter, "enabled"), (assist, "enabled"))
    ):
        print("Control on or off, the minimum output limit, winter mode and the full-charge assist run from runtime-state.json;")
        print(
            "change them on the dashboard or with emsctl (emsctl settings lists them, emsctl set changes one, "
            "for example: emsctl set system.min_output_limit 10)."
        )
    if forecast_on and config_mod.resolve_influxdb_config({"influxdb": influxdb})["enabled"]:
        print("InfluxDB analytics stays on while the forecast is; switch the forecast off first (emsctl forecast disable).")
        return
    influxdb["enabled"] = ask_confirm(
        "InfluxDB analytics enabled?",
        config_mod.resolve_influxdb_config({"influxdb": influxdb})["enabled"],
        noninteractive=noninteractive,
    )


def apply_analytics(config):
    """Enable bundled InfluxDB analytics for the Docker-first setup.

    Sets the supported zero-config bundled defaults and points secrets at
    ``config/influxdb.env`` so a Docker-first install needs no repo checkout.
    Other influxdb keys (url/host_url/org/...) keep their template values.
    """
    influxdb = config.setdefault("influxdb", {})
    influxdb["enabled"] = True
    influxdb["mode"] = "bundled"
    influxdb["auto_init"] = True
    influxdb["auto_sync"] = True
    influxdb["secret_file"] = DOCKER_FIRST_SECRET_FILE
    return config


def apply_answers(
    base_config,
    template_config,
    *,
    noninteractive=False,
    allow_placeholder_defaults=False,
    analytics=False,
    installed=False,
    probe=False,
    operation_in_runtime=False,
    forecast_on=False,
):
    """The config the answers make of ``base_config``.

    For an ``installed`` config the operating values it no longer holds live
    in the runtime state (docs/developer/settings-operation-store.md): neither
    asked nor seeded here, since the next start keeps the running ones. Where
    a runtime state already holds them (``operation_in_runtime``) none is
    asked: the next start keeps the running ones over the config's. With
    ``probe`` each device's serial number is read from the device itself.
    Only the enabled local-API inverters are asked; a switched-off entry, an
    inverter's kept second connection among them, and an entry connected
    over MQTT stay as they are, where they stand.
    """

    updated = copy.deepcopy(base_config)
    updated["grid_meter"] = ask_grid_meter(
        updated.get("grid_meter", {}),
        noninteractive=noninteractive,
        allow_placeholder_defaults=allow_placeholder_defaults,
    )
    existing = updated.get("devices", [])
    existing = existing if isinstance(existing, list) else []
    controlled = [item for item in existing if not is_read_only_device_config(item)]
    asked = config_mod.http_control_device_configs(controlled)
    kept = [item for item in controlled if isinstance(item, dict) and not any(item is entry for entry in asked)]
    answers = ask_devices(
        asked,
        template_config,
        noninteractive=noninteractive,
        allow_placeholder_defaults=allow_placeholder_defaults,
        installed=installed,
        probe=probe,
        kept=kept,
    )
    updated["devices"] = _asked_in_place(controlled, asked, answers) + ask_read_only_devices(
        [item for item in existing if is_read_only_device_config(item)],
        updated["grid_meter"],
        noninteractive=noninteractive,
    )
    apply_system_basics(
        updated,
        noninteractive=noninteractive,
        installed=installed,
        operation_in_runtime=operation_in_runtime,
        forecast_on=forecast_on,
    )
    if analytics:
        apply_analytics(updated)
    return updated


def _meter_summary(grid_meter):
    meter_type = grid_meter.get("type", "shelly")
    if meter_type in config_mod.MQTT_GRID_METER_TYPES:
        mqtt_settings = config_mod.grid_meter_mqtt_settings(grid_meter)
        target = mqtt_settings.get("host") or "(not set)"
        topic = mqtt_settings.get("topic") or "(no topic)"
        label = (
            "Zendure SmartMeter D0"
            if meter_type == config_mod.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE
            else "Generic MQTT"
        )
        return f"{label} at {target}:{mqtt_settings.get('port', 1883)} {topic}"
    if meter_type == "tasmota_http":
        target = grid_meter.get("url") or grid_meter.get("ip") or "(not set)"
        return f"Tasmota HTTP at {target}"
    if meter_type == config_mod.HOMEWIZARD_P1_GRID_METER_TYPE:
        serial = grid_meter.get("serial") or ""
        pairing = f"serial {serial}" if serial and grid_meter.get("token") else "not paired"
        return f"HomeWizard P1 Meter at {grid_meter.get('ip') or '(not set)'}, {pairing}"
    if meter_type == config_mod.POWERFOX_GRID_METER_TYPE:
        key = "API key set" if grid_meter.get("token") else "no API key"
        return f"powerfox poweropti at {grid_meter.get('ip') or '(not set)'}, {key}"
    if meter_type == config_mod.TIBBER_PULSE_GRID_METER_TYPE:
        return (
            f"Tibber Pulse bridge at {grid_meter.get('ip') or '(not set)'} "
            f"node {grid_meter.get('node_id', config_mod.TIBBER_PULSE_DEFAULT_NODE_ID)}, "
            f"password {grid_meter.get('credentials_ref') or '(not set)'}"
        )
    if meter_type == config_mod.DSMR_P1_TCP_GRID_METER_TYPE:
        return f"DSMR P1 bridge at {grid_meter.get('ip') or '(not set)'}:{grid_meter.get('port') or '(no port)'}"
    if meter_type in config_mod.MODBUS_METER_PROFILES:
        profile = config_mod.MODBUS_METER_PROFILES[meter_type]
        return (
            f"{profile.label} Modbus TCP at {grid_meter.get('ip') or '(not set)'}:"
            f"{grid_meter.get('port') or profile.port} unit {grid_meter.get('unit_id', profile.unit_id)}"
        )
    if meter_type in (config_mod.E3DC_MODBUS_GRID_METER_TYPE, config_mod.SUNSPEC_MODBUS_GRID_METER_TYPE):
        port = grid_meter.get("port") or config_mod.E3DC_MODBUS_DEFAULT_PORT
        unit_id = grid_meter.get("unit_id", config_mod.E3DC_MODBUS_DEFAULT_UNIT_ID)
        label = "E3/DC" if meter_type == config_mod.E3DC_MODBUS_GRID_METER_TYPE else "SunSpec meter"
        return (
            f"{label} Modbus TCP at {grid_meter.get('ip') or '(not set)'}:{port} "
            f"unit {unit_id}"
        )
    label = {
        "shelly": "Shelly",
        "shelly_3em_gen1": "Shelly 3EM Gen1",
        "ecotracker": "EcoTracker",
        config_mod.ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE:
            "Zendure Grid Meter via local HTTP",
        config_mod.ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE:
            "Zendure Smart Meter 3CT HTTP",
    }.get(meter_type, meter_type)
    return f"{label} at {grid_meter.get('ip') or '(not set)'}"


def _kept_note(device):
    """``, switched off`` or ``, over MQTT`` for an entry config init keeps as it is (apply_answers)."""

    if config_mod.http_control_device_configs([device]):
        return ""
    return ", over MQTT" if config_entry_enabled(device) else ", switched off"


def print_summary(config, config_path):
    print()
    print("Setup summary:")
    print(f"  config: {config_path}")
    print(f"  grid meter: {_meter_summary(config.get('grid_meter', {}))}")
    devices = config.get("devices", [])
    print(f"  devices: {len(devices) if isinstance(devices, list) else 0}")
    if isinstance(devices, list):
        for device in devices:
            if not isinstance(device, dict):
                continue
            if is_read_only_device_config(device):
                print(
                    f"    {device.get('name', '(unnamed)')}: "
                    f"{device.get('ip') or '(no IP)'}, "
                    f"{READ_ONLY_DEVICE_LABELS[device_config_type(device)]}, read-only"
                )
                continue
            print(
                f"    {device.get('name', '(unnamed)')}: "
                f"{device.get('ip') or '(no IP)'}, "
                f"max {device.get('max_power', 0)} W, "
                f"battery {device.get('battery_kwh', 0)} kWh"
                f"{_kept_note(device)}"
            )
    system = config.get("system", {})
    dashboard = config.get("dashboard", {})
    winter = config.get("winter", {})
    assist = config.get("battery_full_charge_assist", {})
    influxdb = config_mod.resolve_influxdb_config(config)
    print(f"  max total power: {system.get('max_total_power', 0)} W")
    print(f"  dashboard: {'enabled' if dashboard.get('enabled') else 'disabled'}")
    if "enabled" in winter:
        print(f"  winter mode: {'enabled' if winter.get('enabled') else 'disabled'}")
    else:
        print("  winter mode: as set in runtime-state.json")
    if "enabled" in assist:
        print(f"  battery full-charge assist: {'enabled' if assist.get('enabled') else 'disabled'}")
    else:
        print("  battery full-charge assist: as set in runtime-state.json")
    print(
        "  InfluxDB analytics: "
        f"{'enabled' if influxdb.get('enabled') else 'disabled'}"
    )


def redacted_config(config):
    if isinstance(config, dict):
        result = {}
        for key, value in config.items():
            if str(key).lower() in SECRET_KEYS and value:
                result[key] = "<redacted>"
            else:
                result[key] = redacted_config(value)
        return result
    if isinstance(config, list):
        return [redacted_config(item) for item in config]
    return config


def render_redacted_config_json(config, layout=None):
    return config_mod.render_config_json(redacted_config(config), layout)


def print_next_steps():
    print()
    print("Next steps:")
    in_container = str(os.environ.get("EMS_IN_CONTAINER", "")).lower() in (
        "1",
        "true",
        "yes",
    ) or os.path.exists("/.dockerenv")
    if in_container:
        print("  docker compose restart")
        print("  docker compose exec ems python3 emsctl.py diagnose")
        print("  docker compose exec ems python3 emsctl.py diagnose --hardware")
    else:
        print("  python3 emsctl.py diagnose")
        print("  python3 emsctl.py diagnose --hardware")
        print("  python3 -B ems-solarflow-api-control.py --dry-run --once")
        print("  python3 emsctl.py settings")


def print_value_homes(config_path, runtime_path, *, operation_in_runtime):
    """Which file now holds which answers, and where each is changed from now on."""

    print()
    print("Where the answers live:")
    print(f"  {config_path}: the grid meter, the devices, the power limit, the dashboard and analytics.")
    print("    These are installation values, read at the next EMS start; edit the file or run config init again.")
    if operation_in_runtime:
        print(f"  {runtime_path}: control on or off, the minimum output limit, winter mode, the full-charge assist")
        print("    and every other operating value, taken at once. emsctl settings lists them, emsctl set changes one.")
    else:
        print("  Control on or off, the minimum output limit, winter mode and the full-charge assist are starting")
        print(f"    values in the config: the first live EMS start moves them to {runtime_path}.")
        print("    From then on emsctl settings lists them and emsctl set changes one, taken at once.")


def build_plan(config, config_exists, config_path, base_dir):
    kind = classify_config(config, config_exists, base_dir)
    if kind == "edited":
        plan = config_mod.build_config_upgrade_plan(config, base_dir, refresh_defaults=False)
        base_config = plan["upgraded_config"]
        layout = plan.get("template_layout")
    else:
        plan = config_mod.build_config_upgrade_plan({}, base_dir)
        base_config = plan["upgraded_config"]
        layout = plan.get("template_layout")

    return {
        "kind": kind,
        "config_path": config_path,
        "base_config": base_config,
        "layout": layout,
        "template_config": _load_template(base_dir),
    }


def print_intro(plan):
    print("Welcome to EMS setup.")
    print()
    print("Using config file:")
    print(f"  {plan['config_path']}")
    print()

    if plan["kind"] == "missing":
        print("No config.json found.")
        print("The setup assistant will create one from config.template.json.")
    elif plan["kind"] == "template":
        print("This config still looks like the default template.")
        print("The setup assistant will fill it with your answers.")
    else:
        print("Existing config detected.")
        print("The setup assistant can update selected setup fields.")
        print("Unknown/custom values will be preserved.")
    print()


def run_config_init(
    *,
    config,
    config_exists,
    config_path,
    base_dir,
    dry_run=False,
    yes=False,
    analytics=False,
    operation_in_runtime=False,
    runtime_path=None,
):
    plan = build_plan(config, config_exists, config_path, base_dir)
    print_intro(plan)
    if analytics:
        print("Analytics (bundled InfluxDB) will be enabled.")
        print()

    prompt_enabled = not dry_run and not yes
    if prompt_enabled and not ask_confirm("Continue?", True):
        print("Aborted.")
        return None, plan

    # --analytics is a Docker-first bootstrap flag: it must seed a fresh/template
    # config unattended (enabling Analytics) without forcing real device values,
    # so it tolerates template placeholders the same way --dry-run does. Plain
    # `config init --yes` still rejects placeholders.
    allow_placeholder_defaults = dry_run or (yes and analytics)
    updated = apply_answers(
        plan["base_config"],
        plan["template_config"],
        noninteractive=(dry_run or yes),
        allow_placeholder_defaults=allow_placeholder_defaults,
        analytics=analytics,
        installed=plan["kind"] == "edited",
        probe=prompt_enabled and at_terminal(),
        operation_in_runtime=operation_in_runtime,
        forecast_on=plan["kind"] == "edited"
        and forecast_switched_on(config_path, plan["base_config"], runtime_path),
    )
    print_summary(updated, config_path)

    if dry_run:
        print()
        print("Dry run: config preview follows. No files were written.")
        safe_preview = render_redacted_config_json(
            updated,
            plan.get("layout"),
        )
        os.write(1, safe_preview.encode())
        return None, plan

    if prompt_enabled and not ask_confirm("Continue?", True):
        print("Aborted.")
        return None, plan

    return updated, plan

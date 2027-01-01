# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import copy
import functools
import hashlib
import json
import ipaddress
import locale
import logging
import math
import os
import re
import ssl
import sys
import stat
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from ems.device_fingerprints import device_fingerprints
from ems import diagnostics_section, frost_recorder
from ems.logging_utils import log_event
from ems.modbus_meters import PROFILES_BY_TYPE as MODBUS_METER_PROFILES
from ems.paths import (
    ROOT_CONFIG_MOVED_SUFFIX,
    move_root_config_into_config_dir,
    resolve_config_path,
    resolve_template_path,
    runtime_state_setting,
)
from ems.read_only_devices import E3DC_MODBUS_DEVICE_TYPE, SUNSPEC_MODBUS_DEVICE_TYPE, is_read_only_device_config
from ems import storage as storage_mod
from ems.retired_defaults import (
    CONFIG_REVISION_KEY,
    DEFAULTS_REVISION,
    refresh_retired_defaults,
    stored_revision,
)
from ems.template_addresses import is_template_address
from ems.value_rules import CONNECTION_RULES, FALSE_WORDS, TRUE_WORDS, web_address
from ems.winter_policies import MAX_RAISE_ABOVE_SOC, configurable_class_defaults

LATEST_CONFIG_SCHEMA_VERSION = 3
CURRENT_CONFIG_SCHEMA_VERSION = LATEST_CONFIG_SCHEMA_VERSION

BATTERY_CARE_MAX_POINTS = 50
BATTERY_CARE_MAX_WATTS = 5000
BATTERY_CARE_MAX_PERCENT = 100
BATTERY_CARE_DEFAULTS = {
    "enabled": True,
    "summer_full_points": 3,
    "winter_full_points": 4,
    "pv_only_points": 1,
    "min_discharge_w": 50,
    "pv_margin_percent": 20,
    "pv_margin_min_w": 35,
}
BATTERY_CARE_POINT_KEYS = ("summer_full_points", "winter_full_points", "pv_only_points")
BATTERY_CARE_WATT_KEYS = ("min_discharge_w", "pv_margin_min_w")

OUTPUT_CONTROL_DEFAULTS = {
    "load_deadband_w": 5,
    "target_deadband_w": 5,
    "filter_enabled": False,
    "filter_method": "median_ema",
    "median_window": 2,
    "ema_alpha": 0.85,
    "sign_change_fast_response_enabled": True,
    "sign_change_threshold_w": 50,
    "sign_change_filter_reset_factor": 1.0,
    "ramp_enabled": True,
    "ramp_up_w_per_cycle": 500,
    "ramp_down_w_per_cycle": 300,
    "device_ramp_enabled": False,
    "device_ramp_up_w_per_cycle": 400,
    "device_ramp_down_w_per_cycle": 200,
    "large_import_bypass_w": 600,
    "large_export_bypass_w": 600,
    "bypass_ramp_multiplier": 1.5,
    "telemetry_max_age_seconds": 10,
    "stale_telemetry_ramp_factor": 0.5,
    "write_dead_time_seconds": 0.0,
    "direction_change_dead_time_seconds": 10.0
}

SYSTEM_DEFAULTS = {
    "enabled": True,
    "dry_run": False,
    "simulation_mode": False,
    "allow_hardware_writes": True,
    "allow_mqtt_local_control_writes": True,
    "allow_mqtt_zendure_control_writes": True,
    "allow_marstek_control_writes": False,
    "allow_anker_control_writes": False,
    "allow_state_reconciliation_writes": True,
    "reconcile_smart_mode": True,
    "max_total_power": 800,
    "max_device_power": 800,
    "deadband": 2,
    "min_output_limit": 35,
    "grid_target_discharge_w": 0,
    "grid_target_charge_w": 0,
    "loop_interval": 5,
    "output_control": OUTPUT_CONTROL_DEFAULTS,
    "redistribute_clamped_power": True,
    "pv_kwp_weighting": True,
    "pv_charge_balance_enabled": True,
    "pv_charge_balance_deadband_percent": 1,
    "pv_charge_balance_full_bias_percent": 15,
    "pv_charge_balance_strength": 0.7,
    "battery_kwh_weighting": True,
    "soc_reconcile_interval": 10,
}

MISSING_KEY_SYSTEM_DEFAULTS = {
    "dry_run": True,
    "allow_state_reconciliation_writes": False,
}

STORAGE_DEFAULTS = {
    "runtime_state_path": "data/runtime-state.json",
    "history_database_path": storage_mod.TARGET["history_database_path"].default,
    "state_database_path": storage_mod.TARGET["state_database_path"].default,
}

MISSING_KEY_STORAGE_DEFAULTS = {
    "runtime_state_path": None,
}

SIMULATION_SYSTEM_OVERRIDES = {
    "simulation_mode": True,
    "dry_run": True,
    "allow_hardware_writes": False,
    "allow_mqtt_local_control_writes": False,
    "allow_mqtt_zendure_control_writes": False,
    "allow_marstek_control_writes": False,
    "allow_anker_control_writes": False,
    "allow_state_reconciliation_writes": False,
}
SIMULATION_DIAGNOSTICS_OVERRIDES = {"log_level": "debug"}

WINTER_DEFAULTS = {
    "enabled": True,
    "months": [10, 11, 12, 1, 2, 3],
    "summer_min_soc": 15,
    "winter_min_soc": 40,
    "ramp_step_percent": 3,
    "adjust_hour": 12,
    "policies": configurable_class_defaults()
}

LOG_LEVEL_NAMES = frozenset(name.lower() for name in logging.getLevelNamesMapping())
DIAGNOSTICS_DEFAULTS = {
    "log_level": "info",
    "log_buffer_lines": 5000,
    "log_redaction": False,
    "frost_recorder": True,
}

DASHBOARD_DEFAULTS = {
    "enabled": True,
    "host": "0.0.0.0",
    "port": 8080,
    "history_hours": 48,
    "write_interval_seconds": 5,
    "auth_file": "config/dashboard-auth.json",
    "ssl_enabled": False,
    "ssl_cert_file": "config/dashboard.crt",
    "ssl_key_file": "config/dashboard.key",
    "ssl_auto_generate": True,
    "session_idle_timeout_seconds": 1800,
    "session_absolute_max_seconds": 43200,
    # Dashboard animation cost. "normal" keeps the full animated flow view;
    # "reduced" trims glows/filters and slows pipe motion; "off" disables
    # continuous pipe animations and glow/blur filters. Browser-level
    # prefers-reduced-motion is always respected on top of this.
    "animation_mode": "normal",
    "remember_open_sections": False
}

DASHBOARD_ANIMATION_MODES = ("normal", "reduced", "off")
DASHBOARD_FLOW_LINK_NODES = ("solar", "battery", "grid", "home")
DEVICE_LINK_SCOPES = ("both", "inverter", "battery")


def dashboard_flow_links(value):
    """The energy flow's links by node: a web address with a host, ``http`` or ``https``; anything else is no link.

    Only those two schemes, so no other kind of address, a script above all,
    ever becomes a link the page opens.
    """

    links = value if isinstance(value, dict) else {}
    return {node: web_address(links.get(node)) or "" for node in DASHBOARD_FLOW_LINK_NODES}


def device_links(devices, grid_meter=None):
    """The web pages the dashboard links, for everyone who sees it: each device's, by its name, and the grid meter's.

    A device entry's ``link`` stands behind its inverter, its battery or both,
    as ``link_scope`` says (``both`` when it says nothing the EMS knows); its
    ``battery_link``, where it has one, stands behind its battery instead.
    Each address is read as ``ems.value_rules.web_address`` reads it, so
    nothing but an ``http`` or ``https`` page ever becomes a link. A device
    without a link, without a name, or with a name an earlier entry took, is
    left out.
    """

    result = {}
    for entry in devices if isinstance(devices, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name or name in result:
            continue
        link = web_address(entry.get("link")) or ""
        scope = entry.get("link_scope")
        scope = scope if scope in DEVICE_LINK_SCOPES else "both"
        battery = web_address(entry.get("battery_link")) or (link if scope != "inverter" else "")
        inverter = link if scope != "battery" else ""
        if inverter or battery:
            result[name] = {"inverter": inverter, "battery": battery}
    meter = grid_meter if isinstance(grid_meter, dict) else {}
    return {"devices": result, "grid": web_address(meter.get("link")) or ""}

ENERGY_SAVINGS_DEFAULTS = {
    "enabled": True,
    "price_per_kwh": 0.0,
    "currency": "EUR",
    "max_sample_delta_seconds": 20,
    "timezone": "Europe/Berlin"
}

FORECAST_DEFAULTS = {
    "enabled": False,
    "latitude": None,
    "longitude": None,
    "place_name": None,
    "history_days": 365,
    "apikey": "",
    "nominatim_enabled": True,
    "nominatim_url": "https://nominatim.openstreetmap.org/search",
    "level_full_probability": 0.6,
    "level_unlikely_probability": 0.2,
    "level_surplus_kwh": 2.0,
    "surplus_window_w": 500,
    "publish": {
        "enabled": False,
        "broker": None,
        "interval_seconds": 300,
    },
}

FORECAST_BOUNDS = {
    "history_days": (30, 3650),
    "level_full_probability": (0.05, 1.0),
    "level_unlikely_probability": (0.0, 0.95),
    "level_surplus_kwh": (0.0, 50.0),
    "surplus_window_w": (50, 5000),
    "publish.interval_seconds": (30, 3600),
}

BATTERY_FULL_CHARGE_ASSIST_DEFAULTS = {
    "enabled": True,
    "interval_days": 28,
    "assist_window_days": 7,
    "assist_start_soc": 80,
    "force_time": "14:00",
    "ac_charge_power": 600,
    "enable_ac_charge_mode": True,
}

AC_CHARGE_CONTROL_DEFAULTS = {
    # On by default like the other features. What keeps it from acting is the
    # surplus itself: entry needs a sustained export, so an installation that
    # never exports never charges. Entry is deliberate and exit is confirmed, so
    # the two thresholds are never equal — the lower edge is derived from the
    # hysteresis rather than configured, which makes an inverted pair impossible
    # to express.
    "enabled": True,
    "charge_start_w": 150,
    "charge_hysteresis_w": 115,
    # k of the last n observations, not k in a row and not a mean: each sample
    # is judged against the threshold on its own, so a single deep spike can
    # never stand in for a sustained surplus, while one brief dip no longer
    # discards the evidence gathered so far.
    "entry_confirm_cycles": 5,
    "entry_window_cycles": 7,
    "max_charge_entries_per_hour": 12,
    "exit_confirm_cycles": 2,
    "exit_import_w": 1000,
    "min_device_charge_w": 50,
    "hold_charge_w": 25,
    # No charge-specific ramp: the existing output-control ramp already acts on
    # the signed total, and a second one would be a second mechanism deciding
    # the same thing. Keys for it were drafted and deliberately not built, so
    # they are not shipped either -- a setting that changes nothing is worse
    # than an absent one.
    "max_total_charge_power_w": 0,
    "surplus_export_devices": 1,
    "surplus_export_min_headroom_percent": 5,
    "surplus_export_limit_w": 0,
    "surplus_export_limit_seconds": 120,
    "surplus_export_hold_minutes": 15,
}

CONFIG_UPGRADE_DEFAULTS = {
    "on_startup": "check",
    "backup_before_apply": True,
    "backup_failure_policy": "continue_without_upgrade",
}

CONFIG_UPGRADE_STARTUP_MODES = ("disabled", "check", "apply")
CONFIG_UPGRADE_BACKUP_FAILURE_POLICIES = ("continue_without_upgrade",)

INFLUXDB_DEFAULTS = {
    "enabled": True,
    # "bundled" = the bundled docker-compose InfluxDB managed by the setup
    # helper (emsctl influx init). "external" = a pre-existing
    # InfluxDB the operator runs and provides a token for; setup helpers do not
    # create secrets or start containers for it.
    "mode": "bundled",
    # For bundled mode, allow the CLI setup helpers to create missing local
    # secrets and start the bundled InfluxDB service.
    "auto_init": True,
    # Allow setup/start helpers to run the InfluxDB schema sync automatically.
    "auto_sync": True,
    # Local env file (relative to the project root) holding the generated
    # secrets for the bundled InfluxDB. Gitignored; never commit it.
    "secret_file": "deploy/docker/influxdb.env",
    # EMS runtime (in-container) URL. Inside the Docker network the bundled
    # InfluxDB is reachable by its compose service name.
    "url": "http://influxdb:8086",
    # Host-side URL used by emsctl (influx init/sync/status). The
    # Docker service name "influxdb" is not resolvable on the host, so host-side
    # CLI operations for bundled mode use this instead of "url".
    "host_url": "http://127.0.0.1:8086",
    "org": "ems",
    "token": "",
    "token_env": "INFLUXDB_TOKEN",
    "bucket_prefix": "ems",
    # Raw telemetry write cadence. 0 (or null) writes once per EMS control loop
    # for full-resolution spike visibility; a positive value throttles raw
    # writes to at most once every N seconds (SQLite history is unaffected).
    "raw_write_interval_seconds": 0,
    "retention": {
        "raw_days": 14,
        "one_minute_days": 90,
        "five_minute_days": 365,
        "one_hour_days": 1825,
        "thirty_minute_days": 3650,
        "forecast_days": 3650,
    },
    "downsampling": [
        {"source": "raw", "target": "1m", "window": "1m"},
        {"source": "1m", "target": "5m", "window": "5m"},
        {"source": "5m", "target": "1h", "window": "1h"},
    ],
    "query_profiles": [
        {"max_range": "1h", "bucket": "raw", "window": "1s"},
        {"max_range": "6h", "bucket": "raw", "window": "10s"},
        {"max_range": "24h", "bucket": "1m", "window": "1m"},
        {"max_range": "30d", "bucket": "5m", "window": "5m"},
        {"max_range": "365d", "bucket": "1h", "window": "1h"},
    ],
}

# Maps the retention.*_days config keys to the bucket suffix they govern.
INFLUXDB_RETENTION_KEY_BY_BUCKET = {
    "raw": "raw_days",
    "1m": "one_minute_days",
    "5m": "five_minute_days",
    "1h": "one_hour_days",
    "30m": "thirty_minute_days",
    "forecast": "forecast_days",
}

ZENDURE_SMARTMETER_D0_GRID_METER_TYPE = "zendure_smartmeter_d0"
ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE = "zendure_smartmeter_3ct_http"
ZENDURE_SMARTMETER_D0_HTTP_GRID_METER_TYPE = "zendure_smartmeter_d0_http"
# Canonical generic local-HTTP grid-meter type. A Zendure D0, a Smart Meter 3CT
# and the generic type all expose a flat numeric ``total_power`` at
# ``/properties/report``, so one shared client serves them all. The concrete D0
# and 3CT local-API types are kept distinct (a D0 is never stored as a 3CT); the
# generic type stays a backward-compatible/discovery alias so existing configs
# keep working.
ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE = "zendure_grid_meter_http"
ZENDURE_HTTP_GRID_METER_TYPES = frozenset(
    {
        ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE,
        ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE,
        ZENDURE_SMARTMETER_D0_HTTP_GRID_METER_TYPE,
    }
)
MQTT_GRID_METER_TYPES = ("mqtt", ZENDURE_SMARTMETER_D0_GRID_METER_TYPE)
E3DC_MODBUS_GRID_METER_TYPE = E3DC_MODBUS_DEVICE_TYPE
HOMEWIZARD_P1_GRID_METER_TYPE = "homewizard_p1"
POWERFOX_GRID_METER_TYPE = "powerfox_poweropti"
DSMR_P1_TCP_GRID_METER_TYPE = "dsmr_p1_tcp"
SUNSPEC_MODBUS_GRID_METER_TYPE = SUNSPEC_MODBUS_DEVICE_TYPE
TIBBER_PULSE_GRID_METER_TYPE = "tibber_pulse_bridge"

# Single source of truth mapping a grid-meter ``type`` to a user-facing hardware
# model name and a transport label. Diagnostics and status surfaces read this so
# a D0 always reports as a D0 (never a 3CT) and each transport is named
# correctly. Unknown types fall back to ``(None, None)``.
_LOCAL_HTTP_TRANSPORT = "local HTTP API"
_LOCAL_MQTT_TRANSPORT = "local MQTT"
_MODBUS_TCP_TRANSPORT = "Modbus TCP"
GRID_METER_MODEL_TRANSPORTS = {
    "shelly": ("Shelly Pro/Plus", _LOCAL_HTTP_TRANSPORT),
    "shelly_3em_gen1": ("Shelly 3EM Gen1", _LOCAL_HTTP_TRANSPORT),
    "ecotracker": ("everHome EcoTracker", _LOCAL_HTTP_TRANSPORT),
    HOMEWIZARD_P1_GRID_METER_TYPE: ("HomeWizard P1 Meter", _LOCAL_HTTP_TRANSPORT),
    POWERFOX_GRID_METER_TYPE: ("powerfox poweropti", _LOCAL_HTTP_TRANSPORT),
    DSMR_P1_TCP_GRID_METER_TYPE: ("DSMR P1 meter via a TCP bridge", "TCP"),
    SUNSPEC_MODBUS_GRID_METER_TYPE: ("SunSpec meter", _MODBUS_TCP_TRANSPORT),
    **{meter_type: (profile.label, _MODBUS_TCP_TRANSPORT) for meter_type, profile in MODBUS_METER_PROFILES.items()},
    "tasmota_http": ("Tasmota HTTP reader", _LOCAL_HTTP_TRANSPORT),
    ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE: ("Zendure grid meter", _LOCAL_HTTP_TRANSPORT),
    ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE: (
        "Zendure Smart Meter 3CT",
        _LOCAL_HTTP_TRANSPORT,
    ),
    ZENDURE_SMARTMETER_D0_HTTP_GRID_METER_TYPE: (
        "Zendure Smart Meter D0",
        _LOCAL_HTTP_TRANSPORT,
    ),
    ZENDURE_SMARTMETER_D0_GRID_METER_TYPE: ("Zendure Smart Meter D0", _LOCAL_MQTT_TRANSPORT),
    "mqtt": ("Generic MQTT meter", "MQTT"),
    E3DC_MODBUS_GRID_METER_TYPE: ("E3/DC energy storage system", _MODBUS_TCP_TRANSPORT),
    TIBBER_PULSE_GRID_METER_TYPE: ("Tibber Pulse IR bridge", _LOCAL_HTTP_TRANSPORT),
}


def grid_meter_model_transport(meter_type):
    """Return ``(model, transport)`` labels for a grid-meter ``type``.

    Reuses the shared :data:`GRID_METER_MODEL_TRANSPORTS` table so status and
    diagnostics stay consistent and a D0 is never surfaced as a 3CT. Unknown
    types yield ``(None, None)``.
    """

    return GRID_METER_MODEL_TRANSPORTS.get(str(meter_type or "").strip().lower(), (None, None))

E3DC_MODBUS_DEFAULT_PORT = 502
E3DC_MODBUS_DEFAULT_UNIT_ID = 1


def _strict_number(value, field, *, default, minimum, maximum=None, integer=True):
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number, not a boolean")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a number, got {value!r}") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{field} must be a finite number")
    if integer:
        if not number.is_integer():
            raise ValueError(f"{field} must be a whole number, got {value!r}")
        number = int(number)
    if number < minimum or (maximum is not None and number > maximum):
        upper = "" if maximum is None else f"..{maximum}"
        raise ValueError(f"{field} must be in {minimum}{upper}, got {value!r}")
    return number


def _modbus_tcp_connection(
    entry,
    prefix,
    owner,
    *,
    default_port=E3DC_MODBUS_DEFAULT_PORT,
    default_unit_id=E3DC_MODBUS_DEFAULT_UNIT_ID,
):
    host = str(entry.get("ip") or "").strip()
    if not host:
        raise ValueError(f"{owner} requires {prefix}ip")
    return {
        "host": host,
        "port": _strict_number(
            entry.get("port"),
            f"{prefix}port",
            default=default_port,
            minimum=CONNECTION_RULES["port"]["min"],
            maximum=CONNECTION_RULES["port"]["max"],
        ),
        "unit_id": _strict_number(
            entry.get("unit_id"),
            f"{prefix}unit_id",
            default=default_unit_id,
            minimum=CONNECTION_RULES["modbus_unit_id"]["min"],
            maximum=CONNECTION_RULES["modbus_unit_id"]["max"],
        ),
    }


def e3dc_modbus_grid_meter_settings(grid_meter):
    """Validate an ``e3dc_modbus`` grid-meter block into connection settings.

    The one validator for this meter type, used by the client factory and by
    config validation, so a value accepted in one place cannot be refused in the
    other. An explicit invalid value raises rather than falling back to a default.
    """

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    return _modbus_tcp_connection(grid_meter, "grid_meter.", "E3/DC Modbus grid meter")


TIBBER_PULSE_DEFAULT_PORT = 80
TIBBER_PULSE_DEFAULT_NODE_ID = 1
TIBBER_PULSE_BRIDGE_KEYS = ("credentials_ref", "node_id")


def tibber_pulse_grid_meter_settings(grid_meter, *, require_password=True):
    """Validate a ``tibber_pulse_bridge`` grid-meter block into connection settings.

    The one validator for this meter type, shared by the client factory, config
    validation and the Admin. The password itself never sits in the config: the
    block names it by ``credentials_ref`` in the EMS secret store. The factory
    passes ``require_password=False``: a meter whose password is missing still
    starts and reports every read as failed, so the EMS stays up and says why.
    """

    from ems.mqtt_credentials import MqttCredentialError, validate_mqtt_credentials_ref

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    host = str(grid_meter.get("ip") or "").strip()
    if not host:
        raise ValueError("Tibber Pulse grid meter requires grid_meter.ip")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise ValueError("grid_meter.ip must be a host name or IPv4 address, without scheme or port")
    ref = grid_meter.get("credentials_ref")
    if not (isinstance(ref, str) and ref.strip()):
        if require_password:
            raise ValueError(
                "Tibber Pulse grid meter requires grid_meter.credentials_ref, "
                "the bridge password saved in the Admin Console"
            )
        ref = None
    else:
        try:
            validate_mqtt_credentials_ref(ref)
        except MqttCredentialError as exc:
            raise ValueError("grid_meter.credentials_ref is not a canonical reference") from exc
    return {
        "host": host,
        "port": _strict_number(
            grid_meter.get("port"),
            "grid_meter.port",
            default=TIBBER_PULSE_DEFAULT_PORT,
            minimum=CONNECTION_RULES["port"]["min"],
            maximum=CONNECTION_RULES["port"]["max"],
        ),
        "node_id": _strict_number(
            grid_meter.get("node_id"),
            "grid_meter.node_id",
            default=TIBBER_PULSE_DEFAULT_NODE_ID,
            minimum=CONNECTION_RULES["pulse_node_id"]["min"],
            maximum=CONNECTION_RULES["pulse_node_id"]["max"],
        ),
        "credentials_ref": ref,
    }


def e3dc_modbus_device_settings(device):
    """Validate an ``e3dc_modbus`` ``devices[]`` entry, the same way the meter is."""

    device = device if isinstance(device, dict) else {}
    name = str(device.get("name") or "").strip()
    if not name:
        raise ValueError("E3/DC Modbus device requires a name")
    settings = _modbus_tcp_connection(device, "", f"E3/DC Modbus device {name}")
    settings["name"] = name
    return settings


def sunspec_modbus_device_settings(device):
    """Validate a ``sunspec_modbus`` ``devices[]`` entry: a PV inverter's SunSpec models over Modbus TCP."""

    device = device if isinstance(device, dict) else {}
    name = str(device.get("name") or "").strip()
    if not name:
        raise ValueError("SunSpec Modbus device requires a name")
    settings = _modbus_tcp_connection(device, "", f"SunSpec Modbus device {name}")
    settings["name"] = name
    return settings


def modbus_inverter_device_settings(device):
    """Validate a ``devices[]`` entry of a PV inverter read over its maker's Modbus register map.

    The kind's port and unit ID are the defaults (``ems.modbus_inverters.KINDS``).
    """

    from ems.modbus_inverters import KINDS
    from ems.read_only_devices import device_config_type

    device = device if isinstance(device, dict) else {}
    kind = KINDS.get(device_config_type(device))
    if kind is None:
        raise ValueError("not a Modbus inverter entry")
    name = str(device.get("name") or "").strip()
    if not name:
        raise ValueError(f"{kind.label} device requires a name")
    settings = _modbus_tcp_connection(
        device, "", f"{kind.label} device {name}", default_port=kind.default_port, default_unit_id=kind.default_unit_id
    )
    settings["name"] = name
    return settings


OPENDTU_HTTP_DEFAULT_PORT = 80
OPENDTU_HTTP_DEFAULT_MAX_AGE_SECONDS = 60
OPENDTU_INVERTER_SERIAL_PATTERN = re.compile(r"[0-9A-Za-z]{4,20}")
_HOST_NAME_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def plain_host(value):
    """Whether ``value`` is an IPv4 address or a DNS host name, the host a device or meter entry names.

    The one check the EMS and the Admin console apply to a device's ``ip``;
    surrounding whitespace is not part of it.
    """

    value = str(value or "").strip()
    if not value or len(value) > 253:
        return False
    try:
        return ipaddress.ip_address(value).version == 4
    except ValueError:
        pass
    name = value[:-1] if value.endswith(".") else value
    return bool(name) and all(_HOST_NAME_LABEL.fullmatch(label) for label in name.split("."))


def opendtu_http_device_settings(device):
    """Validate an ``opendtu_http`` ``devices[]`` entry: one inverter an OpenDTU reads.

    ``serial`` names the inverter; without one the OpenDTU must list exactly
    one. ``max_age_seconds`` is how old the OpenDTU's last answer from the
    inverter may be before the device counts as offline.
    """

    return _dtu_inverter_settings(device, "OpenDTU", OPENDTU_HTTP_DEFAULT_PORT, OPENDTU_HTTP_DEFAULT_MAX_AGE_SECONDS)


AHOYDTU_HTTP_DEFAULT_PORT = 80
AHOYDTU_HTTP_DEFAULT_MAX_AGE_SECONDS = 60
APSYSTEMS_EZ1_DEFAULT_PORT = 8050


def _http_inverter_address(device, label):
    """``(name, host, owner)`` of an inverter entry read over a web API, or ``ValueError``."""

    device = device if isinstance(device, dict) else {}
    name = str(device.get("name") or "").strip()
    if not name:
        raise ValueError(f"{label} device requires a name")
    owner = f"{label} device {name}"
    host = str(device.get("ip") or "").strip()
    if not host:
        raise ValueError(f"{owner} requires ip")
    if not plain_host(host):
        raise ValueError(f"{owner}: ip must be an IPv4 address or a host name, without a scheme, port or path")
    return name, host, owner


def _dtu_inverter_settings(device, label, default_port, default_max_age):
    """Validate one inverter a DTU reads: its DTU's address, the inverter's serial and how old its answer may be."""

    name, host, owner = _http_inverter_address(device, label)
    serial = device.get("serial")
    serial = None if serial is None else str(serial).strip()
    if serial == "":
        serial = None
    if serial is not None and not OPENDTU_INVERTER_SERIAL_PATTERN.fullmatch(serial):
        raise ValueError(f"{owner}: serial must be 4 to 20 letters or digits")
    return {
        "name": name,
        "host": host,
        "port": _strict_number(device.get("port"), "port", default=default_port, minimum=CONNECTION_RULES["port"]["min"], maximum=CONNECTION_RULES["port"]["max"]),
        "serial": serial,
        "max_age_seconds": _strict_number(
            device.get("max_age_seconds"),
            "max_age_seconds",
            default=default_max_age,
            minimum=CONNECTION_RULES["opendtu_max_age_seconds"]["min"],
            maximum=CONNECTION_RULES["opendtu_max_age_seconds"]["max"],
        ),
    }


def ahoydtu_http_device_settings(device):
    """Validate an ``ahoydtu_http`` ``devices[]`` entry: one inverter an AhoyDTU reads.

    ``serial`` names the inverter; without one the AhoyDTU must list exactly
    one that is switched on. ``max_age_seconds`` is how old the AhoyDTU's last
    answer from the inverter may be before the device counts as offline.
    """

    return _dtu_inverter_settings(device, "AhoyDTU", AHOYDTU_HTTP_DEFAULT_PORT, AHOYDTU_HTTP_DEFAULT_MAX_AGE_SECONDS)


def apsystems_ez1_device_settings(device):
    """Validate an ``apsystems_ez1`` ``devices[]`` entry: one EZ1 microinverter and its local API port."""

    name, host, _owner = _http_inverter_address(device, "APsystems EZ1")
    return {
        "name": name,
        "host": host,
        "port": _strict_number(device.get("port"), "port", default=APSYSTEMS_EZ1_DEFAULT_PORT, minimum=CONNECTION_RULES["port"]["min"], maximum=CONNECTION_RULES["port"]["max"]),
    }


HOMEWIZARD_P1_DEFAULT_PORT = 443
HOMEWIZARD_P1_PAIRING_KEYS = ("serial", "token", "pairing_name")
HOMEWIZARD_P1_SERIAL_PATTERN = re.compile(r"[0-9a-f]{12}")
HOMEWIZARD_P1_TOKEN_PATTERN = re.compile(r"[0-9A-Fa-f]{32}")
HOMEWIZARD_P1_PAIRING_NAME_PATTERN = re.compile(r"local/[A-Za-z0-9_\\/# -]{1,40}")


def homewizard_p1_grid_meter_settings(grid_meter):
    """Validate a ``homewizard_p1`` grid-meter block into connection settings.

    The serial and the token come from pairing; without both the meter cannot
    be read, so a missing one is refused rather than defaulted.
    """

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    host = str(grid_meter.get("ip") or "").strip()
    if not host:
        raise ValueError("HomeWizard P1 Meter requires grid_meter.ip")
    serial = str(grid_meter.get("serial") or "").strip().lower()
    token = str(grid_meter.get("token") or "").strip()
    if not HOMEWIZARD_P1_SERIAL_PATTERN.fullmatch(serial) or not HOMEWIZARD_P1_TOKEN_PATTERN.fullmatch(token):
        raise ValueError(
            "HomeWizard P1 Meter is not paired: grid_meter.serial and grid_meter.token "
            "come from pairing in the Admin Console or 'emsctl config init'"
        )
    return {
        "host": host,
        "port": _strict_number(
            grid_meter.get("port"),
            "grid_meter.port",
            default=HOMEWIZARD_P1_DEFAULT_PORT,
            minimum=CONNECTION_RULES["port"]["min"],
            maximum=CONNECTION_RULES["port"]["max"],
        ),
        "serial": serial,
        "token": token,
    }


def check_homewizard_p1_pairing_name(grid_meter):
    """Refuse a stored pairing name the meter would not accept for pairing again.

    Reading needs no name, so the EMS and ``config init`` treat a malformed one
    as absent and pairing makes up a new one; only the editors refuse it, so a
    name of another form is never written in the first place.
    """

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    name = str(grid_meter.get("pairing_name") or "").strip()
    if name and not HOMEWIZARD_P1_PAIRING_NAME_PATTERN.fullmatch(name):
        raise ValueError(
            "grid_meter.pairing_name must be the name pairing stored: local/ and up to "
            "40 letters, digits, spaces or -_\\/#"
        )


POWERFOX_DEFAULT_PORT = 80
POWERFOX_API_KEY_PATTERN = re.compile(r"[\x21-\x7e]{1,128}")


def powerfox_grid_meter_settings(grid_meter):
    """Validate a ``powerfox_poweropti`` grid-meter block into connection settings.

    The poweropti's local API answers only with its API key, which is the
    device ID on its label; ``grid_meter.token`` holds it like any secret.
    """

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    host = str(grid_meter.get("ip") or "").strip()
    if not host:
        raise ValueError("powerfox poweropti requires grid_meter.ip")
    token = str(grid_meter.get("token") or "").strip()
    if not POWERFOX_API_KEY_PATTERN.fullmatch(token):
        raise ValueError(
            "powerfox poweropti requires grid_meter.token: the API key, which is the "
            "device ID on the poweropti's label"
        )
    return {
        "host": host,
        "port": _strict_number(
            grid_meter.get("port"),
            "grid_meter.port",
            default=POWERFOX_DEFAULT_PORT,
            minimum=CONNECTION_RULES["port"]["min"],
            maximum=CONNECTION_RULES["port"]["max"],
        ),
        "token": token,
    }


def dsmr_p1_tcp_grid_meter_settings(grid_meter):
    """Validate a ``dsmr_p1_tcp`` grid-meter block into connection settings.

    P1 bridges use no common port, so the port is required, not defaulted.
    """

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    host = str(grid_meter.get("ip") or "").strip()
    if not host:
        raise ValueError("DSMR P1 bridge requires grid_meter.ip")
    port = _strict_number(grid_meter.get("port"), "grid_meter.port", default=None, minimum=CONNECTION_RULES["port"]["min"], maximum=CONNECTION_RULES["port"]["max"])
    if port is None:
        raise ValueError("DSMR P1 bridge requires grid_meter.port, the TCP port set on the bridge")
    return {"host": host, "port": port}


def sunspec_modbus_grid_meter_settings(grid_meter):
    """Validate a ``sunspec_modbus`` grid-meter block into connection settings."""

    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    return _modbus_tcp_connection(grid_meter, "grid_meter.", "SunSpec Modbus grid meter")


def modbus_profile_grid_meter_settings(grid_meter, meter_type):
    """Validate a grid-meter block read by a device's Modbus profile into connection settings."""

    profile = MODBUS_METER_PROFILES[meter_type]
    grid_meter = grid_meter if isinstance(grid_meter, dict) else {}
    return _modbus_tcp_connection(
        grid_meter,
        "grid_meter.",
        f"{profile.label} grid meter",
        default_port=profile.port,
        default_unit_id=profile.unit_id,
    )


GRID_METER_READER_SETTINGS = {
    POWERFOX_GRID_METER_TYPE: powerfox_grid_meter_settings,
    DSMR_P1_TCP_GRID_METER_TYPE: dsmr_p1_tcp_grid_meter_settings,
    SUNSPEC_MODBUS_GRID_METER_TYPE: sunspec_modbus_grid_meter_settings,
    **{
        meter_type: functools.partial(modbus_profile_grid_meter_settings, meter_type=meter_type)
        for meter_type in MODBUS_METER_PROFILES
    },
}


_ZENDURE_D0_TOPIC_PREFIX = "Zendure/sensor/"
_ZENDURE_D0_TOPIC_SUFFIX = "/totalPower"
_ZENDURE_D0_TOPIC_ROOT = "Zendure"
_ZENDURE_D0_TOPIC_ENTITY = "sensor"
_ZENDURE_D0_TOPIC_METRIC = "totalPower"
_MQTT_TOPIC_WILDCARDS = ("+", "#")


def zendure_smartmeter_d0_topic(serial_number):
    """Return the canonical D0 grid-meter MQTT topic for a serial number.

    This is the single source of truth shared by the CLI setup assistant and the
    Admin guided setup so both produce ``Zendure/sensor/<serial>/totalPower``. An
    empty or whitespace-only serial (or one carrying a path/wildcard character) is
    rejected rather than yielding a topic with a hole or an extra segment in it.
    """

    serial = str(serial_number or "").strip()
    if not serial:
        raise ValueError("Zendure SmartMeter D0 requires a serial number")
    if "/" in serial or any(w in serial for w in _MQTT_TOPIC_WILDCARDS):
        raise ValueError(
            "Zendure SmartMeter D0 serial must not contain '/', '+' or '#'"
        )
    return f"{_ZENDURE_D0_TOPIC_PREFIX}{serial}{_ZENDURE_D0_TOPIC_SUFFIX}"


def zendure_smartmeter_d0_serial_from_topic(topic):
    """Extract the serial from a canonical D0 topic, or ``""`` when it is not one.

    Strict canonical shape, the single accepted form for a D0 grid-meter topic::

        Zendure/sensor/<serial>/totalPower

    Exactly four segments, exact ``Zendure`` root, exact ``sensor`` entity, exact
    ``totalPower`` metric, a non-empty serial and no MQTT wildcards. Anything else
    (extra/missing segments, a foreign or cloud prefix, the ``number`` write
    channel, a leading/trailing separator, ``+``/``#``) yields ``""``.
    """

    text = str(topic or "").strip()
    if not text:
        return ""
    segments = text.split("/")
    if len(segments) != 4:
        return ""
    root, entity, serial, metric = segments
    if root != _ZENDURE_D0_TOPIC_ROOT or entity != _ZENDURE_D0_TOPIC_ENTITY:
        return ""
    if metric != _ZENDURE_D0_TOPIC_METRIC:
        return ""
    if not serial or any(w in serial for w in _MQTT_TOPIC_WILDCARDS):
        return ""
    return serial


def is_zendure_smartmeter_d0_topic(topic):
    """True when ``topic`` is exactly ``Zendure/sensor/<serial>/totalPower``."""

    return bool(zendure_smartmeter_d0_serial_from_topic(topic))


MQTT_GRID_METER_KEYS = (
    "host",
    "port",
    "tls",
    "tls_insecure",
    "username",
    "password",
    "topic",
    "payload_format",
    "value_path",
    "export_value_path",
    "value_scale",
    "max_age_seconds",
    "_mqtt_client_factory",
)

# Broker-owned connection fields. When a component selects a named broker profile
# via ``broker_ref``, the profile is the single source of truth for these, so
# inlining any of them alongside ``broker_ref`` is ambiguous. One central list so
# the grid meter and any future MQTT consumer reject the same fields.
MQTT_BROKER_CONNECTION_FIELDS = frozenset(
    {
        "host",
        "port",
        "tls",
        "tls_mode",
        "tls_insecure",
        "username",
        "password",
        "credentials_ref",
    }
)


class MqttBrokerReferenceAmbiguousError(ValueError):
    """A component sets ``broker_ref`` and also inlines broker connection fields.

    Carries the stable ``code``, the config ``path`` and the sorted conflicting
    field names (never a secret value) so every validator surfaces one contract.
    """

    code = "mqtt_broker_reference_ambiguous"

    def __init__(self, fields, *, path):
        self.fields = tuple(sorted(fields))
        self.path = path
        super().__init__(
            f"{path} uses broker_ref but also inlines connection field(s): "
            + ", ".join(self.fields)
            + ". Keep connection settings in the broker profile only."
        )


def mqtt_broker_reference_conflict_fields(mqtt_settings):
    """Sorted broker-owned fields inlined in a ``broker_ref`` mqtt block, or ()."""

    if not isinstance(mqtt_settings, dict):
        return ()
    return tuple(
        sorted(
            field
            for field in MQTT_BROKER_CONNECTION_FIELDS
            if mqtt_settings.get(field) not in (None, "")
        )
    )


class ConfigUpgradeError(Exception):
    """Raised when config upgrade planning must abort before writing."""


MISSING = object()


class _JsonLayoutParser:
    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.objects = {}
        self.list_item_objects = {}

    def parse(self):
        self._parse_value(())
        return {
            "objects": self.objects,
            "list_item_objects": self.list_item_objects,
        }

    def _skip_ws(self):
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] in " \t\r\n":
            self.pos += 1
        return self.text[start:self.pos]

    @staticmethod
    def _blank_lines_in(ws):
        return max(0, ws.count("\n") - 1)

    def _parse_string(self):
        start = self.pos
        self.pos += 1
        escaped = False
        while self.pos < len(self.text):
            char = self.text[self.pos]
            self.pos += 1
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                break
        return json.loads(self.text[start:self.pos])

    def _parse_primitive(self):
        while self.pos < len(self.text) and self.text[self.pos] not in ",]} \t\r\n":
            self.pos += 1

    def _parse_value(self, path):
        self._skip_ws()
        if self.pos >= len(self.text):
            return
        char = self.text[self.pos]
        if char == "{":
            self._parse_object(path)
        elif char == "[":
            self._parse_array(path)
        elif char == '"':
            self._parse_string()
        else:
            self._parse_primitive()

    def _parse_object(self, path):
        start = self.pos
        self.pos += 1
        keys = []
        blank_lines_before = {}
        ws = self._skip_ws()
        if self.pos < len(self.text) and self.text[self.pos] == "}":
            self.pos += 1
            self.objects[path] = {
                "keys": keys,
                "blank_lines_before": blank_lines_before,
                "inline": "\n" not in self.text[start:self.pos],
            }
            return

        while self.pos < len(self.text):
            before = self._blank_lines_in(ws)
            key = self._parse_string()
            keys.append(key)
            blank_lines_before[key] = before
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == ":":
                self.pos += 1
            self._parse_value(path + (key,))
            ws = self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == ",":
                self.pos += 1
                ws = self._skip_ws()
                continue
            if self.pos < len(self.text) and self.text[self.pos] == "}":
                self.pos += 1
                break

        layout = {
            "keys": keys,
            "blank_lines_before": blank_lines_before,
            "inline": "\n" not in self.text[start:self.pos],
        }
        self.objects[path] = layout
        if path and isinstance(path[-1], int):
            self.list_item_objects.setdefault(path[:-1], layout)

    def _parse_array(self, path):
        self.pos += 1
        index = 0
        self._skip_ws()
        if self.pos < len(self.text) and self.text[self.pos] == "]":
            self.pos += 1
            return
        while self.pos < len(self.text):
            self._parse_value(path + (index,))
            index += 1
            self._skip_ws()
            if self.pos < len(self.text) and self.text[self.pos] == ",":
                self.pos += 1
                self._skip_ws()
                continue
            if self.pos < len(self.text) and self.text[self.pos] == "]":
                self.pos += 1
                break


def _extract_template_layout(text):
    return _JsonLayoutParser(text).parse()


def _is_json_scalar(value):
    return value is None or isinstance(value, (str, int, float, bool))


def _layout_for_path(layout, path):
    if not layout:
        return None
    if path and isinstance(path[-1], int):
        list_item = layout.get("list_item_objects", {}).get(path[:-1])
        if list_item is not None:
            return list_item
    exact = layout.get("objects", {}).get(path)
    if exact is not None:
        return exact
    return None


def _ordered_object_items(value, object_layout):
    if not object_layout:
        return list(value.items())

    known = [
        (key, value[key])
        for key in object_layout["keys"]
        if key in value
    ]
    unknown = [
        (key, item)
        for key, item in value.items()
        if key not in object_layout["keys"]
    ]
    return known + unknown


def _render_inline_object(value, object_layout):
    items = _ordered_object_items(value, object_layout)
    if not all(_is_json_scalar(item) for _, item in items):
        return None
    body = ", ".join(
        f"{json.dumps(key)}: {json.dumps(item)}"
        for key, item in items
    )
    return "{ " + body + " }"


def _render_json_value(value, path, indent, layout):
    prefix = " " * indent
    if isinstance(value, dict):
        object_layout = _layout_for_path(layout, path)
        if object_layout and object_layout.get("inline"):
            inline = _render_inline_object(value, object_layout)
            if inline is not None:
                return [prefix + inline]
        if not value:
            return [prefix + "{}"]

        lines = [prefix + "{"]
        previous_item = False
        known_keys = set(object_layout["keys"]) if object_layout else set()
        for key, item in _ordered_object_items(value, object_layout):
            if previous_item:
                lines[-1] += ","
            if previous_item and object_layout and key in known_keys:
                for _ in range(object_layout["blank_lines_before"].get(key, 0)):
                    lines.append("")
            elif previous_item and object_layout and key not in known_keys:
                lines.append("")

            child = _render_json_value(item, path + (key,), indent + 2, layout)
            key_prefix = " " * (indent + 2) + f"{json.dumps(key)}: "
            lines.append(key_prefix + child[0].strip())
            lines.extend(child[1:])
            previous_item = True
        lines.append(prefix + "}")
        return lines

    if isinstance(value, list):
        if not value:
            return [prefix + "[]"]
        is_comment_value = bool(path and _is_comment_key(path[-1]))
        if not is_comment_value and all(_is_json_scalar(item) for item in value):
            inline = "[" + ", ".join(json.dumps(item) for item in value) + "]"
            if len(prefix) + len(inline) <= 100:
                return [prefix + inline]

        lines = [prefix + "["]
        previous_item = False
        for index, item in enumerate(value):
            if previous_item:
                lines[-1] += ","
            lines.extend(
                _render_json_value(item, path + (index,), indent + 2, layout)
            )
            previous_item = True
        lines.append(prefix + "]")
        return lines

    return [prefix + json.dumps(value)]


def render_config_json(data, layout=None):
    if layout is None:
        return json.dumps(data, indent=2) + "\n"
    return "\n".join(_render_json_value(data, (), 0, layout)) + "\n"


def default_safe_config():
    """Return a minimal safe config for simulation and replay.

    The defaults a live config resolves missing keys with, with simulation on
    and every write switched off.
    """

    return _default_config(SIMULATION_SYSTEM_OVERRIDES, SIMULATION_DIAGNOSTICS_OVERRIDES)


def default_runtime_config():
    """Missing-key defaults for a normal (non-simulation) config load.

    The template's values (``SYSTEM_DEFAULTS`` and the section defaults), so a
    config that omits a key runs what the Admin and the documentation show as
    its default. Three keys keep a value of their own when missing
    (``MISSING_KEY_SYSTEM_DEFAULTS``, ``MISSING_KEY_STORAGE_DEFAULTS``): a
    config without ``dry_run`` or ``allow_state_reconciliation_writes`` stays
    without those writes, and one without ``storage.runtime_state_path``
    names none, so its runtime state is found where
    ``ems.paths.runtime_state_setting`` finds it. The write gates resolve to the release defaults, the same with
    or without a config-upgrade file rewrite. Safe-mode paths keep
    ``default_safe_config``.
    """

    return _default_config({"simulation_mode": False, **RELEASE_WRITE_GATE_DEFAULTS})


def _default_config(system_overrides, diagnostics_overrides=None):
    return {
        "config_schema_version": CURRENT_CONFIG_SCHEMA_VERSION,
        "system": {
            **copy.deepcopy(SYSTEM_DEFAULTS),
            **MISSING_KEY_SYSTEM_DEFAULTS,
            **system_overrides,
        },
        "storage": {**STORAGE_DEFAULTS, **MISSING_KEY_STORAGE_DEFAULTS},
        "winter": copy.deepcopy(WINTER_DEFAULTS),
        "dashboard": copy.deepcopy(DASHBOARD_DEFAULTS),
        "diagnostics": {**DIAGNOSTICS_DEFAULTS, **(diagnostics_overrides or {})},
        "energy_savings": copy.deepcopy(ENERGY_SAVINGS_DEFAULTS),
        "battery_full_charge_assist": copy.deepcopy(
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS
        ),
        "ac_charge_control": copy.deepcopy(AC_CHARGE_CONTROL_DEFAULTS),
        "battery_care": copy.deepcopy(BATTERY_CARE_DEFAULTS),
        "forecast": copy.deepcopy(FORECAST_DEFAULTS),
        "config_upgrade": copy.deepcopy(CONFIG_UPGRADE_DEFAULTS),
        "influxdb": copy.deepcopy(INFLUXDB_DEFAULTS),
        "devices": [],
        "zendure_mqtt": {},
        "grid_meter": {
            "type": "shelly",
            "ip": ""
        },
    }


def _deep_merge_defaults(defaults, values):
    if not isinstance(defaults, dict):
        return copy.deepcopy(values if values is not None else defaults)

    if not isinstance(values, dict):
        values = {}

    merged = copy.deepcopy(defaults)
    for key, value in values.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge_defaults(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def apply_runtime_config_defaults(config):
    """``config`` in the shapes v0.11.0 reads, merged over the runtime defaults."""

    if not isinstance(config, dict):
        config = {}
    config, _rewritten = rewrite_retired_config_shapes(config)
    return _deep_merge_defaults(default_runtime_config(), config)


def _is_comment_key(key):
    return isinstance(key, str) and key.startswith("_comment")


def _load_template_upgrade_data(base_dir=None):
    base_dir = base_dir or BASE_DIR or os.getcwd()
    path = resolve_template_path(base_dir=base_dir)
    with open(path) as f:
        raw_template = f.read()
    template = json.loads(raw_template)
    if not isinstance(template, dict):
        raise ValueError("config.template.json must contain a JSON object")
    layout = _extract_template_layout(raw_template)

    sample_devices = template.get("devices", [])
    device_defaults = {}
    if sample_devices and isinstance(sample_devices[0], dict):
        device_defaults = {
            key: copy.deepcopy(value)
            for key, value in sample_devices[0].items()
            if key not in ("name", "ip", "sn")
        }

    view = copy.deepcopy(template)
    view["config_schema_version"] = LATEST_CONFIG_SCHEMA_VERSION
    view["devices"] = []
    view.pop(CONFIG_REVISION_KEY, None)
    return view, path, device_defaults, layout


def _template_defaults_revision(base_dir=None):
    """The defaults revision the installed template records, 0 for a template older than it."""

    base_dir = base_dir or BASE_DIR or os.getcwd()
    with open(resolve_template_path(base_dir=base_dir)) as handle:
        return stored_revision(json.load(handle), CONFIG_REVISION_KEY)


def load_template_upgrade_view(base_dir=None):
    view, path, _, _ = _load_template_upgrade_data(base_dir)
    return view, path


def _path_exists(values, path):
    cursor = values
    for key in path:
        if isinstance(cursor, dict):
            if key not in cursor:
                return False
            cursor = cursor[key]
        elif isinstance(cursor, list) and isinstance(key, int):
            if key < 0 or key >= len(cursor):
                return False
            cursor = cursor[key]
        else:
            return False
    return True


def _path_value(values, path):
    cursor = values
    for key in path:
        cursor = cursor[key]
    return cursor


def _format_path(path):
    result = ""
    for item in path:
        if isinstance(item, int):
            result += f"[{item}]"
        elif result:
            result += f".{item}"
        else:
            result = str(item)
    return result


def _collect_added_paths(original, upgraded, path=(), *, comments):
    if comments and path and _is_comment_key(path[-1]):
        if original is MISSING:
            return [path]
        return []

    if isinstance(upgraded, dict):
        added = []
        original_dict = original if isinstance(original, dict) else {}
        for key, value in upgraded.items():
            is_comment = _is_comment_key(key)
            if comments != is_comment:
                continue
            child_path = path + (key,)
            child_original = (
                original_dict[key] if key in original_dict else MISSING
            )
            added.extend(
                _collect_added_paths(
                    child_original,
                    value,
                    child_path,
                    comments=comments,
                )
            )
        if comments:
            for key, value in upgraded.items():
                if not _is_comment_key(key):
                    child_path = path + (key,)
                    child_original = (
                        original_dict[key] if key in original_dict else MISSING
                    )
                    added.extend(
                        _collect_added_paths(
                            child_original,
                            value,
                            child_path,
                            comments=comments,
                        )
                    )
        return added

    if isinstance(upgraded, list):
        added = []
        original_list = original if isinstance(original, list) else []
        for index, value in enumerate(upgraded):
            original_value = (
                original_list[index]
                if index < len(original_list)
                else MISSING
            )
            added.extend(
                _collect_added_paths(
                    original_value,
                    value,
                    path + (index,),
                    comments=comments,
                )
            )
        return added

    if comments:
        return []

    if original is MISSING:
        return [path]
    return []


def _merge_template_upgrade_view(template, user_config, device_defaults):
    upgraded = _deep_merge_defaults(template, user_config)
    devices = user_config.get("devices")
    if isinstance(devices, list):
        enriched = []
        for item in devices:
            if isinstance(item, dict) and not is_read_only_device_config(item):
                enriched.append(_deep_merge_defaults(device_defaults, item))
            else:
                enriched.append(copy.deepcopy(item))
        upgraded["devices"] = enriched
    return upgraded


def read_config_schema_version(config):
    value = config.get("config_schema_version")
    if value is None:
        return 1
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigUpgradeError(
            f"invalid config_schema_version: {value!r}"
        ) from exc
    if parsed < 1:
        raise ConfigUpgradeError(
            f"invalid config_schema_version: {value!r}"
        )
    return parsed


def _migration_entry_parts(entry):
    if isinstance(entry, tuple):
        return entry[0], entry[1]
    return getattr(entry, "__name__", "schema migration"), entry


def rewrite_retired_config_shapes(config):
    """``config`` in the shapes this release reads, and one line per rewrite.

    Releases before v0.11.0 also read two older shapes, which v0.11.0 rewrites
    instead: a top-level ``shelly`` block (config schema 1) becomes
    ``grid_meter`` when the config names none, and goes; the connection keys an
    MQTT grid meter kept beside ``grid_meter.mqtt`` move into that block, where
    a key it already holds keeps its value. The paths kept in other sections
    before the ``storage`` section move into it
    (ems.storage.rewrite_storage_keys), and the log settings kept in ``system``
    and ``dashboard`` into ``diagnostics``
    (ems.diagnostics_section.rewrite_diagnostics_keys). A config with none of
    them comes back unchanged, with no lines.
    """

    if not isinstance(config, dict):
        return config, []
    rewritten, changes = storage_mod.rewrite_storage_keys(config)
    rewritten, diagnostics_changes = diagnostics_section.rewrite_diagnostics_keys(rewritten)
    rewritten, grid_changes = rewrite_retired_grid_meter_shapes(rewritten)
    return rewritten, changes + diagnostics_changes + grid_changes


def rewrite_retired_grid_meter_shapes(config):
    """The grid meter part of rewrite_retired_config_shapes: the ``shelly`` block and an MQTT meter's flat keys."""

    if not isinstance(config, dict):
        return config, []
    rewritten = copy.deepcopy(config)
    changes = []
    if "shelly" in rewritten:
        shelly = rewritten.pop("shelly")
        ip = str(shelly.get("ip") or "").strip() if isinstance(shelly, dict) else ""
        if ip and not isinstance(rewritten.get("grid_meter"), dict):
            rewritten["grid_meter"] = {"type": "shelly", "ip": ip}
            changes.append(f"shelly.ip -> grid_meter.ip ({json.dumps(ip)})")
        changes.append("shelly removed")
    grid = rewritten.get("grid_meter")
    if isinstance(grid, dict) and str(grid.get("type") or "").strip().lower() in MQTT_GRID_METER_TYPES:
        flat = [key for key in MQTT_GRID_METER_KEYS if key in grid]
        if flat:
            nested = dict(grid["mqtt"]) if isinstance(grid.get("mqtt"), dict) else {}
            for key in flat:
                value = grid.pop(key)
                if key in nested:
                    changes.append(f"grid_meter.{key} removed; grid_meter.mqtt.{key} kept")
                else:
                    nested[key] = value
                    changes.append(f"grid_meter.{key} -> grid_meter.mqtt.{key}")
            grid["mqtt"] = nested
    return rewritten, changes


def migrate_config_1_to_2(config, changes):
    rewritten, lines = rewrite_retired_grid_meter_shapes(config)
    for line in lines:
        changes.append({"path": "grid_meter", "value": line, "reason": "retired config shape"})
    return rewritten


def migrate_config_2_to_3(config, changes):
    return config


CONFIG_MIGRATIONS = {
    (1, 2): ("migrate legacy grid meter settings", migrate_config_1_to_2),
    (2, 3): ("enable template-sync-only schema marker", migrate_config_2_to_3),
}

TEMPLATE_PLACEHOLDER_VALUES = {
    "0.0.0.0",
    "example.com",
    "localhost",
    "your_sn",
    "your_token_here",
}


def _is_template_placeholder_host(host):
    if not host:
        return False
    value = str(host).strip().lower().rstrip(".")
    return (
        value in TEMPLATE_PLACEHOLDER_VALUES
        or value.endswith(".example.com")
        or is_template_address(value)
    )


def is_template_placeholder_value(value, *, address=False):
    """True for a template value; ``address`` also for a host nothing can parse.

    Only an address field fails closed on a value ``urlparse`` rejects: a topic
    or a URL password may contain ``[`` legitimately, but a device or broker
    address that cannot be parsed reaches nothing.
    """

    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False

    lowered = text.lower()
    if lowered in TEMPLATE_PLACEHOLDER_VALUES or is_template_address(lowered):
        return True
    if (
        lowered.startswith("your_")
        or lowered.startswith("your-")
        or "your_" in lowered
        or "your-" in lowered
    ):
        return True
    try:
        host = (urlparse(text if "://" in text else f"//{text}").hostname or "").lower()
    except ValueError:
        return address
    return _is_template_placeholder_host(host)


def _missing_or_placeholder(value, *, address=False):
    return (
        value is None
        or str(value).strip() == ""
        or is_template_placeholder_value(value, address=address)
    )


def grid_meter_mqtt_settings(grid_meter):
    """Return the MQTT backend settings of ``grid_meter.mqtt``."""

    if not isinstance(grid_meter, dict):
        return {}
    nested = grid_meter.get("mqtt")
    return copy.deepcopy(nested) if isinstance(nested, dict) else {}


def _zendure_mqtt_broker_connection(config, broker_ref):
    """Return raw connection settings for an effective broker profile, or None.

    Resolves ``broker_ref`` through the shared effective-profile resolver so the
    grid meter, the runtime and the credential scanner agree on which broker a
    ref names: ``default`` addresses the implicit legacy top-level broker even
    when other named brokers exist. Returns a dict with
    host/port/tls/tls_insecure/username/password/source/enabled, or ``None`` when
    the ref resolves to no effective broker.
    """

    from ems.zendure_mqtt.config_entries import (
        effective_broker_enabled,
        get_effective_mqtt_broker_profile,
    )

    effective = get_effective_mqtt_broker_profile(config, broker_ref)
    if effective is None:
        return None
    profile = effective.config
    tls, tls_insecure = resolve_mqtt_tls_metadata(
        tls_mode=profile.get("tls_mode"),
        tls=profile.get("tls"),
        tls_insecure=profile.get("tls_insecure"),
    )
    port = parse_mqtt_port(
        profile.get("port"), default=default_mqtt_port(tls)
    )
    return {
        "host": str(profile.get("host") or "").strip(),
        "port": port,
        "tls": tls,
        "tls_insecure": tls_insecure,
        "username": str(profile.get("username") or ""),
        "password": str(profile.get("password") or ""),
        "credentials_ref": profile.get("credentials_ref"),
        "source": str(profile.get("source") or "local_mqtt").strip().lower(),
        "enabled": effective_broker_enabled(effective),
    }


FORECAST_PUBLISH_REFUSALS = (
    "forecast_publish_broker_missing",
    "forecast_publish_broker_unknown",
    "forecast_publish_broker_invalid",
    "forecast_publish_broker_is_cloud",
    "forecast_publish_broker_off",
    "forecast_publish_broker_unused",
)


def forecast_publish_refusal(config, broker_ref):
    """Why the forecast cannot publish to the broker profile ``broker_ref``, or None (``FORECAST_PUBLISH_REFUSALS``).

    ``forecast_publish_broker_missing`` without a name,
    ``forecast_publish_broker_unknown`` for a name no broker profile with an
    address answers, ``forecast_publish_broker_invalid`` for a profile whose
    connection settings (TLS, port) the EMS refuses,
    ``forecast_publish_broker_is_cloud`` for a Zendure cloud
    broker, ``forecast_publish_broker_off`` for a profile switched off, and
    ``forecast_publish_broker_unused`` for one whose stored account the EMS
    does not keep: an account is kept while a device or the grid meter reads
    from the broker, and the built-in broker's own account always
    (``ems.mqtt_credentials.collect_mqtt_credential_consumers``).
    The publisher (``ems.forecast.publish.resolve_target``) and the Admin's
    choice and save check ask the same question here.
    """

    from ems.mqtt_credentials import collect_mqtt_credential_consumers
    from ems.zendure_mqtt.config_entries import DEFAULT_BROKER_REF, SOURCE_ZENDURE_CLOUD_MQTT

    if not broker_ref:
        return "forecast_publish_broker_missing"
    try:
        connection = _zendure_mqtt_broker_connection(config, broker_ref)
    except ValueError:
        return "forecast_publish_broker_invalid"
    if connection is None or not connection.get("host"):
        return "forecast_publish_broker_unknown"
    if connection.get("source") == SOURCE_ZENDURE_CLOUD_MQTT:
        return "forecast_publish_broker_is_cloud"
    if not connection.get("enabled"):
        return "forecast_publish_broker_off"
    if connection.get("credentials_ref"):
        path = "zendure_mqtt.credentials_ref" if broker_ref == DEFAULT_BROKER_REF else f"zendure_mqtt.brokers.{broker_ref}.credentials_ref"
        if path not in {consumer.config_path for consumer in collect_mqtt_credential_consumers(config)}:
            return "forecast_publish_broker_unused"
    return None


def forecast_publish_targets(config):
    """The broker profiles the forecast can publish to, in the config's order: ``[{ref, host, port}]`` (``forecast_publish_refusal``)."""

    from ems.zendure_mqtt.config_entries import iter_effective_mqtt_broker_profiles

    targets = []
    for profile in iter_effective_mqtt_broker_profiles(config):
        if forecast_publish_refusal(config, profile.broker_ref) is None:
            connection = _zendure_mqtt_broker_connection(config, profile.broker_ref)
            targets.append({"ref": profile.broker_ref, "host": connection["host"], "port": connection["port"]})
    return targets


def resolve_grid_meter_mqtt_settings(config):
    """Resolve the MQTT grid-meter connection, honoring a named broker profile.

    - ``grid_meter.mqtt.broker_ref`` present: the broker profile owns host, port,
      TLS and credentials; the grid-meter block keeps topic, payload format,
      value path and staleness. Inlining a conflicting connection value alongside
      ``broker_ref`` is rejected as ambiguous.
    - No ``broker_ref``: the existing inline ``grid_meter.mqtt`` settings are used
      unchanged (legacy configs keep working).

    Returns the merged MQTT settings dict (never mutates ``config``). Raises
    ``ValueError`` for an unknown/disabled broker ref or a conflicting inline
    connection value. Broker secrets are never copied into the grid-meter block
    on disk; they are only merged into the in-memory runtime settings here.
    """

    grid_meter = config.get("grid_meter") if isinstance(config, dict) else None
    settings = grid_meter_mqtt_settings(grid_meter)
    broker_ref = settings.get("broker_ref")
    if not (isinstance(broker_ref, str) and broker_ref.strip()):
        return settings

    broker_ref = broker_ref.strip()
    conflicting = mqtt_broker_reference_conflict_fields(settings)
    if conflicting:
        raise MqttBrokerReferenceAmbiguousError(conflicting, path="grid_meter.mqtt")

    connection = _zendure_mqtt_broker_connection(config, broker_ref)
    if connection is None:
        raise ValueError(
            f"grid_meter.mqtt.broker_ref '{broker_ref}' is not a configured "
            "zendure_mqtt broker profile"
        )
    if not connection["enabled"]:
        raise ValueError(
            f"grid_meter.mqtt.broker_ref '{broker_ref}' is disabled"
        )
    if connection["source"] != "local_mqtt":
        raise ValueError(
            f"grid_meter.mqtt.broker_ref '{broker_ref}' is not a local_mqtt broker; "
            "Zendure Cloud MQTT grid meters are not supported"
        )

    resolved = dict(settings)
    resolved.pop("broker_ref", None)
    resolved["host"] = connection["host"]
    resolved["port"] = connection["port"]
    resolved["tls"] = connection["tls"]
    resolved["tls_insecure"] = connection["tls_insecure"]
    resolved["username"] = connection["username"]
    resolved["password"] = connection["password"]
    resolved["credentials_ref"] = connection["credentials_ref"]
    return resolved


def mqtt_grid_meter_value_scale(settings):
    """The factor that turns an MQTT meter's values into W: 1, 1000 for kW, -1 to turn the sign."""

    scale = _strict_number(
        settings.get("value_scale"), "grid_meter.mqtt.value_scale", default=1.0, minimum=-1e6, maximum=1e6, integer=False
    )
    if scale == 0:
        raise ValueError("grid_meter.mqtt.value_scale must not be 0")
    return scale


def normalize_mqtt_grid_meter_settings(grid_meter, *, meter_type=None):
    meter_type = str(
        meter_type
        or (grid_meter.get("type") if isinstance(grid_meter, dict) else "mqtt")
    ).strip().lower()
    settings = grid_meter_mqtt_settings(grid_meter)

    credentials_ref = settings.get("credentials_ref")
    if isinstance(credentials_ref, str):
        credentials_ref = credentials_ref.strip() or None
    elif credentials_ref is not None:
        raise ValueError("MQTT grid meter credentials_ref must be a string")
    if credentials_ref and any(
        settings.get(key) not in (None, "") for key in ("username", "password")
    ):
        raise ValueError(
            "MQTT grid meter credentials_ref conflicts with inline credentials"
        )
    if credentials_ref:
        settings["credentials_ref"] = credentials_ref
    else:
        settings.pop("credentials_ref", None)

    for key in (
        "host",
        "username",
        "password",
        "topic",
        "payload_format",
        "value_path",
        "export_value_path",
    ):
        if key in settings and settings[key] is not None:
            settings[key] = str(settings[key])

    if not str(settings.get("host") or "").strip():
        raise ValueError("MQTT grid meter requires grid_meter.mqtt.host")
    if not str(settings.get("topic") or "").strip():
        raise ValueError("MQTT grid meter requires grid_meter.mqtt.topic")

    tls, tls_insecure = resolve_mqtt_tls_metadata(
        tls_mode=settings.get("tls_mode"),
        tls=settings.get("tls"),
        tls_insecure=settings.get("tls_insecure"),
    )
    try:
        settings["port"] = parse_mqtt_port(
            settings.get("port"), default=default_mqtt_port(tls)
        )
    except ValueError as exc:
        raise ValueError(
            f"MQTT grid meter has an invalid grid_meter.mqtt.port: {exc}"
        ) from exc

    from ems.zendure_mqtt.payload_values import PAYLOAD_FORMATS

    payload_format = str(settings.get("payload_format") or "number").strip().lower()
    if payload_format not in PAYLOAD_FORMATS:
        raise ValueError("MQTT grid meter payload_format must be " + " or ".join(PAYLOAD_FORMATS))
    if (
        meter_type == ZENDURE_SMARTMETER_D0_GRID_METER_TYPE
        and payload_format != "number"
    ):
        raise ValueError(
            "Zendure SmartMeter D0 grid meter requires payload_format number"
        )
    settings["payload_format"] = payload_format
    if payload_format != "json":
        settings.pop("value_path", None)
        settings.pop("export_value_path", None)
    settings["max_age_seconds"] = max(
        1,
        safe_int(settings.get("max_age_seconds", 15), 15, minimum=1),
    )
    if meter_type == ZENDURE_SMARTMETER_D0_GRID_METER_TYPE:
        settings.pop("value_scale", None)
    elif "value_scale" in settings:
        settings["value_scale"] = mqtt_grid_meter_value_scale(settings)
    # TLS mirrors the Zendure MQTT read client: plain by default, insecure only
    # when explicitly enabled.
    settings["tls"] = tls
    settings["tls_insecure"] = tls_insecure
    return settings


def _is_paced_battery_entry(device):
    from ems.anker import is_anker_device_config
    from ems.marstek import is_marstek_device_config

    return is_marstek_device_config(device) or is_anker_device_config(device)


def template_placeholder_paths(config):
    """Return required setup fields that still contain template-like values.

    A device switched off in the config (``devices[].enabled`` false) is
    neither read nor controlled, so its address and serial are not required.
    """

    if not isinstance(config, dict):
        return []

    paths = []
    from ems.zendure_mqtt.config_entries import (
        DEFAULT_BROKER_REF,
        config_entry_enabled,
        is_mqtt_telemetry_device_config,
    )

    devices = config.get("devices")
    configured_devices = []
    if isinstance(devices, list):
        configured_devices = [
            device for device in devices
            if isinstance(device, dict)
        ]
        for index, device in enumerate(configured_devices):
            # An entry read over MQTT has no ip/sn by design, so asking for
            # them would make a complete config look unfinished forever.
            if is_mqtt_telemetry_device_config(device) or not config_entry_enabled(device):
                continue
            if _missing_or_placeholder(device.get("ip"), address=True):
                paths.append(f"devices[{index}].ip")
            # A read-only device is reached by address alone; it has no serial.
            if not is_read_only_device_config(device) and not _is_paced_battery_entry(device) and _missing_or_placeholder(
                device.get("sn")
            ):
                paths.append(f"devices[{index}].sn")

    grid_meter = config.get("grid_meter")
    if isinstance(grid_meter, dict) and configured_devices:
        meter_type = str(grid_meter.get("type") or "shelly").strip().lower()
        if meter_type in MQTT_GRID_METER_TYPES:
            mqtt_settings = grid_meter_mqtt_settings(grid_meter)
            broker_ref = mqtt_settings.get("broker_ref")
            if isinstance(broker_ref, str) and broker_ref.strip():
                # A named broker profile owns the connection, so the inline host
                # is intentionally absent — validate the profile's host instead of
                # demanding an inline one. An unknown/disabled/non-local ref is a
                # genuine misconfiguration rejected by
                # resolve_grid_meter_mqtt_settings at load time, not a template
                # placeholder, so it is not flagged here.
                try:
                    connection = _zendure_mqtt_broker_connection(
                        config, broker_ref.strip()
                    )
                except ValueError:
                    # An invalid broker port (etc.) is rejected with an explicit
                    # error by resolve_grid_meter_mqtt_settings at load time.
                    connection = None
                if connection is not None and _missing_or_placeholder(
                    connection.get("host"), address=True
                ):
                    paths.append(
                        "zendure_mqtt.host"
                        if broker_ref.strip() == DEFAULT_BROKER_REF
                        else f"zendure_mqtt.brokers.{broker_ref.strip()}.host"
                    )
            elif _missing_or_placeholder(mqtt_settings.get("host"), address=True):
                paths.append("grid_meter.mqtt.host")
            if _missing_or_placeholder(mqtt_settings.get("topic")):
                paths.append("grid_meter.mqtt.topic")
        elif meter_type == "tasmota_http":
            by_ip = not str(grid_meter.get("url") or "").strip() and bool(grid_meter.get("ip"))
            endpoint = grid_meter.get("ip") if by_ip else grid_meter.get("url")
            if _missing_or_placeholder(endpoint, address=by_ip):
                paths.append("grid_meter.ip" if by_ip else "grid_meter.url")
            if _missing_or_placeholder(grid_meter.get("power_path")):
                paths.append("grid_meter.power_path")
        else:
            if _missing_or_placeholder(grid_meter.get("ip"), address=True):
                paths.append("grid_meter.ip")
            if meter_type == TIBBER_PULSE_GRID_METER_TYPE and _missing_or_placeholder(
                grid_meter.get("credentials_ref")
            ):
                paths.append("grid_meter.credentials_ref")

    return paths


def apply_template_placeholder_safety(config, *, emit_message=None):
    """Force no-write runtime mode while required setup fields are placeholders."""

    paths = template_placeholder_paths(config)
    if not paths:
        return config

    protected = copy.deepcopy(config)
    system = protected.get("system")
    if not isinstance(system, dict):
        system = protected["system"] = {}
    system["enabled"] = False
    system["dry_run"] = True
    for _transport, gate in _CONTROL_GATE_TRANSPORT.values():
        system[gate] = False
    system["allow_state_reconciliation_writes"] = False

    if emit_message:
        shown = ", ".join(paths[:6])
        if len(paths) > 6:
            shown += f", ... ({len(paths)} total)"
        emit_message(
            logging.WARNING,
            "Config still contains template placeholder values; "
            "forcing EMS control disabled, dry_run=true and hardware writes "
            f"disabled until configured fields are replaced: {shown}",
        )

    return protected


def run_config_schema_migrations(
    user_config,
    *,
    migrations=None,
    latest_schema=None,
):
    latest_schema = latest_schema or LATEST_CONFIG_SCHEMA_VERSION
    migrations = CONFIG_MIGRATIONS if migrations is None else migrations
    config = copy.deepcopy(user_config)
    current_schema = read_config_schema_version(config)

    if current_schema > latest_schema:
        raise ConfigUpgradeError(
            "config_schema_version "
            f"{current_schema} is newer than this EMS supports "
            f"({latest_schema}); config.json appears to come from a newer "
            "EMS version"
        )

    steps = []
    while current_schema < latest_schema:
        next_schema = current_schema + 1
        entry = migrations.get((current_schema, next_schema))
        if entry is None:
            raise ConfigUpgradeError(
                "missing config schema migration "
                f"{current_schema} -> {next_schema}; config.json not changed"
            )
        description, migration = _migration_entry_parts(entry)
        changes = []
        config = migration(config, changes)
        if not isinstance(config, dict):
            raise ConfigUpgradeError(
                f"config schema migration {current_schema} -> {next_schema} "
                "did not return a JSON object"
            )
        steps.append({
            "from": current_schema,
            "to": next_schema,
            "description": description,
            "changes": changes,
        })
        current_schema = next_schema

    config["config_schema_version"] = latest_schema
    return config, steps


def _items_from_paths(upgraded, paths):
    return [
        {
            "path": _format_path(path),
            "value": _path_value(upgraded, path),
        }
        for path in paths
    ]


def _collect_comment_items(values, path=()):
    items = []
    if isinstance(values, dict):
        for key, value in values.items():
            child_path = path + (key,)
            if _is_comment_key(key):
                items.append((child_path, copy.deepcopy(value)))
            else:
                items.extend(_collect_comment_items(value, child_path))
    elif isinstance(values, list):
        for index, value in enumerate(values):
            items.extend(_collect_comment_items(value, path + (index,)))
    return items


def _template_comment_items_for_config(user_config, base_dir=None):
    template, _, device_defaults, _ = _load_template_upgrade_data(base_dir)
    items = _collect_comment_items(template)

    devices = user_config.get("devices")
    if isinstance(devices, list):
        device_comment_items = _collect_comment_items(device_defaults)
        for index, device in enumerate(devices):
            if isinstance(device, dict) and not is_read_only_device_config(device):
                for path, value in device_comment_items:
                    items.append((("devices", index) + path, copy.deepcopy(value)))

    return items


def template_comment_differences(user_config, base_dir=None):
    if not isinstance(user_config, dict):
        raise ValueError("config.json must contain a JSON object")

    differences = []
    for path, template_value in _template_comment_items_for_config(
        user_config,
        base_dir,
    ):
        if _path_exists(user_config, path):
            current_value = _path_value(user_config, path)
            if current_value != template_value:
                differences.append({
                    "path": _format_path(path),
                    "value": copy.deepcopy(template_value),
                    "old_value": copy.deepcopy(current_value),
                })
    return differences


def refresh_template_comments(user_config, base_dir=None):
    if not isinstance(user_config, dict):
        raise ValueError("config.json must contain a JSON object")

    refreshed = copy.deepcopy(user_config)
    differences = []
    for path, template_value in _template_comment_items_for_config(
        refreshed,
        base_dir,
    ):
        if _path_exists(refreshed, path):
            current_value = _path_value(refreshed, path)
            if current_value != template_value:
                parent = _path_value(refreshed, path[:-1]) if path[:-1] else refreshed
                parent[path[-1]] = copy.deepcopy(template_value)
                differences.append({
                    "path": _format_path(path),
                    "value": copy.deepcopy(template_value),
                    "old_value": copy.deepcopy(current_value),
                })
    return refreshed, differences


def build_config_upgrade_plan(
    user_config,
    base_dir=None,
    *,
    migrations=None,
    latest_schema=None,
    refresh_defaults=True,
):
    if not isinstance(user_config, dict):
        raise ValueError("config.json must contain a JSON object")

    latest_schema = latest_schema or LATEST_CONFIG_SCHEMA_VERSION
    template, template_path, device_defaults, layout = _load_template_upgrade_data(
        base_dir
    )
    template["config_schema_version"] = latest_schema
    migrated_config, schema_steps = run_config_schema_migrations(
        user_config,
        migrations=migrations,
        latest_schema=latest_schema,
    )
    storage_moved = {
        f"{storage_mod.STORAGE_SECTION}.{target.key}"
        for target in storage_mod.TARGETS
        if target.legacy
        and isinstance(migrated_config.get(target.legacy[0]), dict)
        and isinstance(migrated_config[target.legacy[0]].get(target.legacy[1]), str)
        and migrated_config[target.legacy[0]][target.legacy[1]].strip()
    } | {
        f"{storage_mod.STORAGE_SECTION}.{key}"
        for (section_name, name), key in storage_mod.MOVED_SETTINGS
        if isinstance(migrated_config.get(section_name), dict) and name in migrated_config[section_name]
    }
    migrated_config, storage_moves = storage_mod.rewrite_storage_keys(migrated_config)
    diagnostics_moved = {
        f"{diagnostics_section.SECTION}.{name}"
        for section_name, name in diagnostics_section.MOVED_KEYS
        if isinstance(migrated_config.get(section_name), dict) and name in migrated_config[section_name]
    }
    migrated_config, diagnostics_moves = diagnostics_section.rewrite_diagnostics_keys(migrated_config)
    refreshed_defaults = []
    if refresh_defaults and _template_defaults_revision(base_dir) >= DEFAULTS_REVISION:
        migrated_config, refreshed_defaults = refresh_config_defaults(migrated_config, template)
    upgraded = _merge_template_upgrade_view(
        without_keys_the_upgrade_leaves_out(template),
        migrated_config,
        without_operating_values({"devices": [device_defaults]})["devices"][0],
    )
    upgraded["config_schema_version"] = latest_schema

    added_paths = _collect_added_paths(
        user_config,
        upgraded,
        comments=False,
    )
    comment_paths = _collect_added_paths(
        user_config,
        upgraded,
        comments=True,
    )

    migration_paths = {
        change["path"]
        for step in schema_steps
        for change in step.get("changes", [])
        if "path" in change
    } | storage_moved | diagnostics_moved
    added = [
        item for item in _items_from_paths(upgraded, added_paths)
        if item["path"] not in migration_paths and item["path"] != CONFIG_REVISION_KEY
    ]
    comments = _items_from_paths(upgraded, comment_paths)
    outdated_comments = template_comment_differences(user_config, base_dir)

    return {
        "template_path": template_path,
        "template_layout": layout,
        "upgraded_config": upgraded,
        "add": added,
        "comment_add": comments,
        "comment_refresh": outdated_comments,
        "schema_migrations": schema_steps,
        "refresh_defaults": refreshed_defaults,
        "migrate": [
            change
            for step in schema_steps
            for change in step.get("changes", [])
        ] + [
            {"path": storage_mod.STORAGE_SECTION, "value": line, "reason": "moved into the storage section"}
            for line in storage_moves
        ] + [
            {"path": diagnostics_section.SECTION, "value": line, "reason": "moved into the diagnostics section"}
            for line in diagnostics_moves
        ],
        "changed": without_defaults_revision(upgraded) != without_defaults_revision(user_config),
    }


def without_defaults_revision(config):
    """``config`` without its defaults revision, which alone is no change to offer."""

    return {key: value for key, value in config.items() if key != CONFIG_REVISION_KEY}


def refresh_config_defaults(config, template):
    """``config`` with its untouched old defaults moved to the template's.

    Every value still at a default a later release replaced (see
    ``ems.retired_defaults``) takes the template's value, or the replacement
    the registry names, and the config then records ``DEFAULTS_REVISION``. A config that records it already comes back
    as it is. Returns the config and the changes.
    """

    stored = stored_revision(config, CONFIG_REVISION_KEY)
    if stored >= DEFAULTS_REVISION:
        return config, []
    refreshed, changes = refresh_retired_defaults(config, template, stored)
    refreshed[CONFIG_REVISION_KEY] = DEFAULTS_REVISION
    return refreshed, changes


def describe_refreshed_defaults(changes):
    """One line per refreshed value: its path, the old default, the new one."""

    return [
        f"{change['path']}: {json.dumps(change['from'])} -> {json.dumps(change['to'])}"
        for change in changes
    ]


def write_config_json_atomic(path, data, *, layout=None):
    """Write ``data`` as the config at ``path``, replacing the file atomically.

    The writer every edit of an installed config goes through, so it carries a
    fresh setup's pending runtime reset to the config it writes.
    """

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    try:
        with open(path, "rb") as handle:
            replaced = handle.read()
    except OSError:
        replaced = None

    mode = 0o600
    uid = gid = None
    try:
        current = os.stat(path)
        mode = stat.S_IMODE(current.st_mode)
        uid, gid = current.st_uid, current.st_gid
    except FileNotFoundError:
        pass

    tmp_path = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(render_config_json(data, layout))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, mode)
        if uid is not None and gid is not None:
            try:
                os.chown(tmp_path, uid, gid)
            except PermissionError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.remove(tmp_path)
        except FileNotFoundError:
            pass
        raise
    if replaced is not None:
        _carry_runtime_reset(path, data, replaced)


def _carry_runtime_reset(path, data, replaced):
    """Carry a pending runtime reset along; the config is written by now.

    A failure is reported the way a startup config message is, since the
    startup upgrade writes through here before logging is set up.
    """

    from ems.runtime_state import carry_runtime_reset, config_digest

    try:
        with open(path, "rb") as handle:
            written = handle.read()
        carry_runtime_reset(path, data, config_digest(replaced), config_digest(written))
    except (OSError, ValueError) as exc:
        _emit_startup_config_message(
            logging.WARNING, f"event=runtime_reset_carry_failed path={path} error={exc}"
        )


def normalize_config_upgrade_config(config, *, emit_warning=None):
    if not isinstance(config, dict):
        config = {}

    merged = {
        **CONFIG_UPGRADE_DEFAULTS,
        **config,
    }

    mode = str(merged.get("on_startup", "")).strip().lower()
    if mode not in CONFIG_UPGRADE_STARTUP_MODES:
        if emit_warning:
            emit_warning(
                "Invalid config_upgrade.on_startup "
                f"{merged.get('on_startup')!r}; using 'check'."
            )
        mode = CONFIG_UPGRADE_DEFAULTS["on_startup"]

    backup_failure_policy = str(
        merged.get("backup_failure_policy", "")
    ).strip().lower()
    if backup_failure_policy not in CONFIG_UPGRADE_BACKUP_FAILURE_POLICIES:
        if emit_warning:
            emit_warning(
                "Invalid config_upgrade.backup_failure_policy "
                f"{merged.get('backup_failure_policy')!r}; using "
                "'continue_without_upgrade'."
            )
        backup_failure_policy = CONFIG_UPGRADE_DEFAULTS[
            "backup_failure_policy"
        ]

    return {
        "on_startup": mode,
        "backup_before_apply": safe_bool(
            merged.get("backup_before_apply"),
            CONFIG_UPGRADE_DEFAULTS["backup_before_apply"],
        ),
        "backup_failure_policy": backup_failure_policy,
    }


def _emit_startup_config_message(level, message):
    if logging.getLogger().handlers:
        logging.log(level, message)
    else:
        print(message, file=sys.stderr)


def _read_raw_config(path):
    """The config at ``path`` as an object, as the EMS reads it (scripts/mqtt_write_latency_probe.py reads it so)."""

    return _read_raw_config_and_sha256(path)[0]


def _read_raw_config_and_sha256(path):
    """The config at ``path`` and the SHA-256 of the bytes it was read from, in one read."""

    with open(path, "rb") as f:
        raw = f.read()
    data = json.loads(raw.decode(locale.getpreferredencoding(False)))
    if not isinstance(data, dict):
        raise ValueError("config.json must contain a JSON object")
    return data, hashlib.sha256(raw).hexdigest()


def _refresh_startup_config_defaults(raw_config, path, base_dir, *, backup, backup_factory, emit_message):
    """The config with its untouched old defaults refreshed, once, before EMS starts.

    Runs in check mode too: a missing key the EMS fills in memory, but a value
    at a retired default it reads as it is, so only the file can carry the new
    one. A value changes behind the same backup as an auto-upgrade; with no
    value to change only the revision is recorded. When the template or the
    backup fails, the EMS says so as a warning and starts with the file as it
    was; a file it may not write it only notes, since check mode never wrote.
    """

    if stored_revision(raw_config, CONFIG_REVISION_KEY) >= DEFAULTS_REVISION:
        return raw_config
    if not _config_writable(path):
        emit_message(logging.INFO, "Config defaults refresh skipped: config.json is not writable.")
        return raw_config
    try:
        template = _load_template_upgrade_data(base_dir)[0]
        template_revision = _template_defaults_revision(base_dir)
        with open(path) as handle:
            text = handle.read()
        layout = _own_layout_with_defaults_revision(text)
        unchanged = _same_config(json.loads(text), raw_config)
    except (OSError, ValueError) as exc:
        emit_message(logging.WARNING, f"Config defaults refresh skipped: {exc}")
        return raw_config
    if template_revision < DEFAULTS_REVISION:
        emit_message(
            logging.WARNING,
            "Config defaults refresh skipped: config.template.json is older than this EMS "
            f"(defaults revision {template_revision}, needs {DEFAULTS_REVISION}).",
        )
        return raw_config
    if not unchanged:
        emit_message(logging.INFO, "Config defaults refresh skipped: config.json changed while the EMS started.")
        return raw_config
    refreshed, changes = refresh_config_defaults(raw_config, template)
    written = _write_startup_config(
        raw_config,
        refreshed,
        path,
        base_dir,
        label="Config defaults refresh",
        layout=layout,
        backup=bool(changes) and backup,
        backup_factory=backup_factory,
        emit_message=emit_message,
        unwritable_level=logging.INFO,
        expected_text=text,
    )
    if written is None:
        return raw_config
    if changes:
        emit_message(
            logging.INFO,
            "Config defaults refreshed; these values were still at a default a later "
            "release replaced:\n  " + "\n  ".join(describe_refreshed_defaults(changes)),
        )
    return written


def normalize_startup_config_switches(raw_config, path, base_dir, *, backup, backup_factory, emit_message):
    """The config with its spelled switches written as booleans, before EMS starts.

    A switch spelled as text is written as the boolean the EMS already read
    from it (``ems.spelled_switches``), behind the same backup as an
    auto-upgrade, so the file shows what runs. With none, nothing is written.
    Only once the old-defaults refresh has recorded its revision: it tells a
    value set by hand from one left as shipped by its type too, so a text
    switch rewritten before it ran would look left as shipped and be moved.
    """

    from ems.spelled_switches import normalize_spelled_switches

    normalized, changes = normalize_spelled_switches(raw_config)
    if not changes:
        return raw_config
    if not _config_writable(path):
        emit_message(logging.INFO, "Switch rewrite skipped: config.json is not writable.")
        return raw_config
    try:
        with open(path) as handle:
            text = handle.read()
        layout = _own_layout(text)
        unchanged = _same_config(json.loads(text), raw_config)
    except (OSError, ValueError) as exc:
        emit_message(logging.WARNING, f"Switch rewrite skipped: {exc}")
        return raw_config
    if not unchanged:
        emit_message(logging.INFO, "Switch rewrite skipped: config.json changed while the EMS started.")
        return raw_config
    written = _write_startup_config(
        raw_config,
        normalized,
        path,
        base_dir,
        label="Switch rewrite",
        layout=layout,
        backup=backup,
        backup_factory=backup_factory,
        emit_message=emit_message,
        unwritable_level=logging.INFO,
        expected_text=text,
    )
    if written is None:
        return raw_config
    emit_message(
        logging.WARNING,
        "Config switches written as text were rewritten as the value EMS read from them:\n  "
        + "\n  ".join(describe_refreshed_defaults(changes)),
    )
    return written


def rewrite_startup_config_shapes(raw_config, path, base_dir, *, backup, backup_factory, emit_message):
    """The config in the shapes v0.11.0 reads, written once before EMS starts.

    ``rewrite_retired_config_shapes`` decides what changes; this writes it behind
    the same backup as an auto-upgrade, so the file holds what runs. With
    nothing to rewrite, nothing is written. A config that cannot be written
    keeps its old shape on disk; the EMS rewrites it in memory at every start
    until it can.
    """

    rewritten, changes = rewrite_retired_config_shapes(raw_config)
    if not changes:
        return raw_config
    if not _config_writable(path):
        emit_message(logging.INFO, "Config shape rewrite skipped: config.json is not writable.")
        return raw_config
    try:
        with open(path) as handle:
            text = handle.read()
        layout = _own_layout(text)
        unchanged = _same_config(json.loads(text), raw_config)
    except (OSError, ValueError) as exc:
        emit_message(logging.WARNING, f"Config shape rewrite skipped: {exc}")
        return raw_config
    if not unchanged:
        emit_message(logging.INFO, "Config shape rewrite skipped: config.json changed while the EMS started.")
        return raw_config
    written = _write_startup_config(
        raw_config,
        rewritten,
        path,
        base_dir,
        label="Config shape rewrite",
        layout=layout,
        backup=backup,
        backup_factory=backup_factory,
        emit_message=emit_message,
        unwritable_level=logging.INFO,
        expected_text=text,
    )
    if written is None:
        return raw_config
    emit_message(
        logging.WARNING,
        "Config shapes older releases read were rewritten as this release reads them:\n  " + "\n  ".join(changes),
    )
    return written


def move_startup_operating_values(runtime_data, persist, *, path=None, base_dir=None, emit_message=None, loaded=True):
    """Move the operating values still in ``config.json`` into the runtime state, once.

    docs/developer/settings-operation-store.md: an operating value lives in
    ``runtime-state.json`` only, except for a device without a runtime entry
    (one that never ran, one read without control), whose config entry keeps
    it. The starting EMS has filled ``runtime_data`` with every one, its
    runtime value where one was set, the config's as its own readers took it
    otherwise; ``persist`` writes that to disk, and then each value the
    runtime state holds for a device that owns an entry leaves the config,
    behind the same backup as an auto-upgrade. A value the file held
    differently is named: at the first move as information, since the
    dashboard's changes never reached the file before; after it as a warning,
    since only a hand edit puts one there (``OPERATING_VALUES_MOVED_KEY`` in
    the runtime state records the first move). Only at a live start that may
    write the config (``START_MAY_MOVE_OPERATING_VALUES``), only when the
    runtime state was read (``loaded``) and could be saved, and only while the
    file is still what this start read. Answers the moved paths.
    """

    if not START_MAY_MOVE_OPERATING_VALUES:
        return []
    path = path or config_path()
    base_dir = base_dir or BASE_DIR or os.getcwd()
    emit_message = emit_message or _emit_startup_config_message
    if not loaded:
        emit_message(logging.WARNING, "Operating values move skipped: runtime-state.json could not be read.")
        return []
    try:
        with open(path) as handle:
            text = handle.read()
        raw_config = json.loads(text)
    except (OSError, ValueError) as exc:
        emit_message(logging.WARNING, f"Operating values move skipped: {exc}")
        return []
    if not isinstance(raw_config, dict):
        return []
    if STARTED_RAW_CONFIG is not None and not _same_config(raw_config, STARTED_RAW_CONFIG):
        emit_message(logging.INFO, "Operating values move skipped: config.json changed since the EMS read it.")
        return []
    remaining, moved, dropped = _without_operating_values(raw_config, runtime_data)
    if not moved:
        return []
    if not _config_writable(path):
        emit_message(logging.INFO, "Operating values move skipped: config.json is not writable.")
        return []
    try:
        persist()
    except OSError as exc:
        emit_message(logging.WARNING, f"Operating values move skipped: runtime-state.json could not be written ({exc}).")
        return []
    upgrade_config = normalize_config_upgrade_config(raw_config.get("config_upgrade", {}))
    written = _write_startup_config(
        raw_config,
        remaining,
        path,
        base_dir,
        label="Operating values move",
        layout=_own_layout(text),
        backup=upgrade_config["backup_before_apply"],
        backup_factory=None,
        emit_message=emit_message,
        unwritable_level=logging.INFO,
        expected_text=text,
    )
    if written is None:
        return []
    emit_message(
        logging.INFO,
        "Operating values moved from config.json to runtime-state.json, where the "
        "dashboard and the Admin change them:\n  " + "\n  ".join(moved),
    )
    if dropped:
        emit_message(
            logging.WARNING if runtime_data.get(OPERATING_VALUES_MOVED_KEY) else logging.INFO,
            "Operating values in config.json differ from the ones the EMS runs; the running "
            "values are kept, change them on the dashboard or in the Admin:\n  "
            + "\n  ".join(f"{path}: config.json {before!r}, running {after!r}" for path, before, after in dropped),
        )
    if not runtime_data.get(OPERATING_VALUES_MOVED_KEY):
        runtime_data[OPERATING_VALUES_MOVED_KEY] = True
        try:
            persist()
        except OSError:
            pass
    return moved


def held_operating_device_values(device):
    """The operating values (ems.runtime_commands.OPERATION_DEVICE_KEYS) a config device entry holds in a form the EMS reads as itself.

    The ones a start's move takes out of ``config.json`` once the runtime
    entry holds them (_without_operating_values).
    """

    from ems.runtime_commands import DEVICE_FIELDS, OPERATION_DEVICE_KEYS

    if not isinstance(device, dict):
        return {}
    return {
        key: copy.deepcopy(device[key])
        for key in sorted(OPERATION_DEVICE_KEYS)
        if key in device and _readable(device[key], DEVICE_FIELDS.get(key))
    }


def operation_setting_section(path):
    """The section an operating setting's path names, and its key.

    ``winter.months`` is ``("winter", "months")``, and a section may nest as in
    ``config.json``: ``system.output_control.median_window`` is
    ``("system.output_control", "median_window")``.
    """

    section, _, key = str(path).rpartition(".")
    return section, key


def section_at(data, section, *, create=False):
    """The block a section name names in ``data``, a dotted one nested (``system.output_control``); None where there is none.

    With ``create`` a missing block is made; a block that is no object answers None.
    """

    block = data
    for name in str(section).split("."):
        if not isinstance(block, dict):
            return None
        if create and name not in block:
            block[name] = {}
        block = block.get(name)
    return block if isinstance(block, dict) else None


def operation_field(section, key):
    """The writer's rule for an operating setting (``ems.runtime_commands``), or None."""

    from ems.runtime_commands import SECTION_FIELDS, SYSTEM_FIELDS

    if section == "system":
        return SYSTEM_FIELDS.get(key)
    return SECTION_FIELDS.get(section, {}).get(key)


def without_operating_values(data):
    """``data``, a config or the template, without any operating value.

    The template still names them, as the starting values of a config written
    by hand that the first live start moves; the config upgrade never adds one
    back, and diagnose does not miss one.
    """

    from ems.runtime_commands import OPERATION_DEVICE_KEYS, OPERATION_SETTING_PATHS

    stripped = copy.deepcopy(data)
    if not isinstance(stripped, dict):
        return stripped
    for setting in OPERATION_SETTING_PATHS:
        section, key = operation_setting_section(setting)
        block = section_at(stripped, section)
        if block is not None:
            block.pop(key, None)
    for device in stripped.get("devices") if isinstance(stripped.get("devices"), list) else []:
        if isinstance(device, dict):
            for key in OPERATION_DEVICE_KEYS:
                device.pop(key, None)
    return stripped


def with_operating_values_from(data, source, *, leave_out=()):
    """``data``, a runtime state, with each operating value ``source`` holds readably where ``data`` holds none.

    ``source`` is a config or another runtime state: both nest a setting alike
    (``ems.runtime_commands.OPERATION_SETTING_PATHS``). A value ``data``
    already holds stays, as at the first live start; the paths in
    ``leave_out`` are not taken.
    """

    from ems.runtime_commands import OPERATION_SETTING_PATHS

    filled = copy.deepcopy(data) if isinstance(data, dict) else {}
    if not isinstance(source, dict):
        return filled
    for setting in sorted(OPERATION_SETTING_PATHS):
        if setting in leave_out:
            continue
        section, key = operation_setting_section(setting)
        block = section_at(source, section)
        if not isinstance(block, dict) or key not in block or not _readable(block[key], operation_field(section, key)):
            continue
        target = section_at(filled, section, create=True)
        if isinstance(target, dict) and key not in target:
            target[key] = copy.deepcopy(block[key])
    return filled


def without_keys_the_upgrade_leaves_out(data):
    """``data``, a config or the template, without the keys the config upgrade never adds.

    Every operating value (``without_operating_values``), and
    ``storage.runtime_state_path``: a config without it runs
    ``data/runtime-state.json``, the template's value anyway, and naming it
    would leave behind the runtime state a release before v0.11.0 kept beside
    the installation, which the start moves only for a config that names none
    (``ems.runtime_state.move_runtime_state_into_data``).
    """

    stripped = without_operating_values(data)
    storage = stripped.get(storage_mod.STORAGE_SECTION) if isinstance(stripped, dict) else None
    if isinstance(storage, dict):
        storage.pop("runtime_state_path", None)
    return stripped


def only_operating_values_removed(original, current):
    """Whether ``current`` is ``original`` with none, some or all of its operating values removed, and nothing else.

    That is all the switch-over (``move_startup_operating_values``) does to a
    config: it deletes operating values and rewrites none, so an operating
    value ``current`` still holds is the one ``original`` holds.
    """

    from ems.runtime_commands import OPERATION_DEVICE_KEYS, OPERATION_SETTING_PATHS

    if not isinstance(original, dict) or not isinstance(current, dict):
        return False
    if not _same_config(without_operating_values(original), without_operating_values(current)):
        return False
    for setting in OPERATION_SETTING_PATHS:
        section, key = operation_setting_section(setting)
        block = section_at(current, section)
        if block is not None and key in block and not _holds_same(section_at(original, section), key, block[key]):
            return False
    original_devices = original.get("devices") if isinstance(original.get("devices"), list) else []
    current_devices = current.get("devices") if isinstance(current.get("devices"), list) else []
    for source, device in zip(original_devices, current_devices):
        if isinstance(device, dict) and any(
            key in device and not _holds_same(source, key, device[key]) for key in OPERATION_DEVICE_KEYS
        ):
            return False
    return True


def _holds_same(block, key, value):
    return isinstance(block, dict) and key in block and _same_config(block[key], value)


def _without_operating_values(raw_config, runtime_data):
    """``raw_config`` without the operating values the runtime state holds for it: ``(config, moved paths, dropped)``.

    Every device that owns a runtime entry (ems.runtime_devices.stored_devices),
    switched on or off, loses its own; an entry that owns none, a switched-off
    copy under a running device's name, keeps them. A value the runtime state
    holds in a form the EMS cannot read stays in the config too, since the EMS
    falls back to it.
    ``dropped`` names each moved value the config held differently from the
    runtime state, ``(path, config value, running value)``: the running one
    is kept, so a value edited into the file by hand does not take effect.
    """

    from ems.runtime_commands import (
        DEVICE_FIELDS,
        OPERATION_DEVICE_KEYS,
        OPERATION_SETTING_PATHS,
    )

    remaining = copy.deepcopy(raw_config)
    runtime_data = runtime_data if isinstance(runtime_data, dict) else {}
    moved = []
    dropped = []
    for setting in sorted(OPERATION_SETTING_PATHS):
        section, key = operation_setting_section(setting)
        block = section_at(remaining, section)
        held = section_at(runtime_data, section)
        field = operation_field(section, key)
        if block is not None and key in block and held is not None and key in held and _readable(held[key], field):
            if _values_differ(block[key], held[key]):
                dropped.append((setting, block[key], held[key]))
            del block[key]
            moved.append(setting)
    from ems.runtime_devices import runtime_device_for, stored_devices

    devices = remaining.get("devices") if isinstance(remaining.get("devices"), list) else []
    runtime_devices = runtime_data.get("devices") if isinstance(runtime_data.get("devices"), dict) else {}
    owners = {id(entry): runtime_device_for(runtime_devices, name, serial) for name, serial, entry in stored_devices(devices)}
    for entry in http_control_device_configs(devices) + mqtt_control_device_configs(devices):
        owners.setdefault(id(entry), str(entry.get("name") or "").strip())
    for index, device in enumerate(devices):
        if id(device) not in owners:
            continue
        held = runtime_devices.get(owners[id(device)])
        if not isinstance(held, dict):
            continue
        for key in sorted(OPERATION_DEVICE_KEYS):
            if key in device and key in held and _readable(held[key], DEVICE_FIELDS.get(key)):
                if _values_differ(device[key], held[key]):
                    dropped.append((f"devices[{index}].{key}", device[key], held[key]))
                del device[key]
                moved.append(f"devices[{index}].{key}")
    return remaining, moved, dropped


def _readable(value, field):
    """Whether the EMS reads ``value`` as itself; one it cannot read falls back to the config's, which stays."""

    kind = field[0] if isinstance(field, tuple) and field else None
    if kind == "bool":
        return isinstance(value, bool)
    if kind in ("int", "float"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "enum":
        return isinstance(value, str) and value in (field[1] or ())
    if kind == "coordinate":
        return value is None or (isinstance(value, (int, float)) and not isinstance(value, bool))
    if kind == "name_or_none":
        return value is None or isinstance(value, str)
    if kind == "url_or_none":
        return value is None or isinstance(value, str)
    if kind == "time":
        if not isinstance(value, str) or not value.strip():
            return False
        try:
            normalize_force_time(value)
        except ValueError:
            return False
        return True
    return True


def _values_differ(before, after):
    return before != after or isinstance(before, bool) is not isinstance(after, bool)


def _same_config(left, right):
    """Whether two parsed configs are the same JSON, NaN included."""

    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _config_writable(path):
    """Whether the EMS may replace ``path``: the file and its directory are writable."""

    return os.access(path, os.W_OK) and os.access(os.path.dirname(path) or ".", os.W_OK)


def _own_layout(text):
    """The layout of a config ``text``, each list item its own rather than the first item's."""

    layout = _extract_template_layout(text)
    layout["list_item_objects"] = {}
    return layout


def _own_layout_with_defaults_revision(text):
    """The layout of a config ``text``, with the revision beside the schema version.

    So a refresh changes the values it refreshes and adds one line, and leaves
    the key order and blank lines of the rest as the file has them, each list
    item its own rather than the first item's.
    """

    layout = _own_layout(text)
    root = layout.get("objects", {}).get(())
    if root and CONFIG_REVISION_KEY not in root["keys"] and "config_schema_version" in root["keys"]:
        root["keys"].insert(root["keys"].index("config_schema_version") + 1, CONFIG_REVISION_KEY)
        root["blank_lines_before"][CONFIG_REVISION_KEY] = 0
    return layout


def _startup_config_upgrade_summary(plan):
    return len(plan.get("add", [])) + len(plan.get("comment_add", [])) + len(
        plan.get("migrate", [])
    )


def _create_startup_config_backup(raw_config, path, base_dir):
    from ems import backup as backup_mod

    runtime_config = apply_runtime_config_defaults(raw_config)
    return backup_mod.create_config_backup(
        runtime_config,
        base_dir=base_dir,
        config_path=path,
        backup_purpose="auto",
    )


def perform_startup_config_upgrade(
    raw_config,
    path,
    base_dir=None,
    *,
    backup_factory=None,
    emit_message=None,
    refresh_defaults=True,
):
    base_dir = base_dir or BASE_DIR or os.getcwd()
    emit_message = emit_message or _emit_startup_config_message

    def warn(message):
        emit_message(logging.WARNING, message)

    upgrade_config = normalize_config_upgrade_config(
        raw_config.get("config_upgrade", {}),
        emit_warning=warn,
    )
    mode = upgrade_config["on_startup"]
    if mode == "disabled":
        return raw_config

    if refresh_defaults:
        raw_config = rewrite_startup_config_shapes(
            raw_config,
            path,
            base_dir,
            backup=upgrade_config["backup_before_apply"],
            backup_factory=backup_factory,
            emit_message=emit_message,
        )
        raw_config = _refresh_startup_config_defaults(
            raw_config,
            path,
            base_dir,
            backup=upgrade_config["backup_before_apply"],
            backup_factory=backup_factory,
            emit_message=emit_message,
        )

    if refresh_defaults and stored_revision(raw_config, CONFIG_REVISION_KEY) >= DEFAULTS_REVISION:
        raw_config = normalize_startup_config_switches(
            raw_config,
            path,
            base_dir,
            backup=upgrade_config["backup_before_apply"],
            backup_factory=backup_factory,
            emit_message=emit_message,
        )

    try:
        plan = build_config_upgrade_plan(raw_config, base_dir, refresh_defaults=False)
    except (ConfigUpgradeError, OSError, ValueError) as exc:
        emit_message(
            logging.WARNING,
            f"Config startup upgrade check skipped: {exc}",
        )
        return raw_config

    if not plan["changed"]:
        return raw_config

    missing_count = _startup_config_upgrade_summary(plan)
    if mode == "check":
        emit_message(
            logging.INFO,
            "Config upgrade available: "
            f"{missing_count} missing keys from config.template.json.\n"
            "Run: python3 emsctl.py config upgrade --dry-run",
        )
        return raw_config

    written = _write_startup_config(
        raw_config,
        plan["upgraded_config"],
        path,
        base_dir,
        label="Config auto-upgrade",
        layout=plan.get("template_layout"),
        backup=upgrade_config["backup_before_apply"],
        backup_factory=backup_factory,
        emit_message=emit_message,
    )
    if written is None:
        return raw_config
    emit_message(
        logging.INFO,
        "Config auto-upgrade applied; reloading config.json before startup.",
    )
    return written


def _write_startup_config(
    raw_config,
    new_config,
    path,
    base_dir,
    *,
    label,
    layout,
    backup,
    backup_factory,
    emit_message,
    unwritable_level=logging.WARNING,
    expected_text=None,
):
    """Back ``raw_config`` up when asked, write ``new_config`` and read it back.

    ``None`` when the backup or the write fails, or when the file no longer
    reads ``expected_text`` because something else wrote it meanwhile, after
    saying so: the EMS then starts with the file as it is.
    """

    if backup:
        create_backup = backup_factory or _create_startup_config_backup
        try:
            backup_path = create_backup(raw_config, path, base_dir)
        except Exception as exc:
            emit_message(
                logging.WARNING,
                f"{label} skipped because backup failed. "
                f"Starting with existing config. Error: {exc}",
            )
            return None
        emit_message(logging.INFO, f"{label} backup created: {backup_path}")
    if expected_text is not None:
        try:
            with open(path) as handle:
                current = handle.read()
        except OSError:
            current = None
        if current != expected_text:
            emit_message(logging.INFO, f"{label} skipped: config.json changed while the EMS started.")
            return None
    try:
        write_config_json_atomic(path, new_config, layout=layout)
    except OSError as exc:
        emit_message(unwritable_level, f"{label} skipped: config.json could not be written: {exc}")
        return None
    global RUNNING_CONFIG_SHA256
    written, RUNNING_CONFIG_SHA256 = _read_raw_config_and_sha256(path)
    return written


ARGS = None
START_MAY_MOVE_OPERATING_VALUES = False
START_MAY_MOVE_RUNTIME_STATE = False
STARTED_RAW_CONFIG = None
RUNNING_CONFIG_SHA256 = None
OPERATING_VALUES_MOVED_KEY = "operating_values_moved"
BASE_DIR = None
CONFIG = None
LOADED_DEVICES = []
SETTINGS_READ_AT = None
SYSTEM_ENABLED = True
MAX_TOTAL_POWER = 0
MAX_DEVICE_POWER = 0
DEADBAND = 0
LOOP_INTERVAL = 5
OUTPUT_CONTROL_CONFIG = OUTPUT_CONTROL_DEFAULTS.copy()
RUNTIME_STATE_PATH = None
MIN_OUTPUT_LIMIT = 0
GRID_TARGET_DISCHARGE_W = 0
GRID_TARGET_CHARGE_W = 0
GRID_TARGET_MAX_W = 200
DRY_RUN = True
SIMULATION_MODE = False

# Canonical release defaults for the three output-control write gates. Local API
# and both MQTT transports default on; whether a transport actually writes is
# decided by its configuration presence (API key, broker host, per-device opt-in)
# and the runtime safety preconditions (dry_run/simulation/replay). The release
# template (config/config.template.json and config_catalog._DEFAULT_TEMPLATE),
# config upgrade and the normal runtime missing-key defaults
# (default_runtime_config) all resolve from this one definition, so a normal
# config that omits the gate keys behaves the same with or without a file
# rewrite. Safe paths (default_safe_config, template-placeholder safety) force
# every gate off, and the parser below keeps a fail-safe False fallback for a
# config that bypasses the defaults merge entirely.
RELEASE_WRITE_GATE_DEFAULTS = {
    "allow_hardware_writes": True,
    "allow_mqtt_local_control_writes": True,
    "allow_mqtt_zendure_control_writes": True,
    "allow_marstek_control_writes": False,
    "allow_anker_control_writes": False,
}

ALLOW_HARDWARE_WRITES = False
ALLOW_MQTT_LOCAL_CONTROL_WRITES = False
ALLOW_MQTT_ZENDURE_CONTROL_WRITES = False
ALLOW_MARSTEK_CONTROL_WRITES = False
ALLOW_ANKER_CONTROL_WRITES = False
ALLOW_STATE_RECONCILIATION_WRITES = False
RECONCILE_SMART_MODE = True
LOG_LEVEL = "info"
REDISTRIBUTE_CLAMPED_POWER = True
PV_KWP_WEIGHTING = True
PV_CHARGE_BALANCE_ENABLED = True
PV_CHARGE_BALANCE_DEADBAND_PERCENT = 5.0
PV_CHARGE_BALANCE_FULL_BIAS_PERCENT = 15.0
PV_CHARGE_BALANCE_STRENGTH = 1.0
BATTERY_KWH_WEIGHTING = True
SOC_RECONCILE_INTERVAL = 10
WINTER_CONFIG = WINTER_DEFAULTS.copy()
DASHBOARD_CONFIG = DASHBOARD_DEFAULTS.copy()
DIAGNOSTICS_CONFIG = DIAGNOSTICS_DEFAULTS.copy()
INFLUXDB_CONFIG = None
ENERGY_SAVINGS_CONFIG = ENERGY_SAVINGS_DEFAULTS.copy()
FORECAST_CONFIG = copy.deepcopy(FORECAST_DEFAULTS)
BATTERY_FULL_CHARGE_ASSIST_CONFIG = BATTERY_FULL_CHARGE_ASSIST_DEFAULTS.copy()
AC_CHARGE_CONTROL_CONFIG = AC_CHARGE_CONTROL_DEFAULTS.copy()
BATTERY_CARE_CONFIG = BATTERY_CARE_DEFAULTS.copy()
OFFGRID_SOCKET_MODES = {
    "standard": 0,
    "eco": 1,
    "off": 2
}


def offgrid_socket_mode_for(grid_off_mode):
    """Runtime offgrid mode seeded from a legacy ``devices[].grid_off_mode``."""

    for name, value in OFFGRID_SOCKET_MODES.items():
        if safe_int(grid_off_mode, -1) == value and grid_off_mode is not None:
            return name
    return "off"
ZENDURE_CONFIG = []
ZENDURE_MQTT_CONFIG = {}
GRID_METER_CONFIG = {
    "type": "shelly",
    "ip": ""
}


def load_config(args=None, base_dir=None):
    """Read config.json once for this process and keep what it held for each device.

    ``LOADED_DEVICES`` keeps the fingerprints (ems/device_fingerprints.py) of
    the device entries as the file holds them after the startup upgrade, so the
    control snapshot can say which entries this EMS runs. ``SETTINGS_READ_AT``
    is the wall-clock moment before the file was read: a change saved later is
    not part of what this EMS runs (ems/history/confirmed_retention.py).
    """

    global LOADED_DEVICES, SETTINGS_READ_AT, START_MAY_MOVE_OPERATING_VALUES, START_MAY_MOVE_RUNTIME_STATE, STARTED_RAW_CONFIG
    global RUNNING_CONFIG_SHA256
    LOADED_DEVICES = []
    args = args or ARGS
    base_dir = base_dir or BASE_DIR or os.getcwd()
    checked = any(getattr(args, flag, False) for flag in ("simulate", "replay", "self_test"))
    if not args.config and not os.environ.get("EMS_CONFIG_FILE") and not checked:
        try:
            moved = move_root_config_into_config_dir(base_dir)
        except OSError as exc:
            moved = None
            _emit_startup_config_message(
                logging.WARNING,
                f"config.json at the install root could not be moved into config/: {exc}. "
                "Move it there by hand; v0.11.0 reads only config/config.json.",
            )
        if moved is not None:
            _emit_startup_config_message(
                logging.WARNING,
                f"config.json moved from the install root to {moved}; the root file is kept as "
                f"config.json{ROOT_CONFIG_MOVED_SUFFIX}.",
            )
    path = str(resolve_config_path(args.config, base_dir=base_dir))
    args.config = path

    SETTINGS_READ_AT = time.time()
    try:
        raw_config, RUNNING_CONFIG_SHA256 = _read_raw_config_and_sha256(path)
    except FileNotFoundError:
        if args.simulate or args.replay or args.self_test:
            return default_safe_config()

        print("config.json missing. Please create it from template.")
        sys.exit(1)

    may_refresh = _start_may_refresh_defaults(args, raw_config)
    START_MAY_MOVE_RUNTIME_STATE = may_refresh
    raw_config = perform_startup_config_upgrade(
        raw_config,
        path,
        base_dir,
        refresh_defaults=may_refresh,
    )
    START_MAY_MOVE_OPERATING_VALUES = (
        may_refresh
        and normalize_config_upgrade_config(raw_config.get("config_upgrade", {}))["on_startup"] != "disabled"
        and stored_revision(raw_config, CONFIG_REVISION_KEY) >= DEFAULTS_REVISION
    )
    raw_config, _rewritten = rewrite_retired_config_shapes(raw_config)
    STARTED_RAW_CONFIG = copy.deepcopy(raw_config)
    LOADED_DEVICES = device_fingerprints(raw_config)
    runtime_config = apply_runtime_config_defaults(raw_config)
    return apply_template_placeholder_safety(
        runtime_config,
        emit_message=_emit_startup_config_message,
    )


def control_tuning(system, ac_charge_control, *, emit_warning=None):
    """The control tuning a ``system`` and an ``ac_charge_control`` section give, read as the EMS reads it.

    One reading for the start, which takes the config's sections, and for
    every cycle, which takes the runtime state's operating values over them
    (:func:`live_control_tuning`).
    """

    system = system if isinstance(system, dict) else {}
    defaults = SYSTEM_DEFAULTS
    output_control = system.get("output_control")
    return {
        "deadband": system.get("deadband", defaults["deadband"]),
        "output_control": {
            **OUTPUT_CONTROL_DEFAULTS,
            **(output_control if isinstance(output_control, dict) else {}),
        },
        "redistribute_clamped_power": _allocation_switch(
            system.get("redistribute_clamped_power", defaults["redistribute_clamped_power"])
        ),
        "pv_kwp_weighting": _allocation_switch(
            system.get("pv_kwp_weighting", defaults["pv_kwp_weighting"])
        ),
        "pv_charge_balance_enabled": safe_bool(
            system.get("pv_charge_balance_enabled", defaults["pv_charge_balance_enabled"]),
            defaults["pv_charge_balance_enabled"]
        ),
        "pv_charge_balance_deadband_percent": safe_float(
            system.get(
                "pv_charge_balance_deadband_percent", defaults["pv_charge_balance_deadband_percent"]
            ),
            float(defaults["pv_charge_balance_deadband_percent"]),
            minimum=0.0
        ),
        "pv_charge_balance_full_bias_percent": safe_float(
            system.get(
                "pv_charge_balance_full_bias_percent", defaults["pv_charge_balance_full_bias_percent"]
            ),
            float(defaults["pv_charge_balance_full_bias_percent"]),
            minimum=0.0
        ),
        "pv_charge_balance_strength": min(
            1.0,
            safe_float(
                system.get("pv_charge_balance_strength", defaults["pv_charge_balance_strength"]),
                float(defaults["pv_charge_balance_strength"]),
                minimum=0.0
            )
        ),
        "battery_kwh_weighting": _allocation_switch(
            system.get("battery_kwh_weighting", defaults["battery_kwh_weighting"])
        ),
        "soc_reconcile_interval": system.get(
            "soc_reconcile_interval", defaults["soc_reconcile_interval"]
        ),
        "ac_charge_control": normalize_ac_charge_control_config(
            ac_charge_control, emit_warning=emit_warning
        ),
    }


def install_control_tuning(tuning):
    """Make ``tuning`` (:func:`control_tuning`) the one the EMS runs."""

    global DEADBAND, OUTPUT_CONTROL_CONFIG, REDISTRIBUTE_CLAMPED_POWER, PV_KWP_WEIGHTING
    global PV_CHARGE_BALANCE_ENABLED, PV_CHARGE_BALANCE_DEADBAND_PERCENT
    global PV_CHARGE_BALANCE_FULL_BIAS_PERCENT, PV_CHARGE_BALANCE_STRENGTH
    global BATTERY_KWH_WEIGHTING, SOC_RECONCILE_INTERVAL, AC_CHARGE_CONTROL_CONFIG

    DEADBAND = tuning["deadband"]
    OUTPUT_CONTROL_CONFIG = tuning["output_control"]
    REDISTRIBUTE_CLAMPED_POWER = tuning["redistribute_clamped_power"]
    PV_KWP_WEIGHTING = tuning["pv_kwp_weighting"]
    PV_CHARGE_BALANCE_ENABLED = tuning["pv_charge_balance_enabled"]
    PV_CHARGE_BALANCE_DEADBAND_PERCENT = tuning["pv_charge_balance_deadband_percent"]
    PV_CHARGE_BALANCE_FULL_BIAS_PERCENT = tuning["pv_charge_balance_full_bias_percent"]
    PV_CHARGE_BALANCE_STRENGTH = tuning["pv_charge_balance_strength"]
    BATTERY_KWH_WEIGHTING = tuning["battery_kwh_weighting"]
    SOC_RECONCILE_INTERVAL = tuning["soc_reconcile_interval"]
    AC_CHARGE_CONTROL_CONFIG = tuning["ac_charge_control"]


def installed_control_tuning():
    """The control tuning the EMS runs now, as :func:`control_tuning` answers it."""

    return {
        "deadband": DEADBAND,
        "output_control": OUTPUT_CONTROL_CONFIG,
        "redistribute_clamped_power": REDISTRIBUTE_CLAMPED_POWER,
        "pv_kwp_weighting": PV_KWP_WEIGHTING,
        "pv_charge_balance_enabled": PV_CHARGE_BALANCE_ENABLED,
        "pv_charge_balance_deadband_percent": PV_CHARGE_BALANCE_DEADBAND_PERCENT,
        "pv_charge_balance_full_bias_percent": PV_CHARGE_BALANCE_FULL_BIAS_PERCENT,
        "pv_charge_balance_strength": PV_CHARGE_BALANCE_STRENGTH,
        "battery_kwh_weighting": BATTERY_KWH_WEIGHTING,
        "soc_reconcile_interval": SOC_RECONCILE_INTERVAL,
        "ac_charge_control": AC_CHARGE_CONTROL_CONFIG,
    }


def control_tuning_sections(config, runtime_data):
    """``config``'s ``system`` and ``ac_charge_control`` with ``runtime_data``'s operating tuning over them.

    A value the runtime state holds in a form the EMS cannot read gives way to
    the config's. The AC charging switch keeps its own reader
    (:func:`ac_charge_control_enabled`), so only its thresholds come over.
    """

    config = config if isinstance(config, dict) else {}
    system = dict(config.get("system")) if isinstance(config.get("system"), dict) else {}
    output_control = system.get("output_control")
    output_control = dict(output_control) if isinstance(output_control, dict) else {}
    ac_charge_control = config.get("ac_charge_control")
    ac_charge_control = dict(ac_charge_control) if isinstance(ac_charge_control, dict) else {}
    return _tuning_held_over(system, output_control, ac_charge_control, runtime_data)


def _tuning_held_over(system, output_control, ac_charge_control, runtime_data):
    """``system`` (with ``output_control``) and ``ac_charge_control`` with the operating tuning ``runtime_data`` holds readably over them."""

    from ems.runtime_commands import OUTPUT_CONTROL_SECTION, SECTION_FIELDS, SYSTEM_FIELDS

    runtime_data = runtime_data if isinstance(runtime_data, dict) else {}
    tuned = (
        (system, section_at(runtime_data, "system"), _TUNING_SYSTEM_KEYS, SYSTEM_FIELDS),
        (output_control, section_at(runtime_data, OUTPUT_CONTROL_SECTION), SECTION_FIELDS[OUTPUT_CONTROL_SECTION], SECTION_FIELDS[OUTPUT_CONTROL_SECTION]),
        (ac_charge_control, section_at(runtime_data, "ac_charge_control"), _TUNING_AC_CHARGE_KEYS, SECTION_FIELDS["ac_charge_control"]),
    )
    for target, held, keys, fields in tuned:
        for key in keys:
            if held is not None and key in held and _readable(held[key], fields.get(key)):
                target[key] = held[key]
    system["output_control"] = output_control
    return system, ac_charge_control


_TUNING_SYSTEM_KEYS = (
    "deadband",
    "redistribute_clamped_power",
    "pv_kwp_weighting",
    "battery_kwh_weighting",
    "pv_charge_balance_enabled",
    "pv_charge_balance_strength",
    "pv_charge_balance_deadband_percent",
    "pv_charge_balance_full_bias_percent",
    "soc_reconcile_interval",
)
_TUNING_AC_CHARGE_KEYS = (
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
)


def control_tuning_seed(tuning=None):
    """``tuning`` (:func:`control_tuning`; the one the EMS runs when None) as ``(system, ac_charge_control)``, as a new runtime state starts with it.

    The ``system`` part nests ``output_control`` as ``config.json`` does.
    """

    from ems.runtime_commands import OUTPUT_CONTROL_SECTION, SECTION_FIELDS

    installed = installed_control_tuning() if tuning is None else tuning
    system = {key: installed[key] for key in _TUNING_SYSTEM_KEYS}
    system["output_control"] = {
        key: installed["output_control"][key]
        for key in SECTION_FIELDS[OUTPUT_CONTROL_SECTION]
        if key in installed["output_control"]
    }
    ac_charge_control = {
        key: installed["ac_charge_control"][key]
        for key in _TUNING_AC_CHARGE_KEYS
        if key in installed["ac_charge_control"]
    }
    return system, ac_charge_control


def held_control_tuning(runtime_state=None):
    """The operating tuning the runtime state holds readably, ``{"system": ..., "ac_charge_control": ...}``."""

    system, ac_charge_control = _tuning_held_over({}, {}, {}, getattr(runtime_state, "data", None))
    return {"system": system, "ac_charge_control": ac_charge_control}


def live_control_tuning(runtime_state=None, *, emit_warning=None):
    """The control tuning as it holds now: what the runtime state holds readably over what the EMS runs.

    A value the runtime state does not hold, or holds in a form the EMS cannot
    read, stays as the EMS runs it: the config's from the start, the last one
    taken from the runtime state after it.
    """

    installed = installed_control_tuning()
    system, ac_charge_control = _tuning_held_over(
        {key: installed[key] for key in _TUNING_SYSTEM_KEYS},
        dict(installed["output_control"]),
        dict(installed["ac_charge_control"]),
        getattr(runtime_state, "data", None),
    )
    return control_tuning(system, ac_charge_control, emit_warning=emit_warning)


def _allocation_switch(value):
    """An allocation switch: its words as ``safe_bool`` reads them, anything else by its truth, as before."""

    return safe_bool(value, bool(value))


def _start_may_refresh_defaults(args, raw_config):
    """Whether this start may move old defaults: a live start, not a check or a test.

    A dry run or a simulation is read as ``initialize`` reads it, from the
    config with its defaults and the placeholder safety, so a start the EMS
    runs dry never lets the refresh write.
    """

    for flag in ("simulate", "replay", "self_test", "dry_run", "preflight"):
        if getattr(args, flag, False):
            return False
    try:
        effective = apply_template_placeholder_safety(
            apply_runtime_config_defaults(raw_config),
            emit_message=lambda level, message: None,
        )
    except Exception:
        return False
    system = effective.get("system") if isinstance(effective.get("system"), dict) else {}
    return not (config_dry_run(system) or runtime_control_flag(system, "simulation_mode"))


def config_dry_run(system):
    """Whether a ``system`` block runs dry: its flag, or a simulation flag it cannot read."""

    return runtime_control_flag(system, "dry_run") or not all(
        control_flag_is_valid(system, name) for name in CONTROL_FLAGS_INVALID_FORCE_DRY_RUN
    )


def initialize(args, base_dir):
    global ARGS, BASE_DIR, CONFIG, SYSTEM_ENABLED
    global MAX_TOTAL_POWER, MAX_DEVICE_POWER, LOOP_INTERVAL
    global RUNTIME_STATE_PATH, MIN_OUTPUT_LIMIT
    global GRID_TARGET_DISCHARGE_W, GRID_TARGET_CHARGE_W
    global DRY_RUN, SIMULATION_MODE, ALLOW_HARDWARE_WRITES
    global ALLOW_MQTT_LOCAL_CONTROL_WRITES, ALLOW_MQTT_ZENDURE_CONTROL_WRITES
    global ALLOW_MARSTEK_CONTROL_WRITES, ALLOW_ANKER_CONTROL_WRITES
    global ALLOW_STATE_RECONCILIATION_WRITES
    global RECONCILE_SMART_MODE, LOG_LEVEL
    global WINTER_CONFIG, DASHBOARD_CONFIG, DIAGNOSTICS_CONFIG
    global INFLUXDB_CONFIG
    global ENERGY_SAVINGS_CONFIG, BATTERY_FULL_CHARGE_ASSIST_CONFIG, FORECAST_CONFIG
    global BATTERY_CARE_CONFIG
    global ZENDURE_CONFIG, ZENDURE_MQTT_CONFIG, GRID_METER_CONFIG

    ARGS = args
    BASE_DIR = base_dir
    CONFIG = load_config(args, base_dir)

    SYSTEM_ENABLED = runtime_control_flag(CONFIG["system"], "enabled")
    MAX_TOTAL_POWER = CONFIG["system"]["max_total_power"]
    MAX_DEVICE_POWER = CONFIG["system"]["max_device_power"]
    LOOP_INTERVAL = CONFIG["system"]["loop_interval"]
    RUNTIME_STATE_PATH = storage_mod.configured(CONFIG, "runtime_state_path")

    try:
        MIN_OUTPUT_LIMIT = max(
            0,
            int(CONFIG["system"].get("min_output_limit", SYSTEM_DEFAULTS["min_output_limit"]))
        )
    except (TypeError, ValueError):
        MIN_OUTPUT_LIMIT = SYSTEM_DEFAULTS["min_output_limit"]
    GRID_TARGET_DISCHARGE_W = grid_target_w(CONFIG["system"].get("grid_target_discharge_w"))
    GRID_TARGET_CHARGE_W = grid_target_w(CONFIG["system"].get("grid_target_charge_w"))

    system_config = CONFIG["system"]
    DRY_RUN = config_dry_run(system_config) or args.dry_run
    SIMULATION_MODE = (
        runtime_control_flag(system_config, "simulation_mode") or args.simulate
    )
    ALLOW_HARDWARE_WRITES = runtime_control_flag(system_config, "allow_hardware_writes")
    ALLOW_MQTT_LOCAL_CONTROL_WRITES = runtime_control_flag(
        system_config, "allow_mqtt_local_control_writes"
    )
    ALLOW_MARSTEK_CONTROL_WRITES = runtime_control_flag(
        system_config, "allow_marstek_control_writes"
    )
    ALLOW_ANKER_CONTROL_WRITES = runtime_control_flag(
        system_config, "allow_anker_control_writes"
    )
    ALLOW_MQTT_ZENDURE_CONTROL_WRITES = runtime_control_flag(
        system_config, "allow_mqtt_zendure_control_writes"
    )
    ALLOW_STATE_RECONCILIATION_WRITES = runtime_control_flag(
        system_config, "allow_state_reconciliation_writes"
    )
    RECONCILE_SMART_MODE = runtime_control_flag(system_config, "reconcile_smart_mode")
    DIAGNOSTICS_CONFIG = normalize_diagnostics_config(CONFIG.get(diagnostics_section.SECTION))
    LOG_LEVEL = DIAGNOSTICS_CONFIG["log_level"]

    if args.simulate or args.replay:
        LOG_LEVEL = "debug"

    WINTER_CONFIG = {
        **WINTER_DEFAULTS,
        **CONFIG.get("winter", {})
    }
    DASHBOARD_CONFIG = normalize_dashboard_config(CONFIG.get("dashboard", {}))
    INFLUXDB_CONFIG = resolve_influxdb_config(CONFIG)
    ENERGY_SAVINGS_CONFIG = {
        **ENERGY_SAVINGS_DEFAULTS,
        **CONFIG.get("energy_savings", {})
    }
    BATTERY_FULL_CHARGE_ASSIST_CONFIG = normalize_battery_full_charge_assist_config(
        CONFIG.get("battery_full_charge_assist", {})
    )
    FORECAST_CONFIG = normalize_forecast_config(CONFIG.get("forecast"))
    install_control_tuning(control_tuning(CONFIG["system"], CONFIG.get("ac_charge_control")))
    BATTERY_CARE_CONFIG = normalize_battery_care_config(CONFIG.get("battery_care"))
    ZENDURE_CONFIG = CONFIG["devices"]
    zendure_mqtt_config = CONFIG.get("zendure_mqtt", {})
    ZENDURE_MQTT_CONFIG = zendure_mqtt_config if isinstance(zendure_mqtt_config, dict) else {}
    configured_grid_meter = CONFIG.get("grid_meter")
    if isinstance(configured_grid_meter, dict):
        GRID_METER_CONFIG = dict(configured_grid_meter)
        GRID_METER_CONFIG["type"] = str(
            GRID_METER_CONFIG.get("type", "shelly")
        ).strip().lower()
        for key in (
            "ip",
            "url",
            "power_path",
            "host",
            "username",
            "password",
            "topic",
            "payload_format",
            "value_path",
        ):
            if key in GRID_METER_CONFIG and GRID_METER_CONFIG[key] is not None:
                GRID_METER_CONFIG[key] = str(GRID_METER_CONFIG[key])
        if GRID_METER_CONFIG["type"] in MQTT_GRID_METER_TYPES:
            # Resolve a named broker profile (if any) before validation so the
            # runtime settings carry the broker's host/port/TLS/credentials.
            resolved_mqtt = resolve_grid_meter_mqtt_settings(CONFIG)
            GRID_METER_CONFIG["mqtt"] = normalize_mqtt_grid_meter_settings(
                {"type": GRID_METER_CONFIG["type"], "mqtt": resolved_mqtt},
                meter_type=GRID_METER_CONFIG["type"],
            )
            for stale_key in (
                "ip",
                "url",
                "power_path",
                "channels",
                "host",
                "port",
                "tls",
                "tls_insecure",
                "username",
                "password",
                "topic",
                "payload_format",
                "value_path",
                "max_age_seconds",
            ):
                GRID_METER_CONFIG.pop(stale_key, None)
        if (
            "channels" in GRID_METER_CONFIG
            and GRID_METER_CONFIG["channels"] is not None
        ):
            if not isinstance(GRID_METER_CONFIG["channels"], list):
                raise ValueError("grid_meter.channels must be a list")
            normalized_channels = []
            for item in GRID_METER_CONFIG["channels"]:
                value = str(item).strip().lower()
                if not value:
                    raise ValueError(
                        "grid_meter.channels must not contain empty values"
                    )
                normalized_channels.append(value)
            GRID_METER_CONFIG["channels"] = normalized_channels
    else:
        GRID_METER_CONFIG = {"type": "shelly", "ip": ""}

    return CONFIG


def dashboard_endpoint(dashboard):
    """``(port, tls)`` the EMS serves its dashboard on, read from a ``dashboard`` section as the EMS reads it."""

    dashboard = dashboard if isinstance(dashboard, dict) else {}
    return (
        safe_int(dashboard.get("port", 8080), 8080, minimum=1),
        safe_bool(dashboard.get("ssl_enabled", False), False),
    )


def dashboard_local_url(config):
    """The address of ``config``'s dashboard on this host, as the EMS serves it."""

    dashboard = config.get("dashboard") if isinstance(config, dict) else None
    port, tls = dashboard_endpoint(dashboard)
    return f"{'https' if tls else 'http'}://localhost:{port}"


def device_client_settings(entry):
    """What a controlled device entry hands the client that controls it, HTTP or MQTT alike.

    A missing key reads as the EMS has always read it: SoC limits 0 (left
    unmanaged), smart mode 1, the device's power the fallback
    ``system.max_device_power``, PV and battery size 1.0, both AC directions
    on, no charge power limit of its own.
    """

    return {
        "min_soc": entry.get("min_soc", 0),
        "max_soc": entry.get("max_soc", 0),
        "smart_mode": entry.get("smart_mode", 1),
        "grid_off_mode": entry.get("grid_off_mode"),
        "max_power": entry.get("max_power", MAX_DEVICE_POWER),
        "pv_kwp": entry.get("pv_kwp", 1.0),
        "battery_kwh": entry.get("battery_kwh", 1.0),
        "pv_priority_factor": entry.get("pv_priority_factor", 1.0),
        "ac_discharge_enabled": entry.get("ac_discharge_enabled", True),
        "ac_charge_enabled": entry.get("ac_charge_enabled", True),
        "max_charge_power_w": entry.get("max_charge_power_w", 0),
    }


def marstek_control_device_configs(devices=None):
    """Return enabled ``marstek_venus`` entries that opt in to control (``capabilities.write_output_limit=true``).

    Writes to them pass ``allow_marstek_control_writes``, off unless set; an
    entry that does not opt in is only read (:func:`ems.marstek.build_marstek_device_runtime`).
    """

    from ems.marstek import is_marstek_device_config, marstek_controlled
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    if devices is None:
        devices = ZENDURE_CONFIG
    if not isinstance(devices, list):
        return []
    return [
        item for item in devices
        if is_marstek_device_config(item) and marstek_controlled(item) and config_entry_enabled(item)
    ]


def marstek_controller_configs(devices=None):
    """The Marstek entries the control loop regulates: those that opt in, while ``allow_marstek_control_writes`` is set.

    With the gate shut an entry that opts in is only read
    (:func:`ems.marstek.build_marstek_device_runtime`): a battery whose writes
    are held back would still take a share of the target the others then lack.
    """

    return marstek_control_device_configs(devices) if ALLOW_MARSTEK_CONTROL_WRITES else []


def marstek_device_settings(device):
    """The settings a Marstek Venus entry builds its client from; ``ValueError`` names what is missing."""

    from ems.marstek import DEFAULT_PORT, DEFAULT_POLL_SECONDS, MIN_POLL_SECONDS

    name = str(device.get("name") or "").strip()
    host = str(device.get("ip") or device.get("host") or "").strip()
    if not name:
        raise ValueError("Marstek Venus device requires a name")
    if not host:
        raise ValueError(f"Marstek Venus device {name} requires an ip")
    port = min(65535, safe_int(device.get("port", DEFAULT_PORT), DEFAULT_PORT, minimum=1))
    return {
        "name": name,
        "host": host,
        "port": port,
        "max_power": safe_float(device.get("max_power", 800), 800, minimum=0),
        "max_charge_power_w": safe_float(device.get("max_charge_power_w", 0), 0, minimum=0),
        "rated_charge_power_w": safe_int(device.get("rated_charge_power_w", 2500), 2500, minimum=0),
        "battery_kwh": safe_float(device.get("battery_kwh", 5.12), 5.12, minimum=0.1),
        "pv_kwp": safe_float(device.get("pv_kwp", 1.0), 1.0, minimum=0.0),
        "pv_priority_factor": safe_float(device.get("pv_priority_factor", 1.0), 1.0, minimum=0.0),
        "min_soc": min(100.0, safe_float(device.get("min_soc", 10), 10, minimum=0)),
        "max_soc": min(100.0, safe_float(device.get("max_soc", 100), 100, minimum=0)),
        "ac_charge_enabled": safe_bool(device.get("ac_charge_enabled", True), True),
        "ac_discharge_enabled": safe_bool(device.get("ac_discharge_enabled", True), True),
        "poll_seconds": safe_float(device.get("poll_seconds", DEFAULT_POLL_SECONDS), DEFAULT_POLL_SECONDS, minimum=MIN_POLL_SECONDS),
    }


def anker_control_device_configs(devices=None):
    """Return enabled ``anker_solix`` entries that opt in to control (``capabilities.write_output_limit=true``).

    Writes to them pass ``allow_anker_control_writes``, off unless set; an
    entry that does not opt in is only read (:func:`ems.anker.build_anker_device_runtime`).
    """

    from ems.anker import anker_controlled, is_anker_device_config
    from ems.zendure_mqtt.config_entries import config_entry_enabled

    if devices is None:
        devices = ZENDURE_CONFIG
    if not isinstance(devices, list):
        return []
    return [
        item for item in devices
        if is_anker_device_config(item) and anker_controlled(item) and config_entry_enabled(item)
    ]


def anker_controller_configs(devices=None):
    """The Anker entries the control loop regulates: those that opt in, while ``allow_anker_control_writes`` is set.

    With the gate shut an entry that opts in is only read
    (:func:`ems.anker.build_anker_device_runtime`).
    """

    return anker_control_device_configs(devices) if ALLOW_ANKER_CONTROL_WRITES else []


def anker_device_settings(device):
    """The settings an Anker SOLIX entry builds its client from; ``ValueError`` names what is missing."""

    from ems.anker import DEFAULT_POLL_SECONDS, DEFAULT_PORT, DEFAULT_UNIT_ID, MIN_POLL_SECONDS

    name = str(device.get("name") or "").strip()
    host = str(device.get("ip") or device.get("host") or "").strip()
    if not name:
        raise ValueError("Anker SOLIX device requires a name")
    if not host:
        raise ValueError(f"Anker SOLIX device {name} requires an ip")
    return {
        "name": name,
        "host": host,
        "port": min(65535, safe_int(device.get("port", DEFAULT_PORT), DEFAULT_PORT, minimum=1)),
        "unit_id": min(247, safe_int(device.get("unit_id", DEFAULT_UNIT_ID), DEFAULT_UNIT_ID, minimum=1)),
        "max_power": safe_float(device.get("max_power", 800), 800, minimum=0),
        "max_charge_power_w": safe_float(device.get("max_charge_power_w", 0), 0, minimum=0),
        "rated_charge_power_w": safe_int(device.get("rated_charge_power_w", 1200), 1200, minimum=0),
        "battery_kwh": safe_float(device.get("battery_kwh", 5.0), 5.0, minimum=0.1),
        "pv_kwp": safe_float(device.get("pv_kwp", 1.0), 1.0, minimum=0.0),
        "pv_priority_factor": safe_float(device.get("pv_priority_factor", 1.0), 1.0, minimum=0.0),
        "min_soc": min(100.0, safe_float(device.get("min_soc", 10), 10, minimum=0)),
        "max_soc": min(100.0, safe_float(device.get("max_soc", 100), 100, minimum=0)),
        "ac_charge_enabled": safe_bool(device.get("ac_charge_enabled", True), True),
        "ac_discharge_enabled": safe_bool(device.get("ac_discharge_enabled", True), True),
        "poll_seconds": safe_float(device.get("poll_seconds", DEFAULT_POLL_SECONDS), DEFAULT_POLL_SECONDS, minimum=MIN_POLL_SECONDS),
    }


def http_control_device_configs(devices=None):
    """Return devices[] entries that build an HTTP-controllable ZendureClient.

    Every entry read over MQTT is excluded, whether it is a telemetry-only
    Zendure device or an external inverter, and so is every read-only entry
    such as an E3/DC: none of them is controlled, and an entry that fell
    through here would be handed a client with a write path. A disabled entry
    is excluded for the same reason it is on the MQTT control path:
    ``enabled`` means the same thing for every transport, so an operator who
    disables a device really removes it from the control loop.
    """

    from ems.anker import is_anker_device_config
    from ems.marstek import is_marstek_device_config
    from ems.zendure_mqtt.config_entries import (
        config_entry_enabled,
        is_mqtt_telemetry_device_config,
    )

    if devices is None:
        devices = ZENDURE_CONFIG
    if not isinstance(devices, list):
        return []
    return [
        item
        for item in devices
        if isinstance(item, dict)
        and not is_mqtt_telemetry_device_config(item)
        and not is_read_only_device_config(item)
        and not is_marstek_device_config(item)
        and not is_anker_device_config(item)
        and config_entry_enabled(item)
    ]


def mqtt_control_device_configs(devices=None):
    """Return enabled devices[] entries that build a write-capable MQTT control device.

    These are ``zendure_mqtt`` entries that opt in to output control via
    ``capabilities.write_output_limit=true``. Telemetry-only MQTT entries,
    HTTP/API devices and disabled entries are excluded, as a disabled entry is
    on the HTTP path.
    """

    from ems.zendure_mqtt.config_entries import (
        config_entry_enabled,
        is_control_zendure_mqtt_device_config,
    )

    if devices is None:
        devices = ZENDURE_CONFIG
    if not isinstance(devices, list):
        return []
    return [
        item
        for item in devices
        if isinstance(item, dict)
        and is_control_zendure_mqtt_device_config(item)
        and config_entry_enabled(item)
    ]


def device_identities(names, devices=None):
    """``{name: serial}`` for the controlled devices ``names``, the serial ``ems.runtime_devices.device_serial`` follows each by.

    emsctl, the dashboard and the control loop name devices to the scheduler
    through this, so a rule saved by one follows its device through a rename
    by the same serial in the others, and by the serial its runtime entry is
    owned by.
    """

    from ems.runtime_devices import device_serial

    by_name = {
        item.get("name"): device_serial(item)
        for item in http_control_device_configs(devices) + mqtt_control_device_configs(devices)
    }
    return {name: by_name.get(name) for name in names}


def _writes_enabled():
    """Shared safety precondition for every control-write gate."""

    return (
        not DRY_RUN
        and not SIMULATION_MODE
        and not ARGS.replay
    )


def hardware_writes_allowed():
    """API (local HTTP) outputLimit write gate."""

    return _writes_enabled() and ALLOW_HARDWARE_WRITES


def mqtt_local_control_writes_allowed():
    """Local MQTT broker outputLimit write gate."""

    return _writes_enabled() and ALLOW_MQTT_LOCAL_CONTROL_WRITES


def mqtt_zendure_control_writes_allowed():
    """Zendure cloud MQTT outputLimit write gate."""

    return _writes_enabled() and ALLOW_MQTT_ZENDURE_CONTROL_WRITES


@dataclass(frozen=True)
class WriteGateDecision:
    """Effective write-gate outcome for one device transport.

    Single source of truth for whether an ``outputLimit`` write may proceed and
    why it is blocked, shared by the controller, logs, diagnostics and tests.
    """

    allowed: bool
    transport: str
    gate_name: str
    gate_enabled: bool
    blocked_by: tuple

    def as_log_fields(self) -> dict:
        return {
            "transport": self.transport,
            "write_gate": self.gate_name,
            "write_gate_enabled": self.gate_enabled,
            "blocked_by": ",".join(self.blocked_by),
        }


# control_gate -> (transport, gate_name). Local API and both MQTT transports are
# equal control transports; the per-transport gate is an operational safety
# control, never an experimental classification.
_CONTROL_GATE_TRANSPORT = {
    "api": ("http", "allow_hardware_writes"),
    "mqtt_local": ("mqtt_local", "allow_mqtt_local_control_writes"),
    "mqtt_zendure": ("mqtt_zendure", "allow_mqtt_zendure_control_writes"),
    "marstek_local": ("marstek_local", "allow_marstek_control_writes"),
    "anker_local": ("anker_local", "allow_anker_control_writes"),
}


def _evaluate_write_gate(
    control_gate, *, dry_run, simulation_mode, replay, gate_values
) -> WriteGateDecision:
    """The write-gate policy itself, free of process state.

    Every caller — the loaded runtime and the read-only config projection —
    routes through this one function so a projection can never drift from the
    decision the controller actually makes.
    """

    if control_gate not in _CONTROL_GATE_TRANSPORT:
        return WriteGateDecision(
            allowed=False,
            transport="unknown",
            gate_name="unknown_control_gate",
            gate_enabled=False,
            blocked_by=("unknown_control_gate",),
        )
    transport, gate_name = _CONTROL_GATE_TRANSPORT[control_gate]
    gate_enabled = gate_values[gate_name]

    blocked = []
    if dry_run:
        blocked.append("dry_run")
    if simulation_mode:
        blocked.append("simulation_mode")
    if replay:
        blocked.append("replay_mode")
    if not gate_enabled:
        blocked.append(gate_name)

    return WriteGateDecision(
        allowed=not blocked,
        transport=transport,
        gate_name=gate_name,
        gate_enabled=bool(gate_enabled),
        blocked_by=tuple(blocked),
    )


def resolve_write_gate(control_gate) -> WriteGateDecision:
    """Resolve the effective write-gate decision for a device's transport."""

    return _evaluate_write_gate(
        control_gate,
        dry_run=DRY_RUN,
        simulation_mode=SIMULATION_MODE,
        replay=getattr(ARGS, "replay", False),
        gate_values={
            "allow_hardware_writes": ALLOW_HARDWARE_WRITES,
            "allow_mqtt_local_control_writes": ALLOW_MQTT_LOCAL_CONTROL_WRITES,
            "allow_mqtt_zendure_control_writes": ALLOW_MQTT_ZENDURE_CONTROL_WRITES,
            "allow_marstek_control_writes": ALLOW_MARSTEK_CONTROL_WRITES,
            "allow_anker_control_writes": ALLOW_ANKER_CONTROL_WRITES,
        },
    )


CONTROL_FLAG_BLOCKING_SIDE = {
    "enabled": False,
    "dry_run": True,
    "simulation_mode": False,
    "allow_hardware_writes": False,
    "allow_mqtt_local_control_writes": False,
    "allow_mqtt_zendure_control_writes": False,
    "allow_marstek_control_writes": False,
    "allow_anker_control_writes": False,
    "allow_state_reconciliation_writes": False,
    "reconcile_smart_mode": False,
}


def control_flag_default(name):
    """Value a missing control flag takes once EMS loads the config."""

    return bool(default_runtime_config()["system"][name])


CONTROL_FLAGS_INVALID_FORCE_DRY_RUN = frozenset({"simulation_mode"})


def control_flag_is_valid(system, name):
    """True when a control flag is absent or a real JSON boolean."""

    if not isinstance(system, dict) or name not in system:
        return True
    if system[name] is None:
        return False
    try:
        optional_json_bool(system[name], name, default=False)
    except ValueError:
        return False
    return True


def _projected_flag(system, name, *, default, on_invalid):
    if name in system and system[name] is None:
        return on_invalid
    try:
        return bool(optional_json_bool(system.get(name), name, default=default))
    except ValueError:
        return on_invalid


def runtime_control_flag(system, name):
    """Strict boolean for a control flag; a non-boolean resolves to blocking.

    ``"false"`` is a truthy string, so a plain ``.get()`` armed the very gate
    an operator had tried to close by hand.
    """

    present = isinstance(system, dict) and name in system
    value = system.get(name) if isinstance(system, dict) else None
    blocking = CONTROL_FLAG_BLOCKING_SIDE[name]
    try:
        if present and value is None:
            raise ValueError(f"{name} is null")
        return bool(
            optional_json_bool(value, name, default=control_flag_default(name))
        )
    except ValueError:
        consequence = (
            "running without hardware writes instead"
            if name in CONTROL_FLAGS_INVALID_FORCE_DRY_RUN
            else f"treating it as {str(blocking).lower()} (the safe side)"
        )
        _emit_startup_config_message(
            logging.WARNING,
            f"Config system.{name} is {value!r}, not true or false; "
            f"{consequence}. Write it as true or false without quotes.",
        )
        return blocking


def _with_runtime_defaults(config):
    """The stored config merged with runtime defaults, or ``None`` if it cannot be."""

    if not isinstance(config, dict):
        return None
    try:
        return apply_runtime_config_defaults(config)
    except RecursionError:
        return None


def _as_loaded(config):
    """A stored config as EMS loads it: runtime defaults, then placeholder safety."""

    defaulted = _with_runtime_defaults(config)
    if defaulted is None:
        return None if isinstance(config, dict) else config
    return apply_template_placeholder_safety(defaulted)


def stored_config_placeholder_paths(config):
    """The placeholder paths EMS finds in a stored config once it has loaded it.

    ``None`` when the config cannot be judged at all.
    """

    if not isinstance(config, dict):
        return []
    defaulted = _with_runtime_defaults(config)
    if defaulted is None:
        return None
    return template_placeholder_paths(defaulted)


_DEVICE_PLACEHOLDER_PATH = re.compile(r"^devices\[(\d+)\]\.")


def stored_config_placeholder_fields(config, *, name=None):
    """``stored_config_placeholder_paths`` for a person; ``None`` when it is."""

    paths = stored_config_placeholder_paths(config)
    if paths is None:
        return None
    return placeholder_field_labels(config, paths, name=name)


def placeholder_field_labels(config, paths, *, name=None):
    """Placeholder paths for a person: a device field is preceded by the device's name.

    Name first: a serial redactor reads whatever follows ``sn`` as the serial.
    ``name`` is applied to a name before it is joined, so a masker sees the name
    alone and never a ``label: value`` shape it would read as a secret.
    """

    devices = config.get("devices") if isinstance(config, dict) else None
    named = [
        str(device.get("name") or "").strip()
        for device in (devices if isinstance(devices, list) else [])
        if isinstance(device, dict)
    ]
    fields = []
    for path in paths:
        match = _DEVICE_PLACEHOLDER_PATH.match(path)
        index = int(match.group(1)) if match else -1
        label = named[index] if 0 <= index < len(named) else ""
        if label and name is not None:
            label = name(label)
        fields.append(f"{label}: {path}" if label else path)
    return fields


def resolve_config_write_gate(config, control_gate) -> WriteGateDecision:
    """Write-gate decision a stored config produces once EMS loads it.

    Read-only projection for callers that must state a config's write authority
    without loading it into this process. Missing gate keys resolve to the same
    release defaults the loader applies; an unreadable config, or a value that is
    not a real boolean, resolves to blocked rather than to an armed gate.
    """

    config = _as_loaded(config)
    raw = config.get("system") if isinstance(config, dict) else None
    system = raw if isinstance(raw, dict) else {}
    readable = isinstance(raw, dict)
    gate_values = {
        name: _projected_flag(
            system, name, default=default if readable else False, on_invalid=False
        )
        for name, default in RELEASE_WRITE_GATE_DEFAULTS.items()
    }
    forced_dry_run = not all(
        control_flag_is_valid(system, name)
        for name in CONTROL_FLAGS_INVALID_FORCE_DRY_RUN
    )
    return _evaluate_write_gate(
        control_gate,
        dry_run=forced_dry_run
        or _projected_flag(
            system, "dry_run", default=control_flag_default("dry_run"), on_invalid=True
        ),
        simulation_mode=_projected_flag(
            system,
            "simulation_mode",
            default=control_flag_default("simulation_mode"),
            on_invalid=CONTROL_FLAG_BLOCKING_SIDE["simulation_mode"],
        ),
        replay=False,
        gate_values=gate_values,
    )


def config_control_flags(config):
    """Control-mode flags a stored config produces once EMS loads it.

    Missing keys resolve to the defaults the loader merges in; a value that is
    not a real boolean resolves to the blocking side of the flag, so a typo can
    never read as "EMS is controlling". An unreadable config claims no dry run
    either: that would read as a reassurance nobody can back. A config with no
    ``system`` block is not unreadable: EMS merges its defaults and runs dry.
    """

    config = _as_loaded(config)
    raw = config.get("system") if isinstance(config, dict) else None
    system = raw if isinstance(raw, dict) else {}
    readable = isinstance(raw, dict)
    flags = {
        name: _projected_flag(
            system,
            name,
            default=control_flag_default(name) if readable else name == "enabled",
            on_invalid=CONTROL_FLAG_BLOCKING_SIDE[name],
        )
        for name in (
            "enabled",
            "dry_run",
            "simulation_mode",
            "allow_state_reconciliation_writes",
        )
    }
    if not all(
        control_flag_is_valid(system, name)
        for name in CONTROL_FLAGS_INVALID_FORCE_DRY_RUN
    ):
        flags["dry_run"] = True
    return flags


def config_control_devices_by_gate(config):
    """Group enabled control devices by write gate, as startup would group them."""

    from ems.zendure_mqtt.config_entries import control_gate_for_config_device

    grouped = {gate: [] for gate in _CONTROL_GATE_TRANSPORT}
    devices = config.get("devices") if isinstance(config, dict) else None
    if not isinstance(devices, list):
        return grouped
    grouped["api"] = list(http_control_device_configs(devices))
    for item in mqtt_control_device_configs(devices):
        grouped[control_gate_for_config_device(config, item)].append(item)
    grouped["marstek_local"] = list(marstek_control_device_configs(devices))
    grouped["anker_local"] = list(anker_control_device_configs(devices))
    return grouped


def config_control_gate_counts(config):
    """Count enabled control devices per write gate."""

    return {
        gate: len(items)
        for gate, items in config_control_devices_by_gate(config).items()
    }


def resolve_device_write_gate(device) -> WriteGateDecision:
    """Resolve the write-gate decision for a control-loop device."""

    return resolve_write_gate(getattr(device, "control_gate", "api"))


def control_writes_allowed(control_gate):
    """Dispatch the write decision to the gate named by ``control_gate``."""

    return resolve_write_gate(control_gate).allowed


def resolve_state_write_gate(control_gate="api") -> WriteGateDecision:
    """Auditable gate decision for a state-reconciliation write.

    Single policy for every transport: the device transport's own write gate
    (never a hard-coded ``allow_hardware_writes``) plus the global
    ``allow_state_reconciliation_writes`` gate. ``blocked_by`` names every gate
    that would block the write.
    """

    return _with_state_reconciliation_gate(
        resolve_write_gate(control_gate), ALLOW_STATE_RECONCILIATION_WRITES
    )


def resolve_config_state_write_gate(config, control_gate) -> WriteGateDecision:
    """State-reconciliation gate decision a stored config produces once EMS loads it.

    The read-only projection of :func:`resolve_state_write_gate`, through the
    same rule: :func:`resolve_config_write_gate` for the transport and
    ``allow_state_reconciliation_writes`` as :func:`config_control_flags`
    projects it.
    """

    return _with_state_reconciliation_gate(
        resolve_config_write_gate(config, control_gate),
        config_control_flags(config)["allow_state_reconciliation_writes"],
    )


def _with_state_reconciliation_gate(gate, allow_state_reconciliation_writes):
    """``gate`` with the global ``allow_state_reconciliation_writes`` gate added."""

    blocked = list(gate.blocked_by)
    if not allow_state_reconciliation_writes:
        blocked.append("allow_state_reconciliation_writes")
    return WriteGateDecision(
        allowed=not blocked,
        transport=gate.transport,
        gate_name=gate.gate_name,
        gate_enabled=gate.gate_enabled,
        blocked_by=tuple(blocked),
    )


def state_reconciliation_writes_allowed(control_gate="api"):
    return resolve_state_write_gate(control_gate).allowed


def runtime_state_path():
    """Return absolute path to mutable runtime state."""

    path = runtime_state_setting({"runtime_state_path": RUNTIME_STATE_PATH}, BASE_DIR)
    if os.path.isabs(path):
        return path

    return os.path.join(BASE_DIR, path)


def runtime_state_moves_into_data():
    """Whether this start moves a runtime state an earlier release kept beside the installation into ``data/``.

    Only a live start (``START_MAY_MOVE_RUNTIME_STATE``: not a check, test,
    simulation, replay or dry run) of a config that names no
    ``runtime_state_path``; the config upgrade never adds one
    (``without_keys_the_upgrade_leaves_out``).
    """

    return bool(START_MAY_MOVE_RUNTIME_STATE) and not RUNTIME_STATE_PATH


def recorded_defaults_revision(config):
    """The defaults revision ``config`` records, 0 when it records none."""

    return stored_revision(config, CONFIG_REVISION_KEY)


def runtime_defaults_revision():
    """The defaults revision runtime-state follows at this start; ``None`` in a dry run."""

    if DRY_RUN or SIMULATION_MODE:
        return None
    return recorded_defaults_revision(CONFIG)


def config_path():
    """Return the path to the static config file the EMS was started with."""

    path = resolve_config_path(
        ARGS.config if ARGS else None,
        base_dir=BASE_DIR or os.getcwd(),
    )
    return str(path)


def dashboard_database_path():
    """Return absolute path to the dashboard SQLite database (``storage.history_database_path``)."""

    return storage_mod.resolved(storage_mod.path_setting(CONFIG, "history_database_path"), BASE_DIR)


def battery_full_charge_state_database_path():
    """Return absolute path to the core EMS state SQLite database (``storage.state_database_path``)."""

    return storage_mod.resolved(storage_mod.path_setting(CONFIG, "state_database_path"), BASE_DIR)


def live_dir():
    """The absolute directory the running EMS writes its live files to (ems.storage.live_dir)."""

    return storage_mod.live_dir(CONFIG, runtime_state_path(), BASE_DIR)


def frost_trace_dir():
    """The directory ``storage.frost_trace_dir`` names, absolute; ``None`` where it names none."""

    named = storage_mod.configured(CONFIG, "frost_trace_dir")
    return storage_mod.resolved(named, BASE_DIR) if named else None


def frost_trace_location(runtime_state=None):
    """The frost trace's place: ``storage.frost_trace_location``, else the one an earlier build kept in ``runtime_state``, else RAM.

    ems.frost_recorder.chosen_location.
    """

    data = getattr(runtime_state, "data", None)
    held = data.get(diagnostics_section.SECTION) if isinstance(data, dict) else None
    earlier = held.get("frost_recorder_location") if isinstance(held, dict) else None
    return frost_recorder.chosen_location(storage_mod.setting(CONFIG, storage_mod.FROST_TRACE_LOCATION), earlier)


def frost_placement(runtime_state=None):
    """Where the frost recorder writes now (ems.frost_recorder.placement): its switch as it holds now, its place as the storage section names it."""

    return frost_recorder.placement(
        {
            **diagnostics_operating_values(diagnostics_settings(runtime_state)),
            "frost_recorder_location": frost_trace_location(runtime_state),
        },
        runtime_state_path(),
        frost_trace_dir(),
    )


def frost_trace_written_dir(runtime_state=None):
    """The directory the frost recorder writes to while it is on, else ``None``."""

    placed = frost_placement(runtime_state)
    return str(placed.path.parent) if placed.enabled else None


def storage_paths(runtime_state=None):
    """The path every write target runs, absolute, keyed like ``storage`` (ems.storage.TARGETS).

    The frost trace's only while the recorder is on, under the winter settings
    ``runtime_state`` holds; ``None`` otherwise.
    """

    resolvers = {
        "live_dir": live_dir,
        "runtime_state_path": runtime_state_path,
        "history_database_path": dashboard_database_path,
        "state_database_path": battery_full_charge_state_database_path,
        "frost_trace_dir": lambda: frost_trace_written_dir(runtime_state),
    }
    return {target.key: resolvers[target.key]() for target in storage_mod.TARGETS}


def dashboard_file_path(key, default):
    """Return an absolute path for dashboard-local files."""

    path = str(DASHBOARD_CONFIG.get(key, default))

    if os.path.isabs(path):
        return path

    return os.path.join(BASE_DIR, path)


def grid_target_w(value):
    """A meter reading regulation settles on, in watts: import positive, export negative.

    From ``-GRID_TARGET_MAX_W`` to ``GRID_TARGET_MAX_W``; anything else reads
    as 0, the EMS's aim before the setting existed.
    """

    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number) or abs(number) > GRID_TARGET_MAX_W:
        return 0
    return int(number)


def safe_int(value, default=0, minimum=None):
    try:
        parsed = int(float(value))
    except (TypeError, ValueError, OverflowError):
        parsed = default

    if minimum is not None:
        parsed = max(minimum, parsed)

    return parsed


MQTT_PORT_MIN = CONNECTION_RULES["port"]["min"]
MQTT_PORT_MAX = CONNECTION_RULES["port"]["max"]
MQTT_DEFAULT_PORT = 1883
MQTT_DEFAULT_TLS_PORT = 8883


def default_mqtt_port(tls=False):
    """Protocol default MQTT port: 8883 for TLS, 1883 for plain."""

    return MQTT_DEFAULT_TLS_PORT if tls else MQTT_DEFAULT_PORT


def parse_mqtt_port(value, *, default=None):
    """Strictly validate an MQTT broker port, or raise ``ValueError``.

    The single shared MQTT port validator used by config loading, broker-profile
    parsing, Admin preview, discovery and diagnostics so preview and runtime never
    disagree. Rules:

    - an integer (a bool is not an integer) in ``[1, 65535]`` is accepted;
    - a string form of such an integer is accepted;
    - an absent value (``None`` or ``""``) yields ``default`` when one is given,
      else raises;
    - every other value — a bool, an out-of-range number, a non-numeric or
      fractional string, a fractional float — raises. An explicit invalid port is
      never silently replaced with a default or clamped into range.
    """

    if value is None or (isinstance(value, str) and not value.strip()):
        if default is not None:
            return default
        raise ValueError("MQTT port is required")

    if isinstance(value, bool):
        raise ValueError("MQTT port must be an integer, not a boolean")

    if isinstance(value, int):
        port = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"MQTT port must be a whole number, got {value!r}")
        port = int(value)
    elif isinstance(value, str):
        text = value.strip()
        try:
            port = int(text)
        except ValueError:
            raise ValueError(
                f"MQTT port must be an integer, got {value!r}"
            ) from None
    else:
        raise ValueError(f"MQTT port must be an integer, got {value!r}")

    if not (MQTT_PORT_MIN <= port <= MQTT_PORT_MAX):
        raise ValueError(
            f"MQTT port must be between {MQTT_PORT_MIN} and {MQTT_PORT_MAX}, "
            f"got {port}"
        )
    return port


# Canonical MQTT TLS modes shared across discovery, proposal building, config
# preview and Core. A mode is authoritative for the ``tls``/``tls_insecure``
# pair, so a TLS broker can never be silently downgraded to plain MQTT.
MQTT_TLS_MODE_PLAIN = "plaintext"
MQTT_TLS_MODE_SYSTEM_CA = "system_ca"
MQTT_TLS_MODE_INSECURE = "insecure_no_verify"

# Aliases accepted for backward compatibility with older stored broker records.
_MQTT_TLS_PLAIN_ALIASES = frozenset(
    {"", "plaintext", "plain", "disabled", "none", "tcp"}
)
_MQTT_TLS_SYSTEM_CA_ALIASES = frozenset({"system_ca", "tls", "mqtts", "ssl", "secure"})


def normalize_mqtt_tls_mode(tls_mode):
    """Map an MQTT TLS mode string to a ``(tls, tls_insecure)`` pair.

    The single shared TLS-mode normalizer. Plain modes yield ``(False, False)``,
    ``system_ca`` yields ``(True, False)`` and ``insecure_no_verify`` yields
    ``(True, True)``. An unknown mode raises ``ValueError`` rather than defaulting
    to plain, so an unrecognized mode can never downgrade a TLS broker.
    """

    mode = str(tls_mode or "").strip().lower()
    if mode in _MQTT_TLS_PLAIN_ALIASES:
        return False, False
    if mode in _MQTT_TLS_SYSTEM_CA_ALIASES:
        return True, False
    if mode == MQTT_TLS_MODE_INSECURE:
        return True, True
    raise ValueError(f"unknown MQTT TLS mode: {tls_mode!r}")


# Transport-security modes the Zendure cloud discovery client reports for its own
# connection. ``pinned_ca`` verifies against a CA bundle only that client
# carries, so a stored config records both as ``insecure_no_verify`` rather than
# claiming a verification the EMS runtime cannot reproduce.
_MQTT_TLS_OBSERVED_INSECURE_ALIASES = frozenset({"encrypted_no_verify", "pinned_ca"})

# Every mode such an observed connection may report. The discovery client picks
# its CA strategy from the individual names; the accepted set is owned here so
# the two vocabularies cannot drift apart.
MQTT_TLS_OBSERVED_MODES = (
    frozenset({MQTT_TLS_MODE_SYSTEM_CA}) | _MQTT_TLS_OBSERVED_INSECURE_ALIASES
)


def canonical_mqtt_tls_mode(tls_mode):
    """Map an observed TLS-mode name onto the canonical stored vocabulary.

    The single owner of every TLS-mode alias, including the ones only a
    discovery observation carries. An unrecognized value is returned unchanged
    so strict validation — not a silent rewrite — decides what it means.
    """

    mode = str(tls_mode or "").strip().lower()
    if mode in _MQTT_TLS_OBSERVED_INSECURE_ALIASES:
        return MQTT_TLS_MODE_INSECURE
    return tls_mode


def mqtt_tls_mode_name(*, tls, tls_insecure=False):
    """Canonical stored mode name for a resolved ``(tls, tls_insecure)`` pair.

    ``None`` for a plain connection, so a caller can store "no TLS mode" instead
    of the string ``plaintext`` where the surrounding record uses absence.
    """

    if not tls:
        return None
    return MQTT_TLS_MODE_INSECURE if tls_insecure else MQTT_TLS_MODE_SYSTEM_CA


TLS_INSECURE_WITHOUT_TLS = "tls_insecure is set but TLS is disabled"


def resolve_mqtt_tls_metadata(*, tls_mode=None, tls=None, tls_insecure=None):
    """Reconcile TLS metadata into a canonical ``(tls, tls_insecure)`` pair.

    When a ``tls_mode`` is present it is authoritative; any explicit
    ``tls``/``tls_insecure`` flag that contradicts it is rejected. Without a mode
    the explicit flags are used, but ``tls_insecure`` without ``tls`` is rejected.
    Raises ``ValueError`` on any contradiction so a TLS broker is never
    downgraded to plain MQTT by a stray flag.
    """

    if tls is not None:
        tls = require_json_bool(tls, "tls")
    if tls_insecure is not None:
        tls_insecure = require_json_bool(tls_insecure, "tls_insecure")

    mode_present = tls_mode is not None and str(tls_mode).strip() != ""
    if mode_present:
        mode_tls, mode_insecure = normalize_mqtt_tls_mode(tls_mode)
        if tls is not None and tls != mode_tls:
            raise ValueError(
                f"tls={tls!r} contradicts tls_mode={tls_mode!r}"
            )
        if tls_insecure is not None and tls_insecure != mode_insecure:
            raise ValueError(
                f"tls_insecure={tls_insecure!r} contradicts tls_mode={tls_mode!r}"
            )
        return mode_tls, mode_insecure

    resolved_tls = tls if tls is not None else False
    resolved_insecure = tls_insecure if tls_insecure is not None else False
    if resolved_insecure and not resolved_tls:
        raise ValueError(TLS_INSECURE_WITHOUT_TLS)
    return resolved_tls, resolved_insecure


def configure_mqtt_client_tls(client, *, tls, tls_insecure, ca_certs=None):
    """Apply the resolved TLS mode to a paho-style MQTT client, before connect.

    The single shared TLS application: ``tls_insecure`` skips certificate-chain
    AND hostname verification (paho's ``tls_insecure_set`` alone only disables
    the hostname check, which still rejects self-signed broker chains such as
    the Zendure cloud broker). A ``ca_certs`` bundle pins the chain to that CA
    while tolerating hostname mismatches. Plain TLS keeps full verification and
    ``tls=False`` never touches the client.
    """

    if not tls:
        if tls_insecure:
            raise ValueError(TLS_INSECURE_WITHOUT_TLS)
        return
    if ca_certs:
        client.tls_set(ca_certs=str(ca_certs))
        client.tls_insecure_set(True)
    elif tls_insecure:
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
    else:
        client.tls_set()


def require_json_bool(value, field_name):
    """Return ``value`` when it is a real JSON boolean, else raise ``ValueError``.

    Strict on purpose: strings like ``"false"`` and numbers like ``0`` are
    rejected rather than coerced, so a security- or safety-relevant flag can
    never be enabled by string truthiness.
    """

    if isinstance(value, bool):
        return value
    raise ValueError(
        f"{field_name} must be a JSON boolean (true or false), got {value!r}"
    )


def optional_json_bool(value, field_name, *, default=False):
    """Strict boolean that treats an absent value (``None``) as ``default``."""

    if value is None:
        return default
    return require_json_bool(value, field_name)


def safe_session_timeout(value, default):
    """Parse a session-timeout config value.

    ``0`` is a deliberate "disabled / infinite" opt-in and is preserved.
    Invalid or negative values fall back to the (secure) default rather than
    being clamped to ``0`` — a negative typo must never silently disable a
    timeout.
    """
    try:
        parsed = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return int(default)

    if parsed < 0:
        return int(default)

    return parsed


def normalize_diagnostics_config(config):
    """The ``diagnostics`` section as the EMS reads it: every key read safely, its default where missing or unreadable.

    A log level that names no level of ``logging`` reads as the default.
    """

    config = config if isinstance(config, dict) else {}
    level = config.get("log_level")
    level = level.strip().lower() if isinstance(level, str) else ""
    return {
        "log_level": level if level in LOG_LEVEL_NAMES else DIAGNOSTICS_DEFAULTS["log_level"],
        "log_buffer_lines": safe_int(config.get("log_buffer_lines"), DIAGNOSTICS_DEFAULTS["log_buffer_lines"], minimum=1),
        "log_redaction": safe_bool(config.get("log_redaction"), DIAGNOSTICS_DEFAULTS["log_redaction"]),
        **diagnostics_operating_values(config),
    }


def diagnostics_operating_values(settings):
    """The frost recorder's operating value ``settings`` holds, read as the EMS reads it; the default where missing or unreadable.

    Its place is a storage setting (``frost_trace_location``).
    """

    settings = settings if isinstance(settings, dict) else {}
    return {
        "frost_recorder": safe_bool(settings.get("frost_recorder"), DIAGNOSTICS_DEFAULTS["frost_recorder"]),
    }


def diagnostics_settings(runtime_state=None):
    """The diagnostics section as it holds now: the runtime section's operating values over the config."""

    settings = dict(DIAGNOSTICS_CONFIG)
    data = getattr(runtime_state, "data", None)
    if isinstance(data, dict) and isinstance(data.get(diagnostics_section.SECTION), dict):
        settings.update(data[diagnostics_section.SECTION])
    return settings


def normalize_dashboard_config(config):
    if not isinstance(config, dict):
        config = {}

    merged = {
        **DASHBOARD_DEFAULTS,
        **config,
    }

    merged["session_idle_timeout_seconds"] = safe_session_timeout(
        merged.get("session_idle_timeout_seconds"),
        DASHBOARD_DEFAULTS["session_idle_timeout_seconds"],
    )
    merged["session_absolute_max_seconds"] = safe_session_timeout(
        merged.get("session_absolute_max_seconds"),
        DASHBOARD_DEFAULTS["session_absolute_max_seconds"],
    )
    mode = str(merged.get("animation_mode", "")).strip().lower()
    merged["animation_mode"] = (
        mode if mode in DASHBOARD_ANIMATION_MODES
        else DASHBOARD_DEFAULTS["animation_mode"]
    )
    merged["flow_links"] = dashboard_flow_links(merged.get("flow_links"))
    merged["remember_open_sections"] = safe_bool(
        merged.get("remember_open_sections"),
        DASHBOARD_DEFAULTS["remember_open_sections"],
    )
    return merged


def safe_float(value, default=0.0, minimum=None):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    if not math.isfinite(parsed):
        parsed = default

    if minimum is not None:
        parsed = max(minimum, parsed)

    return parsed


def _bounded_number(value, default, bounds, *, integer=False):
    low, high = bounds
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or isinstance(value, bool):
        return default
    number = min(max(number, low), high)
    return int(round(number)) if integer else number


def _coordinate(value, limit):
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or abs(number) > limit:
        return None
    return number


def _place_name(value):
    if not isinstance(value, str) or len(value.strip()) > 128:
        return None
    return value.strip() or None


def _service_url(value, default):
    """An http(s) address as written, the default for anything else, an empty value included."""

    if not isinstance(value, str):
        return default
    text = value.strip()
    return text if text.startswith(("https://", "http://")) else default


def normalize_forecast_config(raw):
    """The ``forecast`` section as the forecast reads it: defaults filled, numbers bounded.

    A coordinate that is not a number on the globe reads as missing, and the
    forecast stays off without a place (``forecast_location_missing``) rather
    than guessing one. ``publish.broker`` names a profile of
    ``zendure_mqtt.brokers``; the secret it needs stays in that profile's store.
    """

    section = raw if isinstance(raw, dict) else {}
    publish = section.get("publish") if isinstance(section.get("publish"), dict) else {}
    defaults = FORECAST_DEFAULTS
    result = {
        "enabled": safe_bool(section.get("enabled"), defaults["enabled"]),
        "latitude": _coordinate(section.get("latitude"), 90.0),
        "longitude": _coordinate(section.get("longitude"), 180.0),
        "place_name": _place_name(section.get("place_name")),
        "apikey": str(section.get("apikey") or "").strip(),
        "nominatim_enabled": safe_bool(section.get("nominatim_enabled"), defaults["nominatim_enabled"]),
        "nominatim_url": _service_url(section.get("nominatim_url"), defaults["nominatim_url"]),
        "publish": {
            "enabled": safe_bool(publish.get("enabled"), defaults["publish"]["enabled"]),
            "broker": str(publish.get("broker") or "").strip() or None,
            "interval_seconds": _bounded_number(
                publish.get("interval_seconds"),
                defaults["publish"]["interval_seconds"],
                FORECAST_BOUNDS["publish.interval_seconds"],
                integer=True,
            ),
        },
    }
    for key in ("history_days", "surplus_window_w"):
        result[key] = _bounded_number(section.get(key), defaults[key], FORECAST_BOUNDS[key], integer=True)
    for key in ("level_full_probability", "level_unlikely_probability", "level_surplus_kwh"):
        result[key] = _bounded_number(section.get(key), defaults[key], FORECAST_BOUNDS[key])
    if result["level_unlikely_probability"] >= result["level_full_probability"]:
        result["level_unlikely_probability"] = defaults["level_unlikely_probability"]
        result["level_full_probability"] = defaults["level_full_probability"]
    return result


def safe_bool(value, default=False):
    """A switch as the EMS reads it: a bool, one of ``TRUE_WORDS`` or ``FALSE_WORDS`` in any case, else ``default``."""

    if isinstance(value, bool):
        return value

    if value is None:
        return default

    normalized = str(value).strip().lower()

    if normalized in TRUE_WORDS:
        return True

    if normalized in FALSE_WORDS:
        return False

    return default


def load_filter_smooths(output_control):
    """Whether the load filter changes a reading, read as the controller reads ``output_control``.

    It must be on with the median/EMA method, and a window above 1 or an EMA
    below 1. The shipped filter is off; switched on, its window of 2 and EMA
    of 0.85 smooth.
    """

    defaults = OUTPUT_CONTROL_DEFAULTS
    values = output_control if isinstance(output_control, dict) else {}
    if not safe_bool(values.get("filter_enabled", defaults["filter_enabled"]), defaults["filter_enabled"]):
        return False
    if str(values.get("filter_method", defaults["filter_method"])) != "median_ema":
        return False
    window = safe_int(values.get("median_window", defaults["median_window"]), defaults["median_window"], minimum=1)
    alpha = min(1.0, safe_float(values.get("ema_alpha", defaults["ema_alpha"]), defaults["ema_alpha"], minimum=0.0))
    return window > 1 or alpha < 1.0


def device_power_ceiling(value, fallback=None):
    """A device's own watt ceiling, or ``fallback`` (``MAX_DEVICE_POWER``) when it has none.

    Only a finite positive number is a ceiling; anything else would disable
    the per-device backstop instead of setting one.
    """

    fallback = MAX_DEVICE_POWER if fallback is None else fallback
    if isinstance(value, bool):
        return fallback
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return fallback
    if not math.isfinite(number) or number <= 0:
        return fallback
    return int(number) if number.is_integer() else number


def safe_soc_limit(value):
    """A managed SoC bound in whole percent, or 0 (unmanaged) when it is not one."""

    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number) or not 0 <= number <= 100:
        return 0
    return int(number)


def device_soc_limit(device_name, key, value):
    """A device's configured ``min_soc``/``max_soc`` as every reader takes it (K14).

    The whole percent the SoC writer always used (``safe_soc_limit``), or 0,
    unmanaged, for a value that is no percent from 0 to 100; such a value is
    named once, when the device is built. A missing or ``null`` value is
    unmanaged without a word, as 0 is.
    """

    limit = safe_soc_limit(value)
    if limit == 0 and value is not None and safe_float(value, -1.0) != 0:
        log_event(
            logging.WARNING,
            "device_soc_limit_invalid",
            device=device_name,
            key=key,
            value=value,
            reason="left_unmanaged"
        )
    return limit


def safe_percent(value, default=0):
    return max(0, min(100, safe_int(value, default, minimum=0)))


def normalize_force_time(value):
    text = str(value or BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["force_time"]).strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(
            "battery_full_charge_assist.force_time must use HH:MM format"
        )

    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError(
            "battery_full_charge_assist.force_time must use HH:MM format"
        ) from exc

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(
            "battery_full_charge_assist.force_time must use HH:MM format"
        )

    return f"{hour:02d}:{minute:02d}"


def normalize_battery_full_charge_assist_config(config):
    if not isinstance(config, dict):
        config = {}

    merged = {
        **BATTERY_FULL_CHARGE_ASSIST_DEFAULTS,
        **config
    }

    return {
        "enabled": safe_bool(merged.get("enabled"), False),
        "interval_days": safe_int(
            merged.get("interval_days"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["interval_days"],
            minimum=1
        ),
        "assist_window_days": safe_int(
            merged.get("assist_window_days"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_window_days"],
            minimum=0
        ),
        "assist_start_soc": safe_percent(
            merged.get("assist_start_soc"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_start_soc"]
        ),
        "force_time": normalize_force_time(merged.get("force_time")),
        "ac_charge_power": safe_int(
            merged.get("ac_charge_power"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["ac_charge_power"],
            minimum=0
        ),
        "enable_ac_charge_mode": safe_bool(
            merged.get("enable_ac_charge_mode"),
            True
        ),
    }


def is_influx_duration(value):
    """True when value looks like an InfluxDB/Flux duration such as 10s/1m/2h/7d."""
    text = str(value or "").strip()
    if len(text) < 2:
        return False

    unit = text[-1]
    if unit not in ("s", "m", "h", "d", "w"):
        return False

    try:
        amount = float(text[:-1])
    except (TypeError, ValueError):
        return False

    return amount > 0


def sanitize_bucket_prefix(value, default="ems"):
    text = str(value or "").strip()
    cleaned = "".join(
        char for char in text if char.isalnum() or char in ("_", "-")
    ).strip("_-")
    return cleaned or default


INFLUXDB_MODES = ("bundled", "external")


def normalize_ac_charge_control_config(config, *, emit_warning=None):
    """Merge the AC charging settings and say so when the band has collapsed.

    ``charge_start_w`` and ``charge_hysteresis_w`` describe two edges, and the
    lower one is derived so it can never sit *above* the upper one. It can still
    be made to sit *on* it: a hysteresis of zero, or a start of zero, puts entry
    and exit at the same threshold.

    That is not a harmless setting. Measured on the closed loop against a steady
    200 W surplus: the shipped band produces one direction change in 200 cycles,
    a collapsed one produces 24 and pins the hourly entry cap. Relays move on
    every one of them, which is the wear the whole asymmetric entry/exit design
    exists to prevent.

    The operator's numbers are kept — clamping them silently would be a second
    authority for a value they set — but the warning is emitted once here at load
    rather than every cycle from the control loop.
    """

    if not isinstance(config, dict):
        config = {}

    merged = {**AC_CHARGE_CONTROL_DEFAULTS, **config}
    warn = emit_warning or (
        lambda message: log_event(logging.WARNING, "ac_charge_band_collapsed", message=message)
    )

    start = safe_int(merged.get("charge_start_w"), AC_CHARGE_CONTROL_DEFAULTS["charge_start_w"], minimum=0)
    hysteresis = safe_int(merged.get("charge_hysteresis_w"), AC_CHARGE_CONTROL_DEFAULTS["charge_hysteresis_w"], minimum=0)

    # The same derivation ac_charge_stop_w uses. Rebuilding it slightly
    # differently here is how this check first missed charge_start_w = 0.
    stop = max(0, start - hysteresis)

    if safe_bool(merged.get("enabled"), False) and stop >= start:
        warn(
            "ac_charge_control: charge_start_w "
            f"{start} and charge_hysteresis_w {hysteresis} derive a stop "
            f"threshold of {stop}, so entry and exit sit at the same point and "
            "charging will start and stop repeatedly until the hourly entry cap "
            "holds it back. Set charge_start_w above zero and charge_hysteresis_w "
            "below it."
        )

    return merged


def normalize_influxdb_mode(value):
    """Return a valid influxdb mode, falling back to 'bundled' with a warning."""
    text = str(value or "").strip().lower()
    if text in INFLUXDB_MODES:
        return text
    if text:
        logging.warning(
            "Unknown influxdb.mode %r; falling back to 'bundled' "
            "(valid: %s)",
            value,
            ", ".join(INFLUXDB_MODES),
        )
    return INFLUXDB_DEFAULTS["mode"]


def normalize_secret_file(value):
    """Validate the bundled-InfluxDB secret file path.

    The secret file must be a project-local relative path: absolute paths and
    paths that escape the project root via ``..`` are rejected (falling back to
    the default) so generated secrets never land outside the repo. The path is
    returned relative to the project root; callers resolve it against BASE_DIR.
    """
    default = INFLUXDB_DEFAULTS["secret_file"]
    text = str(value or "").strip()
    if not text:
        return default

    if os.path.isabs(text):
        logging.warning(
            "influxdb.secret_file %r is an absolute path; using default %r",
            value,
            default,
        )
        return default

    normalized = os.path.normpath(text)
    if normalized == ".." or normalized.startswith(".." + os.sep):
        logging.warning(
            "influxdb.secret_file %r escapes the project root; using "
            "default %r",
            value,
            default,
        )
        return default

    return normalized


# Bucket/config names are interpolated into Flux query strings and bucket
# paths, so keep them to a conservative character set. Anything outside this
# (spaces, quotes, newlines, Flux fragments, path separators, shell
# metacharacters) is rejected rather than passed through.
INFLUX_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def is_valid_influx_name(value):
    """True when value is a safe InfluxDB bucket/config name.

    Allows only ``[A-Za-z0-9_.-]`` so spaces, quotes, newlines, Flux syntax
    fragments, path separators and shell metacharacters are rejected. Bare dot
    sequences (``.``/``..``) are also rejected to avoid path-style values.
    """
    text = str(value or "")
    if not INFLUX_NAME_PATTERN.match(text):
        return False
    if set(text) <= {"."}:
        return False
    return True


def normalize_influxdb_config(config):
    """Validate and normalize the optional influxdb config block.

    Config is the source of truth for the history schema, so this drops
    malformed downsampling/query-profile entries rather than passing them on
    to the InfluxDB schema reconciler.
    """
    if not isinstance(config, dict):
        config = {}

    retention_input = config.get("retention")
    if not isinstance(retention_input, dict):
        retention_input = {}

    retention = {}
    for key, default in INFLUXDB_DEFAULTS["retention"].items():
        retention[key] = safe_int(
            retention_input.get(key, default), default, minimum=0
        )

    downsampling = []
    raw_downsampling = config.get("downsampling")
    if not isinstance(raw_downsampling, list):
        raw_downsampling = INFLUXDB_DEFAULTS["downsampling"]

    for entry in raw_downsampling:
        if not isinstance(entry, dict):
            continue
        source = str(entry.get("source", "")).strip()
        target = str(entry.get("target", "")).strip()
        window = str(entry.get("window", "")).strip()
        if not source or not target or not is_influx_duration(window):
            continue
        if not is_valid_influx_name(source) or not is_valid_influx_name(target):
            logging.warning(
                "Dropping influxdb downsampling entry with unsafe bucket "
                "name (allowed: A-Za-z0-9_.-): source=%r target=%r",
                source,
                target,
            )
            continue
        downsampling.append(
            {"source": source, "target": target, "window": window}
        )

    query_profiles = []
    raw_profiles = config.get("query_profiles")
    if not isinstance(raw_profiles, list):
        raw_profiles = INFLUXDB_DEFAULTS["query_profiles"]

    for entry in raw_profiles:
        if not isinstance(entry, dict):
            continue
        max_range = str(entry.get("max_range", "")).strip()
        bucket = str(entry.get("bucket", "")).strip()
        window = str(entry.get("window", "")).strip()
        if not is_influx_duration(max_range) or not bucket:
            continue
        if not is_valid_influx_name(bucket):
            logging.warning(
                "Dropping influxdb query profile with unsafe bucket name "
                "(allowed: A-Za-z0-9_.-): bucket=%r",
                bucket,
            )
            continue
        if not is_influx_duration(window):
            continue
        query_profiles.append(
            {"max_range": max_range, "bucket": bucket, "window": window}
        )

    # Profiles are matched smallest-range-first when selecting a bucket.
    query_profiles.sort(key=lambda profile: influx_duration_seconds(profile["max_range"]))

    return {
        "enabled": safe_bool(config.get("enabled"), False),
        "mode": normalize_influxdb_mode(
            config.get("mode", INFLUXDB_DEFAULTS["mode"])
        ),
        "auto_init": safe_bool(
            config.get("auto_init", INFLUXDB_DEFAULTS["auto_init"]),
            INFLUXDB_DEFAULTS["auto_init"],
        ),
        "auto_sync": safe_bool(
            config.get("auto_sync", INFLUXDB_DEFAULTS["auto_sync"]),
            INFLUXDB_DEFAULTS["auto_sync"],
        ),
        "secret_file": normalize_secret_file(
            config.get("secret_file", INFLUXDB_DEFAULTS["secret_file"])
        ),
        "url": str(config.get("url", INFLUXDB_DEFAULTS["url"])).strip(),
        "host_url": (
            str(config.get("host_url", INFLUXDB_DEFAULTS["host_url"])).strip()
            or INFLUXDB_DEFAULTS["host_url"]
        ),
        "org": str(config.get("org", INFLUXDB_DEFAULTS["org"])).strip(),
        "token": str(config.get("token", "")),
        "token_env": str(
            config.get("token_env", INFLUXDB_DEFAULTS["token_env"])
        ).strip(),
        "bucket_prefix": sanitize_bucket_prefix(
            config.get("bucket_prefix", INFLUXDB_DEFAULTS["bucket_prefix"])
        ),
        "raw_write_interval_seconds": safe_float(
            config.get(
                "raw_write_interval_seconds",
                INFLUXDB_DEFAULTS["raw_write_interval_seconds"],
            ),
            INFLUXDB_DEFAULTS["raw_write_interval_seconds"],
            minimum=0,
        ),
        "retention": retention,
        "downsampling": downsampling,
        "query_profiles": query_profiles,
    }


GRID_METER_ALTERNATIVES = "grid_meter_alternatives"
"""The switched-off grid meters a config keeps beside ``grid_meter``: complete meter blocks the EMS never reads, one of which the Admin console can switch on in place of the active meter."""


def stored_grid_meter_alternatives(config):
    """The switched-off grid meters of ``config`` (``GRID_METER_ALTERNATIVES``), each a meter block."""

    items = config.get(GRID_METER_ALTERNATIVES) if isinstance(config, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def resolve_influxdb_config(config):
    """The ``influxdb`` block of a whole config as the EMS runs it.

    The release defaults go under what the file sets, the way ``load_config``
    merges them, so a missing key means the same to every reader as to the EMS.
    ``None`` stands for no config.json at all, which configures nothing.
    """
    if config is None:
        return normalize_influxdb_config(None)
    present = isinstance(config, dict) and "influxdb" in config
    block = config["influxdb"] if present else {}
    if isinstance(block, dict):
        block = _deep_merge_defaults(INFLUXDB_DEFAULTS, block)
    return normalize_influxdb_config(block)


def influx_duration_seconds(value):
    """Convert a Flux duration (10s/1m/2h/7d/4w) to seconds; 0 on parse failure."""
    text = str(value or "").strip()
    if len(text) < 2:
        return 0

    units = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    unit = text[-1]
    if unit not in units:
        return 0

    try:
        amount = float(text[:-1])
    except (TypeError, ValueError):
        return 0

    return int(amount * units[unit])


def resolve_influx_token(influxdb_config, environ=None):
    """Resolve the InfluxDB token: explicit config value wins, else token_env."""
    if environ is None:
        environ = os.environ

    token = str(influxdb_config.get("token", "")).strip()
    if token:
        return token

    env_name = str(influxdb_config.get("token_env", "")).strip()
    if env_name:
        return str(environ.get(env_name, "")).strip()

    return ""


def ac_charge_control_int(key, default=0, minimum=None):
    return safe_int(
        AC_CHARGE_CONTROL_CONFIG.get(key, default), default, minimum=minimum
    )


def installation_charge_limit_w(value):
    """What a ``max_total_charge_power_w`` allows: None for no limit, else watts.

    0 is no limit (owner 2026-11-13): a charge is drawn through the fuse that
    protects the circuit, so the devices' own ceilings bound it; so is no
    value or a blank one, a cleared field. A fraction is cut to whole watts,
    and a value that is no number, or below 0, is 0: it charges nothing rather
    than becoming none.
    """

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    number = -1.0 if isinstance(value, bool) else safe_float(value, -1.0)
    if number < 0:
        return 0
    return None if number == 0 else int(number)


def ac_charge_installation_limit_w():
    """The configured installation charge limit, as :func:`installation_charge_limit_w` reads it."""

    return installation_charge_limit_w(
        AC_CHARGE_CONTROL_CONFIG.get(
            "max_total_charge_power_w",
            AC_CHARGE_CONTROL_DEFAULTS["max_total_charge_power_w"],
        )
    )


def ac_charge_control_enabled(runtime_state=None):
    """Whether AC charging from surplus is switched on.

    Runtime state wins so an operator can stop the EMS drawing from the grid
    without a restart; config is the fallback.
    """

    # Read defensively: this runs every control cycle against whatever runtime
    # state the controller was handed, which may be absent or a partial object.
    data = getattr(runtime_state, "data", None)
    if isinstance(data, dict):
        section = data.get("ac_charge_control")
        if isinstance(section, dict) and "enabled" in section:
            return safe_bool(section.get("enabled"), False)

    return safe_bool(AC_CHARGE_CONTROL_CONFIG.get("enabled", False), False)


def ac_charge_stop_w():
    """Lower edge of the charge band, derived so it can never sit above the start.

    Configuring both edges would allow an inverted pair; configuring the start
    and the hysteresis cannot.
    """

    start = ac_charge_control_int("charge_start_w", 150, minimum=0)
    hysteresis = ac_charge_control_int(
        "charge_hysteresis_w", AC_CHARGE_CONTROL_DEFAULTS["charge_hysteresis_w"], minimum=0
    )
    return max(0, start - hysteresis)


def winter_settings(runtime_state=None):
    """Winter as it holds now: the runtime section over the config.

    The operating values (``SECTION_FIELDS["winter"]`` in
    ``ems.runtime_commands``) are read every cycle against whatever runtime
    state the caller holds; the per-class policies stay in the config.
    """

    settings = dict(WINTER_CONFIG)
    data = getattr(runtime_state, "data", None)
    if isinstance(data, dict) and isinstance(data.get("winter"), dict):
        settings.update(data["winter"])
    return settings


def full_charge_assist_settings(runtime_state=None):
    """The full-charge assist as it holds now: the runtime section over the config, read as the EMS reads it.

    Its operating values (``SECTION_FIELDS["battery_full_charge_assist"]`` in
    ``ems.runtime_commands``) are read every cycle against whatever runtime
    state the caller holds; its state database is a storage path
    (``storage.state_database_path``). A time the
    runtime state holds in a form the EMS cannot read gives way to the
    config's.
    """

    data = getattr(runtime_state, "data", None)
    return full_charge_assist_over(BATTERY_FULL_CHARGE_ASSIST_CONFIG, data)


def full_charge_assist_over(settings, runtime_data):
    """``settings``, the config's full-charge assist as normalized, with ``runtime_data``'s operating values over it.

    The one way the EMS and diagnose read it: the state database stays the
    config's, and a time held in a form the EMS cannot read gives way to the
    config's.
    """

    held = runtime_data.get("battery_full_charge_assist") if isinstance(runtime_data, dict) else None
    if not isinstance(held, dict):
        return dict(settings)
    held = {key: value for key, value in held.items() if key != "state_database_path"}
    if not _readable(held.get("force_time"), ("time", None)):
        held.pop("force_time", None)
    return normalize_battery_full_charge_assist_config({**settings, **held})


def forecast_settings(runtime_state=None):
    """The forecast as it holds now: its runtime sections over the config's, as the forecast reads it.

    Its operating values (``SECTION_FIELDS["forecast"]`` and
    ``SECTION_FIELDS["forecast.publish"]`` in ``ems.runtime_commands``) are
    read against whatever runtime state the caller holds; the API key stays
    installation in the config.
    """

    return forecast_over(FORECAST_CONFIG, getattr(runtime_state, "data", None))


FORECAST_SECTIONS = ("forecast", "forecast.publish")
"""The forecast's operating sections, read by ``forecast_over`` value by value as the EMS reads them."""


def forecast_over(settings, runtime_data):
    """``settings``, a ``forecast`` section of the config, with ``runtime_data``'s operating values over it, normalized.

    The one way the EMS, the dashboard and diagnose read the forecast: a value
    held in a form the forecast cannot read gives way to the config's.
    """

    from ems.runtime_commands import SECTION_FIELDS

    merged = normalize_forecast_config(settings)
    for section in FORECAST_SECTIONS:
        held = section_at(runtime_data, section) if isinstance(runtime_data, dict) else None
        if not isinstance(held, dict):
            continue
        target = merged if section == "forecast" else merged["publish"]
        for key, field in SECTION_FIELDS[section].items():
            if key in held and _readable(held[key], field):
                target[key] = copy.deepcopy(held[key])
    return normalize_forecast_config(merged)


def crossed_forecast_levels(settings, runtime_data):
    """The day-level chances ``(unlikely, full)`` as configured and held, bounded, where the poor day's is not below the good day's; ``None`` where it is.

    ``forecast_over`` runs both defaults then. ``settings`` is the config's
    ``forecast`` section as written; a held chance the forecast cannot read
    gives way to the config's, as there.
    """

    from ems.runtime_commands import SECTION_FIELDS

    section = settings if isinstance(settings, dict) else {}
    held = section_at(runtime_data, "forecast") if isinstance(runtime_data, dict) else None
    held = held if isinstance(held, dict) else {}
    chances = []
    for key in ("level_unlikely_probability", "level_full_probability"):
        raw = held[key] if key in held and _readable(held[key], SECTION_FIELDS["forecast"][key]) else section.get(key)
        chances.append(_bounded_number(raw, FORECAST_DEFAULTS[key], FORECAST_BOUNDS[key]))
    return tuple(chances) if chances[0] >= chances[1] else None


def forecast_operating_values(settings):
    """The operating values of a normalized ``forecast`` section, nested as the runtime state holds them."""

    from ems.runtime_commands import SECTION_FIELDS

    publish = settings.get("publish") if isinstance(settings.get("publish"), dict) else {}
    values = {key: copy.deepcopy(settings.get(key)) for key in SECTION_FIELDS["forecast"]}
    values["publish"] = {key: copy.deepcopy(publish.get(key)) for key in SECTION_FIELDS["forecast.publish"]}
    return values


def readable_time_of_day(value):
    """Whether the EMS reads ``value`` as a time of day (``HH:MM``), as it reads ``force_time``."""

    return _readable(value, ("time", None))


def readable_full_charge_assist_config(config):
    """``normalize_battery_full_charge_assist_config``, a time it cannot read left to the default rather than refused.

    For a reader that must not stop at a hand-edited ``config.json``, as
    emsctl's seed of a runtime state.
    """

    config = dict(config) if isinstance(config, dict) else {}
    if "force_time" in config and not _readable(config["force_time"], ("time", None)):
        config.pop("force_time")
    return normalize_battery_full_charge_assist_config(config)


def winter_config_bool(key, default=False, runtime_state=None):
    return safe_bool(winter_settings(runtime_state).get(key, default), default)


def winter_operating_values(settings):
    """The winter operating values ``settings`` holds, each read as the EMS reads it.

    ``settings`` is a winter section (``winter_settings`` merges the runtime
    one over the config's); a value missing or unreadable there takes the
    default. The step is never more than ``MAX_RAISE_ABOVE_SOC``: configs from
    before the step was 3 carry 5, and a noon step of 5 could lead the SoC by
    ten points.
    """

    settings = settings if isinstance(settings, dict) else {}
    months = settings.get("months", WINTER_DEFAULTS["months"])
    parsed = []
    for month in months if isinstance(months, list) else []:
        value = safe_int(month, 0)
        if 1 <= value <= 12:
            parsed.append(value)

    def number(key, minimum):
        return safe_int(settings.get(key, WINTER_DEFAULTS[key]), WINTER_DEFAULTS[key], minimum=minimum)

    return {
        "months": parsed or list(WINTER_DEFAULTS["months"]),
        "summer_min_soc": number("summer_min_soc", 0),
        "winter_min_soc": number("winter_min_soc", 0),
        "ramp_step_percent": min(number("ramp_step_percent", 1), MAX_RAISE_ABOVE_SOC),
        "adjust_hour": number("adjust_hour", 0) % 24,
    }


def winter_months(runtime_state=None):
    return winter_operating_values(winter_settings(runtime_state))["months"]


def winter_month_active(now, runtime_state=None):
    """Return True when the winter month set contains now.month."""

    return now.month in winter_months(runtime_state)


def winter_feature_enabled(runtime_state=None):
    """Return whether winter mode is enabled: the runtime toggle, else the config."""

    data = getattr(runtime_state, "data", None)
    if isinstance(data, dict):
        winter = data.get("winter", {})
        if isinstance(winter, dict) and "enabled" in winter:
            return safe_bool(winter.get("enabled"), False)

    return winter_config_bool("enabled", False)


def winter_mode_active(now, runtime_state=None):
    return winter_feature_enabled(runtime_state) and winter_month_active(now, runtime_state)


def battery_care_points(value, default):
    """A battery care distance in SoC points, within what the runtime accepts."""

    return min(BATTERY_CARE_MAX_POINTS, safe_int(value, default, minimum=0))


def battery_care_watts(value, default):
    """A battery care power in watts, within what the runtime accepts."""

    return min(BATTERY_CARE_MAX_WATTS, safe_int(value, default, minimum=0))


def battery_care_percent(value, default):
    """A battery care share in percent, within what the runtime accepts."""

    return min(BATTERY_CARE_MAX_PERCENT, safe_int(value, default, minimum=0))


def normalize_battery_care_config(config):
    """The ``battery_care`` block with its defaults, every distance within 0-50
    points, every power within 0-5000 W and the PV margin within 0-100 %."""

    config = config if isinstance(config, dict) else {}
    normalized = {
        "enabled": safe_bool(config.get("enabled"), BATTERY_CARE_DEFAULTS["enabled"]),
    }
    for key in BATTERY_CARE_POINT_KEYS:
        normalized[key] = battery_care_points(config.get(key), BATTERY_CARE_DEFAULTS[key])
    for key in BATTERY_CARE_WATT_KEYS:
        normalized[key] = battery_care_watts(config.get(key), BATTERY_CARE_DEFAULTS[key])
    normalized["pv_margin_percent"] = battery_care_percent(
        config.get("pv_margin_percent"), BATTERY_CARE_DEFAULTS["pv_margin_percent"]
    )
    return normalized


def battery_care_settings(runtime_state=None):
    """Battery care as it holds now: the runtime section over the config.

    Read defensively, like the AC charging switch: this runs every control
    cycle against whatever runtime state the controller was handed.
    """

    settings = dict(BATTERY_CARE_CONFIG)
    data = getattr(runtime_state, "data", None)
    if isinstance(data, dict) and isinstance(data.get("battery_care"), dict):
        settings.update(data["battery_care"])
    return normalize_battery_care_config(settings)


def winter_soc_reading(soc):
    """Return ``soc`` when it is a usable finite SoC reading, else ``None``."""

    try:
        usable = (
            not isinstance(soc, bool)
            and isinstance(soc, (int, float))
            and math.isfinite(soc)
        )
    except OverflowError:
        usable = False

    return soc if usable else None


def winter_step_percent(runtime_state=None):
    """The daily winter step, never more than ``MAX_RAISE_ABOVE_SOC``."""

    return winter_operating_values(winter_settings(runtime_state))["ramp_step_percent"]


def winter_min_soc_percent(runtime_state=None):
    """The winter reserve ceiling."""

    return winter_operating_values(winter_settings(runtime_state))["winter_min_soc"]


def winter_summer_min_soc(runtime_state=None):
    """The reserve outside the winter months."""

    return winter_operating_values(winter_settings(runtime_state))["summer_min_soc"]


def winter_adjust_hour(runtime_state=None):
    """The local hour a timed winter step is due from."""

    return winter_operating_values(winter_settings(runtime_state))["adjust_hour"]


def winter_policy_class_defaults():
    """The configured default policy per device energy class."""

    policies = WINTER_CONFIG.get("policies")
    return policies if isinstance(policies, dict) else {}


def device_config_entry(name):
    """The one enabled ``devices[]`` entry named ``name``, or ``None``.

    Admin keeps names unique; a hand-edited config that does not is ambiguous,
    and an ambiguous entry is no source for a device's settings.
    """

    from ems.zendure_mqtt.config_entries import config_entry_enabled

    devices = ZENDURE_CONFIG if isinstance(ZENDURE_CONFIG, list) else []
    matches = [
        entry for entry in devices
        if isinstance(entry, dict)
        and entry.get("name") == name
        and config_entry_enabled(entry)
    ]
    return matches[0] if len(matches) == 1 else None


def winter_step_within_ceiling(current, raised, winter_min_soc):
    """A step's minSoc: no lower than the current one, never above the ceiling.

    A minSoc already above ``winter_min_soc`` -- set in the app, or left by a
    higher ceiling -- comes down to it.
    """

    return min(winter_min_soc, max(current, raised))


def winter_timed_step_target(soc, current_min_soc, winter_min_soc, step):
    """The minSoc of a timed step: the current minSoc plus ``step``.

    It steps only while the battery is at most ``step`` below its minSoc, so
    minSoc leads the SoC by at most two steps: far enough for the firmware to
    charge it from the grid, never a ramp that runs away from a battery that
    does not charge. Without a SoC reading it does not step.
    """

    reading = winter_soc_reading(soc)
    current = safe_int(current_min_soc, 0, minimum=0)

    if reading is None or reading < current - step:
        return None

    return winter_step_within_ceiling(current, current + step, winter_min_soc)


def winter_morning_step_target(soc, current_min_soc, winter_min_soc, step):
    """The minSoc of the morning step, or ``None`` while the battery is well below minSoc.

    The step starts from the SoC, not from minSoc. A battery one point below
    its minSoc -- drift, rounding -- still steps: it is too close for the
    export hold to start, so waiting for it would stall the ramp.
    """

    reading = winter_soc_reading(soc)
    current = safe_int(current_min_soc, 0, minimum=0)

    if reading is None or reading < current - 1:
        return None

    return winter_step_within_ceiling(current, int(reading) + step, winter_min_soc)


def winter_daytime_follow_target(soc, current_min_soc, winter_min_soc):
    """A minSoc raised to a point below the SoC PV has reached, or ``None``
    when it is no raise.

    Not to the SoC itself: a SolarFlow 800 Pro 2 whose minSoc is written up to
    its SoC enters its SoC protection and draws about 1.2 kW from the grid for a
    few seconds, even while PV is charging it.
    """

    reading = winter_soc_reading(soc)

    if reading is None:
        return None

    target = min(int(reading) - 1, winter_min_soc)

    return target if target > current_min_soc else None


def winter_min_soc_raise_limit(target, current_min_soc, soc, max_raise_above_soc):
    """The winter minSoc to write: a raise only while it leads the SoC by little,
    and never one that lands on the SoC.

    Raised five points above the SoC, minSoc made the firmware charge from the
    grid at full AC power, whatever ``inputLimit`` said; three points above it
    did not. A raise is therefore written once it leads the SoC by at most
    ``max_raise_above_soc`` -- never cut to a part of itself, which written
    again each reconcile would climb with the SoC all day. Written up to the
    SoC itself, minSoc puts a SolarFlow 800 Pro 2 into its SoC protection, and
    it draws about 1.2 kW from the grid for a few seconds; such a raise waits
    until the SoC has moved. A target that is no raise passes unchanged, and
    without a usable SoC reading nothing is raised. A device that reports no
    minSoc gets no raise up to what the battery holds.
    """

    current = safe_int(current_min_soc, 0, minimum=0)
    if target <= current:
        return target

    reading = winter_soc_reading(soc)
    if reading is None or target == int(reading):
        return current

    if current == 0:
        return target if reading > target else current

    if target <= int(reading) + max_raise_above_soc:
        return target

    return current


def estimate_winter_ramp_days(current_min_soc, runtime_state=None):
    """Estimate the remaining daily steps until winter minSoc is reached."""

    winter_min_soc = winter_min_soc_percent(runtime_state)
    step = winter_step_percent(runtime_state)
    remaining = max(0, winter_min_soc - current_min_soc)

    return int((remaining + step - 1) / step)

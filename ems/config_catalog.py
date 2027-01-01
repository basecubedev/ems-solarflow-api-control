# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Central catalog for EMS configuration templates and user-facing metadata."""

import copy
import functools
import json
import logging
import re

from ems.config import (
    BATTERY_CARE_MAX_PERCENT,
    BATTERY_CARE_MAX_POINTS,
    BATTERY_CARE_MAX_WATTS,
    DEVICE_LINK_SCOPES,
    GRID_TARGET_MAX_W,
)
from ems.frost_recorder import DEFAULT_LOCATION as FROST_RECORDER_DEFAULT_LOCATION
from ems.frost_recorder import LOCATIONS as FROST_RECORDER_LOCATIONS
from ems.modbus_meters import PROFILES as MODBUS_METER_PROFILES
from ems.template_addresses import TEMPLATE_ADDRESS_NETWORK, template_address
from ems.value_rules import CONNECTION_RULES
from ems.winter_policies import (
    BATTERY_ONLY,
    MAX_RAISE_ABOVE_SOC,
    PV_BATTERY,
    device_policy_options,
    policy_names_for,
)
from ems.zendure_mqtt.topics import (
    FAMILY_LEGACY_JSON,
    FAMILY_ZENDURE_CLOUD_SCALAR,
    FAMILY_ZENSDK_HA_SCALAR,
)


AUTO_UPDATE_CHANNELS = ("stable", "latest")
AUTO_UPDATE_STABLE_RELEASES = ("fix", "all")
AUTO_UPDATE_FREQUENCIES = ("weekly", "daily", "weekdays", "weekend")
AUTO_UPDATE_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

LEVELS = {"normal", "advanced", "expert", "internal"}
SCOPES = {"setup", "maintenance", "both", "hidden"}
SETUP_GROUPS = (
    {
        "id": "hardware",
        "title": "Hardware",
        "description": "Core building blocks EMS reads and controls.",
        "order": 1,
    },
    {
        "id": "features",
        "title": "Features",
        "description": "Optional behaviors you can turn on when you need them.",
        "order": 2,
    },
    {
        "id": "advanced",
        "title": "Advanced / System settings",
        "description": "System-level and expert tuning. Most users can keep the defaults.",
        "order": 3,
    },
)
RISKS = {
    "none",
    "restart_required",
    "control_stability",
    "data_loss",
    "secret",
}


SECTION_REQUIRES = {"forecast": "influxdb"}
"""A feature section switched on only while the section it names is: the forecast learns from InfluxDB."""

STEPPER_BAR_RANGES = {
    "cleanup.keep_builds": (0, 10),
    "cleanup.keep_influxdb_images": (0, 10),
    "cleanup.min_free_space_gb": (0, 10),
    "cleanup.backups.full": (0, 20),
    "cleanup.backups.config": (0, 30),
    "cleanup.backups.databases": (0, 20),
    "cleanup.backups.influxdb": (0, 20),
    "system.max_total_power": (0, 2400),
    "system.max_device_power": (0, 2400),
    "system.loop_interval": (1, 30),
    "system.deadband": (0, 50),
    "system.min_output_limit": (0, 200),
    "system.grid_target_discharge_w": (-200, 200),
    "system.grid_target_charge_w": (-200, 200),
    "system.output_control.target_deadband_w": (0, 50),
    "system.output_control.load_deadband_w": (0, 50),
    "system.output_control.ramp_up_w_per_cycle": (0, 1000),
    "system.output_control.ramp_down_w_per_cycle": (0, 1000),
    "system.output_control.device_ramp_up_w_per_cycle": (0, 1000),
    "system.output_control.device_ramp_down_w_per_cycle": (0, 1000),
    "system.output_control.median_window": (1, 10),
    "system.output_control.ema_alpha": (0, 1),
    "system.output_control.sign_change_threshold_w": (0, 200),
    "system.output_control.sign_change_filter_reset_factor": (0, 2),
    "system.output_control.large_import_bypass_w": (0, 1500),
    "system.output_control.large_export_bypass_w": (0, 1500),
    "system.output_control.bypass_ramp_multiplier": (0, 3),
    "system.output_control.telemetry_max_age_seconds": (0, 60),
    "system.output_control.stale_telemetry_ramp_factor": (0, 1),
    "system.output_control.write_dead_time_seconds": (0, 10),
    "system.output_control.direction_change_dead_time_seconds": (0, 10),
    "system.pv_charge_balance_deadband_percent": (0, 10),
    "system.pv_charge_balance_full_bias_percent": (0, 50),
    "system.pv_charge_balance_strength": (0, 1),
    "system.soc_reconcile_interval": (1, 60),
    "grid_meter.mqtt.max_age_seconds": (0, 120),
    "devices[].max_power": (0, 2400),
    "devices[].pv_kwp": (0, 5),
    "devices[].pv_priority_factor": (0.01, 3),
    "devices[].battery_kwh": (0, 12),
    "devices[].min_soc": (0, 100),
    "devices[].max_soc": (0, 100),
    "zendure_mqtt.connect_timeout_seconds": (1, 60),
    "zendure_mqtt.keepalive_seconds": (2, 120),
    "winter.summer_min_soc": (0, 100),
    "winter.winter_min_soc": (0, 100),
    "winter.ramp_step_percent": (1, 3),
    "winter.adjust_hour": (0, 23),
    "battery_care.summer_full_points": (0, 10),
    "battery_care.winter_full_points": (0, 10),
    "battery_care.pv_only_points": (0, 10),
    "battery_care.min_discharge_w": (0, 300),
    "battery_care.pv_margin_percent": (0, 100),
    "battery_care.pv_margin_min_w": (0, 200),
    "battery_full_charge_assist.interval_days": (1, 90),
    "battery_full_charge_assist.assist_window_days": (0, 30),
    "battery_full_charge_assist.assist_start_soc": (0, 100),
    "battery_full_charge_assist.ac_charge_power": (0, 2400),
    "ac_charge_control.charge_start_w": (0, 500),
    "ac_charge_control.charge_hysteresis_w": (0, 200),
    "ac_charge_control.entry_confirm_cycles": (1, 20),
    "ac_charge_control.entry_window_cycles": (1, 30),
    "ac_charge_control.exit_confirm_cycles": (1, 30),
    "ac_charge_control.exit_import_w": (0, 3000),
    "ac_charge_control.min_device_charge_w": (1, 200),
    "ac_charge_control.hold_charge_w": (1, 100),
    "ac_charge_control.max_charge_entries_per_hour": (1, 60),
    "ac_charge_control.surplus_export_devices": (0, 4),
    "ac_charge_control.surplus_export_min_headroom_percent": (0, 20),
    "ac_charge_control.surplus_export_limit_seconds": (0, 600),
    "ac_charge_control.surplus_export_hold_minutes": (0, 60),
    "energy_savings.price_per_kwh": (0, 1),
    "energy_savings.max_sample_delta_seconds": (0, 120),
    "dashboard.history_hours": (0, 168),
    "dashboard.write_interval_seconds": (0, 60),
    "dashboard.session_idle_timeout_seconds": (0, 7200),
    "dashboard.session_absolute_max_seconds": (0, 86400),
    "diagnostics.log_buffer_lines": (1, 20000),
    "influxdb.raw_write_interval_seconds": (0, 60),
    "influxdb.retention.raw_days": (0, 120),
    "influxdb.retention.one_minute_days": (0, 365),
    "influxdb.retention.five_minute_days": (0, 1095),
    "influxdb.retention.one_hour_days": (0, 3650),
    "forecast.history_days": (30, 3650),
    "forecast.level_full_probability": (0.05, 1),
    "forecast.level_unlikely_probability": (0, 0.95),
    "forecast.level_surplus_kwh": (0, 10),
    "forecast.surplus_window_w": (50, 3000),
    "forecast.publish.interval_seconds": (30, 3600),
    "influxdb.retention.thirty_minute_days": (0, 3650),
    "influxdb.retention.forecast_days": (0, 3650),
}

STEPPER_WITHOUT_BAR = frozenset(
    {
        "forecast.latitude",
        "forecast.longitude",
        "config_schema_version",
        "config_defaults_revision",
        "grid_meter.unit_id",
        "grid_meter.node_id",
        "grid_meter.mqtt.port",
        "grid_meter.mqtt.value_scale",
        "zendure_mqtt.port",
        "dashboard.port",
        "devices[].max_charge_power_w",
        "ac_charge_control.max_total_charge_power_w",
        "ac_charge_control.surplus_export_limit_w",
    }
)


def _field(
    path,
    label,
    description,
    field_type,
    *,
    level="normal",
    scope="both",
    unit=None,
    minimum=None,
    maximum=None,
    options=None,
    accepted=None,
    open_choices=False,
    required=False,
    requires_restart=True,
    restart_required=None,
    backup_recommended=True,
    risk="restart_required",
    group=None,
    editable=True,
    installation_value=False,
    example_default=False,
    connection=False,
):
    """One catalogue field.

    ``installation_value`` marks a value that describes the installation, such
    as an address, a device's power or the battery size. Its default is only
    the template's example: no badge, marked option or runtime default offers
    it. An emptied one still names the value the EMS falls back to, unless
    ``example_default`` says its default is an example and nothing more, as an
    address or a serial number is.

    ``connection`` marks where something is reached rather than how the EMS
    behaves: an address, a port, a URL, a database the EMS writes to, the
    user a broker knows it by. The overview of settings that differ from the
    defaults leaves it out.

    ``options`` are the choices a form offers; ``accepted`` the values the
    field takes besides, which no form offers (``ems.value_rules``);
    ``open_choices`` marks options that are suggestions only, where the EMS
    reads any value, such as an InfluxDB bucket's name.

    A number named in ``STEPPER_BAR_RANGES`` carries ``scale``, the range
    the Admin draws its stepper as a bar over: generous rather than a limit,
    so a value beyond it fills the bar and is still taken. A number in
    ``STEPPER_WITHOUT_BAR`` is one a fill would say nothing about: an
    address, a port, a version, a factor of any sign, or a power where 0
    means no limit of its own.
    """
    if restart_required is not None:
        requires_restart = restart_required
    risk = {
        "service_restart": "restart_required",
        "secrets": "secret",
        "storage": "data_loss",
    }.get(risk, risk)
    item = {
        "path": path,
        "label": label,
        "description": description,
        "type": field_type,
        "level": level,
        "scope": scope,
        "required": required,
        "requires_restart": requires_restart,
        "restart_required": requires_restart,
        "backup_recommended": backup_recommended,
        "risk": risk,
    }
    if unit is not None:
        item["unit"] = unit
    if minimum is not None:
        item["min"] = minimum
    if maximum is not None:
        item["max"] = maximum
    if path in STEPPER_BAR_RANGES:
        item["scale"] = list(STEPPER_BAR_RANGES[path])
    if options is not None:
        item["options"] = list(options)
    if accepted is not None:
        item["accepted"] = sorted(set(accepted) - set(item.get("options", ())))
    if open_choices:
        item["open_choices"] = True
    if group is not None:
        item["group"] = group
    if not editable:
        item["editable"] = False
    if installation_value:
        item["installation_value"] = True
    if example_default:
        item["example_default"] = True
    if connection:
        item["connection"] = True
    return item


def _section(
    section_id,
    path,
    title,
    summary,
    description,
    order,
    fields,
    *,
    level="normal",
    scope="both",
    enabled_path=None,
    collapsible=True,
    groups=None,
    setup_group="features",
    kind="feature",
):
    item = {
        "id": section_id,
        "path": path,
        "title": title,
        "summary": summary,
        "description": description,
        "level": level,
        "scope": scope,
        "order": order,
        "collapsible": collapsible,
        "setup_group": setup_group,
        "kind": kind,
        "fields": fields,
    }
    if enabled_path is not None:
        item["enabled_path"] = enabled_path
    if groups is not None:
        item["groups"] = groups
    return item


def _group(
    group_id,
    path,
    title,
    summary,
    description,
    order,
    *,
    level,
    risk,
    scope="both",
):
    risk = {
        "service_restart": "restart_required",
        "secrets": "secret",
        "storage": "data_loss",
    }.get(risk, risk)
    return {
        "id": group_id,
        "path": path,
        "title": title,
        "summary": summary,
        "description": description,
        "level": level,
        "scope": scope,
        "order": order,
        "risk": risk,
        "collapsible": True,
    }


_OUTPUT_CONTROL = {
    "group": "output_control",
    "level": "expert",
    "risk": "control_stability",
}

GRID_METER_VARIANTS = {
    "shelly": {
        "label": "Shelly Pro/Plus Gen2/Gen3",
        "description": "Read power from a local Shelly Pro/Plus meter.",
        "fields": ("grid_meter.ip", "grid_meter.channels"),
        "manual_setup": True,
        "default_port": 80,
        "default_manual": True,
    },
    "shelly_3em_gen1": {
        "label": "Shelly 3EM Gen1",
        "description": "Read power from the older Shelly 3EM /status endpoint.",
        "fields": ("grid_meter.ip", "grid_meter.channels"),
        "manual_setup": True,
        "default_port": 80,
    },
    "ecotracker": {
        "label": "everHome EcoTracker",
        "description": "Read power from an EcoTracker local API.",
        "fields": ("grid_meter.ip",),
        "manual_setup": True,
        "default_port": 80,
    },
    "homewizard_p1": {
        "label": "HomeWizard P1 Meter",
        "description": "Read grid power from a HomeWizard P1 Meter over its local "
        "API v2 (HTTPS). Pair the meter once by pressing its button, in the Admin "
        "Console or with emsctl config init.",
        "fields": (
            "grid_meter.ip",
            "grid_meter.serial",
            "grid_meter.token",
            "grid_meter.pairing_name",
        ),
        "manual_setup": True,
        "default_port": 443,
        "port_description": "HTTPS port of the meter's local API. The P1 Meter uses 443.",
    },
    "powerfox_poweropti": {
        "label": "powerfox poweropti",
        "description": "Read grid power from a powerfox poweropti over its local API. "
        "The local API needs the powerfox PRO service and firmware 2.02.07 or later; "
        "its API key is the device ID on the poweropti's label.",
        "fields": ("grid_meter.ip", "grid_meter.token"),
        "manual_setup": True,
        "default_port": 80,
    },
    "dsmr_p1_tcp": {
        "label": "DSMR P1 telegrams over TCP",
        "description": "Read grid power from a Dutch or Belgian smart meter "
        "whose P1 port a bridge, such as a P1-to-WiFi gateway or ser2net, passes on "
        "unchanged over TCP. Read-only: the EMS sends nothing to the bridge.",
        "fields": ("grid_meter.ip",),
        "manual_setup": True,
        "port_description": "TCP port on which the bridge passes on the raw P1 telegrams, "
        "as set on the bridge. There is no common default.",
    },
    "sunspec_modbus": {
        "label": "SunSpec meter via Modbus TCP",
        "description": "Read grid power from a meter that a device serves as a SunSpec "
        "meter model (201 to 204, 211 to 214) over Modbus TCP, such as a Fronius Smart "
        "Meter through the Fronius inverter (unit ID 200) or a Kostal Smart Energy Meter. "
        "Read-only: "
        "the EMS never writes to the device.",
        "fields": ("grid_meter.ip", "grid_meter.unit_id"),
        "manual_setup": True,
        "default_port": 502,
        "port_description": "Modbus TCP port of the device that serves the meter, usually 502.",
    },
    "zendure_grid_meter_http": {
        "label": "Zendure Grid Meter via local HTTP",
        "description": "Read grid power from a Zendure D0 or Smart Meter 3CT local "
        "REST endpoint. Both serve a flat total_power at /properties/report. "
        "Internal/discovery generic type; manual setup offers the concrete 3CT "
        "and D0 local-API entries instead.",
        "fields": ("grid_meter.ip",),
        "default_port": 80,
    },
    "zendure_smartmeter_3ct_http": {
        "label": "Zendure Smart Meter 3CT — Local API",
        "description": "Read grid power from a Zendure Smart Meter 3CT over its "
        "local HTTP endpoint (flat total_power at /properties/report). Shares the "
        "Zendure local-HTTP reader with the D0 local-API meter.",
        "fields": ("grid_meter.ip",),
        "manual_setup": True,
        "default_port": 80,
    },
    "zendure_smartmeter_d0_http": {
        "label": "Zendure Smart Meter D0 — Local API",
        "description": "Read grid power from a Zendure Smart Meter D0 over its "
        "local HTTP endpoint (flat total_power at /properties/report). Shares the "
        "Zendure local-HTTP reader with the 3CT local-API meter; distinct config "
        "type so a D0 is never labelled or stored as a 3CT.",
        "fields": ("grid_meter.ip",),
        "manual_setup": True,
        "default_port": 80,
    },
    "tasmota_http": {
        "label": "Tasmota HTTP / SmartMeter reader",
        "description": "Read power from a Tasmota HTTP JSON endpoint.",
        "fields": ("grid_meter.ip", "grid_meter.url", "grid_meter.power_path", "grid_meter.export_path"),
        "manual_setup": True,
        "default_port": 80,
    },
    "e3dc_modbus": {
        "label": "E3/DC storage system via Modbus TCP",
        "description": "Read the grid power an E3/DC system measures at its root "
        "power meter, over the local Modbus TCP interface in E3DC protocol mode. "
        "Read-only: the EMS never writes to the E3/DC.",
        "fields": (
            "grid_meter.ip",
            "grid_meter.unit_id",
        ),
        "manual_setup": True,
        "default_port": 502,
        "port_description": "Modbus TCP port. The E3/DC default is 502.",
    },
    "tibber_pulse_bridge": {
        "label": "Tibber Pulse IR — local bridge (experimental)",
        "description": "Read the meter's SML telegram from a Tibber Pulse bridge over its "
        "local web server, which must be switched on permanently. The bridge "
        "password is saved in the Admin Console and named by credentials_ref. "
        "Experimental: the bridge answers slowly and Tibber can change its "
        "unofficial local interface with any firmware update.",
        "fields": (
            "grid_meter.ip",
            "grid_meter.node_id",
            "grid_meter.credentials_ref",
        ),
        "manual_setup": True,
        "default_port": 80,
    },
    "zendure_smartmeter_d0": {
        "label": "Zendure SmartMeter D0 via MQTT",
        "description": "Read grid power from a Zendure D0 MQTT topic. The totalPower "
        "topic is generated from the device serial number.",
        "fields": (
            "grid_meter.mqtt.host",
            "grid_meter.mqtt.port",
            "grid_meter.mqtt.username",
            "grid_meter.mqtt.password",
            "grid_meter.mqtt.topic",
            "grid_meter.mqtt.payload_format",
            "grid_meter.mqtt.max_age_seconds",
        ),
    },
    "mqtt": {
        "label": "Generic MQTT grid meter",
        "description": "Read grid power from a custom MQTT topic.",
        "fields": (
            "grid_meter.mqtt.host",
            "grid_meter.mqtt.port",
            "grid_meter.mqtt.username",
            "grid_meter.mqtt.password",
            "grid_meter.mqtt.topic",
            "grid_meter.mqtt.payload_format",
            "grid_meter.mqtt.value_path",
            "grid_meter.mqtt.export_value_path",
            "grid_meter.mqtt.value_scale",
            "grid_meter.mqtt.max_age_seconds",
        ),
    },
}


_MODBUS_PROFILE_TEXTS = {
    "huawei_sun2000_modbus": (
        "Read the grid power a Huawei SUN2000 inverter measures with its DTSU666 power "
        "meter, over Modbus TCP. An installer enables Modbus TCP in FusionSolar first. "
        "Read-only: the EMS never writes to the inverter.",
        "Modbus TCP port: 502 through the SDongle, 6607 on the inverter's own access point.",
    ),
    "sungrow_sh_modbus": (
        "Read the grid power a Sungrow SH hybrid inverter measures with the smart meter "
        "wired to it, over Modbus TCP (WiNet-S, logger or LAN). Read-only: the EMS never "
        "writes to the inverter.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
    "carlo_gavazzi_em24_modbus": (
        "Read grid power from a Carlo Gavazzi EM24 energy meter with Ethernet over "
        "Modbus TCP. Read-only.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
    "victron_gx_modbus": (
        "Read the grid power a Victron GX device (Cerbo GX, Venus OS) reports for its "
        "grid meter, over Modbus TCP, which is switched on in the GX settings. The GX "
        "answers at unit ID 100. Read-only.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
    "smart_me_modbus": (
        "Read grid power from a smart-me Telstar meter over its local Modbus TCP "
        "interface, at most every 2 seconds. Read-only.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
    "iammeter_wem3080t_modbus": (
        "Read grid power from an IAMMETER WEM3080T three-phase meter over Modbus TCP. "
        "It measures with clamps, so the sign follows how they face. Read-only.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
    "wibeee_modbus": (
        "Read grid power from a Circutor Wibeee meter over Modbus TCP, which needs Data "
        "Refresh Time set to -1 in its web settings. Read-only.",
        "Modbus TCP port of the device that serves the meter, usually 502.",
    ),
}


def _with_modbus_profiles(variants):
    """The grid-meter variants with one entry per Modbus profile, right after SunSpec."""

    profiled = {}
    for key, variant in variants.items():
        profiled[key] = variant
        if key == "sunspec_modbus":
            for profile in MODBUS_METER_PROFILES:
                description, port_description = _MODBUS_PROFILE_TEXTS[profile.meter_type]
                profiled[profile.meter_type] = {
                    "label": profile.label,
                    "description": description,
                    "fields": ("grid_meter.ip", "grid_meter.unit_id"),
                    "manual_setup": True,
                    "default_port": profile.port,
                    "port_description": port_description,
                }
    return profiled


GRID_METER_VARIANTS = _with_modbus_profiles(GRID_METER_VARIANTS)

# Grid-meter keys every HTTP variant shares. They are not variant-specific, so a
# switch between two HTTP variants keeps them; a switch to an MQTT variant drops
# them (an MQTT meter carries none of them).
_SHARED_HTTP_GRID_METER_KEYS = ("ip", "port")


def grid_meter_variant_field_spec(grid_type):
    """Grid-meter config keys a variant may legitimately carry.

    Returns ``{"keys": frozenset(...), "mqtt_keys": frozenset(...)}`` for a known
    grid-meter ``type``, or ``None`` for an unknown one. ``keys`` are top-level
    ``grid_meter.*`` keys (``"mqtt"`` is the nested block); ``mqtt_keys`` are the
    allowed keys inside ``grid_meter.mqtt``. This is the single EMS-owned source
    of truth the Admin preview cleanup consumes, derived from
    ``GRID_METER_VARIANTS`` so it cannot drift from the catalog.
    """

    variant = GRID_METER_VARIANTS.get(grid_type)
    if variant is None:
        return None
    top = {"type"}
    mqtt_keys = set()
    for path in variant.get("fields", ()):
        if not path.startswith("grid_meter."):
            continue
        rest = path[len("grid_meter."):]
        head, _, tail = rest.partition(".")
        if head == "mqtt":
            top.add("mqtt")
            if tail:
                mqtt_keys.add(tail)
        elif head:
            top.add(head)
    if "mqtt" not in top:
        top.update(_SHARED_HTTP_GRID_METER_KEYS)
    return {"keys": frozenset(top), "mqtt_keys": frozenset(mqtt_keys)}


def _all_grid_meter_variant_keys():
    keys = set()
    mqtt_keys = set()
    for grid_type in GRID_METER_VARIANTS:
        spec = grid_meter_variant_field_spec(grid_type)
        keys |= spec["keys"]
        mqtt_keys |= spec["mqtt_keys"]
    keys.discard("type")  # the type key itself is never a variant field to strip
    return frozenset(keys), frozenset(mqtt_keys)


# Union of all keys any grid-meter variant may introduce. Only keys in these sets
# are eligible for removal during a variant switch, so operator-defined custom
# keys unrelated to any known variant survive untouched.
GRID_METER_KNOWN_TOP_KEYS, GRID_METER_KNOWN_MQTT_KEYS = _all_grid_meter_variant_keys()


def grid_meter_port_carries_over(from_type, to_type):
    """Whether a stored ``port`` still means the same thing after a type switch.

    A port belongs to its protocol: an HTTP meter's 80 is not a Modbus port, and
    keeping it would point the new meter at a port nothing answers on. It carries
    over only between variants that declare the same default port.
    """

    source = GRID_METER_VARIANTS.get(from_type) or {}
    target = GRID_METER_VARIANTS.get(to_type) or {}
    default_port = source.get("default_port")
    return default_port is not None and default_port == target.get("default_port")


def grid_meter_types():
    """Every valid grid-meter ``type`` the catalog knows about.

    The single source Admin (setup preview and maintenance) consumes so a new
    variant becomes selectable/validatable everywhere by editing the catalog
    only, never a duplicated Admin-side list.
    """

    return frozenset(GRID_METER_VARIANTS)


def http_grid_meter_types():
    """Grid-meter types reached at a network host (require ``grid_meter.ip``).

    Derived from each variant's declared ``grid_meter.ip`` field, so the set
    stays in lockstep with the catalog. That is every local HTTP meter plus the
    E3/DC over Modbus TCP; it excludes the MQTT meters (D0 MQTT, generic MQTT),
    which reach a broker instead.
    """

    return frozenset(
        grid_type
        for grid_type, variant in GRID_METER_VARIANTS.items()
        if "grid_meter.ip" in variant.get("fields", ())
    )


INVERTER_CONNECTION_VARIANTS = {
    "zendure_local_api": {
        "label": "Zendure Local API",
        "description": "Zendure SolarFlow devices reachable through the local HTTP API.",
        "default_port": 80,
        "required_fields": ("host", "port", "serial"),
        "manual_setup": True,
        "default_manual": True,
    },
}

# User-facing Zendure hardware generations for manual MQTT device setup. The UI
# only ever shows label/description; the internal ``topic_family`` and
# ``base_topic`` stay out of the UI copy. The advanced ``legacy_zendure_json_alt``
# family is deliberately absent — discovery assigns it when it sees leading-slash
# topics, but it is never a manual choice.
ZENDURE_MQTT_GENERATIONS = {
    "solarflow_zensdk": {
        "label": "New SolarFlow / ZenSDK generation",
        "description": (
            "For SolarFlow 800, 800 Pro, 800 Pro 2, 800 Plus, SolarFlow 1600 AC+, "
            "SolarFlow 2400 AC / AC+ / Pro and SolarFlow 3000 / 4000 Mix AC+."
        ),
        "topic_family": FAMILY_ZENSDK_HA_SCALAR,
        "base_topic": "Zendure",
        "product_key": False,
        "default": True,
        # Product-model tokens identifying this generation. "solarflow" is the
        # family brand and also prefixes legacy hub names, so the legacy tokens
        # below must be checked first (see _MODEL_MATCH_ORDER in the Admin
        # draft mapping).
        "model_keywords": ("solarflow",),
    },
    "hub_hyper_legacy": {
        "label": "Older Zendure Hub / Hyper generation",
        "description": (
            "For Hub 1200, Hub 2000, Hyper 2000, AIO 2400, ACE 1500 and "
            "SuperBase V devices."
        ),
        "topic_family": FAMILY_LEGACY_JSON,
        "base_topic": "iot",
        "product_key": True,
        "default": False,
        "model_keywords": ("hub", "hyper", "aio", "ace", "superbase"),
    },
    "zendure_cloud": {
        "label": "Zendure Cloud MQTT",
        "description": "For read-only telemetry from the Zendure online MQTT broker.",
        "topic_family": FAMILY_ZENDURE_CLOUD_SCALAR,
        "base_topic": None,
        "product_key": False,
        "default": False,
        # A connection kind, not a hardware line: never matched by model name.
        "model_keywords": (),
    },
}

# Compact manual Zendure MQTT broker fields for the setup wizard. A broker reads
# telemetry; output control is enabled per device when the topic family has a
# verified write method. The password is a secret and carries no default so it is
# never surfaced or persisted.
ZENDURE_MQTT_BROKER_HELP = (
    "Use this when your Zendure devices publish telemetry to a local or cloud "
    "MQTT broker. EMS reads telemetry here, and can control supported inverters "
    "over MQTT using the same control loop as the local API."
)
ZENDURE_MQTT_BROKER_FIELDS = (
    {
        "key": "name",
        "label": "Broker name",
        "description": "Optional label for this broker profile.",
        "type": "text",
        "required": False,
        "default": "local_mqtt",
    },
    {
        "key": "host",
        "label": "Host / IP address",
        "description": "Hostname or IP of the MQTT broker carrying Zendure telemetry.",
        "type": "text",
        "required": True,
    },
    {
        "key": "port",
        "label": "Port",
        "description": "TCP port of the MQTT broker.",
        "type": "number",
        "required": True,
        "default": 1883,
    },
    {
        "key": "security",
        "label": "Connection security",
        "description": "Choose plain MQTT or MQTT over TLS.",
        "type": "select",
        "required": False,
        "default": "plain",
        "options": ("plain", "tls"),
    },
    {
        "key": "username",
        "label": "Username",
        "description": "Optional broker username.",
        "type": "text",
        "required": False,
    },
    {
        "key": "password",
        "label": "Password",
        "description": "Optional broker password.",
        "type": "password",
        "required": False,
        "risk": "secret",
    },
)

_SECTIONS = [
    _section(
        "system",
        "system",
        "System basics",
        "Basic EMS runtime behavior.",
        "Controls whether EMS is allowed to run, write to hardware, and how often the control loop updates.",
        1,
        [
            _field(
                "system.enabled",
                "EMS control enabled",
                "Turns EMS live control on or off. Disable this when you want EMS installed without actively controlling devices.",
                "boolean",
                            group="safety_gates",
            ),
            _field(
                "system.dry_run",
                "Dry run",
                "Runs the control logic without sending hardware writes. Useful for checking a setup safely.",
                "boolean",
                level="advanced",
                            group="safety_holds",
            ),
            _field(
                "system.simulation_mode",
                "Simulation mode",
                "Uses simulated values instead of real hardware. Useful for development and testing.",
                "boolean",
                level="advanced",
                            group="safety_holds",
            ),
            _field(
                "system.allow_hardware_writes",
                "Allow hardware writes",
                "Allows EMS to send control changes to devices over the local API. Turn this off for read-only validation.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.allow_mqtt_local_control_writes",
                "Allow local MQTT control writes",
                "Allows EMS to send output control to devices via a local MQTT broker. Turn this off for read-only validation.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.allow_mqtt_zendure_control_writes",
                "Allow Zendure cloud MQTT control writes",
                "Allows EMS to send output control via the Zendure cloud MQTT broker. Turn this off for read-only validation.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.allow_marstek_control_writes",
                "Allow Marstek control writes (experimental)",
                "Allows EMS to send a Marstek Venus battery its power over the Marstek Local API. Off by default: the signs and timing are not yet confirmed on a real battery.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.allow_anker_control_writes",
                "Allow Anker control writes (experimental)",
                "Allows EMS to send an Anker SOLIX battery its power over Modbus TCP (third-party control). Off by default: it is not yet confirmed on a real battery, and the battery keeps its last power if EMS stops without handing it back.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.allow_state_reconciliation_writes",
                "Repair device state on startup",
                "Allows EMS to correct known device state values when it starts.",
                "boolean",
                level="advanced",
                            group="safety_gates",
            ),
            _field(
                "system.reconcile_smart_mode",
                "Restore smart mode",
                "Checks and restores the expected device smart mode for live EMS control.",
                "boolean",
                level="advanced",
            ),
            _field(
                "system.timezone",
                "Time zone",
                "The zone schedules, the winter step hour, the full-charge assist, the night logic and the forecast's "
                "days run in, such as Europe/Berlin. Empty: the host's zone, which the Admin console reads under "
                "Docker. Next EMS start.",
                "time_zone",
                level="advanced",
            ),
            _field(
                "system.max_total_power",
                "Maximum system output",
                "Maximum combined output of all controlled inverters. Set it where the inverters at one grid "
                "connection must stay below a limit together, such as 800 VA for a plug-in system; Max total "
                "power on the dashboard stops here.",
                "number",
                unit="W",
                minimum=0,
                risk="control_stability",
                            group="limits",
                installation_value=True,
            ),
            _field(
                "system.loop_interval",
                "Loop interval",
                "Time between two EMS control cycles.",
                "integer",
                unit="s",
                minimum=1,
                maximum=3600,
                risk="control_stability",
            ),
            _field(
                "system.output_control.target_deadband_w",
                "System deadband",
                "Power difference the EMS ignores before changing the total "
                "system target.",
                "integer",
                unit="W",
                minimum=0,
                maximum=500,
                risk="control_stability",
            ),
            _field(
                "system.output_control.ramp_up_w_per_cycle",
                "System ramp up",
                "Maximum increase of the total system target during one control "
                "cycle.",
                "integer",
                unit="W/cycle",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "system.output_control.ramp_down_w_per_cycle",
                "System ramp down",
                "Maximum growth of a charge during one control cycle. A falling "
                "output follows the reading at once, down to zero.",
                "integer",
                unit="W/cycle",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "system.deadband",
                "Device deadband",
                "Minimum target change required before the EMS sends a new value "
                "to this device.",
                "integer",
                unit="W",
                minimum=0,
                maximum=500,
                risk="control_stability",
            ),
            _field(
                "system.output_control.device_ramp_up_w_per_cycle",
                "Device ramp up",
                "Maximum target increase sent to this device during one control "
                "cycle. Used only while the per-device ramp is on.",
                "integer",
                unit="W/cycle",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "system.output_control.device_ramp_down_w_per_cycle",
                "Device ramp down",
                "Maximum target reduction sent to this device during one control "
                "cycle. Used only while the per-device ramp is on.",
                "integer",
                unit="W/cycle",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "system.max_device_power",
                "Fallback device limit",
                "The output limit of a device that has none of its own. A device with its own output limit, "
                "set under Devices, is bounded by that alone.",
                "number",
                level="advanced",
                unit="W",
                minimum=0,
                risk="control_stability",
                            group="limits",
                installation_value=True,
            ),
            _field(
                "system.min_output_limit",
                "Minimum output limit",
                "Lowest output value EMS should request when a device needs to stay active.",
                "integer",
                level="advanced",
                unit="W",
                minimum=0,
                maximum=5000,
                risk="control_stability",
                            group="limits",
            ),
            _field(
                "system.grid_target_discharge_w",
                "Grid target while discharging",
                "The meter reading the battery's discharge settles on: positive watts are import, negative "
                "export. 0 aims for 0 W; 10 W of import is a margin so the battery does not feed the grid.",
                "integer",
                level="advanced",
                unit="W",
                minimum=-GRID_TARGET_MAX_W,
                maximum=GRID_TARGET_MAX_W,
                risk="control_stability",
            ),
            _field(
                "system.grid_target_charge_w",
                "Grid target while charging",
                "The meter reading a surplus charge settles on: positive watts are import, negative export. "
                "0 aims for 0 W; -10 W, 10 W of export, is a margin so the battery does not charge from the grid.",
                "integer",
                level="advanced",
                unit="W",
                minimum=-GRID_TARGET_MAX_W,
                maximum=GRID_TARGET_MAX_W,
                risk="control_stability",
            ),
            _field(
                "system.output_control.load_deadband_w",
                "Load deadband",
                "Ignores small measured load changes before calculating a new target.",
                "integer",
                unit="W",
                minimum=0,
                maximum=500,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.filter_enabled",
                "Filter load signal",
                "Smooths measured grid power before EMS reacts to it. Off by default, so EMS acts on every reading at once; switch it on for a meter whose readings jump.",
                "boolean",
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.filter_method",
                "Filter method",
                "Chooses the smoothing method for grid power measurements. Used only while the load filter is on.",
                "select",
                options=("median_ema",),
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.median_window",
                "Median window",
                "Number of samples used by the median filter. Higher values smooth more but react slower. Used only while the load filter is on.",
                "integer",
                minimum=1,
                maximum=60,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.ema_alpha",
                "EMA strength",
                "Controls how strongly recent measurements affect the smoothed value. Used only while the load filter is on.",
                "number",
                minimum=0,
                maximum=1,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.sign_change_fast_response_enabled",
                "Fast response on direction change",
                "Lets EMS react faster when grid power changes from import to export or back. Used only while the load filter is on.",
                "boolean",
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.sign_change_threshold_w",
                "Direction change threshold",
                "Minimum change needed before fast response is triggered. Used only while the load filter is on.",
                "integer",
                unit="W",
                minimum=0,
                maximum=5000,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.sign_change_filter_reset_factor",
                "Filter reset factor",
                "Controls how much the filter is reset during a fast response event. Used only while the load filter is on.",
                "number",
                minimum=0,
                maximum=10,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.ramp_enabled",
                "Enable output ramp",
                "Limits how quickly the total output target may change.",
                "boolean",
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.device_ramp_enabled",
                "Enable per-device ramp",
                "Limits how quickly each single device target may change. Off by "
                "default: the system ramp already limits the total.",
                "boolean",
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.large_import_bypass_w",
                "Large import bypass",
                "Lets EMS react more aggressively when the home imports a lot of power.",
                "integer",
                unit="W",
                minimum=0,
                maximum=5000,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.large_export_bypass_w",
                "Large export bypass",
                "Lets EMS react more aggressively when the home exports a lot of power.",
                "integer",
                unit="W",
                minimum=0,
                maximum=5000,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.bypass_ramp_multiplier",
                "Bypass ramp multiplier",
                "Multiplies ramp speed during large import or export bypass handling.",
                "number",
                minimum=0,
                maximum=10,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.telemetry_max_age_seconds",
                "Telemetry max age",
                "Maximum age of device telemetry before EMS treats it as stale. Readings inside this window are also what the energy statistics count as measured.",
                "number",
                unit="s",
                minimum=0,
                maximum=600,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.stale_telemetry_ramp_factor",
                "Stale telemetry ramp factor",
                "Reduces ramp speed when telemetry is stale.",
                "number",
                minimum=0,
                maximum=1,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.write_dead_time_seconds",
                "Dead time after a write",
                "For a device slower than the next grid reading: a reading that reaches the EMS this soon after a power write is not regulated on. 0 holds none; every reading is corrected for the targets sent after it arrived.",
                "number",
                unit="s",
                minimum=0,
                maximum=10,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.output_control.direction_change_dead_time_seconds",
                "Dead time after a direction change",
                "A device sent into or out of an AC charge takes seconds before the power moves. Until a grid reading arrives after the device reports the power of its new direction, at most this long, new readings are not regulated on. 0 holds none.",
                "number",
                unit="s",
                minimum=0,
                maximum=10,
                **_OUTPUT_CONTROL,
            ),
            _field(
                "system.redistribute_clamped_power",
                "Redistribute limited power",
                "Moves unused output capacity from limited devices to devices that can still provide power.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "system.pv_kwp_weighting",
                "Weight by PV size",
                "Uses configured PV size to influence how output is shared between devices.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "system.pv_charge_balance_enabled",
                "Balance PV charging",
                "Helps keep battery-backed devices closer together while charging from PV.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "system.pv_charge_balance_deadband_percent",
                "Charge balance deadband",
                "Difference that must be exceeded before PV charge balancing reacts.",
                "number",
                level="expert",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "system.pv_charge_balance_full_bias_percent",
                "Full battery bias",
                "Bias used when one battery is much closer to full than another.",
                "number",
                level="expert",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "system.pv_charge_balance_strength",
                "Charge balance strength",
                "How strongly EMS shifts charging behavior to balance devices.",
                "number",
                level="expert",
                minimum=0,
                maximum=1,
                risk="control_stability",
            ),
            _field(
                "system.battery_kwh_weighting",
                "Weight by battery size",
                "Uses configured battery size to influence how output is shared between devices.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "system.soc_reconcile_interval",
                "SoC reconcile interval",
                "How often EMS refreshes and reconciles battery SoC-related state.",
                "integer",
                level="expert",
                minimum=1,
                maximum=3600,
                risk="control_stability",
            ),
        ],
        collapsible=False,
        setup_group="advanced",
        kind="system",
        groups=[
            _group(
                "safety_gates",
                "system",
                "What EMS may change",
                "Turned on, each of these lets EMS act. Turned off, it cannot.",
                "Every write to hardware passes these gates. Turning one on lets EMS "
                "change device output; turning one off makes that transport read-only.",
                1,
                level="normal",
                risk="control_stability",
            ),
            _group(
                "safety_holds",
                "system",
                "Hold EMS back",
                "The opposite direction: turned on, each of these stops EMS from "
                "writing, whatever the switches above allow.",
                "Dry run and simulation mode suppress every hardware write without "
                "changing the gates, so a setup can be checked before it acts.",
                2,
                level="normal",
                risk="control_stability",
            ),
            _group(
                "limits",
                "system",
                "Output limits",
                "The physical envelope EMS must stay inside.",
                "Upper and lower bounds for what EMS may request from the inverters.",
                3,
                level="normal",
                risk="control_stability",
            ),
            _group(
                "output_control",
                "system.output_control",
                "Expert control tuning",
                "Fine tuning for smoothing, ramps, and fast response.",
                "Changes how quickly and smoothly EMS reacts. Wrong values can make control unstable.",
                4,
                level="expert",
                risk="control_stability",
            )
        ],
    ),
    _section(
        "grid_meter",
        "grid_meter",
        "Grid meter",
        "Meter used as the home power signal.",
        "Tells EMS where to read the current grid import or export value.",
        2,
        [
            _field(
                "grid_meter.type",
                "Meter type",
                "Selects the device or integration that provides the home grid power value.",
                "select",
                options=(
                    "shelly",
                    "shelly_3em_gen1",
                    "ecotracker",
                    "homewizard_p1",
                    "powerfox_poweropti",
                    "dsmr_p1_tcp",
                    "zendure_smartmeter_3ct_http",
                    "zendure_smartmeter_d0_http",
                    "tasmota_http",
                    "e3dc_modbus",
                    "sunspec_modbus",
                    "huawei_sun2000_modbus",
                    "sungrow_sh_modbus",
                    "carlo_gavazzi_em24_modbus",
                    "victron_gx_modbus",
                    "smart_me_modbus",
                    "iammeter_wem3080t_modbus",
                    "wibeee_modbus",
                    "tibber_pulse_bridge",
                    "zendure_smartmeter_d0",
                    "mqtt",
                ),
                accepted=GRID_METER_VARIANTS,
                required=True,
                installation_value=True,
            ),
            _field(
                "grid_meter.ip",
                "Meter IP address",
                "IP address of the grid meter in your local network, if the selected meter type needs one.",
                "text",
                installation_value=True,
                example_default=True,
            ),
            _field(
                "grid_meter.channels",
                "Shelly channels",
                "Optional Shelly clamp or phase selection. Leave empty to use the meter total.",
                "string_list",
                level="advanced",
            ),
            _field(
                "grid_meter.url",
                "Meter URL",
                "Full Tasmota HTTP endpoint. Use this when the default endpoint from the IP is not enough.",
                "url",
                level="advanced",
            ),
            _field(
                "grid_meter.power_path",
                "Power value path",
                "Dot-separated JSON path to the current power value. A path that starts "
                "with / is a JSON Pointer, for keys with dots such as 1.7.0.",
                "text",
            ),
            _field(
                "grid_meter.export_path",
                "Export value path",
                "Optional JSON path to a separate export power, subtracted from the power "
                "value, for a reader that reports import and export apart.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.unit_id",
                "Modbus unit ID",
                "Modbus device ID that serves the meter. E3/DC: the device set under Modbus "
                "TCP (\"Gerät\"), usually 1. SunSpec: the meter's unit ID; a Fronius inverter "
                "serves its primary meter at 200.",
                "integer",
                level="advanced",
                minimum=CONNECTION_RULES["modbus_unit_id"]["min"],
                maximum=CONNECTION_RULES["modbus_unit_id"]["max"],
            ),
            _field(
                "grid_meter.serial",
                "Meter serial number",
                "The serial number pairing stored. The EMS reads only the meter whose "
                "certificate names this serial.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.token",
                "Access token",
                "HomeWizard P1 Meter: the token the meter handed out when it was paired. "
                "powerfox poweropti: the API key, which is the device ID on its label. "
                "It is stored in the settings file and never shown.",
                "password",
                risk="secret",
            ),
            _field(
                "grid_meter.pairing_name",
                "Pairing name",
                "The name this installation paired under, kept for pairing again. Every "
                "installation has a name of its own, so several can pair the same meter "
                "without revoking each other's token.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.node_id",
                "Pulse node",
                "Which reading head on the Tibber bridge to read. Usually 1; the "
                "bridge's Pulse page lists the node numbers.",
                "integer",
                level="advanced",
                minimum=CONNECTION_RULES["pulse_node_id"]["min"],
                maximum=CONNECTION_RULES["pulse_node_id"]["max"],
            ),
            _field(
                "grid_meter.credentials_ref",
                "Bridge password",
                "The Tibber bridge password saved in the Admin Console's network "
                "search sources. The config names it only; the password stays in "
                "the encrypted secret store.",
                "text",
            ),
            _field(
                "grid_meter.mqtt.host",
                "MQTT broker",
                "MQTT broker host.",
                "text",
            ),
            _field(
                "grid_meter.mqtt.port",
                "MQTT port",
                "MQTT broker port.",
                "integer",
                minimum=CONNECTION_RULES["port"]["min"],
                maximum=CONNECTION_RULES["port"]["max"],
            ),
            _field(
                "grid_meter.mqtt.username",
                "MQTT username",
                "Optional MQTT username.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.mqtt.password",
                "MQTT password",
                "Optional MQTT password.",
                "password",
                level="advanced",
                risk="secret",
            ),
            _field(
                "grid_meter.mqtt.topic",
                "MQTT topic",
                "MQTT topic that contains the current grid power.",
                "text",
            ),
            _field(
                "grid_meter.mqtt.payload_format",
                "MQTT payload format",
                "Choose whether the topic payload is a plain number or JSON.",
                "select",
                level="advanced",
                options=("number", "json"),
            ),
            _field(
                "grid_meter.mqtt.value_path",
                "MQTT value path",
                "Dot-separated JSON path to the power value. Required for JSON payloads. "
                "A path that starts with / is a JSON Pointer, for keys with dots such as "
                "1.7.0.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.mqtt.export_value_path",
                "MQTT export value path",
                "Optional dot-separated JSON path to a separate export power in the same "
                "payload, subtracted from the power value. Zigbee2MQTT with a ZLinky_TIC: "
                "injected_v_a.",
                "text",
                level="advanced",
            ),
            _field(
                "grid_meter.mqtt.value_scale",
                "MQTT value scale",
                "Factor the values are multiplied by to get watts: 1 for W, 1000 for kW, "
                "-1 for a meter that counts export as positive.",
                "number",
                level="advanced",
            ),
            _field(
                "grid_meter.mqtt.max_age_seconds",
                "MQTT maximum age",
                "Maximum age of the last MQTT value before EMS treats it as stale.",
                "number",
                level="advanced",
                unit="seconds",
            ),
            _field(
                "grid_meter.link",
                "Web page",
                "The grid meter's own web page, which the dashboard opens from the grid meter for everyone who sees it. "
                "Only http:// and https:// addresses; empty for none.",
                "web_address",
                level="advanced",
                connection=True,
            ),
        ],
        collapsible=False,
        setup_group="hardware",
        kind="hardware",
    ),
    _section(
        "devices",
        "devices",
        "Devices",
        "Zendure devices controlled by EMS.",
        "Add one entry for each inverter or battery-backed device EMS should control.",
        3,
        [
            _field(
                "devices[].name",
                "Device name",
                "Friendly name shown in logs, dashboard, and Admin pages.",
                "text",
                required=True,
                installation_value=True,
                example_default=True,
            ),
            _field(
                "devices[].ip",
                "Device IP address",
                "Local IP address used to reach the device.",
                "text",
                required=True,
                installation_value=True,
                example_default=True,
            ),
            _field(
                "devices[].sn",
                "Serial number",
                "Device serial number used by the Zendure API.",
                "text",
                required=True,
                installation_value=True,
                example_default=True,
            ),
            _field(
                "devices[].smart_mode",
                "Smart mode",
                "Runtime mode used for live EMS control. Most users should keep the existing value.",
                "number",
                level="advanced",
                options=(0, 1),
                risk="control_stability",
            ),
            _field(
                "devices[].max_power",
                "Device output limit",
                "Maximum output this inverter may provide. Max power on the dashboard stops here; "
                "without a value of its own, the fallback device limit applies.",
                "number",
                unit="W",
                minimum=0,
                risk="control_stability",
                installation_value=True,
            ),
            _field(
                "devices[].pv_kwp",
                "PV size",
                "Approximate PV power connected to this device. Used for power sharing between devices; "
                "0 marks a battery without PV of its own, which takes the winter noon step.",
                "number",
                level="advanced",
                unit="kWp",
                minimum=0,
                risk="control_stability",
                installation_value=True,
            ),
            _field(
                "devices[].unused_pv_inputs",
                "Empty PV inputs",
                "PV inputs with no module, by number from 1 to 4. The dashboard does not show them and the history "
                "does not record them; the PV total and the control stay as the device reports.",
                "integer_list",
                level="advanced",
                minimum=1,
                maximum=4,
                risk="restart_required",
            ),
            _field(
                "devices[].winter_policy",
                "Winter policy",
                "Winter plan for this device; auto uses the policy for its device type.",
                "select",
                level="advanced",
                options=device_policy_options(),
                risk="control_stability",
            ),
            _field(
                "devices[].pv_priority_factor",
                "PV priority",
                "Gives this device more or less priority during PV-based balancing.",
                "number",
                level="advanced",
                minimum=0.01,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "devices[].battery_kwh",
                "Battery size",
                "Battery capacity connected to this device. Used for SoC-aware power sharing.",
                "number",
                level="advanced",
                unit="kWh",
                minimum=0,
                risk="control_stability",
                installation_value=True,
            ),
            _field(
                "devices[].ac_discharge_enabled",
                "AC discharge",
                "Lets EMS command this device to supply the house. Turn it off to keep a device charged and idle.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "devices[].ac_charge_enabled",
                "AC charging",
                "Lets EMS charge this device from surplus. Needs the AC charging feature on, and a model the hardware catalogue lists as AC chargeable.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "devices[].max_charge_power_w",
                "AC charge limit",
                "Highest AC charging power for this device. Leave at 0 to use the limit the device reports for itself, or its model's rated charge power when it reports none; a value above that limit is capped to it.",
                "number",
                level="advanced",
                unit="W",
                minimum=0,
                risk="control_stability",
            ),
            _field(
                "devices[].min_soc",
                "Minimum SoC",
                "Lowest battery level EMS should normally allow for this device.",
                "number",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "devices[].max_soc",
                "Maximum SoC",
                "Highest battery level EMS should normally use for this device.",
                "number",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "devices[].link",
                "Web page",
                "The device's own web page, which the dashboard opens from the device for everyone who sees it, "
                "for example its inverter's or its battery's page in your network. Only http:// and https:// "
                "addresses; empty for none.",
                "web_address",
                level="advanced",
                connection=True,
            ),
            _field(
                "devices[].link_scope",
                "Web page belongs to",
                "Whether the web page belongs to the inverter and the battery, to the inverter only or to the "
                "battery only: the dashboard opens it from there.",
                "select",
                level="advanced",
                options=DEVICE_LINK_SCOPES,
            ),
            _field(
                "devices[].battery_link",
                "Battery web page",
                "A web page of the battery's own, for example its battery management's, which the dashboard opens "
                "from the battery instead. Only http:// and https:// addresses; empty for none.",
                "web_address",
                level="advanced",
                connection=True,
            ),
        ],
        collapsible=False,
        setup_group="hardware",
        kind="hardware",
    ),
    _section(
        "winter",
        "winter",
        "Winter mode",
        "Keeps more battery reserve in winter.",
        "Raises the minimum battery reserve during selected winter months.",
        4,
        [
            _field(
                "winter.enabled",
                "Winter mode",
                "Keeps more battery reserve during winter months.",
                "boolean",
            ),
            _field(
                "winter.months",
                "Winter months",
                "Months where the higher winter reserve should be active.",
                "month_list",
            ),
            _field(
                "winter.summer_min_soc",
                "Summer minimum SoC",
                "Battery reserve used outside the configured winter months.",
                "integer",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "winter.winter_min_soc",
                "Winter minimum SoC",
                "Battery reserve used during the configured winter months.",
                "integer",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "winter.ramp_step_percent",
                "Reserve change step",
                f"Points minSoc rises per daily winter step, at most {MAX_RAISE_ABOVE_SOC}.",
                "integer",
                level="advanced",
                unit="%",
                minimum=1,
                maximum=MAX_RAISE_ABOVE_SOC,
                risk="control_stability",
            ),
            _field(
                "winter.adjust_hour",
                "Step hour",
                "Local hour in which a timed winter step (noon_step policy) is due.",
                "integer",
                level="advanced",
                unit="h",
                minimum=0,
                maximum=23,
            ),
            _field(
                "winter.policies.pv_battery",
                "Policy: PV with battery",
                "Winter plan for devices with PV and a battery.",
                "select",
                level="advanced",
                options=policy_names_for(PV_BATTERY),
                risk="control_stability",
            ),
            _field(
                "winter.policies.battery_only",
                "Policy: battery only",
                "Winter plan for battery devices without PV of their own (pv_kwp 0).",
                "select",
                level="advanced",
                options=policy_names_for(BATTERY_ONLY),
                risk="control_stability",
            ),
        ],
        enabled_path="winter.enabled",
    ),
    _section(
        "battery_full_charge_assist",
        "battery_full_charge_assist",
        "Battery full-charge assist",
        "Helps batteries reach 100% periodically.",
        "Temporarily raises the device charge target so batteries can complete a full charge from time to time.",
        5,
        [
            _field(
                "battery_full_charge_assist.enabled",
                "Full-charge assist",
                "Helps batteries reach a full charge periodically.",
                "boolean",
            ),
            _field(
                "battery_full_charge_assist.interval_days",
                "Full-charge interval",
                "How often EMS should try to let a battery reach full charge.",
                "integer",
                unit="days",
                minimum=1,
                maximum=90,
            ),
            _field(
                "battery_full_charge_assist.assist_window_days",
                "Assist window",
                "How many days before the target date EMS may start helping the battery reach full charge.",
                "integer",
                level="advanced",
                unit="days",
                minimum=0,
                maximum=30,
            ),
            _field(
                "battery_full_charge_assist.assist_start_soc",
                "Start assist at SoC",
                "Battery level from which EMS may start the full-charge assist behavior.",
                "integer",
                level="advanced",
                unit="%",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "battery_full_charge_assist.force_time",
                "AC charge time",
                "On the assist day the battery charges from its own PV until this time; from then on EMS may charge it from the grid if it is not full yet.",
                "time",
                level="advanced",
                risk="control_stability",
            ),
            _field(
                "battery_full_charge_assist.ac_charge_power",
                "AC charge power",
                "AC charging power used during full-charge assist when supported.",
                "integer",
                level="advanced",
                unit="W",
                minimum=0,
                maximum=2400,
                risk="control_stability",
            ),
            _field(
                "battery_full_charge_assist.enable_ac_charge_mode",
                "Use AC charge mode",
                "Allows EMS to charge the battery from the grid from the AC charge time on, when supported. Without it the assist charges from the device's own PV until the battery is full.",
                "boolean",
                level="advanced",
                risk="control_stability",
            ),
        ],
        enabled_path="battery_full_charge_assist.enabled",
    ),
    _section(
        "battery_care",
        "battery_care",
        "Battery care",
        "Discharges a battery gently close to its minSoc.",
        "Full power just above minSoc makes the cell voltage sag until the device "
        "re-enters its floor and draws from the grid. The battery adds a small margin "
        "to its PV, nothing without PV, and further up a share that grows until the "
        "full point.",
        7,
        [
            _field(
                "battery_care.enabled",
                "Battery care",
                "Discharges a battery gently close to its minSoc.",
                "boolean",
                risk="control_stability",
            ),
            _field(
                "battery_care.summer_full_points",
                "Full power from (summer)",
                "Outside winter mode, from this many points above its minSoc a battery "
                "discharges at full power. 0 switches battery care off then.",
                "integer",
                unit="%",
                minimum=0,
                maximum=BATTERY_CARE_MAX_POINTS,
                risk="control_stability",
            ),
            _field(
                "battery_care.winter_full_points",
                "Full power from (winter)",
                "While winter mode is in effect, from this many points above its minSoc a "
                "battery discharges at full power. 0 switches battery care off then.",
                "integer",
                unit="%",
                minimum=0,
                maximum=BATTERY_CARE_MAX_POINTS,
                risk="control_stability",
            ),
            _field(
                "battery_care.pv_only_points",
                "PV only up to",
                "Up to this many points above its minSoc a battery adds only the PV "
                "margin to its PV, and nothing without PV.",
                "integer",
                unit="%",
                minimum=0,
                maximum=BATTERY_CARE_MAX_POINTS,
                risk="control_stability",
            ),
            _field(
                "battery_care.min_discharge_w",
                "Minimum discharge",
                "One point above PV only a battery may discharge this many watts; from "
                "there its share grows with the square of the distance until full power. "
                "0 leaves that point its PV and margin.",
                "integer",
                unit="W",
                minimum=0,
                maximum=BATTERY_CARE_MAX_WATTS,
                risk="control_stability",
            ),
            _field(
                "battery_care.pv_margin_percent",
                "Above PV",
                "Close to its minSoc a battery may add this share of its PV on top of "
                "it, so the pack does not flip between charging and discharging. 0 % "
                "and 0 W pass the PV through exactly.",
                "integer",
                unit="%",
                minimum=0,
                maximum=BATTERY_CARE_MAX_PERCENT,
                risk="control_stability",
            ),
            _field(
                "battery_care.pv_margin_min_w",
                "Above PV, at least",
                "The least that margin is while there is PV, never more than the PV "
                "itself.",
                "integer",
                unit="W",
                minimum=0,
                maximum=BATTERY_CARE_MAX_WATTS,
                risk="control_stability",
            ),
        ],
        enabled_path="battery_care.enabled",
    ),
    _section(
        "ac_charge_control",
        "ac_charge_control",
        "AC charging",
        "Charges batteries from AC when the house exports surplus.",
        "When the house exports more than the start threshold, EMS charges the devices that allow it instead of letting the surplus leave. On by default; it acts only while the installation exports surplus.",
        8,
        [
            _field(
                "ac_charge_control.enabled",
                "AC charging",
                "Charges battery devices from AC when the house exports surplus power.",
                "boolean",
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.charge_start_w",
                "Start above",
                "Surplus needed before charging starts.",
                "integer",
                unit="W",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.charge_hysteresis_w",
                "Hysteresis",
                "How far below the start threshold charging continues. Charging stops at start minus this value, so the two never sit on the same point.",
                "integer",
                unit="W",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.entry_confirm_cycles",
                "Confirmation cycles",
                "Control loops that must show surplus before charging starts, counted within the confirmation window.",
                "integer",
                level="advanced",
                minimum=1,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.entry_window_cycles",
                "Confirmation window",
                "How many recent control loops the confirmation counts within. A wider window tolerates brief dips in the surplus without restarting the count.",
                "integer",
                level="advanced",
                minimum=1,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.exit_confirm_cycles",
                "Exit confirmation cycles",
                "Readings without surplus that end a charge, counted since it began within the confirmation window. Until then the device stays in charge mode with the smallest charge, so a short load spike moves no relay. 1 ends a charge at once.",
                "integer",
                level="advanced",
                minimum=1,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.exit_import_w",
                "Import that ends a charge at once",
                "A grid import of at least this much ends a charge without waiting for the exit confirmation, so a large load is never fed from the grid for the count. 0 waits for the count in every case.",
                "integer",
                level="advanced",
                unit="W",
                minimum=0,
                maximum=5000,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.min_device_charge_w",
                "Smallest charge per device",
                "The smallest charge worth putting a device into charge mode for. A smaller share goes to another device, so a small surplus charges one device rather than switching several for a trickle.",
                "integer",
                level="advanced",
                unit="W",
                minimum=1,
                maximum=1000,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.hold_charge_w",
                "Hold charge",
                "The smallest charge a device already charging keeps: while the exit is confirmed, and while its share falls below the minimum above. From 25 W a device returns to a full charge in about 4 s, from 0 W in about 13 s.",
                "integer",
                level="advanced",
                unit="W",
                minimum=1,
                maximum=500,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.max_charge_entries_per_hour",
                "Switches per hour",
                "Safety limit on how often a device may enter charging. Reaching it means the thresholds do not fit the installation.",
                "integer",
                level="advanced",
                minimum=1,
                maximum=120,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.max_total_charge_power_w",
                "Total charge limit",
                "Highest combined AC charging power across all devices; 0 sets none beyond the devices' own. This is the installation's limit, not the devices': a charge is drawn through the house fuse that protects it, unlike feed-in.",
                "number",
                unit="W",
                minimum=0,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.surplus_export_devices",
                "Devices passing PV",
                "How many devices that cannot store their PV (full or no battery) may pass all of it out at once (the app's export switch) while another can charge it from AC. Refused elsewhere; models without PV are not switched. 0: EMS stops setting it.",
                "integer",
                minimum=0,
                maximum=4,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.surplus_export_min_headroom_percent",
                "Room before passing",
                "How much room the charging device needs before a device that cannot store its PV starts passing it; once passing, any room keeps it going.",
                "integer",
                unit="%",
                level="advanced",
                minimum=0,
                maximum=100,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.surplus_export_limit_w",
                "Export limit while passing",
                "Refuses the export again when the meter shows more feed-in than this while a full device passes its PV, for longer than the time below; 0 sets no limit.",
                "number",
                unit="W",
                level="advanced",
                minimum=0,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.surplus_export_limit_seconds",
                "Export limit time",
                "How long the feed-in must stay above the export limit before the export is refused.",
                "number",
                unit="s",
                level="advanced",
                minimum=0,
                risk="control_stability",
            ),
            _field(
                "ac_charge_control.surplus_export_hold_minutes",
                "Export limit hold",
                "How long the export stays refused after the export limit was reached, or when no charge followed it.",
                "integer",
                unit="min",
                level="advanced",
                minimum=0,
                maximum=1440,
                risk="control_stability",
            ),
        ],
        enabled_path="ac_charge_control.enabled",
    ),
    _section(
        "energy_savings",
        "energy_savings",
        "Energy savings",
        "Estimates daily savings from measured output.",
        "Uses measured inverter output and your electricity price to estimate savings.",
        6,
        [
            _field(
                "energy_savings.enabled",
                "Energy savings",
                "Enables local savings statistics.",
                "boolean",
            ),
            _field(
                "energy_savings.price_per_kwh",
                "Electricity price",
                "Your electricity price per kWh, used to estimate savings.",
                "number",
                unit="currency/kWh",
                minimum=0,
                installation_value=True,
            ),
            _field(
                "energy_savings.currency",
                "Currency",
                "Currency shown for estimated savings.",
                "text",
                installation_value=True,
            ),
            _field(
                "energy_savings.max_sample_delta_seconds",
                "Max sample gap",
                "Maximum time gap between samples that still counts as continuous measurement.",
                "number",
                level="advanced",
                unit="s",
                minimum=0,
            ),
            _field(
                "energy_savings.timezone",
                "Time zone",
                "Time zone used for daily savings boundaries and reports.",
                "text",
                level="advanced",
                installation_value=True,
            ),
        ],
        enabled_path="energy_savings.enabled",
    ),
    _section(
        "forecast",
        "forecast",
        "Forecast",
        "PV, consumption and battery forecast from the installation's own history and the weather.",
        "Learns from InfluxDB what each PV input makes for sun and sky, adds the Open-Meteo forecast and "
        "never changes the control. Sends only the place, rounded to about 2 km, and what is typed into "
        "the place search. Free for non-commercial use.",
        9,
        [
            _field(
                "forecast.enabled",
                "Forecast",
                "Learns from the history and fetches the weather to forecast PV, consumption and battery.",
                "boolean",
            ),
            _field(
                "forecast.latitude",
                "Latitude",
                "The installation's latitude in degrees, north positive. Sent rounded to 0.02 degrees.",
                "number",
                minimum=-90,
                maximum=90,
                installation_value=True,
            ),
            _field(
                "forecast.longitude",
                "Longitude",
                "The installation's longitude in degrees, east positive. Sent rounded to 0.02 degrees.",
                "number",
                minimum=-180,
                maximum=180,
                installation_value=True,
            ),
            _field(
                "forecast.place_name",
                "Place name",
                "The place picked in the search, shown beside its coordinates. Kept here, never sent; editing a coordinate by hand clears it.",
                "text",
                level="expert",
                installation_value=True,
            ),
            _field(
                "forecast.history_days",
                "History to learn from",
                "How many days back the forecast learns from.",
                "integer",
                level="advanced",
                unit="days",
                minimum=30,
                maximum=3650,
            ),
            _field(
                "forecast.level_full_probability",
                "Level 2 from",
                "The chance of a full battery from which the day counts as good (level 2).",
                "number",
                level="advanced",
                minimum=0.05,
                maximum=1,
                group="levels",
            ),
            _field(
                "forecast.level_unlikely_probability",
                "Level 0 below",
                "The chance of a full battery below which the day counts as poor (level 0).",
                "number",
                level="advanced",
                minimum=0,
                maximum=0.95,
                group="levels",
            ),
            _field(
                "forecast.level_surplus_kwh",
                "Level 3 surplus",
                "The surplus after a full battery from which the day counts as excellent (level 3).",
                "number",
                level="advanced",
                unit="kWh",
                minimum=0,
                maximum=50,
                group="levels",
            ),
            _field(
                "forecast.surplus_window_w",
                "Surplus window from",
                "The PV beyond the consumption from which a time counts into the surplus window.",
                "integer",
                level="advanced",
                unit="W",
                minimum=50,
                maximum=5000,
                group="levels",
            ),
            _field(
                "forecast.publish.enabled",
                "Publish over MQTT",
                "Publishes the forecast's values, retained, under ems-forecast/ for home automation.",
                "boolean",
                scope="maintenance",
                group="publish",
            ),
            _field(
                "forecast.publish.broker",
                "Broker",
                "The broker to publish to, chosen from the brokers the EMS knows: the built-in broker or one "
                "set up for Zendure MQTT. A Zendure cloud broker is not offered.",
                "text",
                scope="maintenance",
                group="publish",
                connection=True,
            ),
            _field(
                "forecast.publish.interval_seconds",
                "Publish interval",
                "How often the values are sent again when nothing changed.",
                "integer",
                scope="maintenance",
                level="advanced",
                unit="s",
                minimum=30,
                maximum=3600,
                group="publish",
            ),
            _field(
                "forecast.nominatim_enabled",
                "Postal codes at Nominatim",
                "The place search looks a postal code up at a Nominatim server, OpenStreetMap's unless "
                "another is set; off, a postal code goes to Open-Meteo like a name.",
                "boolean",
                level="expert",
                scope="maintenance",
            ),
            _field(
                "forecast.nominatim_url",
                "Postal code search",
                "The Nominatim server the place search asks for a postal code; empty uses "
                "OpenStreetMap's.",
                "web_address",
                level="expert",
                scope="maintenance",
                connection=True,
            ),
            _field(
                "forecast.apikey",
                "Commercial API key",
                "Only for commercial use: an Open-Meteo API key switches to its customer service.",
                "password",
                level="expert",
                risk="secret",
                connection=True,
            ),
        ],
        enabled_path="forecast.enabled",
        groups=[
            _group(
                "levels",
                "forecast",
                "Day levels",
                "When a day counts as poor, good or excellent.",
                "The level 0 to 3 and the surplus window the dashboard shows and MQTT publishes.",
                1,
                level="advanced",
                risk="none",
            ),
            _group(
                "publish",
                "forecast.publish",
                "Publishing",
                "Sends the forecast to an MQTT broker.",
                "Values are published retained and expire when the EMS stops sending them.",
                2,
                level="normal",
                risk="none",
            ),
        ],
    ),
    _section(
        "zendure_mqtt",
        "zendure_mqtt",
        "Zendure MQTT telemetry",
        "Zendure MQTT telemetry runtime (always on).",
        "Subscribes to Zendure telemetry from a local or cloud MQTT broker. Always on once its host is configured (cloud needs stored Zendure credentials). Supported inverters can also be controlled over MQTT (capability-based).",
        5,
        [
            _field(
                "zendure_mqtt.host",
                "Broker host",
                "Hostname or IP of the MQTT broker carrying Zendure telemetry.",
                "text",
                connection=True,
            ),
            _field(
                "zendure_mqtt.port",
                "Broker port",
                "TCP port of the MQTT broker.",
                "integer",
                minimum=CONNECTION_RULES["port"]["min"],
                maximum=CONNECTION_RULES["port"]["max"],
                connection=True,
            ),
            _field(
                "zendure_mqtt.tls",
                "Use TLS",
                "Connect to the broker over TLS.",
                "boolean",
                level="advanced",
            ),
            _field(
                "zendure_mqtt.tls_insecure",
                "Skip TLS verification",
                "Disable broker certificate verification (use only on trusted networks).",
                "boolean",
                level="advanced",
            ),
            _field(
                "zendure_mqtt.username",
                "Broker username",
                "Username for the MQTT broker, if required.",
                "text",
                level="advanced",
                risk="secret",
                connection=True,
            ),
            _field(
                "zendure_mqtt.password",
                "Broker password",
                "Password for the MQTT broker, if required.",
                "password",
                level="advanced",
                risk="secret",
            ),
            _field(
                "zendure_mqtt.app_key",
                "Cloud app key",
                "Optional Zendure cloud app key used to derive the cloud subscription prefix.",
                "password",
                level="advanced",
                risk="secret",
            ),
            _field(
                "zendure_mqtt.connect_timeout_seconds",
                "Connect timeout",
                "Broker connection timeout.",
                "number",
                level="advanced",
                unit="s",
                minimum=1,
            ),
            _field(
                "zendure_mqtt.keepalive_seconds",
                "Keepalive interval",
                "MQTT keepalive interval.",
                "number",
                level="advanced",
                unit="s",
                minimum=2,
            ),
        ],
        scope="maintenance",
    ),
    _section(
        "dashboard",
        "dashboard",
        "Dashboard",
        "Local web dashboard.",
        "Provides the local EMS dashboard with live values, history, and optional write controls.",
        7,
        [
            _field(
                "dashboard.enabled",
                "Dashboard enabled",
                "Starts the local EMS dashboard.",
                "boolean",
            ),
            _field(
                "dashboard.host",
                "Dashboard host",
                "Network address the dashboard listens on. Most Docker setups should keep 0.0.0.0.",
                "text",
                level="advanced",
                connection=True,
            ),
            _field(
                "dashboard.port",
                "Dashboard port",
                "Port used to open the dashboard in a browser.",
                "integer",
                minimum=CONNECTION_RULES["port"]["min"],
                maximum=CONNECTION_RULES["port"]["max"],
                connection=True,
            ),
            _field(
                "dashboard.history_hours",
                "Local history window",
                "Number of hours kept in local dashboard history.",
                "number",
                level="advanced",
                unit="h",
                minimum=0,
                risk="storage",
            ),
            _field(
                "dashboard.write_interval_seconds",
                "History write interval",
                "How often dashboard history is written locally.",
                "number",
                level="expert",
                unit="s",
                minimum=0,
                risk="storage",
            ),
            _field(
                "dashboard.auth_file",
                "Dashboard auth file",
                "File used to store local dashboard login data.",
                "text",
                level="expert",
            ),
            _field(
                "dashboard.ssl_enabled",
                "Enable HTTPS",
                "Enables HTTPS for the local dashboard. Usually not needed behind a trusted reverse proxy.",
                "boolean",
                level="advanced",
            ),
            _field(
                "dashboard.ssl_cert_file",
                "HTTPS certificate file",
                "Certificate file used when HTTPS is enabled.",
                "text",
                level="expert",
            ),
            _field(
                "dashboard.ssl_key_file",
                "HTTPS key file",
                "Private key file used when HTTPS is enabled.",
                "text",
                level="expert",
            ),
            _field(
                "dashboard.ssl_auto_generate",
                "Auto-generate HTTPS certificate",
                "Creates a local self-signed certificate if HTTPS is enabled and no certificate exists.",
                "boolean",
                level="advanced",
            ),
            _field(
                "dashboard.session_idle_timeout_seconds",
                "Idle session timeout",
                "Logs users out after this many seconds without activity.",
                "number",
                level="advanced",
                unit="s",
                minimum=0,
            ),
            _field(
                "dashboard.session_absolute_max_seconds",
                "Maximum session length",
                "Logs users out after this maximum total session time.",
                "number",
                level="advanced",
                unit="s",
                minimum=0,
            ),
            _field(
                "dashboard.animation_mode",
                "Animation mode",
                "Controls dashboard animation intensity. Use reduced or off on slower devices.",
                "select",
                options=("normal", "reduced", "off"),
            ),
            _field(
                "dashboard.remember_open_sections",
                "Remember open sections",
                "Each browser keeps the sections of the device cards it opened, such as More values or Diagnosis, open on its next visit. Off: every visit starts with them folded.",
                "boolean",
            ),
            _field(
                "dashboard.flow_links.solar",
                "Link behind solar",
                "Web address the solar node in the Overview's energy flow opens, for example your OpenDTU or PV inverter. Only http:// and https:// addresses; empty for none.",
                "text",
                connection=True,
            ),
            _field(
                "dashboard.flow_links.battery",
                "Link behind battery",
                "Web address the battery node in the Overview's energy flow opens, for example a battery's own web page. Only http:// and https:// addresses; empty for none.",
                "text",
                connection=True,
            ),
            _field(
                "dashboard.flow_links.grid",
                "Link behind grid",
                "Web address the grid node in the Overview's energy flow opens, for example your grid meter. Only http:// and https:// addresses; empty for none.",
                "text",
                connection=True,
            ),
            _field(
                "dashboard.flow_links.home",
                "Link behind home use",
                "Web address the home node in the Overview's energy flow opens, for example your home automation. Only http:// and https:// addresses; empty for none.",
                "text",
                connection=True,
            ),
        ],
        enabled_path="dashboard.enabled",
    ),
    _section(
        "influxdb",
        "influxdb",
        "Analytics / InfluxDB",
        "Long-term analytics storage.",
        "Stores detailed long-term history for analytics charts. Local SQLite history still works when this is disabled.",
        8,
        [
            _field(
                "influxdb.enabled",
                "Analytics enabled",
                "Enables long-term analytics storage with InfluxDB.",
                "boolean",
            ),
            _field(
                "influxdb.mode",
                "InfluxDB mode",
                "Choose bundled InfluxDB for Docker, or external for your own InfluxDB server.",
                "select",
                options=("bundled", "external"),
            ),
            _field(
                "influxdb.auto_init",
                "Auto-initialize bundled InfluxDB",
                "Lets setup create bundled InfluxDB secrets and prepare the local service.",
                "boolean",
                level="advanced",
            ),
            _field(
                "influxdb.auto_sync",
                "Auto-sync analytics schema",
                "Lets setup apply required buckets, retention rules, and downsampling tasks.",
                "boolean",
                level="advanced",
            ),
            _field(
                "influxdb.secret_file",
                "Secret file",
                "Local environment file used to store generated bundled InfluxDB secrets. Never commit this file.",
                "text",
                level="expert",
            ),
            _field(
                "influxdb.url",
                "Container URL",
                "InfluxDB URL used by EMS when it runs inside Docker.",
                "text",
                level="advanced",
                connection=True,
            ),
            _field(
                "influxdb.host_url",
                "Host URL",
                "InfluxDB URL used by host-side commands or native EMS runs.",
                "text",
                level="advanced",
                connection=True,
            ),
            _field(
                "influxdb.org",
                "Organization",
                "InfluxDB organization name.",
                "text",
                level="advanced",
                connection=True,
            ),
            _field(
                "influxdb.token",
                "Token",
                "Direct InfluxDB token. Prefer using the token environment variable or bundled secret file.",
                "password",
                level="expert",
                risk="secrets",
            ),
            _field(
                "influxdb.token_env",
                "Token environment variable",
                "Environment variable name used to read the InfluxDB token.",
                "text",
                level="expert",
                connection=True,
            ),
            _field(
                "influxdb.bucket_prefix",
                "Bucket prefix",
                "Prefix used for EMS analytics buckets.",
                "text",
                level="advanced",
                risk="storage",
                connection=True,
            ),
            _field(
                "influxdb.raw_write_interval_seconds",
                "Raw write interval",
                "How often raw telemetry is written. Use 0 to write once per EMS control loop.",
                "number",
                level="advanced",
                unit="s",
                minimum=0,
                risk="storage",
            ),
            _field(
                "influxdb.retention.raw_days",
                "Raw data retention",
                "How long high-resolution raw telemetry is kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.retention.one_minute_days",
                "1-minute retention",
                "How long 1-minute analytics data is kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.retention.five_minute_days",
                "5-minute retention",
                "How long 5-minute analytics data is kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.retention.one_hour_days",
                "1-hour retention",
                "How long hourly analytics data is kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.retention.thirty_minute_days",
                "Half-hour retention",
                "How long the half-hour means the forecast learns from are kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.retention.forecast_days",
                "Forecast retention",
                "How long weather data, the learned model, issued forecasts and their accuracy are kept.",
                "number",
                level="advanced",
                unit="days",
                minimum=0,
                risk="storage",
                group="retention",
            ),
            _field(
                "influxdb.downsampling[].source",
                "Source bucket",
                "Resolution bucket used as input for this downsampling rule.",
                "select",
                level="expert",
                options=("raw", "1m", "5m", "1h"),
                open_choices=True,
                risk="storage",
                group="downsampling",
            ),
            _field(
                "influxdb.downsampling[].target",
                "Target bucket",
                "Resolution bucket written by this downsampling rule.",
                "select",
                level="expert",
                options=("raw", "1m", "5m", "1h"),
                open_choices=True,
                risk="storage",
                group="downsampling",
            ),
            _field(
                "influxdb.downsampling[].window",
                "Window",
                "Time window used to aggregate data into the target bucket.",
                "duration",
                level="expert",
                risk="storage",
                group="downsampling",
            ),
            _field(
                "influxdb.query_profiles[].max_range",
                "Maximum range",
                "Largest selected time range where this profile should be used.",
                "duration",
                level="expert",
                risk="storage",
                group="query_profiles",
            ),
            _field(
                "influxdb.query_profiles[].bucket",
                "Data bucket",
                "Analytics bucket used for this time range.",
                "select",
                level="expert",
                options=("raw", "1m", "5m", "1h"),
                open_choices=True,
                risk="storage",
                group="query_profiles",
            ),
            _field(
                "influxdb.query_profiles[].window",
                "Query window",
                "Aggregation window used when reading data for charts.",
                "duration",
                level="expert",
                risk="storage",
                group="query_profiles",
            ),
        ],
        enabled_path="influxdb.enabled",
        groups=[
            _group(
                "retention",
                "influxdb.retention",
                "Retention",
                "How long analytics data is kept.",
                "Controls storage periods for each analytics resolution. Longer periods need more memory as "
                "well as storage: InfluxDB loads every stored period when it starts or is upgraded. On a "
                "device with 1 GB of memory, such as a Raspberry Pi 3, keep the defaults.",
                1,
                level="advanced",
                risk="storage",
            ),
            _group(
                "downsampling",
                "influxdb.downsampling",
                "Downsampling",
                "Creates lower-resolution history for longer time ranges.",
                "Combines detailed measurements into longer time windows to reduce storage use.",
                2,
                level="expert",
                risk="storage",
            ),
            _group(
                "query_profiles",
                "influxdb.query_profiles",
                "Query profiles",
                "Chooses analytics resolution by selected time range.",
                "Selects the data resolution used when charts cover different time ranges.",
                3,
                level="expert",
                risk="storage",
            ),
        ],
    ),
    _section(
        "config_upgrade",
        "config_upgrade",
        "Config maintenance",
        "Keeps config files compatible with newer EMS versions.",
        "Checks or applies missing config keys when EMS starts after an update.",
        10,
        [
            _field(
                "config_schema_version",
                "Config schema version",
                "Internal version used by EMS to understand the config file format.",
                "readonly",
                level="expert",
                scope="maintenance",
                restart_required=False,
                backup_recommended=False,
                risk="none",
                editable=False,
            ),
            _field(
                "config_defaults_revision",
                "Config defaults revision",
                "Internal record of the defaults revision EMS last refreshed this "
                "config to: a value still at a default a later release replaced "
                "takes the new one once.",
                "readonly",
                level="expert",
                scope="maintenance",
                restart_required=False,
                backup_recommended=False,
                risk="none",
                editable=False,
            ),
            _field(
                "config_upgrade.on_startup",
                "Startup config check",
                "Chooses whether EMS reports missing config keys or adds them during startup.",
                "select",
                level="advanced",
                scope="maintenance",
                options=("disabled", "check", "apply"),
            ),
            _field(
                "config_upgrade.backup_before_apply",
                "Backup before config update",
                "Creates a backup before EMS writes missing config keys.",
                "boolean",
                level="advanced",
                scope="maintenance",
            ),
            _field(
                "config_upgrade.backup_failure_policy",
                "Backup failure behavior",
                "Chooses what EMS does if a backup cannot be created before updating the config.",
                "select",
                level="advanced",
                scope="maintenance",
                options=("continue_without_upgrade",),
            ),
        ],
        level="advanced",
        scope="maintenance",
        setup_group="advanced",
        kind="system",
    ),
    _section(
        "frost_recorder",
        "diagnostics",
        "Frost recorder",
        "Records what a cold battery reports, for a support bundle.",
        "While a battery is cold, the frost recorder keeps what it reports and every write the EMS sends it, "
        "for a support bundle; on by default, in every month. Where the trace goes is chosen under Storage.",
        13,
        [
            _field(
                "diagnostics.frost_recorder",
                "Frost recorder",
                "Records what a cold battery reports and every write the EMS sends it, for a support bundle. "
                "On by default; while on, it records in every month.",
                "boolean",
            ),
        ],
        enabled_path="diagnostics.frost_recorder",
    ),
    _section(
        "diagnostics",
        "diagnostics",
        "Diagnostics & logging",
        "What the EMS logs.",
        "How much the EMS logs, how many lines the dashboard keeps and whether it hides sensitive values.",
        12,
        [
            _field(
                "diagnostics.log_level",
                "Log level",
                "Controls how much detail EMS writes to the log. Use info for normal operation.",
                "select",
                level="advanced",
                options=("debug", "info", "warning", "error"),
                accepted=tuple(name.lower() for name in logging.getLevelNamesMapping()),
            ),
            _field(
                "diagnostics.log_buffer_lines",
                "Log buffer size",
                "Number of recent log lines kept available for the dashboard.",
                "number",
                level="advanced",
                unit="lines",
                minimum=1,
                risk="storage",
            ),
            _field(
                "diagnostics.log_redaction",
                "Redact logs",
                "Hides sensitive values in dashboard-visible logs when possible.",
                "boolean",
                level="advanced",
            ),
        ],
        setup_group="advanced",
        kind="system",
    ),
    _section(
        "auto_update",
        "auto_update",
        "Automatic update",
        "Installs updates on its own, on the days and in the time window you set.",
        "Off by default. On the chosen days the Admin console installs what the Updates page offers, a backup "
        "first. A run that fails pauses it until you resume it there. The Appliance Manager never updates itself.",
        17,
        [
            _field(
                "auto_update.enabled",
                "Automatic update",
                "Installs updates on its own at the time set below. Off by default.",
                "boolean",
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.channel",
                "Update channel",
                "Stable releases (the default), or the rolling latest build, which changes every week.",
                "select",
                options=AUTO_UPDATE_CHANNELS,
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.stable_releases",
                "Stable releases",
                "Which stable releases it installs on its own: only a fix release of the line that runs (the "
                "default; a new line such as v0.12.0 waits for you), or every newer one.",
                "select",
                options=AUTO_UPDATE_STABLE_RELEASES,
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.frequency",
                "How often",
                "Once a week on the day below (the default), every day, on weekdays or at the weekend.",
                "select",
                options=AUTO_UPDATE_FREQUENCIES,
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.day",
                "Day",
                "The day of a weekly update. Tuesday by default, after the Monday build of latest.",
                "select",
                options=AUTO_UPDATE_WEEKDAYS,
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.window_start",
                "From",
                "Start of the time window. The update runs at a minute in the window drawn once for this "
                "installation, so installations do not all update at once. The same time in both fields runs "
                "the update at exactly that time.",
                "time",
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.window_end",
                "Until",
                "End of the time window. A window that ends before it starts runs past midnight.",
                "time",
                requires_restart=False,
                risk="none",
            ),
            _field(
                "auto_update.include_influxdb",
                "Include InfluxDB",
                "After the EMS update, also upgrade the bundled InfluxDB to the version it ships, with its own "
                "backup first. Off by default.",
                "boolean",
                level="advanced",
                requires_restart=False,
                risk="none",
            ),
        ],
        scope="maintenance",
        enabled_path="auto_update.enabled",
    ),
    _section(
        "cleanup",
        "cleanup",
        "Cleanup",
        "Removes old update images and old automatic backups, and checks the free space before an update.",
        "After each update the Admin console keeps the newest builds, InfluxDB versions and backups set here, "
        "never the running one or a way back. Before an update it cleans up and checks the free space. 0 keeps "
        "everything.",
        18,
        [
            _field(
                "cleanup.enabled",
                "Cleanup",
                "Removes old images and old automatic backups and checks the free space before an update. On by "
                "default.",
                "boolean",
                requires_restart=False,
                risk="none",
            ),
            _field(
                "cleanup.keep_builds",
                "EMS and Admin builds to keep",
                "How many EMS and Admin builds stay on the device after an update, the one that runs and the "
                "way back among them. 5 by default; 0 keeps all.",
                "number",
                minimum=0,
                maximum=20,
                requires_restart=False,
                risk="none",
                group="images",
            ),
            _field(
                "cleanup.keep_influxdb_images",
                "InfluxDB versions to keep",
                "How many InfluxDB images stay on the device, the one that runs and the way back of an InfluxDB "
                "upgrade among them. 2 by default; 0 keeps all, as on a computer that runs another InfluxDB too.",
                "number",
                minimum=0,
                maximum=20,
                requires_restart=False,
                risk="none",
                group="images",
            ),
            _field(
                "cleanup.min_free_space_gb",
                "Free space an update needs",
                "An update downloads nothing while less than this is free after the cleanup. 1 GB by default; "
                "0 checks nothing.",
                "number",
                unit="GB",
                minimum=0,
                maximum=100,
                requires_restart=False,
                risk="none",
                group="images",
            ),
            _field(
                "cleanup.backups.full",
                "Full backups to keep",
                "Full backups, also those you made by hand: the newest stay, older ones are removed. 5 by "
                "default; 0 keeps all.",
                "number",
                minimum=0,
                maximum=100,
                requires_restart=False,
                risk="data_loss",
                group="backups",
            ),
            _field(
                "cleanup.backups.config",
                "Config backups to keep",
                "Automatic ones: before an update, before a restore and when the settings file is brought up "
                "to date. Those you made by hand stay. 10 by default; 0 keeps all.",
                "number",
                minimum=0,
                maximum=100,
                requires_restart=False,
                risk="data_loss",
                group="backups",
            ),
            _field(
                "cleanup.backups.databases",
                "Database backups to keep",
                "Automatic ones, made before a restore. Those you made by hand stay. 5 by default; 0 keeps all.",
                "number",
                minimum=0,
                maximum=100,
                requires_restart=False,
                risk="data_loss",
                group="backups",
            ),
            _field(
                "cleanup.backups.influxdb",
                "InfluxDB backups to keep",
                "Automatic ones: before an InfluxDB upgrade, never the one its way back needs, and before a "
                "restore. Those you made by hand stay. 3 by default; 0 keeps all.",
                "number",
                minimum=0,
                maximum=100,
                requires_restart=False,
                risk="data_loss",
                group="backups",
            ),
        ],
        scope="maintenance",
        enabled_path="cleanup.enabled",
        groups=[
            _group(
                "images",
                "cleanup",
                "Images and free space",
                "What stays of the downloaded images.",
                "Docker keeps every image it downloads. The cleanup removes the oldest EMS, Admin and InfluxDB "
                "images beyond the numbers here, never one a container uses, the running build or the way back.",
                1,
                level="normal",
                risk="none",
            ),
            _group(
                "backups",
                "cleanup.backups",
                "Backups",
                "How many backups of each kind stay.",
                "Counted per kind, newest first. A backup you made by hand on the Backups page stays, except a "
                "full backup; a backup an InfluxDB way back or an unfinished update still needs always stays.",
                2,
                level="normal",
                risk="data_loss",
            ),
        ],
    ),
    _section(
        "storage",
        "storage",
        "Storage",
        "Where the EMS writes its files.",
        "Where each file of the EMS goes, SD card or RAM, its size, how often it is written and what a reboot "
        "loses there; the frost trace's place is chosen here. The databases stay where config.json names them.",
        11,
        [
            _field(
                "storage.live_dir",
                "Live files directory",
                "Where the EMS rewrites its live files every cycle. Empty: live/ beside the runtime state "
                "(data/live). For RAM, mount a tmpfs (size=16m) there on the host; a native EMS may name "
                "/run/ems-solarflow. Keep it in data/ for the Admin.",
                "text",
                level="expert",
                risk="storage",
            ),
            _field(
                "storage.runtime_state_path",
                "Runtime state file",
                "File for the operating values; the schedules and the PV input hints are kept beside it. It must survive a reboot. Most users should keep the existing value.",
                "text",
                level="expert",
            ),
            _field(
                "storage.history_database_path",
                "Dashboard database",
                "SQLite database for the dashboard history and daily energy statistics, the largest writer. In RAM a reboot loses it, and on 1 or 2 GB it may exhaust the memory; a USB drive spares the SD card instead.",
                "text",
                level="expert",
                risk="storage",
            ),
            _field(
                "storage.state_database_path",
                "EMS state database",
                "SQLite database for the winter step and the full-charge assist progress. It must survive a reboot. Most users should keep the existing value.",
                "text",
                level="expert",
                risk="storage",
            ),
            _field(
                "storage.frost_trace_location",
                "Frost recorder location",
                "Where the frost recorder keeps its trace, at most 4 MB: RAM (the default; spares the SD card, "
                "a reboot loses it), data folder (data/diagnostics) or own path (storage.frost_trace_dir). A trace on "
                "disk never moves into RAM. Next EMS start.",
                "select",
                options=list(FROST_RECORDER_LOCATIONS),
            ),
            _field(
                "storage.frost_trace_dir",
                "Frost recorder directory",
                "Where the frost recorder writes when its location is own path, such as a USB drive. Empty: "
                "its location is read as data folder. Under Docker a path inside the EMS container; keep it in data/ "
                "or on a mounted drive.",
                "text",
                level="advanced",
            ),
        ],
        scope="maintenance",
        setup_group="advanced",
        kind="system",
    ),
]

TEMPLATE_GRID_METER_HOST = 50
TEMPLATE_FIRST_DEVICE_HOST = 100
TEMPLATE_DEVICE_LIMIT = TEMPLATE_ADDRESS_NETWORK.num_addresses - 1 - TEMPLATE_FIRST_DEVICE_HOST


_DEFAULT_TEMPLATE = {'_comment': 'Copy this file to config/config.json and adjust your local setup.', '_comment_docs': ['Detailed setup guide: docs/technical/configuration.md.', 'Example profiles: docs/configuration-examples.md.', 'Operating values (control on or off, minimum output, winter, battery care,', 'AC charging, full-charge assist, control tuning, the forecast) are starting', 'values here: the first live start moves them to data/runtime-state.json,', 'which the EMS runs from then on. Change them with emsctl set or on the', 'dashboard; emsctl settings lists them. Everything else stays here, read at', 'each start.'], 'config_schema_version': 3, 'config_defaults_revision': 8, 'config_upgrade': {'_comment': ['Optional config.json maintenance on startup.', "'check' reports missing template keys without writing.", "'apply' backs up the file and adds missing keys before EMS starts."], 'on_startup': 'check', 'backup_before_apply': True, 'backup_failure_policy': 'continue_without_upgrade'}, 'system': {'_comment': ['Standalone live-control defaults.', 'Set dry_run=true when validating a setup without hardware writes.', 'Review power and SOC limits before the first live run.'], 'enabled': True, 'dry_run': False, 'simulation_mode': False, 'allow_hardware_writes': True, 'allow_mqtt_local_control_writes': True, 'allow_mqtt_zendure_control_writes': True, 'allow_marstek_control_writes': False, 'allow_anker_control_writes': False, 'allow_state_reconciliation_writes': True, 'reconcile_smart_mode': True, 'max_total_power': 800, 'max_device_power': 800, 'deadband': 2, 'min_output_limit': 35, 'grid_target_discharge_w': 0, 'grid_target_charge_w': 0, 'loop_interval': 5, 'output_control': {'_comment_output_control': ['Advanced output smoothing and ramp tuning.', 'Most installations should keep these defaults.'], 'load_deadband_w': 5, 'target_deadband_w': 5, 'filter_enabled': False, 'filter_method': 'median_ema', 'median_window': 2, 'ema_alpha': 0.85, 'sign_change_fast_response_enabled': True, 'sign_change_threshold_w': 50, 'sign_change_filter_reset_factor': 1.0, 'ramp_enabled': True, 'ramp_up_w_per_cycle': 500, 'ramp_down_w_per_cycle': 300, 'device_ramp_enabled': False, 'device_ramp_up_w_per_cycle': 400, 'device_ramp_down_w_per_cycle': 200, 'large_import_bypass_w': 600, 'large_export_bypass_w': 600, 'bypass_ramp_multiplier': 1.5, 'telemetry_max_age_seconds': 10, 'stale_telemetry_ramp_factor': 0.5, 'write_dead_time_seconds': 0.0, 'direction_change_dead_time_seconds': 10.0}, 'redistribute_clamped_power': True, 'pv_kwp_weighting': True, 'pv_charge_balance_enabled': True, 'pv_charge_balance_deadband_percent': 1, 'pv_charge_balance_full_bias_percent': 15, 'pv_charge_balance_strength': 0.7, 'battery_kwh_weighting': True, 'soc_reconcile_interval': 10}, 'grid_meter': {'_comment': ['Household or grid power meter used as the EMS load signal.', 'Supported types: shelly, shelly_3em_gen1, ecotracker, homewizard_p1,', 'tasmota_http, zendure_grid_meter_http, zendure_smartmeter_d0, mqtt.', 'Shelly reads total power by default.', 'Use channels like [c] or [a,c] for selected clamps or phases.', 'Tasmota needs url or ip plus power_path; export_path is optional.', 'Zendure grid meter via local HTTP reads total_power from', '/properties/report and needs only grid_meter.ip (recommended; covers', 'both D0 and Smart Meter 3CT). zendure_smartmeter_3ct_http is a', 'backward-compatible alias.', 'Zendure SmartMeter D0 and MQTT use grid_meter.mqtt with topic and', 'either mqtt.broker_ref or host/port; payload_format and max_age_seconds.', 'e3dc_modbus reads an E3/DC over Modbus TCP (read-only) and needs', 'grid_meter.ip; port 502 and unit_id 1 are the defaults.', 'homewizard_p1 reads a HomeWizard P1 Meter over its local API v2 (HTTPS);', 'it needs grid_meter.ip, and serial, token and pairing_name from pairing.', 'powerfox_poweropti reads a powerfox poweropti over its local API; it needs', 'grid_meter.ip, and in grid_meter.token the device ID from its label.', 'dsmr_p1_tcp reads raw DSMR P1 telegrams that a bridge passes on over TCP;', 'it needs grid_meter.ip and grid_meter.port as set on the bridge.', 'sunspec_modbus reads a SunSpec meter model over Modbus TCP (read-only); it', 'needs grid_meter.ip and the unit_id that serves the meter (Fronius: 200).', 'huawei_sun2000_modbus, sungrow_sh_modbus, carlo_gavazzi_em24_modbus,', 'victron_gx_modbus, smart_me_modbus, iammeter_wem3080t_modbus and', 'wibeee_modbus read a device\'s published Modbus map', '(read-only); they need grid_meter.ip, and unit_id where it differs.', 'tibber_pulse_bridge (experimental) reads a Tibber Pulse bridge over its', 'local web server; it needs grid_meter.ip and grid_meter.credentials_ref.'], 'type': 'shelly', 'ip': None}, '_comment_devices': ['One entry per Zendure device.', 'Replace IP and SN with values from your local installation.', 'Use one real device first, then add more devices after validation.', 'An E3/DC can be shown read-only with type e3dc_modbus, name and ip;', 'the EMS never controls it.'], 'devices': [{'name': 'WR1', 'ip': None, 'sn': 'YOUR_SN', '_comment_smart_mode': ['Use smart_mode=1 for runtime/RAM mode.', 'This is the normal setting for live EMS control.'], 'smart_mode': 1, 'max_power': 800, 'pv_kwp': 1.0, 'pv_priority_factor': 1.0, 'battery_kwh': 1.0, 'unused_pv_inputs': [], '_comment_ac_directions': ['Which AC directions EMS may command on this device.', 'Both directions are on by default.', 'Charging also needs a model the hardware catalogue lists as AC chargeable.', 'max_charge_power_w 0 uses the limit the device reports, else the model rating.'], 'ac_discharge_enabled': True, 'ac_charge_enabled': True, 'max_charge_power_w': 0, '_comment_soc': ['Battery SOC limits in percent.', 'Use 0 to leave a value unmanaged.'], 'min_soc': 15, 'max_soc': 100, 'winter_policy': 'auto'}, {'name': 'WR2', 'ip': None, 'sn': 'YOUR_SN', '_comment_smart_mode': ['Use smart_mode=1 for runtime/RAM mode.', 'This is the normal setting for live EMS control.'], 'smart_mode': 1, 'max_power': 800, 'pv_kwp': 1.0, 'pv_priority_factor': 1.0, 'battery_kwh': 1.0, 'unused_pv_inputs': [], '_comment_ac_directions': ['Which AC directions EMS may command on this device.', 'Both directions are on by default.', 'Charging also needs a model the hardware catalogue lists as AC chargeable.', 'max_charge_power_w 0 uses the limit the device reports, else the model rating.'], 'ac_discharge_enabled': True, 'ac_charge_enabled': True, 'max_charge_power_w': 0, '_comment_soc': ['Battery SOC limits in percent.', 'Use 0 to leave a value unmanaged.'], 'min_soc': 15, 'max_soc': 100, 'winter_policy': 'auto'}], 'zendure_mqtt': {'_comment': ['MQTT telemetry is always on: set host to subscribe to Zendure telemetry', 'from a local or cloud MQTT broker.', 'Supported inverters can be controlled over MQTT using the same EMS', 'control loop as the local API, when the topic family has a verified', 'write method. A control device sets capabilities.write_output_limit=true', 'and publishes only behind its write gate (allow_mqtt_local_control_writes', '/ allow_mqtt_zendure_control_writes).', 'Devices whose topic family has no verified write method stay telemetry-only.', "Zendure MQTT devices live in 'devices' with type 'zendure_mqtt'.", 'Leave host empty if no broker is available; EMS still starts normally.'], 'host': '', 'port': 1883, 'tls': False, 'tls_insecure': False, 'username': '', 'password': '', 'app_key': '', 'connect_timeout_seconds': 10.0, 'keepalive_seconds': 30}, 'winter': {'_comment': ['Seasonal minimum-SOC strategy, enabled by default.', 'In the listed months it raises minSoc once a day towards winter_min_soc.', 'policies picks the plan per device type: PV with battery, battery only;', 'a device can override it with its own winter_policy.', 'See docs/configuration-examples.md before changing advanced values.'], 'enabled': True, 'months': [10, 11, 12, 1, 2, 3], 'summer_min_soc': 15, 'winter_min_soc': 40, 'ramp_step_percent': 3, 'adjust_hour': 12, 'policies': {'pv_battery': 'solar_morning_step', 'battery_only': 'noon_step'}}, 'battery_care': {'_comment': ['Gentle discharge close to minSoc, enabled by default.', 'From pv_only_points above minSoc a battery discharges a share that grows', 'with the square of the distance; full power from summer_full_points', '(outside winter mode) or winter_full_points (in winter mode). 0 = off.', 'One point above pv_only_points a battery may discharge min_discharge_w.', 'Up to pv_only_points it adds pv_margin_percent of its PV, at least', 'pv_margin_min_w and never more than the PV itself; nothing without PV.'], 'enabled': True, 'summer_full_points': 3, 'winter_full_points': 4, 'pv_only_points': 1, 'min_discharge_w': 50, 'pv_margin_percent': 20, 'pv_margin_min_w': 35}, 'battery_full_charge_assist': {'_comment': ['Full-charge assist for battery-backed devices, enabled by default.', 'Every interval_days it raises Max-SoC to 100% and may AC-charge from the grid.', 'Use it when devices should reach firmware Max-SoC periodically.'], 'enabled': True, 'interval_days': 28, 'assist_window_days': 7, 'assist_start_soc': 80, 'force_time': '14:00', 'ac_charge_power': 600, 'enable_ac_charge_mode': True}, 'ac_charge_control': {'_comment': ['Optional AC charging from grid surplus.', 'A device charges only when its model and its device entry both allow it.', 'On by default; it only acts while the installation is exporting surplus.', 'surplus_export_devices: how many full devices may pass all their PV out', '(gridReverse) while another device charges it; 0 stops EMS setting that switch.'], 'enabled': True, 'charge_start_w': 150, 'charge_hysteresis_w': 115, 'entry_confirm_cycles': 5, 'entry_window_cycles': 7, 'max_charge_entries_per_hour': 12, 'exit_confirm_cycles': 2, 'exit_import_w': 1000, 'min_device_charge_w': 50, 'hold_charge_w': 25, 'max_total_charge_power_w': 0, 'surplus_export_devices': 1, 'surplus_export_min_headroom_percent': 5, 'surplus_export_limit_w': 0, 'surplus_export_limit_seconds': 120, 'surplus_export_hold_minutes': 15}, 'energy_savings': {'_comment': ['Lightweight daily energy statistics stored in SQLite.', 'Values are based on measured inverter AC output.', 'Set price_per_kwh to estimate savings.'], 'enabled': True, 'price_per_kwh': 0.0, 'currency': 'EUR', 'max_sample_delta_seconds': 20, 'timezone': 'Europe/Berlin'}, 'dashboard': {'_comment': ['Optional live dashboard.', 'Runtime write controls need a local admin password.', 'Create it with: python3 emsctl.py dashboard set-password.'], 'enabled': True, 'host': '0.0.0.0', 'port': 8080, 'history_hours': 48, 'write_interval_seconds': 5, 'auth_file': 'config/dashboard-auth.json', 'ssl_enabled': False, 'ssl_cert_file': 'config/dashboard.crt', 'ssl_key_file': 'config/dashboard.key', 'ssl_auto_generate': True, 'session_idle_timeout_seconds': 1800, 'session_absolute_max_seconds': 43200, '_comment_animation_mode': ['Visual animation cost for the dashboard.', "'normal' keeps the full animated energy-flow view.", "'reduced' trims glows and slows pipe motion.", "'off' disables continuous pipe animations and glow filters.", 'This does not affect control behavior or authentication.'], 'animation_mode': 'normal', 'remember_open_sections': False}, 'diagnostics': {'_comment': ['What the EMS logs and records for a support bundle.', 'log_level (debug, info, warning, error), log_buffer_lines and', 'log_redaction are read at each start. frost_recorder (on by default)', 'keeps what a cold battery reports and every write the EMS sends it;', 'storage.frost_trace_location says where. The first live start moves', 'frost_recorder to data/runtime-state.json.'], 'log_level': 'info', 'log_buffer_lines': 5000, 'log_redaction': False, 'frost_recorder': True}, 'influxdb': {'_comment': ['Optional InfluxDB 2.x backend for long-term analytics.', 'When disabled, the dashboard still uses local SQLite history.', 'Bundled mode is the supported zero-config Docker setup.', "Run 'python3 emsctl.py influx sync' after changing schema settings."], 'enabled': True, '_comment_mode': ["'bundled' uses the docker-compose InfluxDB managed by this project.", "Run 'python3 emsctl.py influx init' for the complete setup.", "'external' points at an InfluxDB instance you manage yourself."], 'mode': 'bundled', '_comment_auto': ['auto_init lets the Admin console create bundled InfluxDB secrets', 'and start the bundled container when it applies Analytics.', 'The EMS control loop never starts Docker by itself.', 'auto_sync applies the schema during setup; the EMS adds what is missing.', 'Set both values false when managing InfluxDB fully by hand.'], 'auto_init': True, 'auto_sync': True, '_comment_secret_file': ['Local gitignored env file for generated bundled secrets.', 'Path is relative to the project root.', 'Never commit this file or place secrets directly in config.json.'], 'secret_file': 'deploy/docker/influxdb.env', '_comment_url': ["'url' is used by EMS when it runs inside Docker.", "In bundled mode, host-side commands use 'host_url' instead.", "A native EMS process also uses 'host_url' in bundled mode.", "External mode always uses 'url'."], 'url': 'http://influxdb:8086', 'host_url': 'http://127.0.0.1:8086', 'org': 'ems', '_comment_token': ['Leave token empty to read it from token_env.', 'This avoids committing secrets.', 'Bundled mode fills token_env from secret_file automatically.'], 'token': '', 'token_env': 'INFLUXDB_TOKEN', 'bucket_prefix': 'ems', '_comment_raw_write_interval': ['Raw telemetry write cadence for InfluxDB.', 'Use 0 or null to write one raw sample per EMS control loop.', 'Use a positive number to throttle writes to every N seconds.', 'This is separate from dashboard.write_interval_seconds.'], 'raw_write_interval_seconds': 0, '_comment_retention': ['How long InfluxDB keeps each resolution bucket.', 'Increase values only when storage capacity is planned.'], 'retention': {'raw_days': 14, 'one_minute_days': 90, 'five_minute_days': 365, 'one_hour_days': 1825, 'thirty_minute_days': 3650, 'forecast_days': 3650}, '_comment_downsampling': ['Rules for creating lower-resolution history buckets.', 'Keep aligned with retention and query profiles.'], 'downsampling': [{'source': 'raw', 'target': '1m', 'window': '1m'}, {'source': '1m', 'target': '5m', 'window': '5m'}, {'source': '5m', 'target': '1h', 'window': '1h'}], '_comment_query_profiles': ['Dashboard analytics query resolution by selected time range.', 'Short ranges use detailed data; long ranges use downsampled buckets.'], 'query_profiles': [{'max_range': '1h', 'bucket': 'raw', 'window': '1s'}, {'max_range': '6h', 'bucket': 'raw', 'window': '10s'}, {'max_range': '24h', 'bucket': '1m', 'window': '1m'}, {'max_range': '30d', 'bucket': '5m', 'window': '5m'}, {'max_range': '365d', 'bucket': '1h', 'window': '1h'}]}, 'storage': {'_comment': ['Where the EMS writes; a relative path is resolved against the installation.', 'live_dir (empty: live/ beside the runtime state) takes the files the', 'running EMS keeps rewriting (control snapshot, MQTT status, forecast', 'status); it may be RAM (tmpfs), where a reboot loses nothing. RAM is', 'the memory the EMS runs in: give a RAM disk a size (size=16m), and on a', 'board with 1 or 2 GB keep the databases off it, or the system may swap', 'and stop.', 'runtime_state_path and state_database_path keep settings and progress,', 'history_database_path the dashboard history and energy statistics: keep', 'them on storage that survives a reboot. frost_trace_location (empty:', 'ram, lost at a reboot) puts the frost recorder\'s trace in ram, on disk', '(data/diagnostics) or at path, the directory frost_trace_dir names.', 'See docs/technical/storage.md.'], 'runtime_state_path': 'data/runtime-state.json', 'history_database_path': 'data/ems_dashboard.sqlite', 'state_database_path': 'data/ems_state.sqlite'}, 'forecast': {'enabled': False, 'latitude': None, 'longitude': None, 'place_name': None, 'history_days': 365, 'apikey': '', 'nominatim_enabled': True, 'nominatim_url': 'https://nominatim.openstreetmap.org/search', 'level_full_probability': 0.6, 'level_unlikely_probability': 0.2, 'level_surplus_kwh': 2.0, 'surplus_window_w': 500, 'publish': {'enabled': False, 'broker': None, 'interval_seconds': 300}}, 'auto_update': {'_comment': ['Automatic update through the Admin console, off by default.', 'On the days frequency and day name, once in the window from window_start to', 'window_end (at a minute drawn once per installation), it installs what the', 'Updates page offers: the newest stable release (stable_releases fix: only a', 'fix release of the line that runs) or, with channel latest, the rolling build.', 'A backup is made first. A failed run pauses it until it is resumed on the', 'Updates page. include_influxdb adds the bundled InfluxDB upgrade.', 'The Appliance Manager never updates itself here.'], 'enabled': False, 'channel': 'stable', 'stable_releases': 'fix', 'frequency': 'weekly', 'day': 'tue', 'window_start': '00:00', 'window_end': '05:00', 'include_influxdb': False}, 'cleanup': {'_comment': ['Cleanup through the Admin console, on by default.', 'After each update it keeps the newest keep_builds EMS and Admin builds and', 'keep_influxdb_images InfluxDB images, never the running one or the way back.', 'Before an update downloads anything it cleans up and needs min_free_space_gb free.', 'backups: how many of each kind stay; backups made by hand stay, except full.', '0 keeps everything.'], 'enabled': True, 'keep_builds': 5, 'keep_influxdb_images': 2, 'min_free_space_gb': 1, 'backups': {'full': 5, 'config': 10, 'databases': 5, 'influxdb': 3}}}  # noqa: E501


def _place_template_addresses(template):
    """Give the template its sample addresses, all from ``TEMPLATE_ADDRESS_NETWORK``."""

    template["grid_meter"]["ip"] = template_address(TEMPLATE_GRID_METER_HOST)
    for index, device in enumerate(template["devices"]):
        device["ip"] = template_address(TEMPLATE_FIRST_DEVICE_HOST + index)


_place_template_addresses(_DEFAULT_TEMPLATE)

_ROOT_FIELDS = [
    _field(
        "_comment",
        "Template note",
        "Short note shown at the top of the generated template.",
        "text",
        level="internal",
        scope="hidden",
        requires_restart=False,
        backup_recommended=False,
        risk="none",
        editable=False,
    ),
    _field(
        "_comment_docs",
        "Documentation links",
        "Links to setup and example documentation.",
        "string_list",
        level="internal",
        scope="hidden",
        requires_restart=False,
        backup_recommended=False,
        risk="none",
        editable=False,
    ),
]


def _template_value(path):
    value = _DEFAULT_TEMPLATE
    for part in path.replace("[]", "").split("."):
        if isinstance(value, list):
            value = value[0]
        if not isinstance(value, dict) or part not in value:
            raise KeyError(path)
        value = value[part]
    return copy.deepcopy(value)


for _section_item in _SECTIONS:
    if _section_item["id"] == "grid_meter":
        _section_item["variants"] = copy.deepcopy(GRID_METER_VARIANTS)
    for _field_item in _section_item["fields"]:
        try:
            _field_item["default"] = _template_value(_field_item["path"])
            _field_item["template"] = True
        except KeyError:
            _field_item["template"] = False

for _field_item in _ROOT_FIELDS:
    _field_item["default"] = _template_value(_field_item["path"])
    _field_item["template"] = True

_variant_defaults = {
    "grid_meter.mqtt.port": 1883,
    "grid_meter.mqtt.payload_format": "number",
    "grid_meter.mqtt.max_age_seconds": 15,
}
for _section_item in _SECTIONS:
    for _field_item in _section_item["fields"]:
        if _field_item["path"] in _variant_defaults:
            _field_item["default"] = _variant_defaults[_field_item["path"]]

_field_overrides = {
    "config_schema_version": {
        "level": "internal",
        "scope": "hidden",
        "type": "integer",
    },
    "config_defaults_revision": {
        "level": "internal",
        "scope": "hidden",
        "type": "integer",
    },
    "config_upgrade.backup_failure_policy": {"level": "expert"},
    "system.dry_run": {"level": "normal"},
    "storage.live_dir": {
        "level": "expert",
        "scope": "maintenance",
        "type": "path",
    },
    "storage.frost_trace_location": {"default": FROST_RECORDER_DEFAULT_LOCATION},
    "devices[].link_scope": {"default": DEVICE_LINK_SCOPES[0]},
    "storage.frost_trace_dir": {
        "level": "advanced",
        "scope": "maintenance",
        "type": "path",
    },
    "storage.runtime_state_path": {
        "level": "internal",
        "scope": "hidden",
        "type": "path",
    },
    "storage.state_database_path": {
        "level": "internal",
        "scope": "hidden",
        "type": "path",
    },
    "storage.history_database_path": {
        "level": "internal",
        "scope": "hidden",
        "type": "path",
    },
    "dashboard.auth_file": {
        "level": "internal",
        "scope": "hidden",
        "type": "path",
    },
    "influxdb.secret_file": {
        "level": "internal",
        "scope": "hidden",
        "type": "path",
    },
}
for _field_item in [
    item for section in _SECTIONS for item in section["fields"]
]:
    _field_item.update(_field_overrides.get(_field_item["path"], {}))

_template_section_order = {
    "config_upgrade": 1,
    "system": 2,
    "grid_meter": 3,
    "devices": 4,
    "zendure_mqtt": 5,
    "winter": 6,
    "battery_care": 7,
    "battery_full_charge_assist": 8,
    "ac_charge_control": 9,
    "energy_savings": 10,
    "dashboard": 11,
    "diagnostics": 12,
    "frost_recorder": 13,
    "influxdb": 14,
    "storage": 15,
    "forecast": 16,
    "auto_update": 17,
    "cleanup": 18,
}
for _section_item in _SECTIONS:
    _section_item["order"] = _template_section_order[_section_item["id"]]
_SECTIONS.sort(key=lambda item: item["order"])


def get_config_feature_sections(mode=None):
    """Return serializable config metadata, optionally filtered by Admin flow."""

    if mode not in (None, "setup", "maintenance"):
        raise ValueError("mode must be 'setup', 'maintenance', or None")
    sections = copy.deepcopy(_SECTIONS)
    switches = {section["id"]: section.get("enabled_path") for section in sections}
    for section in sections:
        _with_zone_choices(section["fields"])
        needed = SECTION_REQUIRES.get(section["id"])
        if needed is not None:
            section["requires"] = {"section": needed, "path": switches[needed]}
        needing = sorted(name for name, other in SECTION_REQUIRES.items() if other == section["id"])
        if needing:
            section["required_by"] = [{"section": name, "path": switches[name]} for name in needing]
    if mode is None:
        return sections

    result = []
    for section in sections:
        if section["scope"] not in ("both", mode):
            continue
        section["fields"] = [
            field
            for field in section["fields"]
            if field["scope"] in ("both", mode)
        ]
        result.append(section)
    return result


def _with_zone_choices(fields):
    """Give each time-zone field the zones this system knows, so a form checks a name as the save does."""

    from ems.time_zone import zone_choices

    for field in fields:
        if field.get("type") == "time_zone":
            field["zones"] = zone_choices()


def get_config_feature_field_index():
    """Return all fields keyed by their stable config path."""

    return {
        field["path"]: copy.deepcopy(field)
        for field in (
            _ROOT_FIELDS
            + [item for section in _SECTIONS for item in section["fields"]]
        )
    }


@functools.lru_cache(maxsize=1)
def _secret_flag_by_path():
    return {
        path: is_secret_catalog_field(field)
        for path, field in get_config_feature_field_index().items()
    }


def secret_catalog_path(path):
    """Whether a full catalog path (``influxdb.token``) is a secret, or ``None``.

    ``None`` when ``path`` is no catalog path, so a caller holding a bare
    config key can fall back to its own reading.
    """

    return _secret_flag_by_path().get(str(path))


def is_secret_catalog_field(field):
    """True for a catalog field whose value must never be surfaced.

    Explicit catalog metadata, never a name guess. Admin re-exports this through
    its secret policy so both layers answer from one declaration.
    """

    return field.get("risk") == "secret" or field.get("type") == "password"


def is_editable_catalog_field(field, *, scope, allow_secret=True):
    """True for a catalog field the given workflow scope may write.

    Hidden and read-only fields stay out of every scope. Whether a
    secret-valued field is writable differs per consumer, so it is an explicit
    argument rather than a per-module rule.
    """

    if field.get("scope") not in (scope, "both"):
        return False
    if field.get("editable") is False:
        return False
    if not allow_secret and is_secret_catalog_field(field):
        return False
    return True


def config_field_index(
    *,
    scope,
    allow_secret=True,
    prefix=None,
    flat_keys=False,
    exclude_keys=(),
    exclude_repeated=False,
    exclude_prefixes=(),
):
    """The one catalog query every Admin field index is built from.

    Filters are explicit because the consumers genuinely differ: the setup
    feature index wants full config paths, the per-device indexes want the flat
    key below ``devices[].``, and the maintenance index excludes the paths owned
    by the dedicated hardware editors. What none of them may do is re-derive
    *which* catalog fields exist or when one is editable.

    With ``prefix`` the result is keyed by the remainder of the path;
    ``flat_keys`` additionally drops nested and repeated remainders so a value
    can never reach a nested structure.
    """

    excluded = frozenset(exclude_keys)
    skipped = tuple(exclude_prefixes)
    index = {}
    for path, field in get_config_feature_field_index().items():
        if not is_editable_catalog_field(field, scope=scope, allow_secret=allow_secret):
            continue
        if exclude_repeated and "[]" in path:
            continue
        if skipped and path.startswith(skipped):
            continue
        key = path
        if prefix is not None:
            if not path.startswith(prefix):
                continue
            key = path[len(prefix) :]
            if not key:
                continue
            if flat_keys and ("." in key or "[" in key):
                continue
        if key in excluded:
            continue
        index[key] = field
    return index


def get_config_catalog():
    """Return the complete serializable catalog."""

    return {
        "root_fields": copy.deepcopy(_ROOT_FIELDS),
        "sections": copy.deepcopy(_SECTIONS),
        "grid_meter_variants": copy.deepcopy(GRID_METER_VARIANTS),
        "inverter_connection_variants": copy.deepcopy(INVERTER_CONNECTION_VARIANTS),
        "template": copy.deepcopy(_DEFAULT_TEMPLATE),
    }


def build_default_template(device_count=2):
    """Build the default manual-user template from catalog defaults.

    Every address comes from ``TEMPLATE_ADDRESS_NETWORK``; a device count the
    range cannot address is refused.
    """

    if not 1 <= device_count <= TEMPLATE_DEVICE_LIMIT:
        raise ValueError(f"device_count must be between 1 and {TEMPLATE_DEVICE_LIMIT}")
    template = copy.deepcopy(_DEFAULT_TEMPLATE)
    device = template["devices"][0]
    template["devices"] = []
    for index in range(device_count):
        item = copy.deepcopy(device)
        item["name"] = f"INV_{index + 1}"
        template["devices"].append(item)
    _place_template_addresses(template)
    return template


DEVICE_IDENTITY_FIELD_KEYS = ("name", "ip", "sn")
DEVICE_LINK_FIELD_KEYS = ("link", "link_scope", "battery_link")


def device_common_field_keys():
    """Common (transport-independent) editable ``devices[]`` keys.

    Derived from the central catalog field index, so a future common device
    field reaches every Admin flow without another hand-written list.
    Identity/connection keys (``name``/``ip``/``sn``) stay explicitly mapped by
    each transport and are never part of the common set, nor are the web page
    keys (``DEVICE_LINK_FIELD_KEYS``): every kind of device holds them, and no
    default fills them.
    """

    keys = []
    for path in get_config_feature_field_index():
        if not path.startswith("devices[]."):
            continue
        key = path[len("devices[].") :]
        if key not in DEVICE_IDENTITY_FIELD_KEYS and key not in DEVICE_LINK_FIELD_KEYS:
            keys.append(key)
    return tuple(keys)


def default_device_config():
    """The template device prototype split into identity/common/comment parts.

    Returns a fresh deep copy. Sample identity values (``WR1`` /
    ``198.51.100.100`` / ``YOUR_SN``) are separated from the common tuning
    values so Admin flows can materialize real defaults without ever copying
    placeholder identity into a discovered device.
    """

    prototype = copy.deepcopy(_DEFAULT_TEMPLATE["devices"][0])
    identity = {}
    comments = {}
    common = {}
    for key, value in prototype.items():
        if str(key).startswith("_"):
            comments[key] = value
        elif key in DEVICE_IDENTITY_FIELD_KEYS:
            identity[key] = value
        else:
            common[key] = value
    return {"identity": identity, "common": common, "comments": comments}


def device_common_defaults():
    """Fresh copy of the central common tuning defaults for one device."""

    return default_device_config()["common"]


def render_default_template(device_count=2):
    """Render deterministic pretty JSON with setup-friendly root grouping."""

    template = build_default_template(device_count)
    groups = (
        ("_comment", "_comment_docs", "config_schema_version", "config_defaults_revision"),
        ("config_upgrade",),
        ("system",),
        ("grid_meter",),
        ("_comment_devices", "devices"),
        ("zendure_mqtt",),
        ("winter",),
        ("battery_care",),
        ("battery_full_charge_assist",),
        ("ac_charge_control",),
        ("energy_savings",),
        ("dashboard",),
        ("diagnostics",),
        ("influxdb",),
        ("storage",),
        ("forecast",),
        ("auto_update",),
        ("cleanup",),
    )
    rendered_groups = []
    for group in groups:
        entries = []
        for key in group:
            wrapped = json.dumps({key: template[key]}, indent=2, ensure_ascii=False)
            entries.append(wrapped[2:-2])
        rendered_groups.append(",\n".join(entries))
    rendered = "{\n" + ",\n\n".join(rendered_groups) + "\n}\n"
    rendered = rendered.replace(
        '      "sn": "YOUR_SN",\n      "_comment_smart_mode":',
        '      "sn": "YOUR_SN",\n\n      "_comment_smart_mode":',
    )
    rendered = rendered.replace(
        '      "unused_pv_inputs": [],\n      "_comment_ac_directions":',
        '      "unused_pv_inputs": [],\n\n      "_comment_ac_directions":',
    )
    rendered = rendered.replace(
        '      "max_charge_power_w": 0,\n      "_comment_soc":',
        '      "max_charge_power_w": 0,\n\n      "_comment_soc":',
    )
    rendered = rendered.replace(
        '    "months": [\n      10,\n      11,\n      12,\n      1,\n      2,\n'
        '      3\n    ]',
        '    "months": [10, 11, 12, 1, 2, 3]',
    )
    for key in ("downsampling", "query_profiles"):
        items = template["influxdb"][key]
        compact_items = [
            "      { "
            + json.dumps(item, ensure_ascii=False)[1:-1]
            + " }"
            for item in items
        ]
        replacement = (
            f'    "{key}": [\n' + ",\n".join(compact_items) + "\n    ]"
        )
        rendered = re.sub(
            rf'    "{key}": \[\n.*?\n    \]',
            replacement,
            rendered,
            count=1,
            flags=re.DOTALL,
        )
    return rendered

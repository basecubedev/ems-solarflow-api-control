# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import logging
import time
from datetime import datetime, timezone
from dataclasses import asdict, is_dataclass

from ems.models import BATTERY_ABSENT, battery_presence, parse_pack_count
from ems.power_direction import derive_house_load_w
from ems.pv_inputs import pv_inputs_kept, unused_pv_inputs
from ems.config import safe_bool
from ems.runtime_state import CONTROL_OFF_START_KEY
from ems.state_store import describe_full_charge_assist_status
from ems.mqtt_control.zendure_profiles import (
    device_model_class,
    profile_energy_class,
    resolve_device_profile,
)
from ems.winter_policies import device_parts


def _rounded(value, digits=1):
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return 0


BATTERY_CONDITION_FIELDS = ("heat_state", "low_temp", "derate", "error_flag", "charge_avail_w", "discharge_avail_w")


def _rounded_or_none(value, digits=1):
    """A reading that may be missing; a missing one stays missing, not 0."""

    return None if value is None else _rounded(value, digits)


RULE_REASONS = {
    "soc_limit_active": "one or more devices report a SOC limit",
    "output_limit_active": "device outputLimit is present",
    "winter_soc_mode": "configured winter month and runtime winter toggle",
    "battery_care_active": "no battery close to its minSoc is held back",
    "full_charge_assist_active": "no device currently in full-charge assist",
    "pv_priority_balancing": "per-device PV priority factor differs from 1.0",
    "battery_balancing": "effective device target differs from allocated target",
    "night_min_soc_idle": "all controllable devices are parked at the minimum output floor",
    "offline_devices": "all devices online",
}
"""A rule's reason in the dashboard's words, which the Modern dashboard translates."""


def _bool_rule(active, reason=None):
    return {
        "active": bool(active),
        "reason": reason or ("active" if active else "inactive")
    }


def _device_runtime(controller, device_name, key, default):
    if not controller.runtime_state:
        return default

    return controller.runtime_state.get_device(device_name, key, default)


def _device_settings_card(controller, dev, state):
    """Each device setting a device has, by label as it reports it, and the value set where it differs.

    The words beside the labels (``reported_value``, ``desired_value``) are the
    setting's own values, so a page in another language can name them itself.
    """

    from ems.zendure import device_settings

    view = device_settings.settings_view(
        dev,
        getattr(state, "setting_properties", None) or {},
        device_settings.desired_words(
            device_settings.stored_settings(getattr(controller, "runtime_state", None), dev.name)
        ),
    )
    card = {}
    for key, entry in view.items():
        if not entry["offered"]:
            continue
        setting = device_settings.SETTINGS_BY_KEY[key]
        reported = setting.value(entry["reported"])
        desired = setting.value(entry["desired"]) if entry["desired"] != entry["reported"] else None
        card[key] = {
            "label": setting.label,
            "reported": reported.label if reported else None,
            "desired": desired.label if desired else None,
            "reported_value": reported.word if reported else None,
            "desired_value": desired.word if desired else None,
        }
    return card


def _control_explain_payload(controller):
    """The last control explanation, with the controller's device order beside it.

    A limit's per-device value and index list follow the controller's device
    order, while the explanation's devices mapping reaches the browser sorted
    by name (the snapshot is sent with sort_keys); ``device_order`` is that
    order as a list, which sorting leaves alone.
    """

    explanation = getattr(controller, "last_control_explanation", None)

    if explanation is None:
        return None

    if hasattr(explanation, "to_dict"):
        payload = explanation.to_dict()
    elif is_dataclass(explanation):
        payload = asdict(explanation)
    elif isinstance(explanation, dict):
        payload = explanation
    else:
        return None

    devices = getattr(controller, "devices", None) or []
    return {**payload, "device_order": [getattr(dev, "name", None) for dev in devices]}


def _battery_care_held_devices(control_explain):
    """The devices battery care holds back in the last cycle, in the controller's order.

    The split keeps a share for a device control is off for or that is offline,
    and may cap it, but nothing is written to it, so nothing holds it back.
    """

    if not control_explain:
        return []
    devices = control_explain.get("devices") or {}
    held = []
    for name in control_explain.get("device_order") or list(devices):
        device = devices.get(name) or {}
        if device.get("limiting_reason") == "battery_care" and device.get("write_decision") != "blocked":
            held.append(name)
    return held


def _unknown_assist_payload(message="Full-charge assist state unavailable"):
    """A minimal, safe battery_full_charge_assist payload with no live state."""

    return {
        "enabled": False,
        "has_battery": False,
        "status": "unknown",
        "inside_assist_window": False,
        "days_until_due": None,
        "assist_window_days": 0,
        "last_full_charge_at": None,
        "next_due_at": None,
        "window_starts_at": None,
        "assist_started_at": None,
        "restore_pending": False,
        "ac_mode_restore_pending": False,
        "soc_limit": 0,
        "ac_mode": 0,
        "ac_status": 0,
        "message": message,
    }


def _grid_reading_is_valid(controller):
    """Whether the grid power in this snapshot came from an answered read.

    A meter that never answered keeps publishing its initial 0 W, and the
    energy statistics must not integrate that as a measured zero: it would
    report no grid import and a perfect autarky for an unreachable meter. A
    client without health data (simulation, replay) counts as valid.
    """

    health = getattr(getattr(controller, "shelly", None), "health", None)
    if health is None:
        return True

    return bool(getattr(health, "success_count", 0)) and not getattr(
        health, "stale_used", False
    )


def device_telemetry_is_measured(controller, name):
    """Whether this device's published power may be integrated as measured.

    Asked of the controller, which owns both the last-read timestamps and the
    staleness window the control loop calculates inside. One failed read leaves
    a cached state the loop still calculates with, so it is a measurement here
    too; only telemetry that aged out of that window is not. A controller that
    cannot date its telemetry -- simulation, replay, a test double -- is taken
    at its word, like a grid client without health data.
    """

    fresh = getattr(controller, "telemetry_fresh", None)
    if not callable(fresh):
        return True

    try:
        return bool(fresh(name))
    except Exception:
        logging.debug("event=dashboard_telemetry_age_unavailable", exc_info=True)
        return True


def _pv_inputs_w(state, unused=frozenset()):
    """Each PV input's power, ``None`` for one the report did not carry or the config marks empty."""

    return [
        _rounded(getattr(state, f"solar{index}", 0)) if kept else None
        for index, kept in enumerate(pv_inputs_kept(state, unused), start=1)
    ]


def _tile_fields(tile, unused_inputs):
    """A read-only tile's own fields; a PV input list it brings leaves out the inputs marked empty too."""

    fields = dict(tile.get("fields", {}))
    if isinstance(fields.get("pv_inputs_w"), list):
        fields["pv_inputs_w"] = [
            None if index in unused_inputs else value
            for index, value in enumerate(fields["pv_inputs_w"], start=1)
        ]
    return fields


def _unused_pv_inputs_of(name):
    """The inputs the device entry named ``name`` marks empty."""

    from ems import config as cfg

    return unused_pv_inputs(cfg.device_config_entry(name))


def _state_telemetry_fields(state, unused_inputs=frozenset()):
    """Map a DeviceState to the shared telemetry fields of a device tile.

    Used for both controlled devices and read-only telemetry-only devices so
    the two tile kinds never drift in how they read the same DeviceState.
    ``unused_inputs`` are the PV inputs the device's entry marks empty.
    """

    return {
        "soc": _rounded(getattr(state, "soc", 0)),
        "min_soc": _rounded(getattr(state, "min_soc", 0)),
        "max_soc": _rounded(getattr(state, "max_soc", 0)),
        "pv_input_w": _rounded(getattr(state, "solar", 0)),
        "pv_inputs_w": _pv_inputs_w(state, unused_inputs),
        "output_w": _rounded(getattr(state, "output", 0)),
        # Measured, not commanded: the mirror of output_w for the charge
        # direction. A charging device reports output_w == 0, so without this
        # field the tile shows a device doing nothing.
        "ac_charge_w": _rounded(getattr(state, "grid_input", 0)),
        # End-user EMS convention: positive means charging, negative means
        # discharging. Zendure/controller field names use the opposite view,
        # so the API publishes pack_out - pack_in exactly once here.
        "battery_power_w": _rounded(
            getattr(state, "pack_out", 0) - getattr(state, "pack_in", 0)
        ),
        "pack_input_w": _rounded(getattr(state, "pack_in", 0)),
        "pack_output_w": _rounded(getattr(state, "pack_out", 0)),
        "output_limit_w": _rounded(getattr(state, "output_limit", 0)),
        "soc_limit": int(getattr(state, "soc_limit", 0) or 0),
        "pack_state": int(getattr(state, "pack_state", 0) or 0),
        "fault_level": int(getattr(state, "fault_level", 0) or 0),
        "temperature_c": _rounded_or_none(getattr(state, "temp", None)),
        "voltage_v": _rounded_or_none(getattr(state, "voltage", None)),
        "battery_packs": [asdict(pack) for pack in getattr(state, "battery_packs", ()) or ()],
        "rssi": int(getattr(state, "rssi", 0) or 0),
        "remain_minutes": _rounded(getattr(state, "remain_minutes", 0)),
        "smart_mode": int(getattr(state, "smart_mode", 0) or 0),
        "grid_off_mode": int(getattr(state, "grid_off_mode", 0) or 0),
        "ac_mode": int(getattr(state, "ac_mode", 0) or 0),
        "ac_status": int(getattr(state, "ac_status", 0) or 0),
        "dc_status": int(getattr(state, "dc_status", 0) or 0),
        "grid_state": int(getattr(state, "grid_state", 0) or 0),
        "soc_status": int(getattr(state, "soc_status", 0) or 0),
        "pack_num": parse_pack_count(getattr(state, "pack_num", None)),
        "input_limit_w": _rounded(getattr(state, "input_limit_w", 0)),
        **{name: _rounded_or_none(getattr(state, name, None), 0) for name in BATTERY_CONDITION_FIELDS},
    }


def _reports_soc(state):
    """A device without packs has no state of charge, whatever it reports."""

    return battery_presence(state) != BATTERY_ABSENT


def _device_hardware(name, state, model_class):
    """The parts the dashboard draws for one device: its PV input and its battery.

    The rule the winter plan reads decides: the model's catalogue class, the
    reported packs and ``pv_kwp: 0``.
    """

    from ems import config as cfg

    entry = cfg.device_config_entry(name) or {}
    pv, battery = device_parts(
        battery_presence(state) == BATTERY_ABSENT, entry.get("pv_kwp"), model_class
    )
    return {"pv": pv, "battery": battery}


def _external_hardware(family, observable):
    """An external device has the parts its bridge publishes a key for."""

    def sent(*keys):
        return any(
            metric in observable
            for key in keys
            if key in family.keys
            for metric in family.keys[key].metrics
        )

    return {
        "pv": sent("solarPower", "solarPower1", "solarPower2", "solarPower3", "solarPower4"),
        "battery": sent("batteryPower", "batterySoc"),
    }


# The DeviceState field parse_device reads each external metric into; an
# external device records only the fields of the metrics it sends.
EXTERNAL_METRIC_FIELDS = {
    "outputHomePower": "output",
    "solarInputPower": "solar",
    "solarPower1": "solar1",
    "solarPower2": "solar2",
    "solarPower3": "solar3",
    "solarPower4": "solar4",
    "outputPackPower": "pack_out",
    "packInputPower": "pack_in",
    "electricLevel": "soc",
}


def _read_only_device_tiles(controller):
    """Tiles of the devices the controller only reads, such as an E3/DC."""

    runtime = getattr(controller, "read_only_devices", None)
    if runtime is None:
        return []
    try:
        return list(runtime.tiles())
    except Exception:
        logging.debug("event=dashboard_read_only_devices_unavailable", exc_info=True)
        return []


def _telemetry_only_tiles(controller):
    """Read-only tiles for every device that streams telemetry but takes no orders.

    Zendure MQTT devices with no write method and external devices with no
    command path at all arrive the same way: they are not part of
    ``controller.devices``, and their live state comes from the telemetry
    runtime's snapshot cache. Returns an empty list when no telemetry runtime is
    wired (older deployments, test doubles) so the dashboard stays stable.
    """

    tiles = _read_only_device_tiles(controller)
    runtime = getattr(controller, "zendure_mqtt_runtime", None)
    if runtime is None:
        return tiles

    try:
        summaries = runtime.device_summaries()
        snapshots = runtime.snapshots()
    except Exception:
        logging.debug("event=dashboard_telemetry_devices_unavailable", exc_info=True)
        return tiles

    from ems import config as cfg
    from ems.clients import parse_device
    from ems.zendure_mqtt.config_entries import zendure_mqtt_hardware_profile
    from ems.zendure_mqtt.external_catalog import CONSUMER, external_topic_family
    from ems.zendure_mqtt.snapshot import observable_metrics, pack_witness

    for summary in summaries:
        name = summary.get("name")
        identifier = summary.get("identifier")
        status = summary.get("status")
        if not name or status not in ("online", "stale"):
            continue
        snapshot = snapshots.get(identifier) if identifier else None
        metrics = getattr(snapshot, "metrics", None) if snapshot else None
        if not metrics:
            continue
        observable = observable_metrics(metrics)
        families = [
            external_topic_family(family)
            for family in sorted(getattr(snapshot, "topic_families", None) or ())
        ]
        external = next((family for family in families if family), None)
        if external is not None:
            observable = _with_pv_total(
                _current_values(observable, snapshot, getattr(runtime, "stale_after_seconds", None))
            )
        online = status == "online" and (external is None or external.offerable(observable))
        tile = {
            "name": name,
            "online": online,
            "soc_reported": observable.get("electricLevel") is not None,
            "state": parse_device({
                "properties": observable,
                # The same second witness the control path weighs, so two
                # readers of one aggregator cannot disagree about packs.
                "packData": pack_witness(snapshot),
            }),
        }
        if external is not None and external.role == CONSUMER:
            tile["consumer_power_w"] = observable.get("consumerPower")
        elif external is not None:
            tile["hardware"] = _external_hardware(external, observable)
            tile["history_fields"] = tuple(
                field for metric, field in EXTERNAL_METRIC_FIELDS.items() if metric in observable
            )
        else:
            tile["hardware_profile"] = resolve_device_profile(
                zendure_mqtt_hardware_profile(cfg.device_config_entry(name)),
                getattr(snapshot, "product", None),
            )
        tiles.append(tile)
    return tiles


def _with_pv_total(metrics):
    """An external device's values, with its strings' sum as its PV when it sends no total."""

    strings = [metrics[key] for key in ("solarPower1", "solarPower2", "solarPower3", "solarPower4") if key in metrics]
    if "solarInputPower" in metrics or not strings:
        return metrics
    return {**metrics, "solarInputPower": sum(strings)}


def _current_values(metrics, snapshot, stale_after_seconds):
    """An external device's values without one it stopped sending.

    Such a device sends each value on its own topic or leaves it out of its
    bundle, as the MQTT mapping does with a string that went stale (#382), so
    a value is current only while it arrives. Its other values keep it online
    while its required one is among them.
    """

    if stale_after_seconds is None:
        return metrics
    received = getattr(snapshot, "metric_monotonic", None) or {}
    now = time.monotonic()
    return {
        key: value
        for key, value in metrics.items()
        if key not in received or now - received[key] <= stale_after_seconds
    }


def _split_telemetry_only_tiles(tiles, controlled_names):
    """Split read-only tiles into ``(consumer tiles, device tiles)`` as the live totals take them.

    A name a controlled device or an earlier device tile already holds is
    skipped, so no device is counted twice; a consumer holds no name.
    """

    taken = set(controlled_names)
    consumer_tiles = []
    device_tiles = []
    for tile in tiles:
        name = tile["name"]
        if name in taken:
            continue
        if "consumer_power_w" in tile:
            consumer_tiles.append(tile)
            continue
        taken.add(name)
        device_tiles.append(tile)
    return consumer_tiles, device_tiles


def _tile_reports_soc(tile):
    """Whether a read-only tile's state of charge is a reading: a device never read, or one that sent none, has none, not 0 %."""

    return bool(
        tile.get("has_reading", True)
        and tile.get("soc_reported", True)
        and _reports_soc(tile["state"])
    )


def telemetry_only_device_tiles(controller):
    """The read-only device tiles the dashboard counts into its totals, for the InfluxDB history.

    Each carries ``soc_reported`` as the dashboard's average decides it.
    """

    controlled = [dev.name for dev in getattr(controller, "devices", None) or ()]
    tiles = _split_telemetry_only_tiles(_telemetry_only_tiles(controller), controlled)[1]
    return [{**tile, "soc_reported": _tile_reports_soc(tile)} for tile in tiles]


def _consumer_keys():
    """``name -> history key`` of the configured consumers (``consumer_history_keys``)."""

    from ems import config as cfg
    from ems.zendure_mqtt.config_entries import consumer_history_keys

    return consumer_history_keys(cfg.ZENDURE_CONFIG)


def consumer_readings(controller):
    """``history key -> power`` of every consumer the telemetry runtime holds, ``None`` while it does not read."""

    keys = _consumer_keys()
    return {
        keys.get(tile["name"], tile["name"]): tile["consumer_power_w"] if tile["online"] else None
        for tile in _telemetry_only_tiles(controller)
        if "consumer_power_w" in tile
    }


def _battery_full_charge_assist_payload(controller, dev, state, now):
    """Build the normalized battery_full_charge_assist status for one device.

    Falls back to a minimal "unknown" payload if the controller does not
    expose the full-charge assist feature (older deployments, test doubles),
    so the dashboard API and GUI never crash on missing assist state.
    """

    unknown = _unknown_assist_payload()

    try:
        config = controller.full_charge_assist_config()
        enabled = controller.full_charge_assist_enabled()
        has_battery = bool(controller.full_charge_assist_has_battery(dev, state))
        held_by = controller.full_charge_assist_held_by(dev)
        store = getattr(controller, "battery_full_charge_store", None)
        record = store.get_device_state(dev.name) if store else None
    except Exception:
        # Keep the dashboard stable on legacy deployments / test doubles that
        # do not expose the assist feature, but record the real cause at DEBUG
        # so genuine failures don't vanish silently behind "state unavailable".
        logging.debug(
            "event=dashboard_assist_payload_unavailable device=%s",
            getattr(dev, "name", "?"),
            exc_info=True,
        )
        return unknown

    derived = describe_full_charge_assist_status(
        config, enabled, has_battery, record, now, held_by=held_by
    )

    return {
        "enabled": enabled,
        "has_battery": has_battery,
        **derived,
        "assist_window_days": int(config.get("assist_window_days") or 0),
        "last_full_charge_at": record.get("last_full_charge_at") if record else None,
        "next_due_at": record.get("next_due_at") if record else None,
        "assist_started_at": record.get("assist_started_at") if record else None,
        "restore_pending": bool(record.get("restore_pending")) if record else False,
        "ac_mode_restore_pending": (
            bool(record.get("ac_mode_restore_pending")) if record else False
        ),
        "soc_limit": int(getattr(state, "soc_limit", 0) or 0),
        "ac_mode": int(getattr(state, "ac_mode", 0) or 0),
        "ac_status": int(getattr(state, "ac_status", 0) or 0),
    }


def _started_control_off(controller):
    """Whether the EMS runs on the control-off start (runtime_state.CONTROL_OFF_START_KEY) and control is still off."""

    state = getattr(getattr(controller, "runtime_state", None), "data", None)
    if not isinstance(state, dict) or not state.get(CONTROL_OFF_START_KEY):
        return False
    system = state.get("system") if isinstance(state.get("system"), dict) else {}
    return not safe_bool(system.get("enabled"), False)


def _ac_switches(controller):
    """The devices the AC charging and AC discharging switches let charge and supply the house.

    Asked of the controller's own permission checks, so the Overview shows what
    the next cycle obeys: the AC charging feature switch, each device's switch
    and its model for a charge; each device's switch for a discharge. Only the
    devices with control switched on are counted, as the controller reads that
    switch. The system's own control switch is the status line's, not these.
    ``None`` where the controller cannot answer.
    """

    charge_permitted = getattr(controller, "charge_permitted", None)
    may_discharge = getattr(controller, "device_may_discharge", None)
    checks = (charge_permitted, may_discharge, getattr(controller, "runtime_device_bool", None))
    if not all(callable(check) for check in checks):
        return None

    from ems import config as cfg

    devices = [
        dev
        for dev in controller.devices
        if controller.runtime_device_bool(dev.name, "enabled", True)
    ]
    return {
        "devices": [dev.name for dev in devices],
        "charge": {
            "enabled": cfg.ac_charge_control_enabled(controller.runtime_state),
            "devices": [dev.name for dev in devices if charge_permitted(dev)],
        },
        "discharge": {
            "devices": [dev.name for dev in devices if may_discharge(dev)],
        },
    }


def build_dashboard_snapshot(
    controller,
    load_w,
    states,
    targets,
    effective_targets,
    allocated_total_w,
    effective_total_w,
    *,
    enabled,
    max_total_power,
    min_output_limit,
    night_min_soc_idle=False,
):
    """Build a read-only telemetry snapshot from current EMS runtime data."""

    now_dt = datetime.now().astimezone()
    now = now_dt.astimezone(timezone.utc).isoformat()
    devices = {}
    pv_total_w = 0
    inverter_total_w = 0
    inverter_charge_total_w = 0
    battery_total_w = 0
    soc_values = []
    offline_devices = []
    # Only a device the operator is actually running can stop the statistics:
    # a unit switched off for the season is disabled, and a disabled device is
    # not expected to report. A failed read is not a gap either -- see
    # device_telemetry_is_measured.
    unmeasured_devices = []

    capabilities = getattr(controller, "_dashboard_capabilities", None) or []

    for index, (dev, state) in enumerate(zip(controller.devices, states)):
        name = dev.name
        fields = _state_telemetry_fields(state, _unused_pv_inputs_of(name))
        online = bool(controller.device_online.get(name, True))
        device_enabled = bool(_device_runtime(controller, name, "enabled", True))

        if not online:
            offline_devices.append(name)

        measured = device_telemetry_is_measured(controller, name)
        soc_reported = _reports_soc(state)
        if not (online and measured):
            fields["battery_packs"] = []

        if device_enabled and not measured:
            unmeasured_devices.append(name)

        # An enabled device that went quiet stays in the totals: its whole
        # sample is dropped, so nothing it carries is ever integrated, and the
        # Overview keeps showing what the control loop still calculates with. A
        # disabled one is exempt from dropping the sample, and pays for that by
        # not contributing -- otherwise a unit switched off for the season would
        # have its last reading integrated until the EMS restarts.
        if measured or device_enabled:
            pv_total_w += fields["pv_input_w"]
            inverter_total_w += fields["output_w"]
            inverter_charge_total_w += fields["ac_charge_w"]
            battery_total_w += fields["battery_power_w"]
            if soc_reported:
                soc_values.append(fields["soc"])

        capability = capabilities[index] if index < len(capabilities) else None
        target_w = effective_targets[index] if index < len(effective_targets) else 0
        allocated_target_w = targets[index] if index < len(targets) else 0

        devices[name] = {
            "online": online,
            "enabled": device_enabled,
            **fields,
            "soc_reported": soc_reported,
            "hardware": _device_hardware(name, state, device_model_class(dev)),
            "target_w": _rounded(target_w),
            "allocated_target_w": _rounded(allocated_target_w),
            "capability": (
                {
                    "can_charge": capability.can_charge,
                    "can_discharge": capability.can_discharge,
                    "can_export": capability.can_export,
                    "can_ac_charge": capability.can_ac_charge,
                    "reason": capability.reason,
                }
                if capability
                else None
            ),
            "battery_full_charge_assist": _battery_full_charge_assist_payload(
                controller, dev, state, now_dt
            ),
            "settings": _device_settings_card(controller, dev, state),
        }

    consumers = {}
    consumer_keys = _consumer_keys()
    consumer_tiles, device_tiles = _split_telemetry_only_tiles(
        _telemetry_only_tiles(controller), devices
    )
    for tile in consumer_tiles:
        name = tile["name"]
        online = tile["online"]
        # A consumer is a part of the house load the meter already saw, so
        # it joins no aggregate and no validity flag: it only says where
        # the house's power went. It is keyed by its history key, so a
        # renamed one keeps its energy and its power series.
        key = consumer_keys.get(name, name)
        if key in consumers:
            continue
        power_w = tile["consumer_power_w"]
        consumers[key] = {
            "name": name,
            "online": online,
            "power_w": _rounded(power_w) if online and power_w is not None else None,
        }
    for tile in device_tiles:
        name = tile["name"]
        state = tile["state"]
        online = tile["online"]
        unused_inputs = _unused_pv_inputs_of(name)
        fields = _state_telemetry_fields(state, unused_inputs)

        if not online:
            fields["battery_packs"] = []
            offline_devices.append(name)
            # A telemetry-only device has no enabled switch of its own and it
            # contributes to the aggregates, so it counts. Its status is
            # already time-based: the MQTT runtime calls a snapshot stale only
            # past its own stale_after_seconds. One whose source answered that
            # it is off, an inverter at night, measured its 0 W.
            if not tile.get("measured_offline"):
                unmeasured_devices.append(name)

        pv_total_w += fields["pv_input_w"]
        inverter_total_w += fields["output_w"]
        inverter_charge_total_w += fields["ac_charge_w"]
        battery_total_w += fields["battery_power_w"]
        soc_reported = _tile_reports_soc(tile)
        if soc_reported:
            soc_values.append(fields["soc"])

        devices[name] = {
            "online": online,
            "read_only": True,
            "enabled": True,
            **fields,
            **_tile_fields(tile, unused_inputs),
            "soc_reported": soc_reported,
            "hardware": tile.get("hardware")
            or _device_hardware(
                name, state, profile_energy_class(tile.get("hardware_profile"))
            ),
            "target_w": 0,
            "allocated_target_w": 0,
            "capability": None,
            "battery_full_charge_assist": _unknown_assist_payload(
                "Telemetry-only device is not managed by full-charge assist"
            ),
        }

    grid_power_w = _rounded(load_w)
    grid_power_valid = _grid_reading_is_valid(controller)
    home_load_w = _rounded(
        derive_house_load_w(inverter_total_w, grid_power_w, inverter_charge_total_w)
    )
    average_soc = _rounded(sum(soc_values) / len(soc_values)) if soc_values else 0
    consumer_total_w = _rounded(
        sum(consumer["power_w"] or 0 for consumer in consumers.values())
    )

    winter_active = False
    try:
        from ems import config as cfg

        winter_active = cfg.winter_mode_active(
            datetime.now(),
            controller.runtime_state
        )
    except Exception:
        winter_active = False

    control_explain = _control_explain_payload(controller)
    battery_care_devices = _battery_care_held_devices(control_explain)

    full_charge_assist_active_devices = [
        name
        for name, device in devices.items()
        if device["battery_full_charge_assist"]["status"] == "active"
    ]

    rule_states = {
        "ems_enabled": _bool_rule(enabled),
        "soc_limit_active": _bool_rule(
            any(device["soc_limit"] for device in devices.values()),
            RULE_REASONS["soc_limit_active"]
        ),
        "output_limit_active": _bool_rule(
            any(device["output_limit_w"] > 0 for device in devices.values()),
            RULE_REASONS["output_limit_active"]
        ),
        "winter_soc_mode": _bool_rule(
            winter_active,
            RULE_REASONS["winter_soc_mode"]
        ),
        "battery_care_active": _bool_rule(
            bool(battery_care_devices),
            ", ".join(battery_care_devices)
            if battery_care_devices
            else RULE_REASONS["battery_care_active"]
        ),
        "full_charge_assist_active": _bool_rule(
            bool(full_charge_assist_active_devices),
            ", ".join(full_charge_assist_active_devices)
            if full_charge_assist_active_devices
            else RULE_REASONS["full_charge_assist_active"]
        ),
        "pv_priority_balancing": _bool_rule(
            any(
                float(_device_runtime(controller, name, "pv_priority_factor", 1.0))
                != 1.0
                for name in devices
            ),
            RULE_REASONS["pv_priority_balancing"]
        ),
        "battery_balancing": _bool_rule(
            any(
                abs(device["target_w"] - device["allocated_target_w"]) > 0
                for device in devices.values()
            ),
            RULE_REASONS["battery_balancing"]
        ),
        "night_min_soc_idle": _bool_rule(
            night_min_soc_idle,
            RULE_REASONS["night_min_soc_idle"]
        ),
        "offline_devices": _bool_rule(
            bool(offline_devices),
            ", ".join(offline_devices) if offline_devices else RULE_REASONS["offline_devices"]
        ),
    }

    return {
        "timestamp": now,
        "devices": devices,
        "grid_power_w": grid_power_w,
        "grid_power_valid": grid_power_valid,
        # A silent device keeps its last telemetry, so the aggregates below are
        # a measurement only while every device that is meant to run has
        # answered inside the staleness window. A disabled device does not block
        # them: switching a unit off for the season is an operator decision,
        # not a gap.
        "device_power_valid": not unmeasured_devices,
        "home_load_w": home_load_w,
        "consumers": consumers,
        "consumer_total_w": consumer_total_w,
        # The part of the house load no consumer measured; a consumer read a
        # moment apart from the meter can briefly sum past the house.
        "home_other_w": _rounded(max(0, home_load_w - consumer_total_w)),
        "pv_total_w": _rounded(pv_total_w),
        "inverter_output_w": _rounded(inverter_total_w),
        "inverter_charge_w": _rounded(inverter_charge_total_w),
        "battery_power_w": _rounded(battery_total_w),
        "average_soc": average_soc,
        "controller": {
            "enabled": bool(enabled),
            "started_control_off": _started_control_off(controller),
            "max_total_power_w": _rounded(max_total_power),
            "min_output_limit_w": _rounded(min_output_limit),
            "allocated_target_total_w": _rounded(allocated_total_w),
            "effective_target_total_w": _rounded(effective_total_w),
            "commanded_total_w": _rounded(controller.commanded_total_w),
            "filtered_load_w": _rounded(controller.filtered_load_w),
            "grid_target_w": _rounded(getattr(controller, "grid_target_w", 0) or 0),
            "night_min_soc_idle": bool(night_min_soc_idle),
            # A projection of the cycle's charge direction, never operator
            # state: the regulator's decision is rebuilt every loop and must not
            # become indistinguishable from something a person chose.
            "ac_charging": bool(
                getattr(getattr(controller, "charge_direction", None), "charging", False)
            ),
            "ac_charge_entries_last_hour": len(
                getattr(getattr(controller, "charge_direction", None), "entries", ())
            ),
        },
        "rules": rule_states,
        "ac_switches": _ac_switches(controller),
        "control_explain": control_explain,
    }

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The operating settings in the Admin console.

An operating setting is one an operator changes while the EMS runs; it lives
in ``runtime-state.json``, which the dashboard, ``emsctl`` and the scheduler
write too (docs/developer/settings-operation-store.md). The Admin shows each
as the EMS takes it and writes a change through the same runtime service,
never into ``config.json``. Which settings these are is named once, in
``ems.runtime_commands`` (``OPERATION_SETTING_PATHS``, ``OPERATION_DEVICE_KEYS``).
"""

import copy
import json
import os

from admin.config_runtime_overlap import (
    compute_overlap_provenance,
    device_group,
    device_power_fallback,
    device_state,
    overlap_provenance_for_context,
    read_runtime_state,
    resolve_runtime_state_path,
    runtime_entry_for,
    values_differ,
)
from admin.runtime_convergence import device_holder, write_targets
from ems.read_only_devices import is_read_only_device_config
from ems.config import (
    FORECAST_DEFAULTS,
    apply_runtime_config_defaults,
    forecast_publish_refusal,
    forecast_publish_targets,
    normalize_forecast_config,
    operation_setting_section,
    section_at,
    template_placeholder_paths,
)
from ems.runtime_devices import clean_identity, device_name, device_serial, new_runtime_entry
from ems.zendure_mqtt.builtin_broker import builtin_profile_refs
from ems.runtime_state import PLACEHOLDER_SEEDED_KEY, owned_runtime_device, runtime_reset_pending
from ems.runtime_commands import (
    OPERATION_DEVICE_KEYS,
    FORECAST_LEVEL_PAIR,
    OPERATION_SETTING_PATHS,
    SECTION_REQUIRES,
    RuntimeWriteError,
    build_validation_context,
    refuse_crossed_levels,
    validate_device_values,
    validate_section_values,
    validate_system_values,
)


def operating_values(context, config):
    """Each operating setting as the EMS takes it: ``(features, devices)``.

    ``features`` maps a setting path to its value; ``devices`` maps a config
    device name to its operating device values.
    """

    return operating_from(operating_provenance(context, config))


def operating_provenance(context, config):
    """The overlap provenance the page shows: the config's values alone while a fresh setup's reset is pending.

    That reset sets the present runtime state aside at the next EMS start, so
    the values it holds are not the ones the EMS will run.
    """

    if held_by_config(context, config):
        return compute_overlap_provenance(config, {})
    return overlap_provenance_for_context(context, config)


def operating_from(provenance):
    """The operating values of an overlap provenance map, as ``operating_values`` answers."""

    features = {
        path: provenance[path]["effective_value"]
        for path in OPERATION_SETTING_PATHS
        if path in provenance
    }
    devices = {
        name: {key: entry[key]["effective_value"] for key in OPERATION_DEVICE_KEYS if key in entry}
        for name, entry in (provenance.get("devices") or {}).items()
        if isinstance(entry, dict)
    }
    return features, devices


def operating_powers(provenance, limits=None, unbuilt=frozenset()):
    """The operating values below the hard limits, as the EMS takes them.

    ``{"system.max_total_power": W, "devices": {name: {"max_power": W, "control": bool}}}``:
    the total and each device's power run in the runtime state, below the
    limits ``config.json`` holds, which the Admin edits (Safety tab, Devices);
    ``control`` is a device's control switch, a setting apart from its
    activation in ``config.json``. Shown beside the limit and the activation,
    changed on the dashboard. ``limits``, the validation context of the
    saved config, holds each power at its limit, as the EMS runs it. A device
    the running EMS does not build (``unbuilt``) has no control switch to name.
    """

    limits = limits if isinstance(limits, dict) else {}
    device_limits = limits.get("device_max_power") if isinstance(limits.get("device_max_power"), dict) else {}
    total = provenance.get("system.max_total_power")
    powers = {
        "system.max_total_power": _held(total.get("effective_value") if isinstance(total, dict) else None, limits.get("system_max_total_power")),
    }
    devices = {}
    for name, entry in (provenance.get("devices") or {}).items():
        if not isinstance(entry, dict):
            continue
        power = entry.get("max_power") if isinstance(entry.get("max_power"), dict) else {}
        control = entry.get("enabled") if isinstance(entry.get("enabled"), dict) else {}
        devices[name] = {
            "max_power": _held(power.get("effective_value"), device_limits.get(name)),
            "control": None if name in unbuilt else control.get("effective_value"),
        }
    powers["devices"] = devices
    return powers


OPERATING_BASE_KEY = "operating_base"


def adopt_operating_values(draft, features, devices):
    """Put the operating values into an editable draft in place of the config's.

    The draft also carries them as they were loaded (``operating_base``, on the
    draft for the settings and on each device for its values), so a save
    writes only what this page changed: a value the dashboard, the scheduler
    or ``emsctl`` set after the page loaded is not put back.
    """

    draft.setdefault("features", {}).update(copy.deepcopy(features))
    draft[OPERATING_BASE_KEY] = copy.deepcopy(features)
    for item in draft.get("devices") or []:
        if not isinstance(item, dict):
            continue
        values = devices.get(_device_name(item))
        if values:
            item.update(copy.deepcopy(values))
            item[OPERATING_BASE_KEY] = copy.deepcopy(values)
    return draft


def held_by_config(context, config):
    """Whether every operating value a save changes goes into ``config.json``.

    So while the next EMS start builds the runtime state from the config: a
    fresh setup's reset request still names the installed config, the runtime
    state was first written by a start whose config still held template
    placeholders (``seeded_from_placeholders``), or there is none yet and the
    config still holds them. A live start after it moves the values again.
    """

    try:
        path = resolve_runtime_state_path(context, config)
        if runtime_reset_pending(path, str(context.config_path)):
            return True
        data = read_runtime_state(path)
        if not data and not os.path.exists(path):
            return bool(template_placeholder_paths(apply_runtime_config_defaults(config)))
        return bool(data.get(PLACEHOLDER_SEEDED_KEY))
    except (OSError, AttributeError, TypeError, ValueError):
        return False


def config_held_device_names(context, config):
    """The config devices whose operating values stay in their config entry.

    A device the running EMS keeps no runtime entry for (a new device, one
    that never ran) has nowhere else to keep them: its config entry holds them
    until the next live start moves them (ems.config.move_startup_operating_values).
    Any other device keeps its entry while it stays in the config, switched on
    or off. While a fresh setup's reset is pending, every device's do.
    """

    devices = config.get("devices") if isinstance(config.get("devices"), list) else []
    named = [
        (str(entry.get("name") or "").strip(), entry)
        for entry in devices
        if isinstance(entry, dict) and not is_read_only_device_config(entry) and str(entry.get("name") or "").strip()
    ]
    if held_by_config(context, config):
        return frozenset(name for name, _entry in named)
    try:
        runtime_data = read_runtime_state(resolve_runtime_state_path(context, config))
    except (OSError, AttributeError, TypeError, ValueError):
        runtime_data = {}
    runtime_devices = runtime_data.get("devices") if isinstance(runtime_data.get("devices"), dict) else {}
    return frozenset(name for name, entry in named if runtime_entry_for(entry, config, runtime_devices) is None)


def unbuilt_device_names(context, config):
    """The config devices the running EMS does not build: switched off, read without control, without a runtime entry yet, or not loaded switched on at its start (control snapshot).

    None of them has a control switch to name; a switched-off device's entry
    keeps one for when it is built again (ems.runtime_devices).
    """

    from ems.runtime_devices import device_name, is_built

    devices = config.get("devices") if isinstance(config.get("devices"), list) else []
    off = frozenset(
        device_name(entry)
        for entry in devices
        if isinstance(entry, dict) and not is_read_only_device_config(entry) and device_name(entry) and not is_built(entry)
    )
    running = _running_devices(context, config)
    if running is None:
        return config_held_device_names(context, config) | off
    runtime_devices = _runtime_data(context, config).get("devices")
    runtime_devices = runtime_devices if isinstance(runtime_devices, dict) else {}
    waiting = frozenset(
        device_name(entry)
        for entry in devices
        if isinstance(entry, dict)
        and not is_read_only_device_config(entry)
        and device_name(entry)
        and not _ems_runs(running, owned_runtime_device(runtime_devices, device_name(entry), device_serial(entry)) or device_name(entry))
    )
    return config_held_device_names(context, config) | off | waiting


def operating_feature_edits(draft):
    """The operating settings a draft changes from the values its page loaded, for a save that writes them into the config."""

    features = draft.get("features") if isinstance(draft.get("features"), dict) else {}
    base = draft.get(OPERATING_BASE_KEY)
    return {
        path: value
        for path, value in features.items()
        if path in OPERATION_SETTING_PATHS and isinstance(base, dict) and _edited(base, path, value)
    }


def _edited(base, key, value):
    """Whether this page changed ``key`` from the value it loaded; a draft that carries none changed nothing.

    A page that loaded a value names it in ``base``; a value it does not name
    there (a key the page added) counts as changed.
    """

    return isinstance(base, dict) and (key not in base or values_differ(base[key], value))


def operation_changes(context, current, draft, *, merged=None, resolved=None):
    """What a draft changes of the operating settings: ``(changes, targets, issues)``.

    ``changes`` are diff rows that take effect at once, ``targets`` what
    ``write_operation_changes`` writes, ``issues`` the values the runtime
    service refuses, as validation errors. Only a value this page changed
    from the one it loaded counts (an existing device the page sent without
    the values it loaded changes none), against the value the EMS runs now, and
    within the limits of ``merged``, the config the apply writes. A device is
    the config entry the merge took it for (``resolved``, by draft position),
    so a name the browser saw masked still finds it and a new device under a
    removed one's name finds none, while one the page added that the merge
    matched to an existing device by its serial brings all of its values;
    one whose values its config entry holds (config_held_device_names) is
    left to the merge.
    """

    features, devices = operating_values(context, current)
    held_in_config = config_held_device_names(context, current)
    everything_in_config = held_by_config(context, current)
    if everything_in_config:
        draft = {**draft, "features": {}}
    validation_context = build_validation_context(merged if isinstance(merged, dict) else current, None)
    changes, targets, issues = [], [], []
    drafted = draft.get("features") if isinstance(draft.get("features"), dict) else {}
    base = draft.get(OPERATING_BASE_KEY)
    for path in sorted(OPERATION_SETTING_PATHS & set(drafted)):
        before, after = features.get(path), drafted[path]
        if not _edited(base, path, after) or not values_differ(before, after):
            continue
        section, key = operation_setting_section(path)
        try:
            if section == "system":
                value = validate_system_values({key: after}, validation_context)[key]
                target = (path, "system", None, key, value)
            else:
                value = validate_section_values(section, {key: after})[key]
                target = (path, "section", section, key, value)
        except RuntimeWriteError as exc:
            issues.append({"code": "operating_value_invalid", "message": f"{path}: {exc}"})
            continue
        if not values_differ(before, value):
            continue
        changes.append({"path": path, "before": before, "after": value, "applies_live": True})
        targets.append(target)
    _name_the_moved_place(targets, drafted)
    positions = _config_positions(current)
    names = resolved.get("names", {}) if isinstance(resolved, dict) else None
    placed = resolved.get("placed", {}) if isinstance(resolved, dict) else {}
    runtime_data = _runtime_data(context, current)
    runtime_devices = runtime_data.get("devices") if isinstance(runtime_data.get("devices"), dict) else {}
    running = _running_devices(context, current)
    for position, item in enumerate(draft.get("devices") or []):
        if not isinstance(item, dict) or item.get("removed") is True:
            continue
        name = names.get(position) if names is not None else _device_name(item)
        if names is not None and not name:
            if not everything_in_config and _speaks_for_its_serial(merged, placed.get(position)):
                _returning_device(item, merged["devices"][placed[position]], placed[position], runtime_data, validation_context, changes, targets, issues, running)
            continue
        if item.get("original_name") and not isinstance(item.get(OPERATING_BASE_KEY), dict):
            continue
        known = devices.get(name)
        if not name or known is None or name not in positions or name in held_in_config:
            continue
        added_here = not item.get("original_name")
        for key in sorted(OPERATION_DEVICE_KEYS & set(item)):
            before, after = known.get(key), item[key]
            if not (added_here or _edited(item.get(OPERATING_BASE_KEY), key, after)) or not values_differ(before, after):
                continue
            path = f"devices[{placed.get(position, positions[name])}].{key}"
            try:
                value = validate_device_values(name, {key: after}, validation_context)[key]
            except RuntimeWriteError as exc:
                issues.append({"code": "operating_value_invalid", "message": f"{path}: {exc}"})
                continue
            holder, value = device_holder(current, name, key, value)
            runs_as = owned_runtime_device(runtime_devices, holder[0], holder[1]) or name
            applies_live = _runs_after(merged, current, placed.get(position, positions[name])) and _ems_runs(running, runs_as)
            changes.append({"path": path, "before": before, "after": value, "applies_live": applies_live})
            targets.append((path, "device", holder, key, value))
    issues.extend(required_issues(merged if isinstance(merged, dict) else current, current, features, targets, everything_in_config))
    issues.extend(crossed_level_issues(features, targets, merged if isinstance(merged, dict) else current, current, everything_in_config))
    issues.extend(publish_broker_issues(features, targets, merged if isinstance(merged, dict) else current, current, everything_in_config))
    return changes, crossing_free(targets, features), issues


def crossed_level_issues(features, targets, config=None, current=None, everything_in_config=False):
    """The save refused where it leaves the forecast's day-level chances crossed (``refuse_crossed_levels``).

    Only a save that changes either is checked: the operating values it
    writes (``targets``) over the ones the EMS runs (``features``), or, while
    the config holds every one of them, ``config`` against ``current``.
    """

    if everything_in_config:
        after = section_at(config, "forecast") or {}
        before = section_at(current, "forecast") or {}
        if all(after.get(key) == before.get(key) for key in FORECAST_LEVEL_PAIR):
            return []
        values = {key: after.get(key) for key in FORECAST_LEVEL_PAIR}
    else:
        written = {path: value for path, kind, _holder, _key, value in targets if kind == "section"}
        paths = {key: f"forecast.{key}" for key in FORECAST_LEVEL_PAIR}
        if not set(paths.values()) & set(written):
            return []
        values = {key: written.get(path, features.get(path)) for key, path in paths.items()}
    try:
        refuse_crossed_levels("forecast", {key: value for key, value in values.items() if value is not None})
    except RuntimeWriteError as exc:
        return [{"code": "forecast_levels_crossed", "message": f"forecast: {exc}"}]
    return []


PUBLISH_ENABLED_PATH = "forecast.publish.enabled"
PUBLISH_BROKER_PATH = "forecast.publish.broker"
PUBLISH_REFUSALS = {
    "forecast_publish_broker_missing": "publishing needs a broker",
    "forecast_publish_broker_unknown": "no broker {broker!r} with an address is set up",
    "forecast_publish_broker_invalid": "the connection settings of {broker!r} (TLS, port) are invalid",
    "forecast_publish_broker_is_cloud": "{broker!r} is a Zendure cloud broker, which the forecast does not publish to",
    "forecast_publish_broker_off": "the broker {broker!r} is switched off",
    "forecast_publish_broker_unused": "the EMS keeps the account of {broker!r} only while a device or the grid meter reads from it",
}


def publish_broker_issues(features, targets, config=None, current=None, everything_in_config=False):
    """The save refused where it leaves the forecast publishing to a broker it cannot use (``forecast_publish_refusal``).

    Checked against ``config``, the config the apply writes, with the
    publishing switch and broker as they hold after it: the ones it writes
    (``targets``) over the ones the EMS runs (``features``), or, while the
    config holds every one of them, the config's own. A save that changes
    neither, and leaves a broker as unusable as it found it (written by
    hand), is not refused for it; one that takes away the broker publishing
    uses is.
    """

    if everything_in_config:
        was = normalize_forecast_config(section_at(current, "forecast"))["publish"]
        after = normalize_forecast_config(section_at(config, "forecast"))["publish"]
        was_on, was_broker, on, broker = was["enabled"], was["broker"], after["enabled"], after["broker"]
    else:
        written = {path: value for path, kind, _holder, _key, value in targets if kind == "section"}
        was_on, was_broker = features.get(PUBLISH_ENABLED_PATH) is True, features.get(PUBLISH_BROKER_PATH) or None
        on = written.get(PUBLISH_ENABLED_PATH, was_on) is True
        broker = written.get(PUBLISH_BROKER_PATH, was_broker) or None
    if not on:
        return []
    if broker not in _profiles(config) and broker == builtin_forecast_ref(config):
        return []
    refusal = forecast_publish_refusal(config, broker)
    if refusal is None:
        return []
    if (was_on, was_broker) == (on, broker) and forecast_publish_refusal(current, was_broker) is not None:
        return []
    reason = PUBLISH_REFUSALS.get(refusal, refusal).format(broker=broker)
    return [{
        "code": "forecast_publish_broker_unusable",
        "message": f"{PUBLISH_BROKER_PATH}: {reason}; choose one of the brokers the EMS knows, or switch publishing off",
    }]


def builtin_broker_port(config_dir):
    """The built-in broker's port while it is switched on (``broker.json``), else ``None``."""

    from admin.mqtt_broker import parse_settings
    from ems.zendure_mqtt.builtin_broker import broker_settings_path

    try:
        with open(broker_settings_path(config_dir), encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, ValueError):
        return None
    settings, _issues = parse_settings(document)
    return settings.port if settings is not None and settings.enabled else None


def _profiles(config):
    section = config.get("zendure_mqtt") if isinstance(config, dict) else None
    brokers = section.get("brokers") if isinstance(section, dict) else None
    return brokers if isinstance(brokers, dict) else {}


def builtin_forecast_ref(config):
    """The name a profile for the built-in broker gets when the forecast asks for one: ``ems-mqtt``, or the first free one after it."""

    from ems.zendure_mqtt.builtin_broker import BUILTIN_PROFILE_REF

    taken = set(_profiles(config))
    ref, index = BUILTIN_PROFILE_REF, 1
    while ref in taken:
        index += 1
        ref = f"{BUILTIN_PROFILE_REF}-{index}"
    return ref


def forecast_broker_choices(config, builtin_port=None):
    """The brokers the forecast's publishing offers (``forecast_publish_targets``): ``[{ref, address, builtin}]``.

    A profile that reaches the built-in broker (``builtin_profile_refs``) is
    offered while the broker is switched on (``builtin_port``), never while it
    is off; with none, the
    built-in broker is offered under ``builtin_forecast_ref``, and choosing it
    gives the config that profile (``provision_builtin_forecast_broker``).
    """

    builtin = builtin_profile_refs(config)
    choices = []
    for target in forecast_publish_targets(config):
        own = target["ref"] in builtin
        if own and builtin_port is None:
            continue
        choices.append({"ref": target["ref"], "address": f"{target['host']}:{target['port']}", "builtin": own})
    if builtin_port is not None and not any(item["builtin"] for item in choices):
        choices.insert(0, {"ref": builtin_forecast_ref(config), "address": f":{builtin_port}", "builtin": True})
    return choices


def forecast_builtin_broker(config, builtin_port):
    """What the forecast's section knows of the built-in broker: switched on, and the profile names that reach it or would."""

    return {"on": builtin_port is not None, "refs": sorted(builtin_profile_refs(config) | {builtin_forecast_ref(config)})}


def _forecast_publish_after(context, current, draft, merged):
    """``(on, broker, changed)`` of the forecast's publishing as the save leaves it, ``changed`` where it differs from before."""

    if held_by_config(context, current):
        was = normalize_forecast_config(section_at(current, "forecast"))["publish"]
        after = normalize_forecast_config(section_at(merged, "forecast"))["publish"]
        return after["enabled"], after["broker"], (after["enabled"], after["broker"]) != (was["enabled"], was["broker"])
    drafted = draft.get("features") if isinstance(draft.get("features"), dict) else {}
    features, _devices = operating_values(context, current)
    was_on, was_broker = features.get(PUBLISH_ENABLED_PATH) is True, features.get(PUBLISH_BROKER_PATH) or None
    on = (drafted[PUBLISH_ENABLED_PATH] if PUBLISH_ENABLED_PATH in drafted else was_on) is True
    broker = (drafted[PUBLISH_BROKER_PATH] if PUBLISH_BROKER_PATH in drafted else was_broker) or None
    return on, broker, (on, broker) != (was_on, was_broker)


def provision_builtin_forecast_broker(context, current, draft, merged, issues, address=None):
    """Gives the config the apply writes the built-in broker's profile where the save points the forecast's publishing at it.

    A save that switches publishing on to the built-in broker, or turns it
    there, gets the profile or is refused; one that leaves both as they
    were only puts back a profile that is missing behind a publishing
    already on, and refuses nothing. The profile is the one adding a device found on the built-in
    broker gives (``admin.mqtt_broker.host_address``, its port, the EMS's
    account), under ``builtin_forecast_ref``; the credential staging then
    keeps that account. With the broker switched off, or without its address
    on this network, the save is refused here in words that name the Add-ons
    tab (``publish_broker_issues`` leaves an unprovisioned choice to this
    check).
    """

    from admin.zendure_mqtt_broker_profiles import set_broker_profile
    from ems.zendure_mqtt.builtin_broker import BUILTIN_CREDENTIALS_REF

    on, broker, changed = _forecast_publish_after(context, current, draft, merged)
    if not (on and broker):
        return
    existing = broker in builtin_profile_refs(merged)
    if not existing and broker != builtin_forecast_ref(merged):
        return
    report = issues if changed else []
    port = builtin_broker_port(context.config_path.parent)
    if port is None:
        report.append({
            "code": "forecast_publish_builtin_off",
            "message": f"{PUBLISH_BROKER_PATH}: the built-in MQTT broker is switched off; switch it on under Settings > Add-ons, or choose another broker",
        })
        return
    if existing:
        return
    if address is None:
        from admin.mqtt_broker import host_address

        address = host_address()
    if not address:
        report.append({
            "code": "forecast_publish_builtin_address_unknown",
            "message": f"{PUBLISH_BROKER_PATH}: the built-in broker's address on this network is not known",
        })
        return
    set_broker_profile(merged, broker, {
        "enabled": True,
        "source": "local_mqtt",
        "host": address,
        "port": port,
        "tls": False,
        "credentials_ref": BUILTIN_CREDENTIALS_REF,
    })


def crossing_free(targets, features):
    """The writes in an order whose every step keeps the day-level chances apart.

    Each is written on its own, checked against the other as it stands: the
    poor day's chance goes first where it ends below the good day's chance
    held now, else the good day's.
    """

    unlikely, full = (f"forecast.{key}" for key in FORECAST_LEVEL_PAIR)
    pair = {target[0]: target for target in targets if target[0] in (unlikely, full)}
    if len(pair) < 2:
        return targets
    held = features.get(full)
    held = held if isinstance(held, (int, float)) and not isinstance(held, bool) else FORECAST_DEFAULTS[FORECAST_LEVEL_PAIR[1]]
    order = (unlikely, full) if pair[unlikely][4] < held else (full, unlikely)
    return [target for target in targets if target[0] not in pair] + [pair[path] for path in order]


def required_issues(config, current, features, targets, everything_in_config=False):
    """The save refused where it leaves a section on while the section it needs is off (``SECTION_REQUIRES``).

    The forecast learns from InfluxDB: it is switched on only together with
    InfluxDB, and InfluxDB is switched off only once the forecast is. Checked
    against ``config``, the config the apply writes, with the operating values
    as they hold after it: the ones it writes (``targets``) over the ones the
    EMS runs (``features``), or, while the config holds every one of them, the
    config's own. A save that changes neither switch of a pair already apart
    (written by hand) is not refused for it.
    """

    written = {path: value for path, kind, _holder, _key, value in targets if kind == "section"}
    on_now = build_validation_context(config, None)["sections_on"]
    on_before = build_validation_context(current, None)["sections_on"]
    issues = []
    for section, needed in sorted(SECTION_REQUIRES.items()):
        path = f"{section}.enabled"
        if everything_in_config:
            was = (section_at(current, section) or {}).get("enabled")
            after = (section_at(config, section) or {}).get("enabled")
        else:
            was = features.get(path)
            after = written.get(path, was)
        if after is True and needed not in on_now and (was is not True or needed in on_before):
            issues.append({
                "code": "section_needs_section",
                "message": f"{path}: {section} needs {needed}; switch {needed} on, or {section} off",
            })
    return issues


def _running_devices(context, config):
    """``{name: enabled}`` of the device entries the running EMS read at its start (admin.ems_device_states), or None where no fresh control snapshot says."""

    from admin.ems_device_states import read_snapshot

    try:
        fingerprints = read_snapshot(context, config)["fingerprints"]
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return None
    if fingerprints is None:
        return None
    running = {}
    for item in fingerprints:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            running[name] = running.get(name, False) or item.get("enabled") is True
    return running


def running_runtime_entries(context, config, entries):
    """The runtime entries ``entries`` of devices the running EMS drives now, read switched on at its start; all of them where no fresh control snapshot says.

    A value the mirror writes into another entry takes effect when that
    device runs, not at once: one added by an earlier save, switched on since,
    or switched off.
    """

    running = _running_devices(context, config)
    if running is None:
        return entries
    return {name: entry for name, entry in entries.items() if running.get(name) is True}


def _ems_runs(running, name):
    """Whether the running EMS drives the device it read as ``name``, switched on; taken as so where no snapshot says.

    A device added, or switched on, since it started takes a value written to
    its entry at its next start, not at once.
    """

    return running is None or running.get(name) is True


def _runs_after(merged, current, index):
    """Whether the EMS builds the device at ``index`` of the config the save writes, so a value written to its entry takes effect at once.

    A switched-off device's entry takes the value now, for when it runs again.
    """

    from ems.runtime_devices import is_built

    config = merged if isinstance(merged, dict) else current
    devices = config.get("devices") if isinstance(config.get("devices"), list) else []
    return 0 <= index < len(devices) and is_built(devices[index])


def _returning_device(item, device, index, runtime_data, validation_context, changes, targets, issues, running=None):
    """A device the draft adds whose serial the runtime state still holds values for.

    Removed and added back without an EMS start in between, its serial still
    owns a runtime entry, which the next start keeps; those values would win
    over what was typed for it, so the typed values go there too. The device
    is the entry the merge wrote for ``item`` (``device``), so its name and
    serial are the ones the next start reads, whatever the browser saw masked.
    """

    group = device_group(device)
    if group is None or group[0] != "serial" or index is None:
        return
    name, identity = str(device.get("name") or "").strip(), group[1]
    runtime_devices = runtime_data.get("devices") if isinstance(runtime_data.get("devices"), dict) else {}
    entry = owned_runtime_device(runtime_devices, name, identity)
    if entry is None or (runtime_devices.get(entry) or {}).get("identity") != identity:
        return
    held = runtime_devices.get(entry)
    if not isinstance(held, dict) or not held:
        return
    for key in sorted(OPERATION_DEVICE_KEYS & set(item)):
        before, after = held.get(key), item[key]
        if not values_differ(before, after):
            continue
        path = f"devices[{index}].{key}"
        try:
            value = validate_device_values(name, {key: after}, validation_context)[key]
        except RuntimeWriteError as exc:
            issues.append({"code": "operating_value_invalid", "message": f"{path}: {exc}"})
            continue
        changes.append({"path": path, "before": before, "after": value, "applies_live": _ems_runs(running, entry)})
        targets.append((path, "device", (name, identity, None), key, value))


def new_device_entries(context, current, draft, *, merged, resolved):
    """The runtime entries an apply creates before it writes ``merged``: ``([(index, name, identity, values)], issues)``.

    docs/developer/settings-operation-store.md: a device the draft adds that
    owns no runtime entry gets one from the Admin, with its operating values
    (ems.runtime_devices.new_runtime_entry), and its config entry keeps none
    (without_entry_values). Not while a setup reset is pending
    (held_by_config) or while ``runtime-state.json`` exists but cannot be
    read (no writer replaces it; the EMS runs on its last good copy), not
    for a device whose serial an entry already carries (the next start
    follows that entry), and not for a device whose name an entry of another
    device holds, one renamed or removed since the EMS started included:
    until its next start the running EMS drives that device under that name,
    so this one keeps its values in its config entry until its own start. A device added back whose serial still owns an entry is
    _returning_device's. ``issues`` are the values the runtime service
    refuses, as validation errors.
    """

    if not isinstance(merged, dict) or not isinstance(merged.get("devices"), list) or held_by_config(context, current):
        return [], []
    if _runtime_file_unreadable(context, current):
        return [], []
    names = resolved.get("names", {}) if isinstance(resolved, dict) else {}
    placed = resolved.get("placed", {}) if isinstance(resolved, dict) else {}
    runtime_devices = _runtime_data(context, current).get("devices")
    runtime_devices = runtime_devices if isinstance(runtime_devices, dict) else {}
    validation_context = build_validation_context(merged, None)
    fallback = device_power_fallback(merged)
    entries, issues = [], []
    for position, item in enumerate(draft.get("devices") or []):
        if not isinstance(item, dict) or item.get("removed") is True or names.get(position):
            continue
        index = placed.get(position)
        if not _speaks_for_its_serial(merged, index):
            continue
        device = merged["devices"][index]
        name, identity = device_name(device), device_serial(device)
        carried = identity is not None and any(
            isinstance(state, dict) and clean_identity(state.get("identity")) == identity for state in runtime_devices.values()
        )
        if not name or name in runtime_devices or carried:
            continue
        values = new_runtime_entry(device, fallback)
        try:
            validate_device_values(name, {key: value for key, value in values.items() if key != "identity"}, validation_context)
        except RuntimeWriteError as exc:
            issues.append({"code": "operating_value_invalid", "message": f"devices[{index}]: {exc}"})
            continue
        entries.append((index, name, identity, values))
    return entries, issues


def without_entry_values(merged, entries):
    """``merged`` without the operating values ``entries`` (new_device_entries) carry into the runtime state."""

    from ems.config import held_operating_device_values

    if not entries:
        return merged
    stripped = copy.deepcopy(merged)
    for index, _name, _identity, _values in entries:
        device = stripped["devices"][index]
        for key in held_operating_device_values(device):
            del device[key]
    return stripped


def _speaks_for_its_serial(merged, index):
    """Whether the device the merge placed at ``index`` is the one the next EMS start builds for its serial.

    A switched-off copy of a running device's entry is not: its values never
    reach the runtime entry of the device it copies.
    """

    devices = merged.get("devices") if isinstance(merged, dict) and isinstance(merged.get("devices"), list) else []
    if index is None or not 0 <= index < len(devices) or not isinstance(devices[index], dict):
        return False
    group = device_group(devices[index])
    state = device_state(merged, group) if group is not None else None
    return state is not None and state[0] is devices[index]


def _runtime_file_unreadable(context, config):
    """Whether ``runtime-state.json`` exists but holds no JSON object a writer could replace."""

    try:
        path = resolve_runtime_state_path(context, config)
    except (OSError, AttributeError, TypeError, ValueError):
        return False
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return True
    return not isinstance(data, dict)


def _runtime_data(context, config):
    try:
        return read_runtime_state(resolve_runtime_state_path(context, config))
    except (OSError, AttributeError, TypeError, ValueError):
        return {}


PLACE_PATHS = ("forecast.latitude", "forecast.longitude")
PLACE_NAME_PATH = "forecast.place_name"


def _name_the_moved_place(targets, drafted):
    """A write that moves the forecast's place names it after the coordinates, even a name that reads the same.

    The runtime service clears the name of a place a coordinate write moves
    (ems.runtime_commands.forget_moved_place_name); a pick of another place
    of the same name changes no name, so the apply would lose it.
    """

    written = {target[0] for target in targets}
    if PLACE_NAME_PATH in written or not written & set(PLACE_PATHS) or PLACE_NAME_PATH not in drafted:
        return
    try:
        name = validate_section_values("forecast", {"place_name": drafted[PLACE_NAME_PATH]})["place_name"]
    except RuntimeWriteError:
        return
    if name is not None:
        targets.append((PLACE_NAME_PATH, "section", "forecast", "place_name", name))


def write_operation_changes(context, config, targets):
    """Write the operating changes of an apply through the runtime service."""

    return write_targets(context, config, targets, create=True)


def _held(value, limit):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or isinstance(limit, bool) or not isinstance(limit, (int, float)):
        return value
    return min(value, limit)


def _device_name(item):
    return str(item.get("original_name") or item.get("name") or "").strip()


def _config_positions(config):
    devices = config.get("devices") if isinstance(config.get("devices"), list) else []
    return {
        str(device.get("name") or "").strip(): index
        for index, device in enumerate(devices)
        if isinstance(device, dict) and str(device.get("name") or "").strip()
    }

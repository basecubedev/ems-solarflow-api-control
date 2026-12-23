# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``emsctl settings``, ``get`` and ``set``: every setting by its name, whichever file holds it.

An operating value (docs/developer/settings-operation-store.md) lives in the
runtime state. It is read there and written through ``ems.runtime_commands``,
the one command path the dashboard, the Admin console and the scheduler take,
so it is checked by the same rules and the running EMS takes it at its next
cycle. An installation value lives in ``config.json`` and takes effect at the
next start: ``get`` reads it there, and ``set`` names that place and writes
nothing -- but for the installation values ``CONFIG_SET_NAMES``, which it
writes into ``config.json`` by the Admin console's rules (ems.config_mutation,
the maintenance policy) and the one config writer
(ems.config.write_config_json_atomic).

A name follows the file that holds the value: ``system.deadband``,
``system.output_control.ramp_up_w_per_cycle``, ``winter.months``,
``devices.WR1.ac_charge_enabled``, ``grid_meter.ip``. The list of operating
values is the writer's whitelist itself, so a setting added there is offered
here without a second list. Import-side-effect-free.
"""

import difflib
import json
from dataclasses import dataclass

from ems import diagnostics_section, frost_recorder
from ems.zendure import device_settings
from ems import runtime_commands as rc
from ems import storage as storage_mod
from ems import value_rules
from ems.config import section_at
from ems.config_catalog import get_config_feature_field_index, is_secret_catalog_field
from ems.config_init import SECRET_KEYS, redacted_config
from ems.runtime_state import kept_runtime_state
from ems.zendure_mqtt.config_entries import config_entry_enabled

OPERATION = "operation"
INSTALLATION = "installation"
REDACTED = "<redacted>"
UNSET = "-"
CLEARABLE_KINDS = ("coordinate", "name_or_none", "url_or_none")
CONFIG_SET_NAMES = frozenset({"system.timezone", "storage.live_dir"})
_MISSING = object()


class SettingError(ValueError):
    pass


@dataclass(frozen=True)
class Setting:
    """One operating value: its name, the runtime scope that holds it and the writer's rule for it."""

    name: str
    scope: str
    key: str
    kind: str
    rule: object
    device: str | None = None

    @property
    def catalog_key(self):
        return f"{'devices[]' if self.scope == 'devices' else self.scope}.{self.key}"


def runtime_device_names(runtime_data):
    devices = runtime_data.get("devices") if isinstance(runtime_data, dict) else None
    return [name for name, entry in devices.items() if isinstance(entry, dict)] if isinstance(devices, dict) else []


def operating_settings(runtime_data, validation_context=None):
    """Every operating value the runtime state can hold, in the order the writer's tables name them."""

    settings = [
        Setting(f"system.{key}", "system", key, kind, rule)
        for key, (kind, rule) in rc.writable_fields("system", validation_context=validation_context).items()
    ]
    for section in rc.SECTION_FIELDS:
        settings.extend(
            Setting(f"{section}.{key}", section, key, kind, rule)
            for key, (kind, rule) in rc.writable_fields(section).items()
        )
    for device in runtime_device_names(runtime_data):
        settings.extend(
            Setting(f"devices.{device}.{key}", "devices", key, kind, rule, device)
            for key, (kind, rule) in rc.writable_fields(
                "devices", device=device, validation_context=validation_context
            ).items()
        )
    return settings


def find_setting(name, runtime_data, validation_context=None):
    return next(
        (setting for setting in operating_settings(runtime_data, validation_context) if setting.name == name),
        None,
    )


def current_value(setting, runtime_data):
    if setting.scope == "devices":
        block = (runtime_data.get("devices") or {}).get(setting.device)
    else:
        block = section_at(runtime_data, setting.scope)
    return block.get(setting.key) if isinstance(block, dict) else None


def catalog_default(setting):
    field = get_config_feature_field_index().get(setting.catalog_key) or {}
    if field.get("installation_value") or "default" not in field:
        return _MISSING
    return field["default"]


def shown(kind, value):
    """A value as ``settings`` and ``get`` print it, in the words ``set`` takes."""

    if value is _MISSING:
        return "-"
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None:
        if kind == "setting":
            return device_settings.UNMANAGED
        if kind == "int_or_max":
            return rc.DEVICE_MAXIMUM
        return UNSET
    if kind == "month_list" and isinstance(value, list):
        return ",".join(str(month) for month in value)
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    if isinstance(value, float):
        return _number(value)
    return str(value)


def allowed(kind, rule):
    """What ``set`` accepts for a value, as one line."""

    if kind == "bool":
        return "on|off"
    if kind in ("int", "float"):
        return f"{_number(rule[0])}..{_number(rule[1])}"
    if kind == "int_or_max":
        return f"{_number(rule[0])}..{_number(rule[1])}|{rc.DEVICE_MAXIMUM}"
    if kind == "enum":
        return "|".join(rule)
    if kind == "month_list":
        return f"months {rule[0]}..{rule[1]}"
    if kind == "time":
        return "HH:MM"
    if kind == "setting":
        return "|".join((*rule, device_settings.UNMANAGED))
    if kind == "coordinate":
        return f"-{_number(rule)}..{_number(rule)}|{UNSET}"
    if kind == "name_or_none":
        return f"name|{UNSET}"
    if kind == "url_or_none":
        return f"https://...|{UNSET}"
    return ""


def _number(value):
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def describe_operating(setting, runtime_data):
    default = catalog_default(setting)
    value = current_value(setting, runtime_data)
    return {
        "name": setting.name,
        "kind": OPERATION,
        "value": value,
        "shown": shown(setting.kind, value),
        "allowed": allowed(setting.kind, setting.rule),
        "default": None if default is _MISSING else default,
        "default_shown": shown(setting.kind, default),
    }


def settings_rows(runtime_data, validation_context=None, prefix="", config=None):
    """Each operating value whose name starts with ``prefix``, described as ``settings`` lists it.

    A device's value also says whether ``config.json`` switches the device
    off (config_activation).
    """

    prefix = str(prefix or "").strip().rstrip(".")
    rows = []
    for setting in operating_settings(runtime_data, validation_context):
        if prefix and not _under(prefix, setting):
            continue
        row = describe_operating(setting, runtime_data)
        if setting.scope == "devices":
            row["device"] = setting.device
            row["device_active"] = config_activation(setting.device, config or {}, runtime_data)
        rows.append(row)
    if prefix and not rows:
        raise SettingError(f"no operating value is named {prefix} or starts with it{_suggestion(prefix, runtime_data, {}, validation_context)}")
    return rows


def installation_value(name, config):
    """The value ``config.json`` holds under ``name``, its catalogue field, and whether the file holds one."""

    index = get_config_feature_field_index()
    path, catalog_key = _config_path(name, config)
    if path is None:
        return _MISSING, None
    value = config
    for part in path:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and isinstance(part, int):
            value = value[part]
        else:
            value = _MISSING
            break
    field = index.get(catalog_key)
    if value is _MISSING and field is None:
        return _MISSING, None
    if any(str(part).startswith("_comment") for part in path):
        return _MISSING, None
    return value, field or {}


def _config_path(name, config):
    parts = str(name).split(".")
    if parts[0] != "devices":
        return parts, name
    devices = config.get("devices") if isinstance(config, dict) else None
    best = None
    for position, entry in enumerate(devices if isinstance(devices, list) else []):
        device = entry.get("name") if isinstance(entry, dict) else None
        if (
            isinstance(device, str)
            and str(name).startswith(f"devices.{device}.")
            and (best is None or len(device) > len(best[1]))
        ):
            best = (position, device)
    if best is None:
        return None, None
    rest = str(name)[len(f"devices.{best[1]}."):].split(".")
    return ["devices", best[0], *rest], "devices[]." + ".".join(rest)


def config_activation(device, config, runtime_data):
    """Whether ``config.json`` activates the device a runtime entry belongs to.

    Its ``devices[].enabled``, a setting apart from the runtime control
    switch of the same name: a device switched off there is not read, shown or
    controlled, whatever its runtime entry says. The entry is found by name,
    else by the serial the runtime entry carries; one the config does not name
    counts as active.
    """

    devices = config.get("devices") if isinstance(config, dict) and isinstance(config.get("devices"), list) else []
    entry = (runtime_data.get("devices") or {}).get(device) if isinstance(runtime_data, dict) else None
    identity = entry.get("identity") if isinstance(entry, dict) else None
    named = [item for item in devices if isinstance(item, dict) and item.get("name") == device]
    if not named and identity:
        named = [item for item in devices if isinstance(item, dict) and item.get("sn") == identity]
    return config_entry_enabled(named[0]) if named else True


def describe(name, runtime_data, config, validation_context=None):
    """What ``get`` prints for ``name``: an operating value, an installation value, or a refusal naming close ones."""

    name = str(name or "").strip()
    setting = find_setting(name, runtime_data, validation_context)
    if setting is not None:
        row = describe_operating(setting, runtime_data)
        limit = _installation_limit(setting, config, validation_context)
        if limit is not None:
            row["limit"] = limit
        if setting.scope == "devices":
            row["device_active"] = config_activation(setting.device, config, runtime_data)
        return row
    if _operating_group(name, runtime_data, validation_context):
        raise SettingError(f"{name} is a group of operating values: emsctl settings {name} lists them")
    value, field = installation_value(name, config)
    if field is None:
        _refuse_unknown(name, runtime_data, config, validation_context)
    if isinstance(value, dict):
        keys = ", ".join(key for key in value if not str(key).startswith("_comment"))
        raise SettingError(f"{name} is a group of installation values: emsctl get {name}.<name> reads one of {keys}")
    secret = is_secret_catalog_field(field) or name.rsplit(".", 1)[-1].lower() in SECRET_KEYS
    legacy_value, held_under = _legacy_storage_value(name, config)
    if not held_under:
        legacy_value, held_under = diagnostics_section.legacy_value(config, name)
    held_in_runtime = False
    if not held_under:
        legacy_value, held_under = _runtime_storage_choice(name, runtime_data, config)
        held_in_runtime = bool(held_under)
    if held_under:
        value = legacy_value
    held = value is not _MISSING
    if held and secret and value not in (None, ""):
        value = REDACTED
    elif isinstance(value, list):
        value = redacted_config(value)
    default = _MISSING if field.get("installation_value") else field.get("default", _MISSING)
    row = {
        "name": name,
        "kind": INSTALLATION,
        "value": value if held else None,
        "shown": shown(None, value) if held else "(not set)",
        "default": None if default is _MISSING or secret else default,
        "default_shown": "-" if secret else shown(None, default),
    }
    if held_under:
        row["held_under"] = held_under
        row["held_in_runtime"] = held_in_runtime
    return row


def _runtime_storage_choice(name, runtime_data, config):
    """A storage choice an earlier build kept in the runtime state, and its key there, where ``config.json`` names none.

    "Names none" and the value read as the EMS reads them
    (ems.storage.setting, ems.frost_recorder.chosen_location).

    The frost trace's place (``storage.frost_trace_location``), which builds of
    main before it kept as ``diagnostics.frost_recorder_location``; the EMS
    uses that one until the storage section names a place
    (ems.frost_recorder.chosen_location). ``(None, None)`` otherwise.
    """

    for (section_name, key), moved in storage_mod.MOVED_SETTINGS:
        if name != f"{storage_mod.STORAGE_SECTION}.{moved}" or storage_mod.setting(config, moved) is not None:
            continue
        section = runtime_data.get(section_name) if isinstance(runtime_data, dict) else None
        value = section.get(key) if isinstance(section, dict) else None
        if value in frost_recorder.LOCATIONS:
            return value, f"{section_name}.{key}"
    return None, None


def _legacy_storage_value(name, config):
    """A storage path ``config`` still holds under the key an older release kept it in, and that key.

    The EMS runs it (ems.storage.configured) until a config upgrade moves it
    into ``storage``; (None, None) where ``storage`` names the path itself or
    no older key holds one.
    """

    section, _, key = str(name).partition(".")
    target = storage_mod.TARGET.get(key) if section == storage_mod.STORAGE_SECTION else None
    if target is None or not target.legacy:
        return None, None
    stored = config.get(storage_mod.STORAGE_SECTION) if isinstance(config, dict) else None
    own = stored.get(key) if isinstance(stored, dict) else None
    if isinstance(own, str) and own.strip():
        return None, None
    value = storage_mod.configured(config, key)
    return (value, ".".join(target.legacy)) if value else (None, None)


def _installation_limit(setting, config, validation_context):
    """The installation cap above an operating power value, which only the config sets."""

    limits = rc.effective_limits(validation_context)
    if setting.scope == "system" and setting.key in rc.CAP_PAIRED_SYSTEM_KEYS:
        return limits["system"].get(setting.key)
    if setting.scope == "devices" and setting.key == "max_power":
        return limits["devices"].get(setting.device, limits["fallback_device_max_power"])
    return None


def parsed(setting, text):
    """The value ``set`` hands the writer: a switch's words as the one check reads them (ems.value_rules), ``-`` as no value where one may be unset, any other text as typed."""

    if setting.kind in CLEARABLE_KINDS and value_rules.trimmed(str(text)) == UNSET:
        return None
    if setting.kind != "bool":
        return text
    checked = value_rules.check({"type": "boolean", "required": True}, str(text))
    if checked.problem is not None:
        raise SettingError(f"set {setting.name}: the value must be on or off")
    return checked.value


def set_value(runtime_state, config, name, text, validation_context=None, *, config_path):
    """Write one operating value through the runtime command path; refuse an installation value.

    Answers the value before and after; whether the next EMS start keeps the
    runtime state (ems.runtime_state.kept_runtime_state) or builds it afresh
    from ``config.json`` and drops the value; and, for a device's value,
    whether ``config.json`` switches the device off.
    """

    name = str(name or "").strip()
    data = runtime_state.snapshot()
    setting = find_setting(name, data, validation_context)
    if setting is None:
        if _operating_group(name, data, validation_context):
            raise SettingError(
                f"{name} is a group of operating values: set takes one of them; emsctl settings {name} lists them"
            )
        _value, field = installation_value(name, config)
        if field is None:
            _refuse_unknown(name, data, config, validation_context)
        if name in CONFIG_SET_NAMES:
            return set_installation_value(config, name, text, config_path=config_path)
        raise SettingError(
            f"{name} is an installation value: it lives in {config_path} and takes effect at the "
            "next EMS start. Change it there or in the Admin console; nothing was changed."
        )
    value = parsed(setting, text)
    before = current_value(setting, data)
    payload = {setting.key: value}
    try:
        if setting.scope == "system":
            rc.apply_system_update(runtime_state, payload, validation_context, source="emsctl")
        elif setting.scope == "devices":
            rc.apply_device_update(runtime_state, setting.device, payload, validation_context, source="emsctl")
        else:
            rc.apply_section_update(runtime_state, setting.scope, payload, validation_context, source="emsctl")
    except rc.RuntimeWriteError as exc:
        raise SettingError(f"set {name}: {exc}") from exc
    after_data = runtime_state.snapshot()
    return {
        "name": name,
        "before": shown(setting.kind, before),
        "after": shown(setting.kind, current_value(setting, after_data)),
        "dropped": kept_runtime_state(runtime_state.path, config_path) is None,
        "device_active": (
            config_activation(setting.device, config, after_data) if setting.scope == "devices" else True
        ),
    }


def set_installation_value(config, name, text, *, config_path, base_dir=None):
    """Write one of ``CONFIG_SET_NAMES`` into ``config.json`` as an Admin save would; ``-`` empties it.

    The file is read again and must still be the config emsctl read; it is
    backed up first (the startup upgrade's automatic config backup) and
    written in its own key order and blank lines, and refused where it
    changed in between. Answers as ``set_value`` does, with ``installation``
    true: the value takes effect at the next EMS start.
    """

    from ems import config as config_mod
    from ems.config_mutation import _MISSING as ABSENT
    from ems.config_mutation import MAINTENANCE_POLICY, ConfigChange, apply_config_changes, copy_config, get_config_path
    from ems.paths import BASE_DIR

    try:
        with open(config_path, encoding="utf-8") as handle:
            raw = handle.read()
        current = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise SettingError(f"set {name}: {config_path} cannot be read ({exc}); nothing was changed") from exc
    if current != config:
        raise SettingError(f"set {name}: {config_path} changed since emsctl read it; nothing was changed, run it again")
    value = "" if value_rules.trimmed(str(text)) == UNSET else text
    updated = copy_config(current)
    before = get_config_path(current, name)
    result = apply_config_changes(updated, [ConfigChange(name, value)], MAINTENANCE_POLICY)
    refused = [issue.message for issue in result.issues]
    if refused:
        raise SettingError(f"set {name}: {'; '.join(refused)}")
    if result.applied_changes:
        try:
            config_mod._create_startup_config_backup(current, config_path, base_dir or BASE_DIR)
        except Exception as exc:
            raise SettingError(f"set {name}: no backup of {config_path} could be made ({exc}); nothing was changed") from exc
        with open(config_path, encoding="utf-8") as handle:
            if handle.read() != raw:
                raise SettingError(f"set {name}: {config_path} changed while emsctl wrote it; nothing was changed, run it again")
        config_mod.write_config_json_atomic(config_path, updated, layout=config_mod._own_layout(raw))
    after = get_config_path(updated, name)
    return {
        "name": name,
        "before": shown("text", _MISSING if before is ABSENT or before in (None, "") else before),
        "after": shown("text", _MISSING if after is ABSENT or after in (None, "") else after),
        "dropped": False,
        "device_active": True,
        "installation": True,
        "outside_data": name == "storage.live_dir" and not storage_mod.live_dir_in_data(None if after is ABSENT else after),
    }


def _under(prefix, setting):
    """Whether ``setting`` is ``prefix`` or in the group it names; a device's group is its whole name, dots and all."""

    if setting.name == prefix:
        return True
    if setting.scope == "devices":
        return prefix in ("devices", f"devices.{setting.device}")
    return setting.name.startswith(prefix + ".")


def _operating_group(name, runtime_data, validation_context):
    name = name.rstrip(".")
    return any(
        setting.name != name and _under(name, setting)
        for setting in operating_settings(runtime_data, validation_context)
    )


def _refuse_unknown(name, runtime_data, config, validation_context):
    raise SettingError(f"unknown setting {name}{_suggestion(name, runtime_data, config, validation_context)}")


def setting_names(device_names):
    """Every operating value's name for these devices, as ``set`` takes them."""

    return [setting.name for setting in operating_settings({"devices": {name: {} for name in device_names}})]


def group_names(device_names):
    """The groups ``settings`` takes: the system, each section, the devices and each device."""

    return ["system", *rc.SECTION_FIELDS, "devices", *(f"devices.{name}" for name in device_names)]


def installation_names(config):
    """The names ``get`` reads from ``config.json``: the catalogue's, each device's under its own name."""

    keys = [key for key in get_config_feature_field_index() if not _commentary(key)]
    devices = config.get("devices") if isinstance(config, dict) and isinstance(config.get("devices"), list) else []
    names = [key for key in keys if not key.startswith("devices[]")]
    names.extend(
        f"devices.{entry['name']}.{key[len('devices[].'):]}"
        for entry in devices
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]
        for key in keys
        if key.startswith("devices[].")
    )
    return names


def value_words(device_names):
    """The fixed words ``set`` takes, each set of them with the names of the values that take it.

    A switch takes on or off, a choice its choices, a device setting its
    words or unmanaged, a device's AC charge power ``max``; a number or a
    time has no fixed words.
    """

    words = {}
    for setting in operating_settings({"devices": {name: {} for name in device_names}}):
        if setting.kind == "bool":
            choice = ("on", "off")
        elif setting.kind == "enum":
            choice = tuple(setting.rule)
        elif setting.kind == "setting":
            choice = (*setting.rule, device_settings.UNMANAGED)
        elif setting.kind == "int_or_max":
            choice = (rc.DEVICE_MAXIMUM,)
        else:
            continue
        words.setdefault(choice, []).append(setting.name)
    return words


def _commentary(key):
    return any(part.startswith("_comment") for part in str(key).split("."))


def _suggestion(name, runtime_data, config, validation_context):
    names = [setting.name for setting in operating_settings(runtime_data, validation_context)]
    names.extend(
        key for key in get_config_feature_field_index()
        if not key.startswith("devices[]") and not key.split(".")[-1].startswith("_comment")
    )
    last = str(name).rsplit(".", 1)[-1]
    close = [candidate for candidate in names if candidate.rsplit(".", 1)[-1] == last]
    close.extend(difflib.get_close_matches(str(name), names, n=3, cutoff=0.6))
    close = list(dict.fromkeys(close))[:5]
    hint = "; emsctl settings lists every operating value"
    return f"; did you mean {', '.join(close)}{hint}" if close else hint

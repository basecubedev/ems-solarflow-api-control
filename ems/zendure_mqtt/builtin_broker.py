# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the EMS knows about the built-in MQTT broker, which the Admin owns.

The Admin switches the broker and writes ``config/mqtt/broker.json``; the EMS
only reads that file to say whether the broker is on, and sees the broker
itself as an ordinary local MQTT profile named ``ems-mqtt``. The names here are
the one place both sides take them from. Import-side-effect-free.
"""

import json
import os
import time
from collections.abc import Mapping

from ems.config import grid_meter_mqtt_settings
from ems.paths import ZENDURE_MQTT_STATUS_FILENAME, configured_live_dir, readable_live_file
from ems.zendure_mqtt.config_entries import config_entry_enabled, zendure_mqtt_broker_ref

BUILTIN_PROFILE_REF = "ems-mqtt"
BUILTIN_CREDENTIALS_REF = "ems-mqtt"
BROKER_SETTINGS_PARTS = ("mqtt", "broker.json")
MAPPINGS_PARTS = ("mqtt", "mappings.json")
MAPPING_STATUS_PARTS = ("mqtt-mapping", "status.json")
MAPPING_STATUS_STALE_SECONDS = 120
EMS_STATUS_STALE_SECONDS = 120
BUILTIN_BROKER_STATES = ("off", "on", "connected", "not_connected", "unknown")
NATIVE_TOPIC_ROOTS = ("iot", "Zendure", "")
NATIVE_TOPIC_TREES = tuple(f"{root}/#" for root in NATIVE_TOPIC_ROOTS)
EMS_COMMAND_TOPICS = ("iot/+/+/properties/write", "iot/+/+/function/invoke")
FORECAST_TOPIC_ROOT = "ems-forecast"
_UNREADABLE = object()


def broker_settings_path(config_dir) -> str:
    return os.path.join(str(config_dir), *BROKER_SETTINGS_PARTS)


def mappings_path(config_dir) -> str:
    return os.path.join(str(config_dir), *MAPPINGS_PARTS)


def mapping_status_path(data_dir) -> str:
    return os.path.join(str(data_dir), *MAPPING_STATUS_PARTS)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return _UNREADABLE


def broker_enabled(config_dir) -> bool | None:
    """``True``/``False`` from ``broker.json``; no file is off; an unreadable file is ``None``."""

    document = _read_json(broker_settings_path(config_dir))
    if document is None:
        return False
    if not isinstance(document, Mapping):
        return None
    enabled = document.get("enabled", False)
    return enabled if isinstance(enabled, bool) else None


def builtin_profile_refs(config) -> set[str]:
    """The profiles that reach the built-in broker: by its account, or by its name holding no other account.

    Adding a mapped device through discovery mints a local profile of its own
    name; the account the Admin gave the EMS is what marks it as this broker.
    The name ``ems-mqtt`` is reserved for it, so a profile of that name counts
    too, unless it holds another account (a ``credentials_ref`` or a user
    name of its own): then it is someone's own broker.
    """

    if not isinstance(config, Mapping):
        return set()
    section = config.get("zendure_mqtt")
    brokers = section.get("brokers") if isinstance(section, Mapping) else None
    if not isinstance(brokers, Mapping):
        return set()
    refs = set()
    for ref, profile in brokers.items():
        profile = profile if isinstance(profile, Mapping) else {}
        account = profile.get("credentials_ref")
        if account == BUILTIN_CREDENTIALS_REF or (ref == BUILTIN_PROFILE_REF and not account and not profile.get("username")):
            refs.add(str(ref))
    return refs


def builtin_broker_refs(config) -> set[str]:
    """The broker references that mean the built-in broker: its profiles (``builtin_profile_refs``), and its reserved name while no profile has it."""

    section = config.get("zendure_mqtt") if isinstance(config, Mapping) else None
    brokers = section.get("brokers") if isinstance(section, Mapping) else None
    refs = builtin_profile_refs(config)
    return refs if isinstance(brokers, Mapping) and BUILTIN_PROFILE_REF in brokers else refs | {BUILTIN_PROFILE_REF}


def builtin_profile_configured(config) -> bool:
    return bool(builtin_profile_refs(config))


def _runtime_data(config, config_dir, install_root=None, runtime_path=None):
    from ems.runtime_state import read_runtime_data, runtime_state_path_under

    try:
        path = runtime_path or runtime_state_path_under(install_root or _install_root(config_dir), config)
        return read_runtime_data(path)
    except (OSError, TypeError, ValueError):
        return None


def forecast_publishes_here(config, config_dir, *, install_root=None, runtime_path=None) -> bool:
    """Whether the forecast publishes to the built-in broker, as its operating values say (``ems.config.forecast_over``).

    The operating values are read from ``runtime_path``, else from the
    runtime-state file under ``install_root`` (as in builtin_broker_view),
    else under the config directory's parent.
    """

    from ems.config import forecast_over

    if not isinstance(config, Mapping) or not config_dir:
        return False
    runtime = _runtime_data(config, config_dir, install_root, runtime_path)
    settings = forecast_over(config.get("forecast"), runtime if isinstance(runtime, Mapping) else None)
    publish = settings["publish"]
    refs = builtin_broker_refs(config)
    return settings["enabled"] is True and publish["enabled"] is True and publish["broker"] in refs


def builtin_profile_users(config, config_dir=None, *, install_root=None, runtime_path=None) -> list[str]:
    """Names of the active devices and the grid meter that read from ``ems-mqtt``, and ``forecast`` where it publishes there (with ``config_dir``; ``install_root`` and ``runtime_path`` as in forecast_publishes_here)."""

    if not isinstance(config, Mapping):
        return []
    refs = builtin_broker_refs(config)
    users = []
    devices = config.get("devices")
    for index, item in enumerate(devices if isinstance(devices, list) else []):
        if not isinstance(item, Mapping) or not config_entry_enabled(item):
            continue
        mqtt = item.get("mqtt")
        if isinstance(mqtt, Mapping) and zendure_mqtt_broker_ref(item) in refs:
            users.append(str(item.get("name") or f"device {index + 1}"))
    grid_meter = config.get("grid_meter")
    if isinstance(grid_meter, Mapping) and grid_meter_mqtt_settings(grid_meter).get("broker_ref") in refs:
        users.append("grid meter")
    if forecast_publishes_here(config, config_dir, install_root=install_root, runtime_path=runtime_path):
        users.append("forecast")
    return users


def ems_status_path(config, data_dir, install_root=None):
    """The MQTT status file the running EMS writes, for the installation at ``install_root``.

    In its live directory (ems.paths.configured_live_dir); one an older
    release wrote into ``data_dir`` while that is the newer one. Without
    ``install_root`` the installation is the data directory's parent.
    """

    install_root = install_root or os.path.dirname(os.path.abspath(str(data_dir)))
    config = config if isinstance(config, Mapping) else {}
    return readable_live_file(configured_live_dir(config, install_root), data_dir, ZENDURE_MQTT_STATUS_FILENAME)


def _install_root(config_dir):
    """The installation a config directory belongs to: its parent (``config/`` beside ``data/``)."""

    return os.path.dirname(os.path.abspath(str(config_dir))) if config_dir else None


def _ems_connected(config, data_dir, now, install_root=None):
    """Whether the EMS reports a live connection to the broker, or ``None`` when it reports none.

    The EMS writes each profile's connection into its MQTT status file every
    cycle; a file older than two minutes says nothing about now.
    """

    payload = _read_json(ems_status_path(config, data_dir, install_root))
    if not isinstance(payload, Mapping):
        return None
    written = payload.get("written_at")
    if not isinstance(written, (int, float)) or now - written > EMS_STATUS_STALE_SECONDS:
        return None
    status = payload.get("status")
    brokers = status.get("brokers") if isinstance(status, Mapping) else None
    refs = builtin_broker_refs(config)
    reported = [
        broker for broker in brokers or [] if isinstance(broker, Mapping) and broker.get("broker_ref") in refs
    ]
    if not reported:
        return None
    return any(broker.get("connected") is True for broker in reported)


def builtin_broker_view(config, config_dir, data_dir, *, now=None, install_root=None, runtime_path=None) -> dict:
    """The broker as the EMS sees it, read-only: switched on, used, and connected.

    ``install_root`` is the installation the EMS resolves its live directory
    and its runtime-state file against (ems.paths.BASE_DIR for emsctl and the
    dashboard); without it the config directory's parent. ``runtime_path``
    names the runtime-state file where the caller already resolved it.

    ``state`` is ``off``, ``unknown`` (``broker.json`` unreadable), ``connected``
    or ``not_connected`` (as the EMS reports its profile), or ``on`` when the
    EMS reports no connection for it at all: nothing of it is in use yet, or
    only an MQTT grid meter, whose client does not report one.
    """

    now = time.time() if now is None else now
    enabled = broker_enabled(config_dir)
    users = builtin_profile_users(config, config_dir, install_root=install_root, runtime_path=runtime_path)
    connected = _ems_connected(config, data_dir, now, install_root or _install_root(config_dir)) if enabled else None
    if enabled is None:
        state = "unknown"
    elif not enabled:
        state = "off"
    elif connected is None:
        state = "on"
    else:
        state = "connected" if connected else "not_connected"
    mapping = _read_json(mapping_status_path(data_dir))
    devices = [item for item in (mapping.get("devices") or []) if isinstance(item, Mapping)] if isinstance(mapping, Mapping) else []
    return {
        "state": state,
        "enabled": enabled,
        "users": users,
        "ems_connected": connected,
        "mapped_devices": len(devices),
        "publishing_devices": sum(1 for item in devices if item.get("publishing") is True),
    }


def _cause(code, title, message, suggested):
    return {
        "code": code,
        "severity": "warning",
        "title": title,
        "message": message,
        "suggested_next_check": suggested,
    }


def second_source_causes(data_dir, *, now=None, config=None, install_root=None) -> list[dict]:
    """A finding for each external device the EMS sees on a second broker, from the EMS's own MQTT status."""

    now = time.time() if now is None else now
    payload = _read_json(ems_status_path(config, data_dir, install_root))
    if not isinstance(payload, Mapping):
        return []
    written = payload.get("written_at")
    if not isinstance(written, (int, float)) or now - written > EMS_STATUS_STALE_SECONDS:
        return []
    status = payload.get("status") if isinstance(payload.get("status"), Mapping) else {}
    causes = []
    for item in status.get("second_sources") or []:
        if not isinstance(item, Mapping) or not all(isinstance(item.get(key), str) for key in ("device_id", "read_from", "also_on")):
            continue
        causes.append(
            _cause(
                "external_device_second_source",
                "An external device publishes on two brokers",
                f"{item['device_id']} is read from {item['read_from']}, but {item['also_on']} carries it too; "
                "the EMS counts only the first.",
                "Stop the second publisher, or give it an id of its own.",
            )
        )
    return causes


def builtin_broker_root_causes(config, config_dir, data_dir, *, now=None, install_root=None, runtime_path=None) -> list[dict]:
    """The diagnosis findings about the built-in broker, the MQTT mapping and external devices seen twice.

    ``install_root`` and ``runtime_path`` as in builtin_broker_view.
    """

    now = time.time() if now is None else now
    causes = second_source_causes(
        data_dir, now=now, config=config, install_root=install_root or _install_root(config_dir)
    )
    enabled = broker_enabled(config_dir)
    users = builtin_profile_users(config, config_dir, install_root=install_root, runtime_path=runtime_path)
    if users and enabled is False:
        causes.append(
            _cause(
                "mqtt_broker_stopped_in_use",
                "The built-in MQTT broker is stopped while it is in use",
                "Stopped, so these read or publish nothing over it: " + ", ".join(users) + ".",
                "Start it again under Admin, Settings, Add-ons, or move what uses it to another broker or switch it off.",
            )
        )
    status_file = mapping_status_path(data_dir)
    status = _read_json(status_file)
    if not isinstance(status, Mapping):
        return causes
    try:
        age = now - os.stat(status_file).st_mtime
    except OSError:
        age = None
    devices = [item for item in status.get("devices") or [] if isinstance(item, Mapping)]
    active = [item for item in devices if item.get("enabled") is not False]
    if age is not None and age > MAPPING_STATUS_STALE_SECONDS and active:
        causes.append(
            _cause(
                "mqtt_mapping_device_silent",
                "The MQTT mapping has stopped reporting",
                f"Its status is {int(age // 60)} minutes old, so no mapped device is published.",
                "Check the ems-mqtt-mapping container on the Services page of the Admin.",
            )
        )
        return causes
    silent = [item for item in active if not item.get("publishing")]
    if silent:
        causes.append(
            _cause(
                "mqtt_mapping_device_silent",
                "A mapped device publishes nothing",
                "Not published: "
                + ", ".join(f"{item.get('id')} ({item.get('reason') or 'unknown'})" for item in silent)
                + ".",
                "Open the MQTT mapping in the Admin and look at the device's sources.",
            )
        )
    publishing_builtin = any(
        item.get("publishing") and item.get("broker_ref") == BUILTIN_PROFILE_REF for item in active
    )
    if enabled is True and publishing_builtin and not builtin_profile_configured(config):
        causes.append(
            _cause(
                "mqtt_broker_profile_missing",
                "Mapped devices are published but not yet added",
                "The MQTT mapping publishes devices on the built-in broker, and the EMS has no "
                f"profile {BUILTIN_PROFILE_REF} to read them from.",
                "Add the devices under Find devices in the Admin.",
            )
        )
    return causes

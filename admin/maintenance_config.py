# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maintenance draft, preview and apply preparation for an existing EMS config.

Loads the real resolved ``config/config.json``, exposes a normalized draft the
Admin UI can edit, and prepares a validated merged config with a bounded diff.
This module never writes: applying the prepared payload is owned by the shared
atomic config apply service.
"""

import copy
import hashlib
import hmac
import json
from collections.abc import Callable
from typing import NamedTuple

from admin import consumer_history
from admin.config_preview import (
    _GRID_TYPE_CHOICES,
    _normalize_bundled_influx_secret,
    tibber_grid_meter_issues,
)
from admin.config_runtime_overlap import (
    applies_live,
    device_group,
    live_device_paths,
    read_runtime_state,
    resolve_runtime_state_path,
    runtime_device_entries,
    values_differ,
)
from ems.runtime_commands import OPERATION_DEVICE_KEYS, OPERATION_SETTING_PATHS, build_validation_context
from ems.storage import live_dir_in_data
from admin.operation_settings import (
    OPERATING_BASE_KEY,
    adopt_operating_values,
    builtin_broker_port,
    forecast_builtin_broker,
    config_held_device_names,
    forecast_broker_choices,
    provision_builtin_forecast_broker,
    unbuilt_device_names,
    held_by_config,
    operating_feature_edits,
    operating_from,
    operating_powers,
    operating_provenance,
    operation_changes,
    new_device_entries,
    running_runtime_entries,
    without_entry_values,
)
from admin.connection_planner import (
    INTENT_SWITCH_CONNECTION,
    plan_connection_change,
)
from admin.device_common_fields import (
    apply_common_device_values,
    device_link_draft_values,
    device_link_fields,
    operating_device_value_fields,
    common_device_value_fields,
)
from admin.inverter_names import next_compact_inverter_name
from admin.secret_policy import (
    REDACTED_PLACEHOLDER,
    SCOPE_BROWSER_VIEW,
    is_secret_key,
)
from admin.install_context import detect_install_context
from admin.setup_config import (
    grid_meter_variant_catalog,
    hardware_section_catalog,
)
from admin.zendure_mqtt_broker_profiles import (
    BrokerEndpointError,
    default_zendure_cloud_auth_available,
    draft_broker_endpoint,
    endpoint_broker_profile,
    existing_broker_profiles,
    resolve_broker_ref,
    source_is_local,
)
from admin.zendure_mqtt_config_draft import (
    CATALOG_CONNECTION_ID_FIELD,
    CATALOG_DEVICE_ID_FIELD,
    EXTERNAL_DEVICE_EDIT_HINT,
    TRUSTED_CONNECTION_SELECTION_FIELD,
    apply_zendure_mqtt_draft_fields,
    catalog_connection_id,
    catalog_device_id,
    concerns_external_device,
    external_mqtt_fragment,
    generation_catalog,
    zendure_hardware_profile_options,
    zendure_mqtt_connection_switched,
    zendure_mqtt_device_draft,
    zendure_mqtt_untrusted_connection_block,
)
from ems.config import (
    anker_device_settings,
    marstek_device_settings,
    plain_host,
    DASHBOARD_DEFAULTS,
    GRID_METER_ALTERNATIVES,
    stored_grid_meter_alternatives,
    rewrite_retired_config_shapes,
    E3DC_MODBUS_GRID_METER_TYPE,
    GRID_METER_READER_SETTINGS,
    HOMEWIZARD_P1_GRID_METER_TYPE,
    HOMEWIZARD_P1_PAIRING_KEYS,
    TIBBER_PULSE_BRIDGE_KEYS,
    TIBBER_PULSE_GRID_METER_TYPE,
    MQTT_DEFAULT_PORT,
    MQTT_GRID_METER_TYPES,
    MqttBrokerReferenceAmbiguousError,
    check_homewizard_p1_pairing_name,
    config_control_devices_by_gate,
    config_control_flags,
    default_mqtt_port,
    e3dc_modbus_device_settings,
    e3dc_modbus_grid_meter_settings,
    grid_meter_mqtt_settings,
    homewizard_p1_grid_meter_settings,
    normalize_mqtt_grid_meter_settings,
    ahoydtu_http_device_settings,
    apsystems_ez1_device_settings,
    modbus_inverter_device_settings,
    opendtu_http_device_settings,
    sunspec_modbus_device_settings,
    parse_mqtt_port,
    resolve_config_write_gate,
    resolve_grid_meter_mqtt_settings,
    resolve_influxdb_config,
    resolve_mqtt_tls_metadata,
    safe_bool,
    stored_config_placeholder_fields,
    TLS_INSECURE_WITHOUT_TLS,
)
from ems.anker import ANKER_DEVICE_TYPE, anker_controlled, is_anker_device_config
from ems.marstek import MARSTEK_DEVICE_TYPE, is_marstek_device_config, marstek_controlled
from ems.read_only_devices import (
    AHOYDTU_HTTP_DEVICE_TYPE,
    APSYSTEMS_EZ1_DEVICE_TYPE,
    E3DC_MODBUS_DEVICE_TYPE,
    MODBUS_INVERTER_DEVICE_TYPES,
    OPENDTU_HTTP_DEVICE_TYPE,
    READ_ONLY_DEVICE_TYPES,
    SUNSPEC_MODBUS_DEVICE_TYPE,
    device_config_type,
    is_read_only_device_config,
)
from ems.config_catalog import (
    ZENDURE_MQTT_BROKER_HELP,
    config_field_index,
    device_common_defaults,
    device_common_field_keys,
    get_config_feature_sections,
    grid_meter_variant_field_spec,
    is_editable_catalog_field,
    http_grid_meter_types,
)
from ems.config_mutation import (
    MAINTENANCE_POLICY,
    ConfigChange,
    CredentialIntent,
    apply_config_changes,
    apply_grid_meter_changes,
    coerce_catalog_value,
    editable_grid_meter_mqtt_keys,
    mutation_diff,
)
from ems.mqtt_credentials import find_mqtt_credential_consumer_issues
from ems.pv_inputs import UNUSED_PV_INPUTS_KEY, unused_pv_inputs, unused_pv_inputs_problem
from ems.device_identity import (
    PHYSICAL_EVIDENCE_KINDS,
    PHYSICAL_IDENTITY_ALIAS_TOKENS_FIELD,
    PHYSICAL_IDENTITY_TOKEN_FIELD,
    broker_sources_from_config,
    connection_coordinates,
    identity_evidence_conflict,
    opaque_config_entry_id,
    opaque_connection_id,
    resolve_inverter_identity_evidence,
    resolve_physical_identity,
    supplied_identity_token,
)
from admin.observation_identity import (
    CONNECTION_ID_FIELD,
    IDENTITY_STATUS_FIELD,
    PHYSICAL_DEVICE_ID_FIELD,
)
from ems.external_status import (
    mask_external_mqtt_string,
    mask_mqtt_topic,
    sanitize_external_mqtt_status,
)
from ems.winter_policies import find_winter_policy_issues
from ems.zendure_mqtt.external_catalog import (
    CONSUMER,
    default_device_name,
    external_topic_family,
    successor_family,
    valid_device_id,
)
from ems.zendure_mqtt.config_entries import (
    EXTERNAL_MQTT_TYPE,
    SOURCE_LOCAL_MQTT,
    config_entry_enabled,
    find_duplicate_zendure_device_identities,
    find_reserved_mqtt_broker_ref_issues,
    find_zendure_mqtt_broker_profile_issues,
    has_runtime_control_device,
    is_control_zendure_mqtt_device_config,
    is_external_mqtt_device_config,
    is_zendure_mqtt_device_config,
    legacy_default_broker_present,
    normalized_broker_identity,
    validate_external_mqtt_device_config,
    validate_zendure_mqtt_control_device_config,
    validate_zendure_mqtt_device_config,
    zendure_mqtt_broker_profile_views,
    zendure_mqtt_broker_ref,
    zendure_mqtt_route_device_id,
    zendure_mqtt_topic_family,
)

# HTTP/IP and MQTT grid-meter type sets both come from the central catalog/config
# (via http_grid_meter_types / MQTT_GRID_METER_TYPES) so a new variant is
# validated here without a duplicated maintenance-only list.
_HOST_GRID_METER_TYPES = http_grid_meter_types()
_MQTT_GRID_METER_TYPES = tuple(MQTT_GRID_METER_TYPES)
# Non-secret MQTT grid-meter values the editor may change, across every
# variant. The password is handled separately (keep/clear/set) and never
# round-trips through the draft.
_MQTT_GRID_METER_EDIT_KEYS = editable_grid_meter_mqtt_keys(None)
GRID_METER_ACTIVE = "active"
GRID_METER_ALTERNATIVE = "alternative:"

_SERIAL_PLACEHOLDER = "YOUR_SN"
_MAX_STRING_LEN = 160

_REDACTED = REDACTED_PLACEHOLDER


def _issue(code, message):
    return {"code": code, "message": message}


def _is_secret_leaf(key):
    return is_secret_key(key, scope=SCOPE_BROWSER_VIEW)


def _redact_secrets(value):
    """Replace secret leaf values in-place with a placeholder for display only."""

    if isinstance(value, dict):
        for key, item in value.items():
            if _is_secret_leaf(key) and item not in (None, "", False):
                value[key] = _REDACTED
            else:
                _redact_secrets(item)
    elif isinstance(value, list):
        for item in value:
            _redact_secrets(item)
    return value


def redact_config_for_browser(
    value, *, identity_token_key=None, broker_sources=None
):
    """Redact config/draft secrets in a browser-facing copy in-place."""

    if identity_token_key is not None:
        _attach_physical_identity_tokens(
            value, identity_token_key, broker_sources=broker_sources
        )
    safe = sanitize_external_mqtt_status(
        value,
        sensitive_context=value,
        drop_secrets=False,
    )
    if isinstance(value, dict) and isinstance(safe, dict):
        value.clear()
        value.update(safe)
    elif isinstance(value, list) and isinstance(safe, list):
        value[:] = safe
    else:
        value = safe
    _redact_cloud_mqtt_route_ids(value, broker_sources=broker_sources)
    _redact_secrets(value)
    _redact_mqtt_device_id_diff(value)
    return value


def _attach_physical_identity_tokens(value, token_key, *, broker_sources=None):
    """Attach the browser-facing identity of each configured device.

    Three separate answers, three separate fields, exactly as discovery stamps
    them: ``physical_device_id`` only when Core resolved actual hardware,
    ``connection_id`` for the transport route, ``identity_status`` for why.
    The equality tokens stay physical-evidence only — a device known solely by
    the endpoint it answers on has a route, not an identity, and must not be
    handed one the browser would then compare as hardware.
    """

    def walk(node, inherited_sources=None):
        if not isinstance(node, dict):
            if isinstance(node, list):
                for child in node:
                    walk(child, inherited_sources)
            return
        sources = {**(inherited_sources or {}), **broker_sources_from_config(node)}
        devices = node.get("devices")
        if isinstance(devices, list):
            for device in devices:
                if not isinstance(device, dict):
                    continue
                coordinates = connection_coordinates(device, broker_sources=sources)
                if coordinates is not None:
                    device[CONNECTION_ID_FIELD] = opaque_connection_id(
                        coordinates, token_key
                    )
                identity = resolve_physical_identity(
                    device, broker_sources=sources, token_key=token_key
                )
                device[IDENTITY_STATUS_FIELD] = identity.status
                device[PHYSICAL_DEVICE_ID_FIELD] = identity.public_identity_id
                evidence = resolve_inverter_identity_evidence(
                    device, broker_sources=sources, token_key=token_key
                )
                if evidence is None:
                    continue
                if (
                    evidence.primary.opaque_token is not None
                    and evidence.primary.kind in PHYSICAL_EVIDENCE_KINDS
                ):
                    device[PHYSICAL_IDENTITY_TOKEN_FIELD] = (
                        evidence.primary.opaque_token
                    )
                alias_tokens = [
                    identity.opaque_token
                    for identity in evidence.identities
                    if identity.kind in PHYSICAL_EVIDENCE_KINDS
                    and identity.opaque_token is not None
                ]
                if alias_tokens:
                    device[PHYSICAL_IDENTITY_ALIAS_TOKENS_FIELD] = alias_tokens
        for child in node.values():
            walk(child, sources)

    walk(value, broker_sources or {})


def _cloud_route_ids_of(node, sources):
    """The cloud route ids a cloud device node names; ``None`` for any other node."""

    mqtt = node.get("mqtt")
    if not isinstance(mqtt, dict):
        return None
    broker_ref = str(mqtt.get("broker_ref") or "default").strip()
    source = str(mqtt.get("source") or sources.get(broker_ref) or "")
    if source != "zendure_cloud_mqtt":
        return None
    return {
        raw.strip()
        for raw in (
            mqtt.get("device_id"),
            mqtt.get("product_key"),
            node.get("device_id"),
            node.get("product_key"),
        )
        if isinstance(raw, str) and raw.strip()
    }


def cloud_route_masker(config):
    """A function masking a text built from ``config`` as the browser draft masks it."""

    if not isinstance(config, dict):
        return lambda text: mask_external_mqtt_string(text, sensitive_values=frozenset())
    sources = broker_sources_from_config(config)
    sensitive = set()

    def collect(node):
        if isinstance(node, dict):
            sensitive.update(_cloud_route_ids_of(node, sources) or ())
            for child in node.values():
                collect(child)
        elif isinstance(node, list):
            for child in node:
                collect(child)

    collect(config)
    values = frozenset(sensitive)
    return lambda text: mask_external_mqtt_string(
        text, sensitive_values=values, cloud_scoped=bool(values)
    )


def _redact_cloud_mqtt_route_ids(value, *, broker_sources=None):
    """Hide account-scoped cloud route ids while preserving physical serials."""

    sources = dict(broker_sources or {})
    if isinstance(value, dict):
        sources.update(broker_sources_from_config(value))

    def mask_strings(node, sensitive):
        if isinstance(node, dict):
            for child_key in list(node):
                child = node[child_key]
                if str(child_key).lower() in {
                    "sn",
                    "serial_number",
                    PHYSICAL_IDENTITY_TOKEN_FIELD,
                }:
                    continue
                safe_key = (
                    mask_external_mqtt_string(
                        child_key,
                        sensitive_values=frozenset(sensitive),
                        cloud_scoped=True,
                    )
                    if isinstance(child_key, str)
                    else child_key
                )
                safe_child = mask_strings(child, sensitive)
                if safe_key != child_key:
                    del node[child_key]
                node[safe_key] = safe_child
            return node
        if isinstance(node, list):
            return [mask_strings(child, sensitive) for child in node]
        if isinstance(node, str):
            return mask_external_mqtt_string(
                node, sensitive_values=frozenset(sensitive), cloud_scoped=True
            )
        return node

    all_sensitive = set()

    def walk(node):
        if isinstance(node, dict):
            sensitive = _cloud_route_ids_of(node, sources)
            if sensitive is not None:
                mqtt = node["mqtt"]
                all_sensitive.update(sensitive)
                mask_strings(node, sensitive)
                for target in (mqtt, node):
                    for key in ("device_id", "product_key"):
                        if target.get(key) not in (None, ""):
                            target[key] = _REDACTED
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(value)
    if all_sensitive:
        mask_strings(value, all_sensitive)


def _redact_mqtt_device_id_diff(value):
    """Diff entries lack their parent device, so mask every MQTT routing id."""

    if isinstance(value, dict):
        path = value.get("path")
        if isinstance(path, str) and path.endswith(
            (".mqtt.device_id", ".mqtt.product_key")
        ):
            for key in ("before", "after"):
                if value.get(key) not in (None, ""):
                    value[key] = _REDACTED
        elif isinstance(path, str) and "topic" in path.lower():
            # A diff entry has lost its parent device and cannot prove local vs
            # Cloud scope, so it masks every routing topic fail-safe.
            for key in ("before", "after"):
                if isinstance(value.get(key), str):
                    value[key] = mask_mqtt_topic(value[key], cloud_scoped=True)
        for item in value.values():
            _redact_mqtt_device_id_diff(item)
    elif isinstance(value, list):
        for item in value:
            _redact_mqtt_device_id_diff(item)


def _is_maintenance_field(field):
    """True for catalog feature fields the maintenance editor may write.

    Device and grid-meter paths are owned by the dedicated hardware editors;
    read-only and secret fields stay out so the editor can never
    surface a secret value or write outside the catalog.
    """

    return is_editable_catalog_field(field, scope="maintenance", allow_secret=False)


ZENDURE_MQTT_BROKER_CARD_FIELDS = (
    "zendure_mqtt.host",
    "zendure_mqtt.port",
    "zendure_mqtt.tls",
)


def _maintenance_field_index():
    """Feature fields Maintenance edits generically.

    The broker card owns ``zendure_mqtt`` host, port and TLS
    (``_merge_zendure_mqtt_broker``); as feature fields too, every apply sent
    the old values back and reverted the card's change. The other
    ``zendure_mqtt`` settings stay feature fields.
    """

    return config_field_index(
        scope="maintenance",
        allow_secret=False,
        exclude_repeated=True,
        exclude_prefixes=("devices", "grid_meter"),
        exclude_keys=ZENDURE_MQTT_BROKER_CARD_FIELDS,
    )


# Catalog device fields (beyond name/ip/sn identity) the editor may write.
# Shared with the Zendure MQTT draft path via admin.device_common_fields so
# both transports project the identical common value set.
_DEVICE_VALUE_FIELDS = common_device_value_fields()


def _get_path(config, path):
    cursor = config
    for part in path.split("."):
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(part)
    return cursor


def _bounded(value):
    """Bound a scalar for safe UI rendering; lists/dicts collapse to a summary."""

    if isinstance(value, str):
        return value if len(value) <= _MAX_STRING_LEN else value[:_MAX_STRING_LEN] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return f"[{len(value)} items]"
    if isinstance(value, dict):
        return "{…}"
    text = str(value)
    return text if len(text) <= _MAX_STRING_LEN else text[:_MAX_STRING_LEN] + "…"


# --- load / draft --------------------------------------------------------


def load_maintenance_config(base_dir=None, *, identity_token_key=None):
    """Load the resolved EMS config and return a normalized maintenance view.

    Missing or invalid config degrades to a clear status (never an exception),
    so the Admin route can return a non-500 result the UI can render.
    """

    context = detect_install_context(base_dir=base_dir)
    config_path = str(context.config_path)
    if not context.config_exists:
        return {
            "status": "missing",
            "config_path": config_path,
            "source": context.config_source,
            "message": "No config.json was found at the resolved install path.",
        }
    try:
        raw = context.config_path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        return {
            "status": "invalid",
            "config_path": config_path,
            "source": context.config_source,
            "message": f"The config file could not be read: {exc}.",
        }
    try:
        config = json.loads(text)
    except ValueError:
        return {
            "status": "invalid",
            "config_path": config_path,
            "source": context.config_source,
            "message": "The config file is not valid JSON.",
        }
    config, _rewritten = rewrite_retired_config_shapes(config)
    if not isinstance(config, dict):
        return {
            "status": "invalid",
            "config_path": config_path,
            "source": context.config_source,
            "message": "The config file is not a JSON object.",
        }

    draft = build_maintenance_draft(config, identity_token_key=identity_token_key)
    provenance = operating_provenance(context, config)
    adopt_operating_values(draft, *operating_from(provenance))
    browser_fields = {
        "draft": copy.deepcopy(draft),
        "operating": operating_powers(provenance, build_validation_context(config, None), unbuilt_device_names(context, config)),
    }
    redact_config_for_browser(
        browser_fields,
        identity_token_key=identity_token_key,
        broker_sources=broker_sources_from_config(config),
    )
    browser_fields = sanitize_external_mqtt_status(
        browser_fields,
        sensitive_context=config,
        drop_secrets=False,
    )
    builtin_port = builtin_broker_port(context.config_path.parent)
    return {
        "status": "ok",
        "config_path": config_path,
        "source": context.config_source,
        "revision": hashlib.sha256(raw).hexdigest(),
        "summary": _summary(config, draft, _runtime_control_enabled(context, config)),
        "draft": browser_fields["draft"],
        "operating": browser_fields["operating"],
        "forecast_brokers": forecast_broker_choices(config, builtin_port),
        "builtin_broker": forecast_builtin_broker(config, builtin_port),
        "catalog": _catalog(),
        "warnings": [],
    }


def build_maintenance_draft(config, *, identity_token_key=None):
    """Build an editable in-memory draft from the current config values."""

    broker_sources = broker_sources_from_config(config)
    devices = _config_devices(config)
    entry_refs = {
        id(device): ref
        for ref, device in _external_entry_refs(devices, identity_token_key).items()
    }
    broker_views = zendure_mqtt_broker_profile_views(config.get("zendure_mqtt"))
    return {
        "devices": [
            _device_draft(
                device,
                broker_sources,
                entry_ref=entry_refs.get(id(device)),
                catalog_ids=_installed_catalog_ids(
                    device, broker_views, identity_token_key
                ),
            )
            for device in devices
        ],
        "grid_meter": _grid_meter_draft(config.get("grid_meter"), source=GRID_METER_ACTIVE),
        GRID_METER_ALTERNATIVES: [
            _grid_meter_draft(meter, source=f"{GRID_METER_ALTERNATIVE}{index}")
            for index, meter in enumerate(stored_grid_meter_alternatives(config))
        ],
        "zendure_mqtt": _zendure_mqtt_broker_draft(config.get("zendure_mqtt")),
        "features": _feature_draft(config),
    }


def _config_devices(config):
    devices = config.get("devices")
    if not isinstance(devices, list):
        return []
    return [device for device in devices if isinstance(device, dict)]


_EXTERNAL_ENTRY_REF_FIELD = "entry_ref"


def _external_entry_refs(devices, identity_token_key):
    """Each installed external entry of ``devices`` by its server-issued reference.

    The reference is keyed over the entry's place and content, so it names one
    entry of the config the draft was loaded from, whatever the entry is called
    and however the browser view masks that name. No key issues no reference,
    and a draft without one cannot keep the entry.
    """

    if identity_token_key is None:
        return {}
    return {
        opaque_config_entry_id(
            [EXTERNAL_MQTT_TYPE, index, device], identity_token_key
        ): device
        for index, device in enumerate(devices)
        if is_external_mqtt_device_config(device)
    }


def _catalog_family_of(device):
    """The catalog family an entry names, or its successor when that one is retired."""

    family = zendure_mqtt_topic_family(device)
    successor = successor_family(family)
    return successor.family if successor is not None else family


def _installed_catalog_ids(device, broker_views, identity_token_key):
    """The catalog device id, and the id of the connection it is read on.

    An entry of a retired family is its successor's device of the same id, read
    on a connection of its own, so discovery offers to move it there.
    """

    if not is_external_mqtt_device_config(device):
        return None, None
    mqtt = device.get("mqtt") if isinstance(device.get("mqtt"), dict) else {}
    family, device_id = mqtt.get("topic_family"), mqtt.get("device_id")
    view = broker_views.get(zendure_mqtt_broker_ref(device))
    return (
        catalog_device_id(_catalog_family_of(device), device_id, identity_token_key),
        catalog_connection_id(
            family,
            device_id,
            view.host if view is not None else None,
            view.port if view is not None else None,
            identity_token_key,
        ),
    )


def _external_device_draft(device, entry_ref, catalog_ids=(None, None)):
    """The browser's view of an entry this page has no editor for.

    It is never classified as the nearest editable kind, and ``entry`` is a copy
    to display: the merge writes back the installed entry ``entry_ref`` refers
    to and reads nothing else from this item.
    """

    name = str(device.get("name") or "").strip()
    mqtt = device.get("mqtt") if isinstance(device.get("mqtt"), dict) else {}
    catalog = external_topic_family(mqtt.get("topic_family"))
    return {
        "kind": EXTERNAL_MQTT_TYPE,
        "original_name": name,
        "name": name,
        "enabled": config_entry_enabled(device),
        _EXTERNAL_ENTRY_REF_FIELD: entry_ref,
        "catalog_label": catalog.label if catalog is not None else None,
        "catalog_retired": successor_family(mqtt.get("topic_family")) is not None,
        CATALOG_DEVICE_ID_FIELD: catalog_ids[0],
        CATALOG_CONNECTION_ID_FIELD: catalog_ids[1],
        "entry": copy.deepcopy(device),
        **_pv_inputs_draft(device),
        **device_link_draft_values(device),
    }


def _device_draft(device, broker_sources=None, *, entry_ref=None, catalog_ids=(None, None)):
    if is_external_mqtt_device_config(device):
        return _external_device_draft(device, entry_ref, catalog_ids)
    if is_zendure_mqtt_device_config(device):
        return _with_pv_inputs_draft(zendure_mqtt_device_draft(device, broker_sources=broker_sources), device)
    if is_read_only_device_config(device):
        return _read_only_device_draft(device)
    if _paced_battery_kind(device) is not None:
        return _paced_battery_draft(device)
    name = str(device.get("name") or "").strip()
    draft = {
        "kind": "local_api",
        "original_name": name,
        "name": name,
        "ip": str(device.get("ip") or "").strip(),
        "sn": str(device.get("sn") or "").strip(),
        "enabled": config_entry_enabled(device),
        "has_enabled_key": "enabled" in device,
        "connection_type": str(device.get("connection_type") or "").strip() or "local API",
    }
    for key in _DEVICE_VALUE_FIELDS:
        if key in device:
            draft[key] = device[key]
    return _with_pv_inputs_draft(draft, device)


def _pv_inputs_draft(device):
    """The empty PV inputs a stored entry names, for an editor that offers them.

    A value the EMS cannot read in full is shown as what it reads, so the boxes
    say what the EMS does and an apply writes nothing it did not do.
    """

    value = device.get(UNUSED_PV_INPUTS_KEY)
    if value is None:
        return {}
    if unused_pv_inputs_problem(device) is None:
        return {UNUSED_PV_INPUTS_KEY: copy.deepcopy(value)}
    return {UNUSED_PV_INPUTS_KEY: sorted(unused_pv_inputs(device))}


def _with_pv_inputs_draft(draft, device):
    """A Zendure device's draft with its empty PV inputs as ``_pv_inputs_draft`` shows them; a stored null is left out, so it stays."""

    draft = {key: value for key, value in draft.items() if key != UNUSED_PV_INPUTS_KEY}
    return {**draft, **_pv_inputs_draft(device)}


def _apply_pv_inputs(device, item):
    """Write a draft's empty PV inputs onto an entry its catalogue fields do not reach.

    The set the entry already names leaves it as stored, so a no-op apply never
    rewrites it, and no input left empty removes the key. A value that is no
    list of input numbers is written as sent, for the validation to refuse.
    """

    if UNUSED_PV_INPUTS_KEY not in item:
        return
    stored_valid = unused_pv_inputs_problem(device) is None
    value = item[UNUSED_PV_INPUTS_KEY]
    if value is None or value == "" or value == []:
        if unused_pv_inputs(device) or not stored_valid:
            device.pop(UNUSED_PV_INPUTS_KEY, None)
        return
    coerced = coerce_catalog_value({"type": "integer_list"}, value)
    if unused_pv_inputs_problem({UNUSED_PV_INPUTS_KEY: coerced}) is not None:
        device[UNUSED_PV_INPUTS_KEY] = coerced
    elif not stored_valid or set(coerced) != unused_pv_inputs(device):
        device[UNUSED_PV_INPUTS_KEY] = sorted(set(coerced))


class _ReadOnlyKind(NamedTuple):
    """The optional draft keys of one read-only device kind, and the EMS validator for it.

    ``pv_inputs`` says whether the kind reads its PV inputs one by one, so its
    editor offers to mark one empty.
    """

    text_keys: tuple
    number_keys: tuple
    settings: Callable
    invalid_code: str
    pv_inputs: bool


_READ_ONLY_KINDS = {
    E3DC_MODBUS_DEVICE_TYPE: _ReadOnlyKind(
        (), ("port", "unit_id"), e3dc_modbus_device_settings, "e3dc_modbus_device_invalid", True
    ),
    OPENDTU_HTTP_DEVICE_TYPE: _ReadOnlyKind(
        ("serial",), ("port", "max_age_seconds"), opendtu_http_device_settings, "opendtu_http_device_invalid", True
    ),
    SUNSPEC_MODBUS_DEVICE_TYPE: _ReadOnlyKind(
        (), ("port", "unit_id"), sunspec_modbus_device_settings, "sunspec_modbus_device_invalid", True
    ),
    AHOYDTU_HTTP_DEVICE_TYPE: _ReadOnlyKind(
        ("serial",), ("port", "max_age_seconds"), ahoydtu_http_device_settings, "ahoydtu_http_device_invalid", True
    ),
    APSYSTEMS_EZ1_DEVICE_TYPE: _ReadOnlyKind(
        (), ("port",), apsystems_ez1_device_settings, "apsystems_ez1_device_invalid", True
    ),
    **{
        device_type: _ReadOnlyKind((), ("port", "unit_id"), modbus_inverter_device_settings, f"{device_type}_device_invalid", True)
        for device_type in sorted(MODBUS_INVERTER_DEVICE_TYPES)
    },
}


_BATTERY_NUMBER_KEYS = ("port", "poll_seconds", "max_power", "rated_charge_power_w", "battery_kwh", "min_soc", "max_soc")
_PACED_BATTERIES = {
    MARSTEK_DEVICE_TYPE: (is_marstek_device_config, marstek_controlled, marstek_device_settings, _BATTERY_NUMBER_KEYS),
    ANKER_DEVICE_TYPE: (is_anker_device_config, anker_controlled, anker_device_settings, _BATTERY_NUMBER_KEYS + ("unit_id",)),
}


def _paced_battery_kind(device):
    """The type of a battery of another maker the EMS paces (Marstek, Anker), or ``None`` for any other entry."""

    return next((kind for kind, (is_config, *_rest) in _PACED_BATTERIES.items() if is_config(device)), None)


def _paced_battery_draft(device):
    """Editable view of a Marstek or Anker battery entry: its connection, its limits, and whether the EMS controls it."""

    kind = _paced_battery_kind(device)
    _is_config, controlled, _settings, number_keys = _PACED_BATTERIES[kind]
    name = str(device.get("name") or "").strip()
    draft = {
        "kind": kind,
        "original_name": name,
        "name": name,
        "ip": str(device.get("ip") or "").strip(),
        "enabled": config_entry_enabled(device),
        "has_enabled_key": "enabled" in device,
        "control": controlled(device),
    }
    for key in number_keys:
        if device.get(key) is not None:
            draft[key] = device[key]
    return {**draft, **device_link_draft_values(device)}


def _is_paced_battery_draft_item(item):
    return item.get("kind") in _PACED_BATTERIES


def _materialize_paced_battery(original, item, issues=None):
    """Write a Marstek or Anker draft item back onto its stored entry, keeping custom keys; ``control`` is ``capabilities.write_output_limit``.

    Like a read-only entry it gets no Zendure defaults and no serial, and an
    entry of another kind is never turned into one silently.
    """

    kind = item["kind"]
    is_config, _controlled, _settings, number_keys = _PACED_BATTERIES[kind]
    base = original if is_config(original) else {}
    device = copy.deepcopy(base)
    device["type"] = kind
    for key in ("name", "ip"):
        if key in item:
            device[key] = str(item.get(key) or "").strip()
    for key in number_keys:
        if key not in item:
            continue
        value = item.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            device.pop(key, None)
        else:
            device[key] = _coerce_number(value)
    if "control" in item:
        capabilities = dict(device.get("capabilities") or {}) if isinstance(device.get("capabilities"), dict) else {}
        if item.get("control") is True:
            capabilities["write_output_limit"] = True
        else:
            capabilities.pop("write_output_limit", None)
        if capabilities:
            device["capabilities"] = capabilities
        else:
            device.pop("capabilities", None)
    _apply_device_links(device, item, issues)
    enabled = bool(item.get("enabled", True))
    if enabled != config_entry_enabled(device) or ("enabled" not in device and item.get("has_enabled_key")):
        device["enabled"] = enabled
    return device


def _apply_device_links(device, item, issues):
    """Write a draft item's web page values onto a device entry of any kind; one the EMS would not open is refused into ``issues``."""

    refused = []
    apply_common_device_values(device, item, device_link_fields(), issues=refused)
    if issues is not None:
        _refused_values(issues, refused, str(device.get("name") or item.get("name") or "Device").strip())


def _read_only_device_draft(device):
    """Editable view of a read-only device: its connection, nothing to control."""

    kind = device_config_type(device)
    spec = _READ_ONLY_KINDS[kind]
    name = str(device.get("name") or "").strip()
    draft = {
        "kind": kind,
        "original_name": name,
        "name": name,
        "ip": str(device.get("ip") or "").strip(),
        "enabled": config_entry_enabled(device),
        "has_enabled_key": "enabled" in device,
    }
    for key in (*spec.text_keys, *spec.number_keys):
        if device.get(key) is not None:
            draft[key] = device[key]
    if spec.pv_inputs:
        draft.update(_pv_inputs_draft(device))
    return {**draft, **device_link_draft_values(device)}


def _reads_pv_inputs(device):
    """Whether the EMS reads a device entry's PV inputs one by one; a read-only kind says so itself."""

    kind = device_config_type(device)
    return kind not in _READ_ONLY_KINDS or _READ_ONLY_KINDS[kind].pv_inputs


def _is_read_only_draft_item(item):
    kind = item.get("kind")
    return isinstance(kind, str) and kind in READ_ONLY_DEVICE_TYPES


def _materialize_read_only_device(original, item, issues=None):
    """Write a read-only draft item back onto its stored entry, keeping custom keys.

    A read-only device gets no Zendure defaults, no Zendure serial and no
    control values; an entry of another kind is never turned into one silently,
    so only a stored entry of the item's own kind is used as the base.
    """

    kind = item["kind"]
    spec = _READ_ONLY_KINDS[kind]
    base = original if device_config_type(original) == kind else {}
    device = copy.deepcopy(base)
    device["type"] = kind
    for key in ("name", "ip"):
        if key in item:
            device[key] = str(item.get(key) or "").strip()
    for key in (*spec.text_keys, *spec.number_keys):
        if key not in item:
            continue
        value = item.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            device.pop(key, None)
        elif key in spec.number_keys:
            device[key] = _coerce_number(value)
        else:
            device[key] = value.strip() if isinstance(value, str) else value
    if spec.pv_inputs:
        _apply_pv_inputs(device, item)
    _apply_device_links(device, item, issues)
    enabled = bool(item.get("enabled", True))
    if enabled != config_entry_enabled(device) or ("enabled" not in device and item.get("has_enabled_key")):
        device["enabled"] = enabled
    return device


def _stored_broker_tls(broker):
    """``(tls, invalid)`` for the editable view of a stored legacy broker.

    Read from the stored ``tls_mode``, ``tls`` and ``tls_insecure`` with the
    resolver the EMS connects with, so the card shows the TLS the EMS uses. A
    view cannot refuse, so an unresolvable stored mode is presented as TLS
    rather than as plaintext: showing it as plain is the one reading that could
    talk an operator into saving a downgrade of a broker EMS Core would have
    rejected at startup. ``invalid`` tells the merge that this TLS is the view's
    and not the config's, so an untouched card leaves the stored keys alone.
    """

    try:
        tls, _insecure = resolve_mqtt_tls_metadata(
            tls_mode=broker.get("tls_mode"),
            tls=broker.get("tls"),
            tls_insecure=broker.get("tls_insecure"),
        )
    except ValueError:
        return True, True
    return tls, False


def _has_named_brokers(broker):
    return (
        isinstance(broker, dict)
        and isinstance(broker.get("brokers"), dict)
        and bool(broker["brokers"])
    )


def _zendure_mqtt_broker_draft(broker):
    """Editable, secret-free view of the top-level Zendure MQTT broker.

    The password is never returned; only whether one is stored is surfaced so the
    UI can offer keep/clear without ever displaying the secret. ``managed``
    records how the broker block is owned: ``legacy`` for an editable top-level
    single broker, ``named`` for a config whose connections live under
    ``brokers`` (owned by the setup/proposal flow — never edited via this form),
    or ``none`` when no broker exists yet.
    """

    if not isinstance(broker, dict):
        return {
            "present": False,
            "managed": "none",
            "enabled": False,
            "host": "",
            "port": None,
            "tls": False,
            "tls_stored_invalid": False,
            "username": "",
            "has_password": False,
        }
    top_host = str(broker.get("host") or "").strip()
    if _has_named_brokers(broker) and not top_host:
        # Named broker profiles are the modern connection model. The maintenance
        # top-level broker form must not surface (or later inject) legacy
        # host/port/tls fields beside them, so it is presented as read-only.
        return {
            "present": False,
            "managed": "named",
            # The feature is always on; named profiles carry their own flags.
            "enabled": True,
            "host": "",
            "port": None,
            "tls": False,
            "tls_stored_invalid": False,
            "username": "",
            "has_password": False,
        }
    tls, tls_invalid = _stored_broker_tls(broker)
    return {
        "present": True,
        "managed": "legacy",
        # Always-on feature: a legacy broker is active exactly when it has a
        # host; the stored legacy ``enabled`` key is ignored.
        "enabled": bool(top_host),
        "host": top_host,
        "port": broker.get("port"),
        "tls": tls,
        "tls_stored_invalid": tls_invalid,
        "username": str(broker.get("username") or "").strip(),
        "has_password": bool(broker.get("password")),
    }


def _grid_meter_draft(grid_meter, *, source=None):
    """A grid meter's editable view; ``source`` names the stored meter it shows (``active`` or ``alternative:<n>``)."""

    if not isinstance(grid_meter, dict):
        return {"type": "", "ip": "", "present": False}
    draft = {
        "present": True,
        "type": str(grid_meter.get("type") or "").strip(),
        "ip": str(grid_meter.get("ip") or "").strip(),
    }
    if source is not None:
        draft["source"] = source
    if grid_meter.get("port") is not None:
        draft["port"] = grid_meter.get("port")
    if grid_meter.get("url"):
        draft["url"] = str(grid_meter.get("url")).strip()
    if grid_meter.get("power_path"):
        draft["power_path"] = str(grid_meter.get("power_path")).strip()
    if grid_meter.get("export_path"):
        draft["export_path"] = str(grid_meter.get("export_path")).strip()
    channels = grid_meter.get("channels")
    if isinstance(channels, list):
        draft["channels"] = [str(item) for item in channels]
    for key in (*_GRID_METER_MODBUS_KEYS, *_GRID_METER_BRIDGE_KEYS):
        if grid_meter.get(key) is not None:
            draft[key] = grid_meter.get(key)
    if draft["type"] == HOMEWIZARD_P1_GRID_METER_TYPE:
        draft["serial"] = str(grid_meter.get("serial") or "").strip()
        draft["pairing_name"] = str(grid_meter.get("pairing_name") or "").strip()
    if "token" in (grid_meter_variant_field_spec(draft["type"]) or {}).get("keys", ()):
        draft["has_token"] = bool(grid_meter.get("token"))
    if draft["type"] in _MQTT_GRID_METER_TYPES:
        draft["mqtt"] = _grid_meter_mqtt_draft(grid_meter)
    if grid_meter.get("link") is not None:
        draft["link"] = copy.deepcopy(grid_meter["link"])
    return draft


def _grid_meter_mqtt_draft(grid_meter):
    """Secret-free editable view of the MQTT grid-meter settings.

    Reads ``grid_meter.mqtt``; the password is only surfaced as a ``has_password`` flag so the UI can offer
    keep/clear without ever seeing the stored secret. ``tls`` says, read the way
    the EMS connects, that the meter speaks TLS, so the editor names 8883 as
    its default port; like ``has_password`` it is only a view, and
    ``_grid_meter_changes`` never turns it into a change.
    """

    settings = grid_meter_mqtt_settings(grid_meter)
    draft = {}
    for key in _MQTT_GRID_METER_EDIT_KEYS:
        if settings.get(key) not in (None, ""):
            draft[key] = settings[key]
    draft["has_password"] = bool(settings.get("password"))
    if _stored_broker_tls(settings)[0]:
        draft["tls"] = True
    return draft


def _feature_draft(config):
    """The editable values, the analytics switch as the EMS reads it.

    A missing switch stays missing, so an unchanged apply writes nothing; the
    editors show the catalogue default for it, which is what the EMS runs. A
    switch the file spells as text or null, or a block that is no object, would
    be read by the editors differently from the EMS, so it gets its resolved
    value.
    """

    draft = {}
    index = _maintenance_field_index()
    for path in index:
        value = _get_path(config, path)
        if value is not None:
            draft[path] = value
    influx = config.get("influxdb", {}) if isinstance(config, dict) else {}
    misread = not isinstance(influx, dict) or (
        "enabled" in influx and not isinstance(influx["enabled"], bool)
    )
    if "influxdb.enabled" in index and misread:
        draft["influxdb.enabled"] = resolve_influxdb_config(config)["enabled"]
    return draft


CONTROL_GATE_ORDER = ("api", "mqtt_local", "mqtt_zendure")


def _optional_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _soc_window(devices):
    lows = [_optional_number(device.get("min_soc")) for device in devices]
    highs = [_optional_number(device.get("max_soc")) for device in devices]
    lows = [value for value in lows if value is not None]
    highs = [value for value in highs if value is not None]
    if not lows or not highs:
        return {"soc_min": None, "soc_max": None, "soc_uniform": None}
    return {
        "soc_min": min(lows),
        "soc_max": max(highs),
        "soc_uniform": len(set(lows)) == 1 and len(set(highs)) == 1,
    }


def _control_state(config, runtime_enabled=None):
    """What the stored config permits, stated without adding an authority.

    Every value is a projection of an EMS/Core decision: the gates come from the
    shared write-gate evaluator, the device grouping from the Core selectors.
    The status ladder is ordered by cause so the most fundamental reason is the
    one shown. It states what the saved config and the operator's control
    switch permit, never that EMS is running: ``may_control`` requires an armed
    transport with a device behind it, nothing more. Control on or off is an
    operating value, so ``runtime_enabled`` stands before the config's, as the
    EMS takes it.
    """

    flags = dict(config_control_flags(config))
    if runtime_enabled is not None:
        flags["enabled"] = runtime_enabled
    grouped = config_control_devices_by_gate(config)
    transports = []
    for control_gate in CONTROL_GATE_ORDER:
        decision = resolve_config_write_gate(config, control_gate)
        transports.append(
            {
                "control_gate": control_gate,
                "gate": decision.gate_name,
                "transport": decision.transport,
                "armed": decision.allowed,
                "blocked_by": list(decision.blocked_by),
                "device_count": len(grouped[control_gate]),
            }
        )

    placeholders = stored_config_placeholder_fields(config, name=cloud_route_masker(config))
    if placeholders:
        status = "safe_mode"
    elif not flags["enabled"]:
        status = "disabled"
    elif flags["simulation_mode"]:
        status = "simulated"
    elif flags["dry_run"]:
        status = "calculating_only"
    elif any(entry["armed"] and entry["device_count"] for entry in transports):
        status = "may_control"
    else:
        status = "not_writing"

    system = config.get("system") if isinstance(config.get("system"), dict) else {}
    controlled = [device for items in grouped.values() for device in items]
    # Named after what the row shows, never after the core config key: admin.js
    # must not carry a control-tuning key name (tests/test_control_tuning_defaults).
    envelope = {
        "total_output_w": _optional_number(system.get("max_total_power")),
        "device_output_w": _optional_number(system.get("max_device_power")),
    }
    envelope.update(_soc_window(controlled))
    return {
        "status": status,
        "enabled": flags["enabled"],
        "dry_run": flags["dry_run"],
        "simulation_mode": flags["simulation_mode"],
        "state_reconciliation": flags["allow_state_reconciliation_writes"],
        "placeholder_fields": placeholders,
        "transports": transports,
        "envelope": envelope,
    }


def _runtime_control_enabled(context, config):
    """Control on or off as the operator set it at runtime, or ``None`` when the runtime state holds no such value."""

    if held_by_config(context, config):
        return None
    try:
        system = read_runtime_state(resolve_runtime_state_path(context, config)).get("system")
    except (OSError, TypeError, ValueError):
        return None
    value = system.get("enabled") if isinstance(system, dict) else None
    return value if isinstance(value, bool) else None


def _summary(config, draft, runtime_enabled=None):
    devices = draft["devices"]
    grid_meter = config.get("grid_meter") if isinstance(config.get("grid_meter"), dict) else {}
    dashboard = config.get("dashboard") if isinstance(config.get("dashboard"), dict) else {}
    influx = resolve_influxdb_config(config)
    read_only = [device for device in devices if _is_read_only_draft_item(device)]
    controlled = [device for device in devices if not _is_read_only_draft_item(device)]
    return {
        "device_count": len(controlled),
        "enabled_device_count": sum(1 for device in controlled if device.get("enabled", True)),
        "read_only_device_count": len(read_only),
        "grid_meter_type": str(grid_meter.get("type") or "").strip() or None,
        "dashboard_enabled": safe_bool(dashboard.get("enabled", DASHBOARD_DEFAULTS["enabled"]), False),
        "influx_enabled": influx["enabled"],
        "influx_mode": influx["mode"],
        "control": _control_state(config, runtime_enabled),
    }


def _catalog():
    """Serializable metadata the UI needs to render editors and options."""

    index = _maintenance_field_index()
    sections = []
    for section in get_config_feature_sections(mode="maintenance"):
        if section.get("setup_group") == "hardware":
            continue
        fields = [field for field in section["fields"] if field["path"] in index]
        if not fields:
            continue
        section = dict(section)
        section["fields"] = fields
        sections.append(section)

    return {
        "feature_sections": sections,
        # Hardware metadata shared with the setup catalog (single source:
        # ems.config_catalog) so both hardware editors render the same fields.
        "hardware_sections": hardware_section_catalog("maintenance"),
        # Central default common values for a new inverter, from the same
        # catalog/template source the config template is generated from. The
        # browser initializes new devices from this payload; the merge path
        # re-materializes the same defaults, so a buggy client cannot produce
        # an incomplete device.
        "default_device": {"common": device_common_defaults()},
        "grid_meter_variants": grid_meter_variant_catalog(),
        "zendure_mqtt_generations": generation_catalog(),
        "zendure_mqtt_hardware_models": [
            {
                key: value
                for key, value in option.items()
                if key
                in {
                    "id",
                    "label",
                    "generation",
                    "compatible_generations",
                    "control_supported",
                    "supported_operations",
                    "power_write_profile",
                    "validation_maturity",
                }
            }
            for option in zendure_hardware_profile_options()
        ],
        "zendure_mqtt_broker": {"help": ZENDURE_MQTT_BROKER_HELP},
    }


# --- preview / merge -----------------------------------------------------


def _load_current(base_dir):
    """Read the resolved config, returning ``(error, raw_bytes, config)``."""

    context = detect_install_context(base_dir=base_dir)
    config_path = str(context.config_path)
    if not context.config_exists:
        return {
            "status": "missing",
            "config_path": config_path,
            "message": "No config.json was found at the resolved install path.",
        }, None, None
    try:
        raw = context.config_path.read_bytes()
        current, _rewritten = rewrite_retired_config_shapes(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError):
        return {
            "status": "invalid",
            "config_path": config_path,
            "message": "The current config could not be read as JSON.",
        }, None, None
    if not isinstance(current, dict):
        return {
            "status": "invalid",
            "config_path": config_path,
            "message": "The current config is not a JSON object.",
        }, None, None
    return None, raw, current


def preview_maintenance_config(draft, base_dir=None, *, identity_token_key=None):
    """Merge a draft with the current config and return validation + diff.

    Never writes: the resolved config is only ever read, and the merged result
    stays in memory. The returned ``preview``/``diff`` are redacted so no stored
    or newly entered secret (broker password, tokens) reaches the browser.
    Missing/invalid config degrades to a clear status.
    """

    context = detect_install_context(base_dir=base_dir)
    config_path = str(context.config_path)
    error, raw, current = _load_current(base_dir)
    if error is not None:
        return error

    draft = draft if isinstance(draft, dict) else {}
    merge_issues = []
    resolved = {"names": {}, "placed": {}}
    merged = _merge_draft(
        current, draft, merge_issues, identity_token_key=identity_token_key,
        held_in_config=config_held_device_names(context, current),
        operating_in_config=held_by_config(context, current),
        resolved=resolved,
    )
    provision_builtin_forecast_broker(context, current, draft, merged, merge_issues)
    operating, _targets = _operating_changes(context, current, draft, merge_issues, merged, resolved)
    history = _consumer_history(current, merged, draft, context)
    entries, written = _new_device_entries(context, current, draft, merge_issues, merged, resolved)
    validation = _validate(written, merge_issues)
    # Read-only preview surfaces the global MQTT credentials_ref contract early
    # (canonical refs, single-source ownership) so the UI shows a bad reference
    # before an apply is attempted; the apply itself defers to the shared
    # credential-staging layer, which rejects the same references with a stable
    # structured code and a byte-exact rollback.
    _append_mqtt_credential_consumer_issues(validation, merged)
    diff = _with_operating(summarize_config_changes(current, merged, running_runtime_entries(context, current, runtime_device_entries(context, merged))), operating)
    response = {
        "status": "ok",
        "config_path": config_path,
        "revision": hashlib.sha256(raw).hexdigest(),
        "changed": diff["changed"],
        "diff": redact_config_for_browser(
            diff,
            identity_token_key=identity_token_key,
            broker_sources=broker_sources_from_config(merged),
        ),
        "validation": validation,
        "preview": redact_config_for_browser(
            copy.deepcopy(written),
            identity_token_key=identity_token_key,
            broker_sources=broker_sources_from_config(merged),
        ),
        "runtime_entries": _runtime_entries(entries),
        "consumer_history": history,
    }
    return sanitize_external_mqtt_status(
        response,
        sensitive_context=merged,
        drop_secrets=False,
    )


def _operating_changes(context, current, draft, merge_issues, merged, resolved):
    """The draft's operating changes and their writes; a refused value joins ``merge_issues``.

    Values are checked against the limits of ``merged``, the config the apply
    writes, as the runtime service checks the write; ``resolved`` names the
    config entry the merge took each draft device for (``names``) and where
    it placed it in ``merged`` (``placed``), both by draft position.
    """

    changes, targets, issues = operation_changes(context, current, draft, merged=merged, resolved=resolved)
    merge_issues.extend(_issue(issue["code"], issue["message"]) for issue in issues)
    return changes, targets


def _new_device_entries(context, current, draft, merge_issues, merged, resolved):
    """The runtime entries the apply creates for devices the draft adds, and the config it then writes: ``(entries, written)``.

    admin.operation_settings.new_device_entries; a value the runtime service
    refuses joins ``merge_issues``. ``written`` is ``merged`` without the
    operating values those entries hold.
    """

    entries, issues = new_device_entries(context, current, draft, merged=merged, resolved=resolved)
    merge_issues.extend(_issue(issue["code"], issue["message"]) for issue in issues)
    return entries, without_entry_values(merged, entries)


def _runtime_entries(entries):
    """``{name: values}`` of the runtime entries an apply creates, for the preview."""

    return {name: copy.deepcopy(values) for _index, name, _identity, values in entries}


def _with_operating(diff, operating):
    """The config diff with the operating changes as rows that take effect at once.

    An operating value the config diff itself names takes effect at the next
    start, not at once: a device the save adds, whose values go into the
    runtime entry the apply creates for it (``runtime_entries``) or, where it
    gets none, into ``config.json``; a device that never ran, a serial change,
    a pending setup reset. Where the same value also
    takes effect at once, only that row is listed.
    """

    live = {row.get("path") for row in operating or [] if isinstance(row, dict)}
    for bucket in ("changes", "added", "removed"):
        rows = [row for row in diff.get(bucket) or [] if not (isinstance(row, dict) and row.get("path") in live)]
        for row in rows:
            if isinstance(row, dict) and _is_operating_path(row.get("path")):
                row["applies_live"] = False
        if bucket in diff:
            diff[bucket] = rows

    if operating:
        diff["changes"] = list(diff.get("changes") or []) + operating
        diff["changed"] = True
    return diff


def _consumer_history(current, merged, draft, context):
    """The consumer history questions of the draft, its answers written into ``merged``."""

    return consumer_history.resolve(
        current,
        merged,
        consumer_history.recorded_histories(current, str(context.install_root)),
        draft.get(consumer_history.DRAFT_FIELD),
    )


def prepare_maintenance_config_apply(
    draft, expected_revision, base_dir=None, *, identity_token_key=None
):
    """Validate a reviewed draft and serialize it without writing anything.

    The serialized ``payload`` carries the true merged config (secrets intact)
    and ``replaced`` the config it replaces, which the runtime mirror compares
    it with; only the browser-facing ``preview``/``diff`` are redacted.
    """

    error, raw, current = _load_current(base_dir)
    if error is not None:
        return error
    revision = hashlib.sha256(raw).hexdigest()
    context = detect_install_context(base_dir=base_dir)

    draft = draft if isinstance(draft, dict) else {}
    merge_issues = []
    resolved = {"names": {}, "placed": {}}
    merged = _merge_draft(
        current, draft, merge_issues, identity_token_key=identity_token_key,
        held_in_config=config_held_device_names(context, current),
        operating_in_config=held_by_config(context, current),
        resolved=resolved,
    )
    provision_builtin_forecast_broker(context, current, draft, merged, merge_issues)
    operating, targets = _operating_changes(context, current, draft, merge_issues, merged, resolved)
    history = _consumer_history(current, merged, draft, context)
    entries, written = _new_device_entries(context, current, draft, merge_issues, merged, resolved)
    validation = _validate(written, merge_issues)
    diff = _with_operating(summarize_config_changes(current, merged, running_runtime_entries(context, current, runtime_device_entries(context, merged))), operating)
    result = sanitize_external_mqtt_status(
        {
            "status": "ok",
            "config_path": str(context.config_path),
            "revision": revision,
            "changed": diff["changed"],
            "diff": redact_config_for_browser(
                diff,
                identity_token_key=identity_token_key,
                broker_sources=broker_sources_from_config(merged),
            ),
            "validation": validation,
            "preview": redact_config_for_browser(
                copy.deepcopy(written),
                identity_token_key=identity_token_key,
                broker_sources=broker_sources_from_config(merged),
            ),
            "runtime_entries": _runtime_entries(entries),
            "consumer_history": history,
        },
        sensitive_context=merged,
        drop_secrets=False,
    )
    if not expected_revision or expected_revision != revision:
        return {
            "status": "conflict",
            "message": (
                "config/config.json changed after this workflow was opened. "
                "Reload the current config and review the draft again."
            ),
            "revision": revision,
        }
    if not validation["ok"]:
        result["status"] = "invalid"
        result["message"] = "The draft is not valid and was not applied."
        return result
    result["payload"] = (
        json.dumps(written, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    result["replaced"] = current
    result["operating_targets"] = targets
    result["device_entries"] = entries
    return result


def _merge_draft(
    current, draft, issues, *, identity_token_key=None, held_in_config=frozenset(), operating_in_config=False, resolved=None
):
    """Merge the draft onto a copy of the current config.

    ``issues`` collects actionable ``{code, message}`` errors raised while
    merging (currently broker-profile resolution); the validator surfaces them
    so an apply can never proceed past a failed merge step.
    """

    merged = copy.deepcopy(current)
    _merge_devices(
        merged,
        draft.get("devices"),
        issues,
        identity_token_key=identity_token_key,
        removed_external=draft.get(_REMOVED_EXTERNAL_FIELD),
        held_in_config=held_in_config,
        resolved=resolved,
    )
    _merge_grid_meters(merged, draft, issues)
    _merge_zendure_mqtt_broker(merged, draft.get("zendure_mqtt"))
    _merge_features(merged, draft.get("features"), issues)
    if operating_in_config:
        _merge_features(merged, operating_feature_edits(draft), issues, operating=True)
    return merged


def _refused_values(issues, refused, label=None):
    """Report values the mutation refused as merge errors, so no apply passes."""

    for issue in refused:
        message = f"{label}: {issue.message}" if label else issue.message
        issues.append(_issue(issue.code, message))


def _is_mqtt_draft_item(item):
    return item.get("kind") == "zendure_mqtt" or item.get("type") == "zendure_mqtt"


# Connection/identity keys owned by exactly one transport. A transport switch
# removes the old transport's keys and nothing else, so common tuning values
# and unknown custom keys survive the switch untouched.
_LOCAL_API_ONLY_DEVICE_KEYS = ("ip", "sn", "port", "connection_type")
_ZENDURE_MQTT_ONLY_DEVICE_KEYS = (
    "type",
    "serial_number",
    "device_id",
    "product",
    "product_key",
    "mqtt",
    "capabilities",
    "hardware_profile",
    "power_write_profile",
)


# Keys that outlive a change of MQTT connection: the config type stays
# zendure_mqtt and the physical serial names the same inverter.
_ZENDURE_MQTT_DEVICE_IDENTITY_KEYS = ("type", "serial_number")
# Everything a concrete MQTT connection owns — broker, route, topic identity and
# the write/hardware profile bound to it. Selecting a different connection
# replaces all of them at once so nothing from the old broker or account can
# survive; name, enabled and every common tuning value stay untouched.
_ZENDURE_MQTT_CONNECTION_KEYS = tuple(
    key
    for key in _ZENDURE_MQTT_ONLY_DEVICE_KEYS
    if key not in _ZENDURE_MQTT_DEVICE_IDENTITY_KEYS
)


def _strip_stale_transport_keys(device, transport):
    stale = (
        _ZENDURE_MQTT_ONLY_DEVICE_KEYS
        if transport == "local_api"
        else _LOCAL_API_ONLY_DEVICE_KEYS
    )
    for key in stale:
        device.pop(key, None)
    return device


def _strip_stale_connection_keys(device):
    for key in _ZENDURE_MQTT_CONNECTION_KEYS:
        device.pop(key, None)
    return device


def materialize_maintenance_device(
    *,
    existing_device,
    draft_item,
    transport,
    defaults,
    connection_switched=False,
    broker_sources=None,
    issues=None,
    keep_operating=False,
):
    """Materialize one maintenance draft entry into a config device.

    Value precedence: existing explicit device values, then explicit draft
    edits, then the central catalog defaults. A transport switch keeps the
    device's common/custom values and replaces only the connection: the old
    transport's keys are dropped before the new transport's fields apply.
    ``connection_switched`` applies the same replacement within one transport,
    for an MQTT device moved to another concrete MQTT connection — its stale
    connection keys go first, so the selected broker, route, topic identity and
    write profile are projected as one whole instead of patched field by field.
    The operating values of the draft entry are kept in the config device for
    a new device, where ``keep_operating`` says the running EMS keeps no
    runtime entry for it (admin/operation_settings.py config_held_device_names),
    and where the save changes the serial its runtime entry is keyed by: the
    next start finds no entry for the new serial and seeds it from the config.
    A transport switch fills no operating default the device does not hold.
    Missing common defaults materialize for brand-new devices and transport
    switches only — an untouched existing device keeps its byte-exact stored
    shape so a no-op apply never rewrites config.
    """

    is_mqtt = transport == "zendure_mqtt"
    new_device = existing_device is None
    switched = not new_device and is_zendure_mqtt_device_config(existing_device) != is_mqtt
    if new_device:
        device = {}
    elif switched:
        device = _strip_stale_transport_keys(copy.deepcopy(existing_device), transport)
    elif is_mqtt and connection_switched:
        device = _strip_stale_connection_keys(copy.deepcopy(existing_device))
    else:
        device = copy.deepcopy(existing_device)
    refused = []
    if is_mqtt:
        apply_zendure_mqtt_draft_fields(
            device, draft_item, broker_sources=broker_sources, issues=refused
        )
    else:
        _apply_device_fields(device, draft_item, refused)
    if new_device:
        apply_common_device_values(device, draft_item, operating_device_value_fields(), issues=refused)
    elif keep_operating:
        apply_common_device_values(device, _operating_edits(existing_device, draft_item), operating_device_value_fields(), issues=refused)
    if issues is not None:
        label = str(device.get("name") or draft_item.get("name") or "Device").strip()
        _refused_values(issues, refused, label)
    if new_device or switched:
        for key, value in defaults.items():
            if key not in device and (new_device or keep_operating or key not in OPERATION_DEVICE_KEYS):
                device[key] = copy.deepcopy(value)
    if not new_device and _identity_of(existing_device) != _identity_of(device):
        apply_common_device_values(device, draft_item, operating_device_value_fields(), issues=refused)
    return device


def _identity_of(device):
    """The serial, else the name, the EMS keys a device's runtime entry by."""

    group = device_group(device)
    return group[1] if group is not None else None


PROPOSAL_IDENTITY_MISMATCH_CODE = "mqtt_proposal_identity_mismatch"
PROPOSAL_IDENTITY_MISMATCH_MESSAGE = (
    "The selected connection belongs to a different inverter. Rerun discovery "
    "and choose a connection for the same physical device."
)


def _declared_ref_for_selected_endpoint(config, item):
    """Ref an already declared profile uses for this selection's endpoint.

    A proposal names its endpoint under a freshly generated ref, so the same
    physical broker can appear under two refs until the apply reuses the stored
    profile. Scoped route identities are keyed on the ref, so without this the
    same connection would compare as two scopes.
    """

    broker = item.get("broker")
    if not isinstance(broker, dict) or not broker:
        return None
    ref = str(broker.get("ref") or "").strip()
    try:
        endpoint = draft_broker_endpoint(broker)
    except BrokerEndpointError:
        return None
    if not source_is_local(endpoint, ref):
        return None
    identity = normalized_broker_identity(
        endpoint_broker_profile(endpoint, SOURCE_LOCAL_MQTT)
    )
    if identity is None:
        return None
    for declared_ref, profile in existing_broker_profiles(config).items():
        if normalized_broker_identity(profile) == identity:
            return declared_ref
    return None


def selected_connection_probe(config, item):
    """The selection as the server reads it, scoped the way config is scoped.

    A proposal names its endpoint under a freshly generated broker ref, so the
    probe is rewritten onto the already declared ref before any identity is
    resolved — otherwise one connection would compare as two scopes.
    """

    declared = _declared_ref_for_selected_endpoint(config, item)
    mqtt = item.get("mqtt") if isinstance(item.get("mqtt"), dict) else {}
    if declared and declared != str(mqtt.get("broker_ref") or "").strip():
        probe = copy.deepcopy(item)
        probe.setdefault("mqtt", {})["broker_ref"] = declared
        return probe
    return item


def selected_connection_identity_evidence(
    config, item, *, broker_sources=None, identity_token_key=None
):
    """Identity evidence of a resolved connection selection, scoped like config."""

    return resolve_inverter_identity_evidence(
        selected_connection_probe(config, item),
        broker_sources=broker_sources
        if broker_sources is not None
        else broker_sources_from_config(config),
        token_key=identity_token_key,
    )


def plan_trusted_selection(
    config, original, item, *, broker_sources=None, identity_token_key=None
):
    """The canonical plan for a trusted connection selection on a stored device.

    Both sides are read server-side — the stored config entry and the connection
    the resolver wrote onto the entry — so dropping or rewriting the browser's
    identity fields cannot make a foreign selection pass. The decision itself
    belongs to ``admin.connection_planner``; Maintenance only adapts the inputs.
    """

    return plan_connection_change(
        current_device=original,
        candidate=selected_connection_probe(config, item),
        intent=INTENT_SWITCH_CONNECTION,
        identity_token_key=identity_token_key,
        broker_sources=broker_sources
        if broker_sources is not None
        else broker_sources_from_config(config),
    )


def trusted_selection_targets_other_inverter(
    config, original, item, *, broker_sources=None, identity_token_key=None
):
    """True when a trusted connection selection names another physical inverter.

    A resolved proposal proves the connection exists, not that it belongs to the
    device the draft edits.
    """

    if not isinstance(item, dict) or item.get(TRUSTED_CONNECTION_SELECTION_FIELD) is not True:
        return False
    if not isinstance(original, dict):
        return False
    return not plan_trusted_selection(
        config,
        original,
        item,
        broker_sources=broker_sources,
        identity_token_key=identity_token_key,
    ).same_physical_device


def trusted_selection_conflicts_with_stored_device(
    original_name, item, *, base_dir=None, identity_token_key=None
):
    """True when a resolved selection would re-home the stored device it names.

    Reads the config from disk so the HTTP boundary can refuse a cross-device
    selection before any merge, broker provisioning, backup or write happens.
    """

    name = str(original_name or "").strip()
    if not name:
        return False
    error, _raw, current = _load_current(base_dir)
    if error is not None:
        return False
    original = next(
        (
            device
            for device in _config_devices(current)
            if str(device.get("name") or "") == name
        ),
        None,
    )
    if original is None:
        return False
    if is_external_mqtt_device_config(original):
        return not _same_catalog_device(original, item)
    return trusted_selection_targets_other_inverter(
        current, original, item, identity_token_key=identity_token_key
    )


def _resolve_original_device(
    item,
    by_name,
    identity_index,
    alias_owners,
    token_index,
    evidence_by_id,
    claimed_ids,
    issues,
    *,
    broker_sources,
    identity_token_key,
):
    """Find the config entry a draft item edits, failing closed on conflicts.

    ``original_name`` is authoritative when it resolves. Otherwise the item's
    trusted identity aliases (serial, scoped route, endpoint) are intersected
    against the configured devices: a route-only entry still matches a later
    serial-bearing observation of the same route (enrichment), while a shared
    route that claims a different physical serial is a contradiction and refuses
    to guess. When name and identity resolve to different originals, or one alias
    is ambiguous across entries, the merge fails closed — unless the draft names
    one of the entries that share it: the paths kept to one inverter (#430) share
    its serial, and the name says which of them the item edits.
    """

    named = by_name.get(str(item.get("original_name") or ""))
    evidence = resolve_inverter_identity_evidence(
        item,
        broker_sources=broker_sources,
        token_key=identity_token_key,
    )
    supplied_token = supplied_identity_token(item)
    token_match = token_index.get(supplied_token) if supplied_token else None
    label = str(item.get("name") or item.get("original_name") or "device").strip()

    matched = None
    if evidence is not None:
        hits = []
        for key in evidence.comparison_keys:
            if key in identity_index:
                found = identity_index[key]
                if found is None and named is not None and any(owner is named for owner in alias_owners.get(key, ())):
                    found = named
                if found is None:
                    # A trusted alias shared by two configured entries is
                    # ambiguous; refuse to guess which one is edited.
                    issues.append(
                        _issue(
                            "device_identity_conflict",
                            f"{label}: a trusted identity alias matches more than "
                            "one configured device. Reload the current config and "
                            "review the draft.",
                        )
                    )
                    return None
                if all(found is not hit for hit in hits):
                    hits.append(found)
        if len(hits) > 1:
            issues.append(
                _issue(
                    "device_identity_conflict",
                    f"{label}: the draft's identity aliases refer to different "
                    "configured devices. Reload the current config and review the "
                    "draft.",
                )
            )
            return None
        if hits:
            matched = hits[0]

    if (
        supplied_token
        and evidence is not None
        and evidence.opaque_tokens
        and not any(
            hmac.compare_digest(supplied_token, token)
            for token in evidence.opaque_tokens
        )
    ):
        issues.append(
            _issue(
                "device_identity_conflict",
                f"{label}: the server-issued device identity does not match the "
                "draft's physical or scoped route identity. Reload the current "
                "config and review the draft.",
            )
        )
        return None

    candidates = [
        candidate for candidate in (named, matched, token_match) if candidate is not None
    ]
    if candidates and any(candidate is not candidates[0] for candidate in candidates[1:]):
        issues.append(
            _issue(
                "device_identity_conflict",
                f"{label}: the draft name, physical identity and scoped route "
                "identity refer to different configured devices. Reload the "
                "current config and review the draft.",
            )
        )
        return None
    if supplied_token and evidence is None and named is None and token_match is None:
        issues.append(
            _issue(
                "device_identity_conflict",
                f"{label}: the server-issued device identity is unknown or stale. "
                "Reload the current config and review the draft.",
            )
        )
        return None

    resolved = named or token_match or matched
    # A shared route with a different serial is a conflict only for an
    # identity/token match — a device the draft did not name. When the draft
    # authoritatively names the entry (``original_name``), the user is editing
    # that one device, so correcting/changing its serial on the same route is a
    # legitimate edit, not a contradiction between two devices.
    if (
        named is None
        and resolved is not None
        and evidence is not None
        and identity_evidence_conflict(evidence, evidence_by_id.get(id(resolved)))
    ):
        issues.append(
            _issue(
                "device_identity_conflict",
                f"{label}: this Cloud route is already bound to a different "
                "physical serial. Reload the current config and review the draft.",
            )
        )
        return None

    if named is not None:
        return named
    fallback = token_match or matched
    if fallback is not None and id(fallback) not in claimed_ids:
        return fallback
    return None


def _restore_unchanged_cloud_display_name(original, item, broker_sources):
    """Keep a redacted no-op name byte-exact without trusting browser input."""

    if not isinstance(original, dict) or not isinstance(item, dict):
        return item
    mqtt = original.get("mqtt")
    if not isinstance(mqtt, dict):
        return item
    broker_ref = str(mqtt.get("broker_ref") or "default").strip()
    source = str(mqtt.get("source") or broker_sources.get(broker_ref) or "")
    if source != "zendure_cloud_mqtt":
        return item
    original_name = str(original.get("name") or "").strip()
    sensitive = frozenset(
        raw.strip()
        for raw in (mqtt.get("device_id"), mqtt.get("product_key"))
        if isinstance(raw, str) and raw.strip()
    )
    safe_name = mask_external_mqtt_string(
        original_name, sensitive_values=sensitive, cloud_scoped=True
    )
    if safe_name == original_name or str(item.get("name") or "").strip() != safe_name:
        return item
    restored = copy.deepcopy(item)
    restored["name"] = original_name
    return restored


def _referenced_external_device(item, external_by_ref):
    ref = item.get(_EXTERNAL_ENTRY_REF_FIELD) if isinstance(item, dict) else None
    return external_by_ref.get(ref) if isinstance(ref, str) else None


def _installed_external_device(item, external_by_ref, kept_ids, issues):
    """The installed external entry a draft item refers to, or ``None`` and an issue.

    The browser only says which installed entry stays, by the reference the
    server issued with the draft, and says it once; the content always comes
    from the installed config. Anything the item carries itself would otherwise
    become a device without passing a single check the device path applies.
    """

    installed = _referenced_external_device(item, external_by_ref)
    if installed is not None and id(installed) not in kept_ids:
        return installed
    label = str(item.get("name") or "").strip() or "External device"
    issues.append(
        _issue(
            "external_mqtt_device_not_installed",
            f"{label}: this row does not refer to exactly one installed external "
            "MQTT device, nor to one discovery found. Reload the current config "
            "and review the draft.",
        )
    )
    return None


def _unnamed_external_name(item, allocation_names, allocation_count):
    """A consumer is named after its catalog entry and id, anything else takes the next INV_ name."""

    mqtt = item.get("mqtt") if isinstance(item.get("mqtt"), dict) else {}
    entry = external_topic_family(mqtt.get("topic_family"))
    if entry is not None and entry.role == CONSUMER and valid_device_id(mqtt.get("device_id")):
        return default_device_name(entry, mqtt["device_id"])
    return next_compact_inverter_name(allocation_names, allocation_count)


def _is_adopted_external_device(item):
    """A new row for a catalog device the server resolved from current discovery."""

    return (
        item.get(TRUSTED_CONNECTION_SELECTION_FIELD) is True
        and not str(item.get("original_name") or "").strip()
        and not item.get(_EXTERNAL_ENTRY_REF_FIELD)
    )


def _adopted_external_device(merged, item, name, issues):
    """The entry for a catalog device picked from discovery.

    Built from the fields the server took from the trusted proposal, and only
    those; its broker is provisioned the way every adopted connection's is, and
    never as a Zendure Cloud profile, which carries no such device.
    """

    device = external_mqtt_fragment({"name": name, "mqtt": item.get("mqtt")})
    if item.get("enabled") is False:
        device["enabled"] = False
    _apply_pv_inputs(device, item)
    _apply_device_links(device, item, issues)
    _resolve_draft_broker_ref(
        merged, item.get("broker"), device["mqtt"], name, issues, local_only=True
    )
    return device


def _external_edit_hint(device):
    """What this page can change about an external device, said where it can.

    A retired entry takes no edit until Use connection moves it or Remove takes
    it out, and its own error says so.
    """

    if successor_family(zendure_mqtt_topic_family(device)) is not None:
        return ""
    return f" {EXTERNAL_DEVICE_EDIT_HINT}"


def _same_catalog_device(installed, item):
    """True when a resolved selection names the device ``installed`` reads."""

    mqtt = item.get("mqtt") if isinstance(item.get("mqtt"), dict) else {}
    family = _catalog_family_of(installed)
    return (
        bool(family)
        and family == str(mqtt.get("topic_family") or "")
        and zendure_mqtt_route_device_id(installed) == str(mqtt.get("device_id") or "")
    )


def _edited_external_device(merged, installed, item, issues):
    """The installed entry with the edits a catalog device allows.

    Its name, whether it is enabled, its web page and its empty PV inputs
    are the operator's; its broker changes only to one the server resolved from
    current discovery for this very device, and a retired family with it to
    its successor. Everything else --
    type, device id, any key the entry carries -- is the installed entry's,
    whatever the row says.
    """

    device = copy.deepcopy(installed)
    name = item.get("name")
    if (
        isinstance(name, str)
        and name.strip()
        and name != item.get("original_name")
    ):
        device["name"] = name.strip()
    enabled = item.get("enabled")
    if isinstance(enabled, bool) and enabled != config_entry_enabled(installed):
        device["enabled"] = enabled
    _apply_pv_inputs(device, item)
    _apply_device_links(device, item, issues)
    if item.get(TRUSTED_CONNECTION_SELECTION_FIELD) is True:
        label = str(device.get("name") or "External device").strip()
        if not _same_catalog_device(installed, item):
            issues.append(
                _issue(
                    PROPOSAL_IDENTITY_MISMATCH_CODE,
                    f"{label}: {PROPOSAL_IDENTITY_MISMATCH_MESSAGE}",
                )
            )
            return device
        mqtt = device.setdefault("mqtt", {})
        mqtt["topic_family"] = _catalog_family_of(installed)
        _resolve_draft_broker_ref(
            merged, item.get("broker"), mqtt, label, issues, local_only=True
        )
    return device


_REMOVED_EXTERNAL_FIELD = "removed_external"


def _removed_external_devices(refs, external_by_ref, issues):
    """The installed external entries the draft removes, by the server's references.

    Removal is a statement the card's Remove makes about one entry it showed,
    never something read from a row that is merely missing; a reference to no
    installed entry is refused rather than ignored.
    """

    removed = set()
    for ref in refs if isinstance(refs, list) else []:
        installed = external_by_ref.get(ref) if isinstance(ref, str) else None
        if installed is None:
            issues.append(
                _issue(
                    "external_mqtt_device_not_installed",
                    "The draft removes an external MQTT device that is not "
                    "installed. Reload the current config and review the draft.",
                )
            )
            continue
        removed.add(id(installed))
    return removed


def _external_devices_not_kept(originals, settled_ids, issues):
    """Installed external entries the draft neither kept nor removed, kept as installed."""

    dropped = []
    for device in originals:
        if not is_external_mqtt_device_config(device) or id(device) in settled_ids:
            continue
        issues.append(
            _issue(
                "external_mqtt_device_read_only",
                f"{str(device.get('name') or '').strip()} is an external MQTT "
                "device, and this draft neither keeps it nor removes it with its "
                "Remove button. Reload the current config and review the draft.",
            )
        )
        dropped.append(copy.deepcopy(device))
    return dropped


def _operating_edits(existing_device, item):
    """The operating values ``item`` changes from those its page loaded, else from those ``existing_device`` holds.

    An item the page added (no ``original_name``) that the merge matched to
    an existing entry by its serial brings all of its values, as a new device does.
    """

    base = item.get(OPERATING_BASE_KEY) if isinstance(item.get(OPERATING_BASE_KEY), dict) else None
    if not item.get("original_name"):
        return {key: item[key] for key in operating_device_value_fields() if key in item}
    edits = {}
    for key in operating_device_value_fields():
        if key not in item:
            continue
        before = base.get(key) if base is not None and key in base else existing_device.get(key, _NO_VALUE)
        if before is _NO_VALUE or values_differ(before, item[key]):
            if base is not None or before is not _NO_VALUE:
                edits[key] = item[key]
    return edits


_NO_VALUE = object()


def _is_operating_path(path):
    text = str(path or "")
    if text in OPERATION_SETTING_PATHS:
        return True
    head, _, key = text.rpartition(".")
    return head.startswith("devices[") and key in OPERATION_DEVICE_KEYS


def _held_in_config(original, held_in_config):
    return isinstance(original, dict) and str(original.get("name") or "").strip() in held_in_config


def _merge_devices(
    merged, devices, issues, *, identity_token_key=None, removed_external=None, held_in_config=frozenset(), resolved=None
):
    if not isinstance(devices, list):
        return
    originals = _config_devices(merged)
    by_name = {}
    for device in originals:
        key = str(device.get("name") or "")
        if key and key not in by_name:
            by_name[key] = device
    broker_sources = broker_sources_from_config(merged)
    identity_index = {}
    alias_owners = {}
    token_index = {}
    evidence_by_id = {}
    for device in originals:
        evidence = resolve_inverter_identity_evidence(
            device,
            broker_sources=broker_sources,
            token_key=identity_token_key,
        )
        if evidence is None:
            continue
        evidence_by_id[id(device)] = evidence
        # Index every trusted alias (serial AND scoped route AND endpoint), not
        # only the strongest one, so a route-only entry still matches a later
        # serial-bearing observation of the same route. A key shared by two
        # entries maps to None (ambiguous) and fails closed on match.
        for key in evidence.comparison_keys:
            identity_index[key] = None if key in identity_index else device
            alias_owners.setdefault(key, []).append(device)
        for token in evidence.opaque_tokens:
            token_index[token] = None if token in token_index else device
    claimed_ids = {
        id(by_name[str(item.get("original_name") or "")])
        for item in devices
        if isinstance(item, dict) and str(item.get("original_name") or "") in by_name
    }
    external_by_ref = _external_entry_refs(originals, identity_token_key)
    for item in devices:
        installed = _referenced_external_device(item, external_by_ref)
        if installed is not None:
            claimed_ids.add(id(installed))
    kept_external_ids = set()
    stored_entries = {id(device): copy.deepcopy(device) for device in originals}
    kept_paths = []
    allocation_names = [str(device.get("name") or "").strip() for device in originals]
    allocation_count = len(originals)
    defaults = device_common_defaults()

    result = []
    for position, item in enumerate(devices):
        if not isinstance(item, dict) or item.get("removed") is True:
            continue
        if item.get("kind") == EXTERNAL_MQTT_TYPE and _is_adopted_external_device(item):
            name = str(item.get("name") or "").strip() or _unnamed_external_name(
                item, allocation_names, allocation_count
            )
            allocation_count += 1
            allocation_names.append(name)
            result.append(_adopted_external_device(merged, item, name, issues))
            continue
        if item.get("kind") == EXTERNAL_MQTT_TYPE:
            installed = _installed_external_device(
                item, external_by_ref, kept_external_ids, issues
            )
            if installed is not None:
                kept_external_ids.add(id(installed))
                result.append(_edited_external_device(merged, installed, item, issues))
            continue
        original = _resolve_original_device(
            item,
            by_name,
            identity_index,
            alias_owners,
            token_index,
            evidence_by_id,
            claimed_ids,
            issues,
            broker_sources=broker_sources,
            identity_token_key=identity_token_key,
        )
        if is_external_mqtt_device_config(original):
            issues.append(
                _issue(
                    "external_mqtt_device_read_only",
                    f"{str(original.get('name') or '').strip()} is an external MQTT "
                    "device and cannot be edited as another kind of device. Reload "
                    "the current config and review the draft.",
                )
            )
            if id(original) not in kept_external_ids:
                kept_external_ids.add(id(original))
                result.append(copy.deepcopy(original))
            continue
        item = _restore_unchanged_cloud_display_name(
            original, item, broker_sources
        )
        if original is not None:
            claimed_ids.add(id(original))
            if resolved is not None:
                resolved["names"][position] = str(original.get("name") or "").strip()
        if original is None and "name" not in item:
            item = copy.deepcopy(item)
            item["name"] = next_compact_inverter_name(
                allocation_names, allocation_count
            )
        if original is None:
            allocation_count += 1
            name = str(item.get("name") or "").strip()
            if name:
                allocation_names.append(name)
        if _is_read_only_draft_item(item):
            result.append(_materialize_read_only_device(original, item, issues))
            continue
        if _is_paced_battery_draft_item(item):
            result.append(_materialize_paced_battery(original, item, issues))
            continue
        if _is_mqtt_draft_item(item):
            was_mqtt = is_zendure_mqtt_device_config(original)
            # A resolved proposal authorizes the connection, not the device: one
            # for another physical inverter leaves the stored entry untouched
            # rather than materializing a foreign identity into the preview.
            if trusted_selection_targets_other_inverter(
                merged,
                original,
                item,
                broker_sources=broker_sources,
                identity_token_key=identity_token_key,
            ):
                label = str(
                    item.get("name") or original.get("name") or "Zendure MQTT device"
                ).strip()
                issues.append(
                    _issue(
                        PROPOSAL_IDENTITY_MISMATCH_CODE,
                        f"{label}: {PROPOSAL_IDENTITY_MISMATCH_MESSAGE}",
                    )
                )
                result.append(copy.deepcopy(original))
                continue
            # Moving a stored device onto another concrete MQTT connection is a
            # proposal-authorized action. Whichever entry the merge resolved it
            # onto, an endpoint block the server never checked against current
            # discovery is refused here rather than provisioning a profile.
            untrusted = original is not None and zendure_mqtt_untrusted_connection_block(
                item
            )
            if untrusted:
                label = str(
                    item.get("name") or original.get("name") or "Zendure MQTT device"
                ).strip()
                issues.append(
                    _issue(
                        "mqtt_proposal_untrusted",
                        f"{label}: the selected MQTT connection is not backed by a "
                        "current discovery proposal; rerun discovery and pick the "
                        "connection again.",
                    )
                )
            connection_switched = was_mqtt and zendure_mqtt_connection_switched(
                original, item, broker_sources
            )
            device = materialize_maintenance_device(
                existing_device=original,
                draft_item=item,
                transport="zendure_mqtt",
                defaults=defaults,
                connection_switched=connection_switched,
                broker_sources=broker_sources,
                issues=issues,
                keep_operating=_held_in_config(original, held_in_config),
            )
            # A newly added device, a transport switch and an MQTT device moved
            # to another concrete connection provision their broker; an ordinary
            # field edit never rewrites an untouched broker profile.
            if not untrusted and (not was_mqtt or connection_switched):
                _resolve_draft_broker_ref(
                    merged,
                    item.get("broker"),
                    device.get("mqtt"),
                    str(device.get("name") or "Zendure MQTT device").strip(),
                    issues,
                )
        else:
            device = materialize_maintenance_device(
                existing_device=original,
                draft_item=item,
                transport="local_api",
                defaults=defaults,
                issues=issues,
                keep_operating=_held_in_config(original, held_in_config),
            )
        result.append(device)
        if resolved is not None:
            resolved["placed"][position] = len(result) - 1
        left = _connection_left(stored_entries.get(id(original)) if original is not None else None, item, device)
        if left is not None:
            result.append(left)
            kept_paths.append((left, str(device.get("name") or "").strip(), _connection_label(left, broker_sources)))
    removed_ids = _removed_external_devices(removed_external, external_by_ref, issues)
    if removed_ids & kept_external_ids:
        issues.append(
            _issue(
                "external_mqtt_device_read_only",
                "The draft both keeps and removes the same external MQTT device. "
                "Reload the current config and review the draft.",
            )
        )
        removed_ids -= kept_external_ids
    result.extend(
        _external_devices_not_kept(originals, kept_external_ids | removed_ids, issues)
    )
    _name_kept_paths(kept_paths, result)
    merged["devices"] = result


KEEP_PREVIOUS_CONNECTION = "keep_previous"


def _connection(entry):
    """Where an inverter entry is reached: its transport and the address or broker route that tells two of them apart."""

    if is_zendure_mqtt_device_config(entry):
        mqtt = entry.get("mqtt") if isinstance(entry.get("mqtt"), dict) else {}
        return ("mqtt", zendure_mqtt_broker_ref(entry), str(mqtt.get("host") or ""), str(mqtt.get("device_id") or entry.get("device_id") or ""))
    return ("local_api", str(entry.get("ip") or "").strip())


def _connection_left(stored, item, device):
    """The connection a switch moved an inverter away from, kept as a switched-off entry when the draft asks (``keep_previous``, #430).

    The stored entry as it was, ``enabled`` false: one device, two paths, one
    of them active; ``_name_kept_paths`` names it. Nothing is kept where the
    connection did not change.
    """

    if item.get(KEEP_PREVIOUS_CONNECTION) is not True or not isinstance(stored, dict) or _connection(stored) == _connection(device):
        return None
    kept = copy.deepcopy(stored)
    kept["enabled"] = False
    return kept


def _connection_label(entry, broker_sources):
    """How a kept path is told apart in its name: ``Local API``, ``MQTT`` or ``Cloud MQTT``."""

    if not is_zendure_mqtt_device_config(entry):
        return "Local API"
    source = broker_sources.get(zendure_mqtt_broker_ref(entry))
    return "Cloud MQTT" if source == "zendure_cloud_mqtt" else "MQTT"


def _name_kept_paths(kept_paths, result):
    """Name each kept path after the inverter and the connection it keeps (``WR1 (Local API)``), free among the names the save writes."""

    taken = {str(device.get("name") or "").strip() for device in result if all(device is not kept for kept, _, _ in kept_paths)}
    for kept, inverter, label in kept_paths:
        base = f"{inverter or 'Inverter'} ({label})"
        name = base
        number = 2
        while name in taken:
            name = f"{base} {number}"
            number += 1
        kept["name"] = name
        taken.add(name)


def _resolve_draft_broker_ref(merged, broker, mqtt, label, issues, *, local_only=False):
    """Persist the broker profile a selected Zendure MQTT connection references.

    The one provisioning path for every Admin consumer of a discovery proposal —
    inverter devices and the central MQTT grid meter alike. Runs the same shared
    resolver as Fresh Setup on the endpoint the browser passed through from the
    trusted proposal: a matching existing profile (any ref) is reused, a new
    endpoint provisions its own profile, and a ref that already exists with
    different connection data is rejected with an actionable conflict instead of
    being silently replaced. The effective ref is written back into ``mqtt`` and
    returned, or ``None`` when nothing was resolved. ``local_only`` consumers
    (the grid meter) never mint a Zendure Cloud profile: EMS Core rejects a cloud
    grid-meter broker, so one must not be provisioned for it.
    """

    if not isinstance(broker, dict) or not broker:
        return None
    validation = {"errors": issues}
    try:
        endpoint = draft_broker_endpoint(broker)
    except BrokerEndpointError as exc:
        issues.append(_issue("zendure_mqtt_broker_endpoint_invalid", f"{label}: {exc}."))
        return None
    settings = mqtt if isinstance(mqtt, dict) else {}
    ref = (
        str(broker.get("ref") or "").strip()
        or str(settings.get("broker_ref") or "").strip()
    )
    if not ref:
        return None
    if local_only and not source_is_local(endpoint, ref):
        return None
    resolved = resolve_broker_ref(
        merged,
        ref,
        endpoint,
        label,
        validation,
        default_zendure_cloud_auth_available,
        ref_conflict="reject",
    )
    if resolved is None:
        return None
    if isinstance(mqtt, dict):
        mqtt["broker_ref"] = resolved
    return resolved


def _merge_zendure_mqtt_broker(merged, broker):
    """Write the top-level Zendure MQTT broker from its draft, secrets preserved.

    An empty password field keeps the stored password; an explicit
    ``clear_password`` removes it. The ``brokers`` sub-profiles are never touched
    here.
    """

    if not isinstance(broker, dict) or not broker:
        return
    existing = merged.get("zendure_mqtt")
    existing_is_dict = isinstance(existing, dict)
    top_host_present = existing_is_dict and bool(str(existing.get("host") or "").strip())
    # Named-broker configs are owned by the setup/proposal flow. The maintenance
    # top-level broker form never writes legacy top-level host/port/tls beside
    # named profiles, so an unchanged draft is a strict no-op for them.
    if str(broker.get("managed") or "").strip() == "named" or (
        _has_named_brokers(existing) and not top_host_present
    ):
        return
    host = str(broker.get("host") or "").strip()
    if broker.get("present") is False and not host and not existing_is_dict:
        return
    creating = not existing_is_dict
    target = existing if existing_is_dict else {}
    if creating:
        merged["zendure_mqtt"] = target

    # The telemetry feature is always on, so the removed top-level ``enabled``
    # toggle is never written; an existing legacy key round-trips untouched
    # (the runtime ignores it). Optional keys are only written when the profile
    # already tracks them or the user supplies a value, so a minimal legacy
    # broker is never migrated with injected port/tls fields on a no-op apply.
    if host:
        target["host"] = host
    elif "host" in target:
        target["host"] = host
    if broker.get("port") not in (None, ""):
        target["port"] = _coerce_number(broker.get("port"))
    elif creating and host:
        target["port"] = default_mqtt_port(bool(broker.get("tls")))
    stored_tls, stored_invalid = (
        _stored_broker_tls(existing) if existing_is_dict else (False, False)
    )
    wanted_tls = bool(broker.get("tls"))
    if stored_invalid:
        if broker.get("tls_explicit") is True:
            if wanted_tls:
                target["tls"] = True
            elif "tls" in target:
                target["tls"] = False
    elif wanted_tls != stored_tls:
        target["tls"] = wanted_tls
    if "username" in broker:
        username = str(broker.get("username") or "").strip()
        if username:
            target["username"] = username
        elif target.get("username") not in (None, ""):
            target.pop("username", None)
    if broker.get("clear_password"):
        target.pop("password", None)
    else:
        password = broker.get("password")
        if isinstance(password, str) and password:
            target["password"] = password


def _apply_device_fields(device, item, refused=None):
    for key in ("name", "ip", "sn"):
        if key in item:
            device[key] = str(item.get(key) or "").strip()
    apply_common_device_values(device, item, issues=refused)
    enabled = bool(item.get("enabled", True))
    if enabled != config_entry_enabled(device) or ("enabled" not in device and item.get("has_enabled_key")):
        device["enabled"] = enabled


def _coerce_number(value):
    # Broker-profile ports are not catalog fields, but they read the same way a
    # catalog number does; a bool is left alone because it is never a port.
    if isinstance(value, bool):
        return value
    return coerce_catalog_value({"type": "number"}, value)


_GRID_METER_MODBUS_KEYS = ("unit_id",)
_GRID_METER_BRIDGE_KEYS = TIBBER_PULSE_BRIDGE_KEYS
_GRID_METER_DRAFT_KEYS = (
    "type", "ip", "port", "url", "power_path", "export_path", "channels", *_GRID_METER_MODBUS_KEYS,
    *HOMEWIZARD_P1_PAIRING_KEYS, *_GRID_METER_BRIDGE_KEYS, "link",
)
_GRID_METER_OPTIONAL_NUMBER_KEYS = frozenset({"port", "node_id", *_GRID_METER_MODBUS_KEYS})
_GRID_METER_MQTT_VIEW_KEYS = frozenset({"has_password", "tls"})


def _grid_meter_changes(grid_meter):
    """Turn the grid-meter draft into typed changes for the canonical mutation.

    Only keys the draft actually carries become changes, so a value the editor
    never rendered cannot clear a stored one. Narrowing to what the target
    variant may hold is the canonical mutation's job, not this adapter's.
    """

    changes = []
    for key in _GRID_METER_DRAFT_KEYS:
        if key not in grid_meter:
            continue
        value = grid_meter[key]
        if key in _GRID_METER_OPTIONAL_NUMBER_KEYS and value is None:
            continue
        changes.append(ConfigChange(key, value))
    mqtt = grid_meter.get("mqtt")
    if isinstance(mqtt, dict):
        changes.extend(
            ConfigChange(f"mqtt.{key}", value)
            for key, value in mqtt.items()
            if key not in _GRID_METER_MQTT_VIEW_KEYS
        )
    return changes


def _merge_grid_meters(merged, draft, issues):
    """The active grid meter and the switched-off ones (``grid_meter_alternatives``) from the draft.

    Each draft meter names the stored meter it shows (``source``): switching
    one on or off moves the stored block with its secrets, and the draft's
    fields apply on top as for any edit; a meter without a source is new. A
    stored meter no draft meter names is removed. An active meter without a
    source edits the stored active one, as before this list existed, unless a
    switched-off meter took that one. A draft without the alternatives list
    edits the active meter alone and keeps the stored switched-off ones. What
    no draft can show stays as written: an entry of the list that is no meter
    block keeps its place, and a list without meters, or a value that is no
    list, is left alone unless a meter is kept in it.
    """

    alternatives = draft.get(GRID_METER_ALTERNATIVES)
    if not isinstance(alternatives, list):
        _merge_grid_meter(merged, draft.get("grid_meter"), issues)
        return
    stored = {GRID_METER_ACTIVE: merged.get("grid_meter")}
    stored.update(
        (f"{GRID_METER_ALTERNATIVE}{index}", meter)
        for index, meter in enumerate(stored_grid_meter_alternatives(merged))
    )

    claimed = {str(meter.get("source") or "") for meter in alternatives if isinstance(meter, dict)}

    def start(meter, default=""):
        block = stored.get(str(meter.get("source") or "") or default)
        return copy.deepcopy(block) if isinstance(block, dict) else None

    active = draft.get("grid_meter")
    if isinstance(active, dict) and active.get("present") is not False:
        stored_block = start(active, "" if GRID_METER_ACTIVE in claimed else GRID_METER_ACTIVE)
        merged["grid_meter"] = stored_block if stored_block is not None else {}
        _merge_grid_meter(merged, active, issues)
        if stored_block is None and not str(merged["grid_meter"].get("type") or "").strip():
            issues.append(_issue("grid_meter_type_missing", "Choose the type of the grid meter you set up."))
    else:
        _merge_grid_meter(merged, active, issues)
    kept = []
    for position, meter in enumerate(alternatives):
        if not isinstance(meter, dict) or meter.get("present") is False:
            continue
        stored_block = start(meter)
        target = stored_block if stored_block is not None else {}
        _merge_grid_meter(merged, meter, issues, target=target, label=f"Switched-off grid meter {position + 1}")
        if stored_block is None and not str(target.get("type") or "").strip():
            issues.append(_issue("grid_meter_alternative_invalid", f"Switched-off grid meter {position + 1} has no meter type."))
            continue
        kept.append(target)
    written = merged.get(GRID_METER_ALTERNATIVES)
    for index, item in enumerate(written if isinstance(written, list) else []):
        if not isinstance(item, dict):
            kept.insert(min(index, len(kept)), item)
    if kept:
        merged[GRID_METER_ALTERNATIVES] = kept
    elif stored_grid_meter_alternatives(merged):
        merged.pop(GRID_METER_ALTERNATIVES, None)


def _merge_grid_meter(merged, grid_meter, issues, *, target=None, label="Grid meter"):
    """Apply the grid-meter draft, then resolve any broker the draft names.

    Field interpretation, the variant switch and the nested/legacy-flat decision
    all belong to the canonical mutation; what stays here is the Maintenance
    policy around it — an absent meter may be removed, and a draft broker is
    resolved against this config's own profiles. ``target`` is a switched-off
    meter's block, edited the same way; without it, the active meter's.
    """

    if not isinstance(grid_meter, dict):
        return
    if target is None:
        if grid_meter.get("present") is False:
            merged.pop("grid_meter", None)
            return
        target = merged.get("grid_meter")
        if not isinstance(target, dict):
            target = {}
            merged["grid_meter"] = target

    result = apply_grid_meter_changes(
        target,
        _grid_meter_changes(grid_meter),
        MAINTENANCE_POLICY,
        credential=CredentialIntent.from_draft(grid_meter.get("mqtt")),
    )
    _refused_values(issues, result.errors, label)

    new_type = str(target.get("type") or "").strip().lower()
    if new_type in _MQTT_GRID_METER_TYPES:
        broker = grid_meter.get("broker")
        if isinstance(broker, dict) and broker:
            _resolve_draft_broker_ref(
                merged,
                broker,
                _grid_meter_mqtt_container(target),
                label,
                issues,
                local_only=True,
            )


def _grid_meter_mqtt_container(target):
    """The dict that holds the meter's MQTT settings, ``grid_meter.mqtt``."""

    nested = target.get("mqtt")
    if isinstance(nested, dict):
        return nested
    nested = {}
    target["mqtt"] = nested
    return nested


def _merge_features(merged, features, issues, *, operating=False):
    """The settings draft onto ``merged``, its operating settings left out.

    Those live in the runtime state and are written there by the apply
    (``admin.operation_settings``), except while a fresh setup's reset is
    pending (``operating``: the changed ones, held_by_config).

    Switching analytics on here puts the bundled InfluxDB secret where Docker
    reads it, as Setup does: a config that ran Setup with analytics off still
    holds the template's path in the image, and nothing else in the Admin
    could move it. An apply that switches nothing leaves the file as it is.
    """

    if not isinstance(features, dict):
        return
    analytics_was_on = resolve_influxdb_config(merged)["enabled"]
    result = apply_config_changes(
        merged,
        [ConfigChange(path, value) for path, value in features.items() if operating or path not in OPERATION_SETTING_PATHS],
        MAINTENANCE_POLICY,
        field_index=_maintenance_field_index(),
    )
    _refused_values(issues, result.errors)
    if not analytics_was_on and resolve_influxdb_config(merged)["enabled"]:
        _normalize_bundled_influx_secret(merged)


# --- validation ----------------------------------------------------------


def _has_enabled_cloud_control_device(config):
    brokers = (config.get("zendure_mqtt") or {}).get("brokers")
    if not isinstance(brokers, dict):
        return False
    cloud_refs = {
        ref
        for ref, broker in brokers.items()
        if isinstance(broker, dict)
        and broker.get("source") == "zendure_cloud_mqtt"
    }
    if not cloud_refs:
        return False
    for device in config.get("devices") or []:
        if not isinstance(device, dict) or not config_entry_enabled(device):
            continue
        if not is_control_zendure_mqtt_device_config(device):
            continue
        if (device.get("mqtt") or {}).get("broker_ref") in cloud_refs:
            return True
    return False


_COMMON_DEVICE_VALUE_KEYS = tuple(
    key
    for key in device_common_field_keys()
    if device_common_defaults().get(key) != [] and key not in OPERATION_DEVICE_KEYS
)


def _append_common_value_warning(validation, device, label, transport_label):
    """Flag an enabled control device that lacks common tuning values.

    A warning, not an error: legacy configs relying on runtime fallbacks stay
    applyable byte-for-byte, but an incomplete control device can no longer
    pass preview as silently fully configured. A key whose central default is
    an empty list (``unused_pv_inputs``) means the same left out, so it is no
    gap.
    """

    if not config_entry_enabled(device):
        return
    missing = [key for key in _COMMON_DEVICE_VALUE_KEYS if key not in device]
    if not missing:
        return
    validation["warnings"].append(
        _issue(
            "device_common_values_missing",
            f"{label} ({transport_label}): no configured value for "
            f"{', '.join(missing)}; the EMS runtime falls back to built-in "
            "defaults. Central defaults are added per device only when it is "
            "newly created or its transport is switched; existing entries are "
            "not changed retroactively.",
        )
    )


def _validate(config, merge_issues=()):
    validation = {"errors": list(merge_issues), "warnings": [], "info": []}
    # A reserved named broker ref (``default``) is rejected regardless of devices:
    # it collides with the implicit legacy top-level broker's identity.
    for issue in find_reserved_mqtt_broker_ref_issues(config):
        validation["errors"].append(_issue(issue["code"], issue["message"]))
    zendure_block = config.get("zendure_mqtt")
    if isinstance(zendure_block, dict) and legacy_default_broker_present(zendure_block):
        try:
            resolve_mqtt_tls_metadata(
                tls_mode=zendure_block.get("tls_mode"),
                tls=zendure_block.get("tls"),
                tls_insecure=zendure_block.get("tls_insecure"),
            )
        except ValueError as exc:
            hint = (
                "Turn TLS on for this broker, or set zendure_mqtt.tls_insecure "
                "to false in config.json."
                if str(exc) == TLS_INSECURE_WITHOUT_TLS
                else "Correct zendure_mqtt.tls, tls_insecure and tls_mode in "
                "config.json: true or false without quotes, and no value that "
                "contradicts tls_mode."
            )
            validation["errors"].append(
                _issue(
                    "zendure_mqtt_tls_invalid",
                    f"The Zendure MQTT broker TLS settings are invalid: {exc}. {hint}",
                )
            )
        try:
            parse_mqtt_port(zendure_block.get("port"), default=MQTT_DEFAULT_PORT)
        except ValueError as exc:
            validation["errors"].append(
                _issue(
                    "zendure_mqtt_port_invalid",
                    f"The Zendure MQTT broker port is invalid: {exc}. EMS would run "
                    "without this broker; enter a whole number from 1 to 65535.",
                )
            )
    devices = config.get("devices")
    if not isinstance(devices, list) or not devices:
        validation["errors"].append(_issue("no_devices", "At least one inverter is required."))
    else:
        if not has_runtime_control_device(config):
            validation["errors"].append(
                _issue(
                    "no_control_devices",
                    "At least one enabled API or MQTT output-control inverter is required; telemetry-only MQTT devices cannot run the EMS control loop.",
                )
            )
        broker_views = zendure_mqtt_broker_profile_views(config.get("zendure_mqtt"))
        known_refs = set(broker_views)
        zmqtt = config.get("zendure_mqtt")
        brokers_defined = isinstance(zmqtt, dict) and bool(zmqtt.get("brokers"))
        # The broker profile is authoritative for a device's transport source,
        # which is a write-capability axis: validating without it would refuse
        # every control device as having no resolvable source.
        device_broker_sources = broker_sources_from_config(config)
        names = []
        for index, device in enumerate(devices, 1):
            if not isinstance(device, dict):
                validation["errors"].append(
                    _issue("device_invalid", f"Inverter {index} is not a valid entry.")
                )
                continue
            name = str(device.get("name") or "").strip()
            names.append(name)
            label = name or f"inverter {index}"
            if not name:
                validation["errors"].append(
                    _issue("device_name_empty", f"Inverter {index} needs a config name.")
                )
            unused_inputs_problem = unused_pv_inputs_problem(device) if _reads_pv_inputs(device) else None
            if unused_inputs_problem:
                validation["errors"].append(
                    _issue(
                        "device_unused_pv_inputs_invalid",
                        f"{label}: {UNUSED_PV_INPUTS_KEY} {unused_inputs_problem}.",
                    )
                )
            if is_external_mqtt_device_config(device):
                hint = _external_edit_hint(device)
                for issue in validate_external_mqtt_device_config(
                    device,
                    known_broker_refs=known_refs,
                    brokers_defined=brokers_defined,
                    broker_sources=device_broker_sources,
                ):
                    if issue.get("severity") == "error":
                        validation["errors"].append(
                            _issue(
                                issue["code"],
                                f"{label}: {issue['message']}.{hint}",
                            )
                        )
                continue
            if is_zendure_mqtt_device_config(device):
                # Zendure MQTT devices never carry ip/sn. Pick the Core validator
                # by capability so an existing control (write-capable) device is
                # not forced off to satisfy the telemetry-only shape check.
                validator = (
                    validate_zendure_mqtt_control_device_config
                    if is_control_zendure_mqtt_device_config(device)
                    else validate_zendure_mqtt_device_config
                )
                for issue in validator(
                    device,
                    known_broker_refs=known_refs,
                    brokers_defined=brokers_defined,
                    broker_sources=device_broker_sources,
                ):
                    if issue.get("severity") == "error":
                        validation["errors"].append(
                            _issue(issue["code"], f"{label}: {issue['message']}.")
                        )
                # Telemetry-only MQTT devices never need control tuning values.
                if is_control_zendure_mqtt_device_config(device):
                    _append_common_value_warning(
                        validation, device, label, "Zendure MQTT"
                    )
                continue
            battery_kind = _paced_battery_kind(device)
            if battery_kind is not None:
                if not plain_host(device.get("ip")):
                    validation["errors"].append(
                        _issue("device_host_invalid", f"{label} has an invalid IP address or hostname.")
                    )
                try:
                    _PACED_BATTERIES[battery_kind][2](device)
                except ValueError as exc:
                    validation["errors"].append(_issue(f"{battery_kind}_device_invalid", f"{label}: {exc}"))
                continue
            if is_read_only_device_config(device):
                if not plain_host(device.get("ip")):
                    validation["errors"].append(
                        _issue("device_host_invalid", f"{label} has an invalid IP address or hostname.")
                    )
                spec = _READ_ONLY_KINDS[device_config_type(device)]
                try:
                    spec.settings(device)
                except ValueError as exc:
                    validation["errors"].append(_issue(spec.invalid_code, f"{label}: {exc}"))
                continue
            if not plain_host(device.get("ip")):
                validation["errors"].append(
                    _issue("device_host_invalid", f"{label} has an invalid IP address or hostname.")
                )
            serial = str(device.get("sn") or "").strip()
            if not serial or serial == _SERIAL_PLACEHOLDER:
                validation["errors"].append(
                    _issue("device_serial_missing", f"{label} requires a serial number.")
                )
            _append_common_value_warning(validation, device, label, "Local API")
        duplicates = sorted({name for name in names if name and names.count(name) > 1})
        if duplicates:
            validation["errors"].append(
                _issue(
                    "device_name_duplicate",
                    f"Config names must be unique: {', '.join(duplicates)}.",
                )
            )
        for issue in find_duplicate_zendure_device_identities(
            devices, broker_sources=broker_sources_from_config(config)
        ):
            validation["errors"].append(_issue(issue["code"], issue["message"]))
        for issue in find_winter_policy_issues(config):
            validation["errors"].append(_issue(issue["code"], f"{issue['message']}."))
        for issue in find_zendure_mqtt_broker_profile_issues(config):
            message = issue["message"]
            if concerns_external_device(config, issue):
                message = f"{message}.{_external_edit_hint(devices[issue['device_index']])}"
            validation["errors"].append(_issue(issue["code"], message))

    grid_meter = config.get("grid_meter")
    if isinstance(grid_meter, dict):
        meter_type = str(grid_meter.get("type") or "").strip().lower()
        if meter_type and meter_type not in _GRID_TYPE_CHOICES:
            validation["errors"].append(
                _issue("grid_meter_type_invalid", f"Unknown grid meter type: {meter_type}.")
            )
        if meter_type in _HOST_GRID_METER_TYPES and not plain_host(grid_meter.get("ip")):
            if not (meter_type == "tasmota_http" and grid_meter.get("url")):
                validation["errors"].append(
                    _issue("grid_meter_host_invalid", "The grid meter has an invalid IP or hostname.")
                )
        if meter_type == E3DC_MODBUS_GRID_METER_TYPE:
            try:
                e3dc_modbus_grid_meter_settings(grid_meter)
            except ValueError as exc:
                validation["errors"].append(
                    _issue("grid_meter_e3dc_modbus_invalid", str(exc))
                )
        if meter_type == HOMEWIZARD_P1_GRID_METER_TYPE:
            try:
                homewizard_p1_grid_meter_settings(grid_meter)
                check_homewizard_p1_pairing_name(grid_meter)
            except ValueError as exc:
                validation["errors"].append(
                    _issue("grid_meter_homewizard_p1_unpaired", str(exc))
                )
        if meter_type in GRID_METER_READER_SETTINGS:
            try:
                GRID_METER_READER_SETTINGS[meter_type](grid_meter)
            except ValueError as exc:
                validation["errors"].append(
                    _issue("grid_meter_settings_invalid", str(exc))
                )
        if meter_type == TIBBER_PULSE_GRID_METER_TYPE:
            validation["errors"].extend(tibber_grid_meter_issues(grid_meter))
        # Parity with the Core resolver EMS runs at startup: an MQTT grid meter
        # that Core rejects (missing host/topic, unknown/disabled broker ref,
        # invalid port, conflicting inline settings) must fail Maintenance before
        # a payload is written, not silently pass and abort EMS boot. Core
        # messages carry no secrets, so they are safe to surface.
        if meter_type in _MQTT_GRID_METER_TYPES:
            try:
                resolved = resolve_grid_meter_mqtt_settings(config)
                normalize_mqtt_grid_meter_settings(
                    {"type": meter_type, "mqtt": resolved}, meter_type=meter_type
                )
            except MqttBrokerReferenceAmbiguousError as exc:
                validation["errors"].append(_issue(exc.code, str(exc)))
            except ValueError as exc:
                validation["errors"].append(
                    _issue("grid_meter_mqtt_invalid", str(exc))
                )
    else:
        validation["warnings"].append(_issue("grid_meter_missing", "No grid meter is configured."))

    if _has_enabled_cloud_control_device(config):
        validation["warnings"].append(
            _issue(
                "zendure_cloud_mqtt_single_controller",
                "Zendure Cloud MQTT output control is enabled: use only one "
                "active controller. Disable Zendure HEMS, Smart Matching, "
                "Zendure schedules and any other system that writes inverter "
                "power.",
            )
        )

    if not live_dir_in_data((config.get("storage") if isinstance(config.get("storage"), dict) else {}).get("live_dir")):
        validation["warnings"].append(
            _issue(
                "storage_live_dir_outside_data",
                "The live files directory is outside data/, where the Admin console cannot read the "
                "control snapshot and the broker status: its pages then show no running EMS. Keep it "
                "under data/ (data/live by default) and mount a RAM disk there on the host to keep the "
                "live files in RAM.",
            )
        )

    try:
        json.dumps(config, allow_nan=False)
    except (TypeError, ValueError):
        validation["errors"].append(
            _issue("config_not_serializable", "The resulting config is not valid JSON data.")
        )

    validation["ok"] = not validation["errors"]
    return validation


def _append_mqtt_credential_consumer_issues(validation, config):
    """Add the global MQTT credential contract issues to a validation result.

    Used by the read-only preview only: it enforces the same canonical/
    single-source contract as Core config validation and Admin Apply, keeping
    ``validation["ok"]`` in sync when a bad reference is present.
    """

    for issue in find_mqtt_credential_consumer_issues(config):
        validation["errors"].append(_issue(issue["code"], issue["message"]))
    validation["ok"] = not validation["errors"]


# --- diff ----------------------------------------------------------------


def summarize_config_changes(before, after, runtime_devices=None):
    """Return a compact, bounded diff of leaf-value changes between two configs.

    The flattening, ordering and secret suppression are the canonical ones; the
    Admin half is which keys count as secret and how far a value is bounded for
    UI rendering. A row is live as the apply's mirror makes it: a device key
    only where the mirror writes it into an entry ``runtime_devices``
    (runtime_device_entries) holds (live_device_paths), which for a key removed
    from a device is the default the EMS falls back to, and never another
    removed row. The rows compare
    devices by list position while the mirror compares each device with
    itself, so after a removal a row can show a neighbour's values under the
    removed device's position or miss a change of the neighbour the mirror
    writes; a device the EMS no longer builds is switched off, and a device
    whose default a system setting changed gets it, without a row of their own;
    and where several entries stand for one device, the write names the entry
    that speaks for it, which need not be the row that was changed.
    """

    diff = mutation_diff(
        before,
        after,
        is_secret_leaf=_is_secret_leaf,
        bound_value=_bounded,
    )
    # Which rows are live at once is Admin's half of the answer, and it comes
    # from the one module that owns the config/runtime overlap.
    live_devices = None if runtime_devices is None else live_device_paths(before, after, runtime_devices)
    for bucket in ("changes", "added", "removed"):
        source = before if bucket == "removed" else after
        for entry in diff.get(bucket) or []:
            if bucket == "removed":
                entry["applies_live"] = live_devices is not None and entry["path"] in live_devices
            else:
                entry["applies_live"] = applies_live(entry["path"], source, live_devices)
    return diff


__all__ = [
    "load_maintenance_config",
    "build_maintenance_draft",
    "materialize_maintenance_device",
    "preview_maintenance_config",
    "prepare_maintenance_config_apply",
    "summarize_config_changes",
    "redact_config_for_browser",
]

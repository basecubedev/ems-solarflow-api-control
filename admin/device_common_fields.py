# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared transport-independent inverter value handling for Admin flows.

One catalog-derived definition of the common (transport-independent) device
value set, its coercion and its default materialization. Both the Local API
and the Zendure MQTT maintenance paths project these values through this
module, so a future common ``devices[]`` catalog field reaches every editor
and merge path without a second transport-specific implementation.
Identity/connection fields (``name``/``ip``/``sn``/``mqtt.*``) stay explicitly
owned by each transport.
"""

import copy

from ems.config_catalog import (
    DEVICE_IDENTITY_FIELD_KEYS,
    DEVICE_LINK_FIELD_KEYS,
    config_field_index,
    device_common_defaults,
    is_editable_catalog_field,
)
from ems.config_mutation import apply_common_values, coerce_catalog_value

# Coercion is a config semantic, so it is owned by ems.config_mutation. Admin
# consumers keep reaching it through this module.
coerce_field_value = coerce_catalog_value


def is_editable_maintenance_field(field):
    """True for catalog fields an Admin editor may write.

    Read-only and secret fields stay out so no editor can surface
    a secret value or write outside the catalog.
    """

    return is_editable_catalog_field(field, scope="maintenance", allow_secret=False)


def common_device_value_fields():
    """Editable common device catalog fields keyed by their device key.

    Derived from the central catalog so the editable per-device value set is
    never a flow-local copy; identity keys keep dedicated handling.
    """

    return config_field_index(
        scope="maintenance",
        allow_secret=False,
        prefix="devices[].",
        exclude_keys=DEVICE_IDENTITY_FIELD_KEYS,
    )


def device_link_fields():
    """The web page fields every kind of device entry holds (``DEVICE_LINK_FIELD_KEYS``), keyed by their device key."""

    return {key: field for key, field in common_device_value_fields().items() if key in DEVICE_LINK_FIELD_KEYS}


def device_link_draft_values(device):
    """The web page values a stored device entry holds, for the editable draft of any kind."""

    return {key: copy.deepcopy(device[key]) for key in device_link_fields() if key in device}


def installation_device_value_fields():
    """The common device fields a config entry holds: without the operating ones.

    An operating device value (``ems.runtime_commands.OPERATION_DEVICE_KEYS``)
    lives in the runtime state, except for a device the running EMS keeps no
    runtime entry for (operating_device_value_fields).
    """

    from ems.runtime_commands import OPERATION_DEVICE_KEYS

    return {key: field for key, field in common_device_value_fields().items() if key not in OPERATION_DEVICE_KEYS}


def operating_device_value_fields():
    """The common device fields that are operating values.

    A config entry holds them only for a device the running EMS keeps no
    runtime entry for, a new one among them, until a live start moves them
    (admin/operation_settings.py config_held_device_names).
    """

    from ems.runtime_commands import OPERATION_DEVICE_KEYS

    return {key: field for key, field in common_device_value_fields().items() if key in OPERATION_DEVICE_KEYS}


def apply_common_device_values(device, item, fields=None, *, issues=None):
    """Write coerced installation values present in a draft entry onto a device.

    A value its type cannot hold is not written and is reported into ``issues``.
    """

    if fields is None:
        fields = installation_device_value_fields()
    return apply_common_values(device, item, fields, issues=issues)


def common_device_draft_values(device):
    """Common values stored on a config device, for the editable draft."""

    values = {}
    for key in common_device_value_fields():
        if key in device:
            values[key] = copy.deepcopy(device[key])
    return values


def materialize_common_device_defaults(device):
    """Fill missing common values with the central defaults.

    Existing explicit values (including explicit ``0``) are never replaced;
    only absent keys inherit the catalog/template default. Callers apply this
    to newly created devices and transport switches — never to an untouched
    existing device, whose byte-exact shape must survive a no-op apply.
    """

    for key, value in device_common_defaults().items():
        if key not in device:
            device[key] = copy.deepcopy(value)
    return device


__all__ = [
    "coerce_field_value",
    "is_editable_maintenance_field",
    "common_device_value_fields",
    "apply_common_device_values",
    "common_device_draft_values",
    "materialize_common_device_defaults",
]

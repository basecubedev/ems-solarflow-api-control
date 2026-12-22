# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``devices[]`` entries the EMS reads and never controls.

Every question of the form "does this entry reach a control or write path?"
asks :func:`is_read_only_device_config` first. An entry of a type named here
never becomes a controller device, never gets a runtime-state entry, and is
never reconciled, written or commanded, whatever else it carries.
"""

import logging
from collections.abc import Mapping

from ems.logging_utils import log_event

E3DC_MODBUS_DEVICE_TYPE = "e3dc_modbus"
OPENDTU_HTTP_DEVICE_TYPE = "opendtu_http"
SUNSPEC_MODBUS_DEVICE_TYPE = "sunspec_modbus"
AHOYDTU_HTTP_DEVICE_TYPE = "ahoydtu_http"
APSYSTEMS_EZ1_DEVICE_TYPE = "apsystems_ez1"
HUAWEI_SUN2000_DEVICE_TYPE = "huawei_sun2000_modbus"
SUNGROW_DEVICE_TYPE = "sungrow_modbus"
VICTRON_GX_DEVICE_TYPE = "victron_gx_modbus"
MODBUS_INVERTER_DEVICE_TYPES = frozenset({HUAWEI_SUN2000_DEVICE_TYPE, SUNGROW_DEVICE_TYPE, VICTRON_GX_DEVICE_TYPE})

READ_ONLY_DEVICE_TYPES = frozenset(
    {E3DC_MODBUS_DEVICE_TYPE, OPENDTU_HTTP_DEVICE_TYPE, SUNSPEC_MODBUS_DEVICE_TYPE, AHOYDTU_HTTP_DEVICE_TYPE, APSYSTEMS_EZ1_DEVICE_TYPE}
    | MODBUS_INVERTER_DEVICE_TYPES
)


def device_config_type(item):
    """The normalized ``type`` of one ``devices[]`` entry, or ``""``."""

    if not isinstance(item, Mapping):
        return ""
    return str(item.get("type") or "").strip().lower()


def is_read_only_device_config(item):
    """True for a ``devices[]`` entry the EMS may only read."""

    return device_config_type(item) in READ_ONLY_DEVICE_TYPES


def is_e3dc_modbus_device_config(item):
    return device_config_type(item) == E3DC_MODBUS_DEVICE_TYPE


def is_opendtu_http_device_config(item):
    return device_config_type(item) == OPENDTU_HTTP_DEVICE_TYPE


def is_sunspec_modbus_device_config(item):
    return device_config_type(item) == SUNSPEC_MODBUS_DEVICE_TYPE


def is_ahoydtu_http_device_config(item):
    return device_config_type(item) == AHOYDTU_HTTP_DEVICE_TYPE


def is_apsystems_ez1_device_config(item):
    return device_config_type(item) == APSYSTEMS_EZ1_DEVICE_TYPE


def is_modbus_inverter_device_config(item):
    """True for an inverter read over its maker's own Modbus register map."""

    return device_config_type(item) in MODBUS_INVERTER_DEVICE_TYPES


class ReadOnlyDevices:
    """Several kinds of read-only device read as one: refreshed in turn, tiled together.

    A kind that fails to refresh leaves the others read.
    """

    def __init__(self, runtimes):
        self._runtimes = list(runtimes)

    @property
    def names(self):
        return [name for runtime in self._runtimes for name in runtime.names]

    def refresh(self):
        for runtime in self._runtimes:
            try:
                runtime.refresh()
            except Exception as exc:
                log_event(logging.WARNING, "read_only_devices_refresh_failed", kind=type(runtime).__name__, error=exc)

    def tiles(self):
        return [tile for runtime in self._runtimes for tile in runtime.tiles()]

    def close(self):
        for runtime in self._runtimes:
            close = getattr(runtime, "close", None)
            if callable(close):
                close()


def combine_read_only_devices(*runtimes):
    """The read-only devices of every kind that has some, or ``None`` when no kind has."""

    present = [runtime for runtime in runtimes if runtime is not None]
    return ReadOnlyDevices(present) if present else None


def read_only_runtime_builders(e3dc_sessions, sunspec_links=None):
    """``type -> build(device_configs)`` for every read-only device type, one each.

    ``sunspec_links`` lets a SunSpec inverter share its connection with a
    SunSpec meter at the same endpoint; without it the inverter owns its own.
    """

    from ems.ahoydtu_http import build_ahoydtu_device_runtime
    from ems.apsystems_ez1 import build_ez1_device_runtime
    from ems.e3dc_runtime import build_e3dc_device_runtime
    from ems.modbus_inverters import build_modbus_inverter_runtime
    from ems.opendtu_http import build_opendtu_device_runtime
    from ems.sunspec_inverter import build_sunspec_inverter_runtime

    return {
        E3DC_MODBUS_DEVICE_TYPE: lambda configs: build_e3dc_device_runtime(configs, e3dc_sessions),
        OPENDTU_HTTP_DEVICE_TYPE: build_opendtu_device_runtime,
        SUNSPEC_MODBUS_DEVICE_TYPE: lambda configs: build_sunspec_inverter_runtime(configs, sunspec_links),
        AHOYDTU_HTTP_DEVICE_TYPE: build_ahoydtu_device_runtime,
        APSYSTEMS_EZ1_DEVICE_TYPE: build_ez1_device_runtime,
        **{
            device_type: (lambda configs, device_type=device_type: build_modbus_inverter_runtime(configs, device_type, sunspec_links))
            for device_type in sorted(MODBUS_INVERTER_DEVICE_TYPES)
        },
    }


def build_read_only_devices(device_configs, *, e3dc_sessions, sunspec_links=None):
    """The runtime that reads every enabled read-only entry of ``devices[]``, or ``None``."""

    builders = read_only_runtime_builders(e3dc_sessions, sunspec_links)
    return combine_read_only_devices(*(build(device_configs) for build in builders.values()))

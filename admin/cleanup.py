# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Cleanup feature's settings, as the Admin console reads them from ``config.json``.

``cleanup`` in ``config.json`` says how many EMS and Admin builds and how
many InfluxDB images stay after an update, how much space an update needs
free before it downloads anything, and how many backups of each kind stay.
A value missing or out of range falls back to its default, so a config
written before the feature existed cleans up as the defaults say; 0 keeps
everything of its kind, and a minimum of 0 checks nothing. With
``enabled: false`` nothing is removed and nothing is checked.

Import-side-effect-free.
"""

import math
from dataclasses import dataclass, field

SECTION = "cleanup"
BACKUP_KINDS = ("full", "config", "databases", "influxdb")
DEFAULT_KEEP_BUILDS = 5
DEFAULT_KEEP_INFLUXDB_IMAGES = 2
DEFAULT_MIN_FREE_SPACE_GB = 1
DEFAULT_BACKUPS = {"full": 5, "config": 10, "databases": 5, "influxdb": 3}
KEEP_IMAGES_RANGE = (0, 20)
KEEP_BACKUPS_RANGE = (0, 100)
FREE_SPACE_RANGE_GB = (0, 100)
BYTES_PER_GB = 1_000_000_000


def _count(value, default, limits):
    low, high = limits
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return default
    return value


def _gigabytes(value, default, limits):
    low, high = limits
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return value if low <= value <= high else default


@dataclass(frozen=True)
class CleanupSettings:
    """What the cleanup keeps and checks."""

    enabled: bool = True
    keep_builds: int = DEFAULT_KEEP_BUILDS
    keep_influxdb_images: int = DEFAULT_KEEP_INFLUXDB_IMAGES
    min_free_space_gb: float = DEFAULT_MIN_FREE_SPACE_GB
    backups: dict = field(default_factory=lambda: dict(DEFAULT_BACKUPS))

    @classmethod
    def from_config(cls, config):
        section = config.get(SECTION) if isinstance(config, dict) else None
        section = section if isinstance(section, dict) else {}
        backups = section.get("backups") if isinstance(section.get("backups"), dict) else {}
        return cls(
            enabled=section.get("enabled") is not False,
            keep_builds=_count(section.get("keep_builds"), DEFAULT_KEEP_BUILDS, KEEP_IMAGES_RANGE),
            keep_influxdb_images=_count(section.get("keep_influxdb_images"), DEFAULT_KEEP_INFLUXDB_IMAGES, KEEP_IMAGES_RANGE),
            min_free_space_gb=_gigabytes(section.get("min_free_space_gb"), DEFAULT_MIN_FREE_SPACE_GB, FREE_SPACE_RANGE_GB),
            backups={kind: _count(backups.get(kind), DEFAULT_BACKUPS[kind], KEEP_BACKUPS_RANGE) for kind in BACKUP_KINDS},
        )

    @property
    def min_free_bytes(self):
        return int(self.min_free_space_gb * BYTES_PER_GB)

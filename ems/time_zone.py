# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The time zone the EMS keeps its hours in, and where it comes from.

Schedules, winter's adjust hour, the full-charge assist's force time, the
night logic and the forecast's days are local hours, and inside a container
local time is whatever ``TZ`` says -- UTC where nothing sets it, as on an
installation whose ``.env`` or Compose file predates ``TZ``. ``system.timezone``
names the zone outright. Left empty, the EMS takes the host's zone: the Admin
console reads it through Docker and leaves it in ``data/host-timezone``
(``HOST_ZONE_FILENAME``), and a native EMS has it as its own. The EMS sets the
zone it chose as ``TZ`` before it reads any hour, so every reader of local time
in the process agrees. Import-side-effect-free.
"""

import functools
import json
import os
import re
import stat
import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

HOST_ZONE_FILENAME = "host-timezone"
SETTING = "setting"
HOST = "host"
ENVIRONMENT = "environment"
SOURCES = (SETTING, HOST, ENVIRONMENT)
LONGEST_NAME = 64
LONGEST_HOST_FILE = 128
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+)*")
LEGACY_NAMES = {
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
    "America/Catamarca": "America/Argentina/Catamarca",
    "America/Cordoba": "America/Argentina/Cordoba",
    "America/Godthab": "America/Nuuk",
    "America/Indianapolis": "America/Indiana/Indianapolis",
    "America/Jujuy": "America/Argentina/Jujuy",
    "America/Louisville": "America/Kentucky/Louisville",
    "America/Mendoza": "America/Argentina/Mendoza",
    "Africa/Asmera": "Africa/Asmara",
    "Asia/Calcutta": "Asia/Kolkata",
    "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Rangoon": "Asia/Yangon",
    "Asia/Saigon": "Asia/Ho_Chi_Minh",
    "Atlantic/Faeroe": "Atlantic/Faroe",
    "Europe/Kiev": "Europe/Kyiv",
    "Pacific/Enderbury": "Pacific/Kanton",
    "Pacific/Ponape": "Pacific/Pohnpei",
    "Pacific/Truk": "Pacific/Chuuk",
}
"""Older names a browser's time zone data still gives (ICU), by the name the zone database keeps now."""
_NOT_PLACES = frozenset({"Factory", "localtime", "posixrules"})
UTC_NAMES = frozenset({"UTC", "Etc/UTC", "Etc/GMT", "GMT", "Etc/Universal", "Universal", "Etc/Zulu", "Zulu"})
"""Names that read as UTC itself rather than as a place (frontend/dashboard-modern/src/lib/timeZone.js)."""


@functools.lru_cache(maxsize=1)
def known_zones():
    """The zone names this system's zone database holds, without the entries that name no place."""

    return frozenset(available_timezones()) - _NOT_PLACES


def zone_choices():
    """``known_zones`` in order, for a form that checks a name while it is typed."""

    return sorted(known_zones())


def zone_name(value):
    """``value`` as a zone name the zone database knows, or ``None``: a name like ``Europe/Berlin``, never a path or a POSIX rule.

    An older name a browser gives (``LEGACY_NAMES``) is read as the name kept now.
    """

    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or len(name) > LONGEST_NAME or not _NAME.fullmatch(name):
        return None
    name = LEGACY_NAMES.get(name, name)
    if name not in known_zones():
        return None
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return name


def configured_zone(config):
    """``system.timezone`` of ``config`` as a zone name; ``None`` where it is empty or names no zone."""

    system = config.get("system") if isinstance(config, dict) else None
    return zone_name(system.get("timezone")) if isinstance(system, dict) else None


def host_zone_path(data_dir):
    return Path(data_dir) / HOST_ZONE_FILENAME


def read_host_zone(data_dir):
    """The host's zone the Admin console left in the data directory, or ``None``.

    Read as a small regular file, never through a link: the EMS container's
    user can write the data directory.
    """

    try:
        fd = os.open(host_zone_path(data_dir), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        text = os.read(fd, LONGEST_HOST_FILE + 1).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)
    if len(text) > LONGEST_HOST_FILE:
        return None
    return zone_name(text.strip())


def read_config(config_path):
    """The config at ``config_path`` as JSON, or ``{}``: what the next EMS start reads of ``system.timezone``."""

    try:
        with open(config_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def host_zone_from(timezone_file, localtime_link):
    """The zone a host's ``/etc/timezone`` text or ``/etc/localtime`` link target names, or ``None``."""

    name = zone_name((timezone_file or "").strip().splitlines()[0] if (timezone_file or "").strip() else None)
    if name:
        return name
    target = (localtime_link or "").strip()
    return zone_name(target.split("/zoneinfo/", 1)[1]) if "/zoneinfo/" in target else None


def chosen_zone(config, data_dir):
    """``(name, source)``: the setting's zone, else the host's, else ``(None, "environment")`` -- ``TZ`` and ``/etc/localtime`` as they are."""

    name = configured_zone(config)
    if name:
        return name, SETTING
    name = read_host_zone(data_dir)
    if name:
        return name, HOST
    return None, ENVIRONMENT


def apply_zone(name, environ=None, tzset=None):
    """Make ``name`` the process's local zone: ``TZ`` and the C library's, so ``time.localtime`` and every later reader agree."""

    environ = os.environ if environ is None else environ
    environ["TZ"] = name
    (tzset or time.tzset)()


def process_zone_name(environ=None, localtime="/etc/localtime"):
    """The zone this process keeps its hours in, by name: ``TZ`` where this system's zone database holds it, else where ``/etc/localtime`` links, else ``UTC``.

    An older name the database lacks is UTC here, as the C library runs it.
    """

    environ = os.environ if environ is None else environ
    name = str(environ.get("TZ") or "").strip().lstrip(":")
    if name in known_zones():
        return name
    try:
        target = os.path.realpath(localtime)
    except OSError:
        target = ""
    return zone_name(target.split("/zoneinfo/", 1)[1]) if "/zoneinfo/" in target else "UTC"


def running_zone(config, data_dir, environ=None, localtime="/etc/localtime"):
    """``{"zone", "source", "next_start"}``: the zone this process keeps its hours in, where it came from, and the zone the next start takes where that differs."""

    name = process_zone_name(environ, localtime)
    chosen, source = chosen_zone(config, data_dir)
    if chosen is None or chosen == name:
        return {"zone": name, "source": source if chosen else ENVIRONMENT, "next_start": None}
    return {"zone": name, "source": ENVIRONMENT, "next_start": chosen}


def zone_key(zone):
    """A zone's name for a report: its key, else its text; ``None`` for no zone."""

    if zone is None:
        return None
    return getattr(zone, "key", None) or str(zone)

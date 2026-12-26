# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only EMS diagnose service layer.

Extracted verbatim from emsctl.py so that both the CLI (emsctl.py) and the
dashboard can consume the same diagnosis functions without importing the CLI.
This module is import-side-effect-free and must never import emsctl.

The report shape is a versioned public contract (see docs/developer/developer.md and
tests/test_emsctl_diagnose_contract.py); do not change it incompatibly without
bumping DIAGNOSE_SCHEMA_VERSION / SUPPORT_BUNDLE_VERSION.
"""

import argparse
import functools
import io
import json
import math
import os
import platform
import re
import shutil
import socket
import sqlite3
import stat
import statistics
import subprocess
import sys
import time
import zipfile
import zoneinfo
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dashboard import auth as dashboard_auth
from ems import anker, marstek
from ems import config as config_mod
from ems import storage as storage_mod
from ems import frost_recorder
from ems.time_zone import UTC_NAMES, chosen_zone, read_config
from ems.runtime_state import CONTROL_OFF_START_KEY
from ems.external_status import sanitize_external_mqtt_status
from ems.health import (
    CommHealth,
    render_device_health,
    render_grid_meter_health,
)
from ems.paths import (
    BASE_DIR,
    CONTROL_STATUS_FILENAME,
    readable_live_file,
    resolve_config_path,
    resolve_control_status_path,
    resolve_forecast_status_path,
    resolve_data_dir,
    resolve_project_path,
    resolve_runtime_path,
    resolve_dashboard_auth_path,
    resolve_template_path,
    root_config_waiting,
)
from ems.build_info import collect_build_info
from ems.control_status import CONTROL_STATUS_SCHEMA_VERSION
from ems.models import BATTERY_ABSENT
from ems.pv_inputs import unused_pv_inputs_problem
from ems.retired_defaults import CONFIG_REVISION_KEY
from ems.zendure_mqtt import config_entries as zendure_mqtt_entries
from ems.zendure_mqtt.builtin_broker import (
    broker_enabled,
    builtin_broker_root_causes,
    builtin_profile_users,
)
from ems.read_only_devices import (
    AHOYDTU_HTTP_DEVICE_TYPE,
    APSYSTEMS_EZ1_DEVICE_TYPE,
    E3DC_MODBUS_DEVICE_TYPE,
    MODBUS_INVERTER_DEVICE_TYPES,
    OPENDTU_HTTP_DEVICE_TYPE,
    SUNSPEC_MODBUS_DEVICE_TYPE,
    device_config_type,
    is_ahoydtu_http_device_config,
    is_apsystems_ez1_device_config,
    is_e3dc_modbus_device_config,
    is_modbus_inverter_device_config,
    is_opendtu_http_device_config,
    is_read_only_device_config,
    is_sunspec_modbus_device_config,
)
from ems.state_store import full_charge_assist_solar_phase


BATTERY_FULL_CHARGE_ASSIST_DEFAULTS = config_mod.BATTERY_FULL_CHARGE_ASSIST_DEFAULTS


DIAGNOSE_REDACT_KEYWORDS = (
    "password",
    "passwd",
    "passphrase",
    "token",
    "secret",
    "key",
    "apikey",
    "auth",
    "authorization",
    "credential",
    "credentials",
    "username",
    "hash",
    "serial",
    "latitude",
    "longitude",
    "identity",
    "sn",
    "bearer",
    "cookie",
    "session",
)
DIAGNOSE_REDACT_TOKEN_PAIRS = (("device", "id"), ("place", "name"))

DIAGNOSE_SCHEMA_VERSION = 1
SUPPORT_BUNDLE_VERSION = 2
ROOT_CAUSE_SEVERITIES = ("info", "warning", "error")

@dataclass
class DiagnosisSection:
    id: str
    title: str
    status: str
    metrics: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)


@dataclass
class DiagnosisResult:
    version: int
    timestamp: str
    status: str
    sections: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    root_causes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)


EXPORT_PEAK_WARNING_W = 100
EXPORT_PEAK_ERROR_W = 250
EXPORT_DURATION_WARNING_PERCENT = 20
EXPORT_AVERAGE_WARNING_W = 40
NEAR_ZERO_BAND_W = 30
SOC_SPREAD_WARNING_PERCENT = 15
SOC_SPREAD_ERROR_PERCENT = 30
LOW_SOC_PROTECTION_MARGIN_PERCENT = 3
# Past this a cached reading is no longer the value the control loop calculates
# with, it is history, and the energy statistics would keep integrating a device
# that has already gone quiet. Whichever of the two is more generous applies: the
# allowance scales with the loop, and the floor keeps a one-second loop from
# being nagged about an ordinary window.
ENERGY_TELEMETRY_WINDOW_MAX_PLAUSIBLE_INTERVALS = 12
ENERGY_TELEMETRY_WINDOW_MAX_PLAUSIBLE_SECONDS = 60


def diagnose_add(checks, section, level, code, message, hint=None, docs=None, **details):
    check = {
        "section": section,
        "level": level,
        "code": code,
        "message": message,
        "details": details,
    }
    if hint:
        check["hint"] = hint
    if docs:
        check["docs"] = docs
    checks.append(check)


FORECAST_STALE_SECONDS = 2 * 3600


def diagnose_forecast(checks, config_data, runtime_path, now=None):
    """The forecast's checks: what it needs, and what its status file says.

    Read-only. Nothing is said while the forecast is switched off. Its
    settings are read as the EMS reads them, the runtime state's operating
    values over the config's (``ems.config.forecast_over``).
    """

    from ems.runtime_state import read_runtime_data

    runtime_data = read_runtime_data(str(runtime_path)) if runtime_path else None
    section = config_mod.forecast_over(
        config_data.get("forecast") if isinstance(config_data, dict) else None,
        runtime_data if isinstance(runtime_data, dict) else None,
    )
    if section["enabled"] is not True:
        return
    crossed = config_mod.crossed_forecast_levels(
        config_data.get("forecast") if isinstance(config_data, dict) else None,
        runtime_data if isinstance(runtime_data, dict) else None,
    )
    if crossed is not None:
        diagnose_add(
            checks, "data", "warning", "forecast_levels_crossed",
            f"The forecast's chance of a poor day ({crossed[0]}) is not below that of a good day ({crossed[1]}); it runs with both defaults.",
            hint="Set the poor day's chance below the good day's under Settings > Features > Forecast > Day levels.",
        )
    if not config_mod.resolve_influxdb_config(config_data)["enabled"]:
        diagnose_add(
            checks, "data", "warning", "forecast_influx_required",
            "The forecast is switched on but InfluxDB is not; it learns from InfluxDB and stays idle without it.",
            hint="Switch on InfluxDB, or switch the forecast off.",
        )
        return
    if section["latitude"] is None or section["longitude"] is None:
        diagnose_add(
            checks, "data", "warning", "forecast_location_missing",
            "The forecast is switched on but has no place.",
            hint="Enter the installation's place under Settings > Features > Forecast.",
        )
        return
    if not runtime_path:
        return
    path = resolve_forecast_status_path(runtime_path, diagnose_live_dir(config_data, runtime_path))
    payload, error = diagnose_json_file(str(path))
    if error == "missing":
        diagnose_add(checks, "data", "warning", "forecast_status_missing", "The forecast has written no status yet; it does once the EMS runs with it switched on.", path=str(path))
        return
    if error or not isinstance(payload, dict):
        diagnose_add(checks, "data", "warning", "forecast_status_unreadable", f"The forecast status is unreadable: {error}", path=str(path))
        return
    now = time.time() if now is None else now
    problems = payload.get("problems") or {}
    for event, reason in sorted(problems.items()):
        diagnose_add(checks, "data", "warning", "forecast_problem", f"Forecast: {event} ({reason})", event=event, reason=reason)
    publishing = payload.get("publish")
    if isinstance(publishing, dict) and publishing.get("error"):
        diagnose_add(
            checks, "data", "warning", "forecast_publish_failed",
            (
                f"The forecast cannot publish to the broker {publishing['broker']!r}: {publishing['error']}."
                if publishing.get("broker") else f"The forecast cannot publish: {publishing['error']}."
            ),
            broker=publishing.get("broker"), reason=publishing["error"],
            hint="Check the forecast's broker (forecast.publish.broker) under Settings > Features > Forecast, and that the broker runs.",
        )
    snapshot = payload.get("snapshot")
    issued = snapshot.get("issued_at") if isinstance(snapshot, dict) else None
    if payload.get("state") == "weather_stale":
        diagnose_add(checks, "data", "warning", "forecast_weather_stale", "The forecast has had no new weather for more than six hours.", hint="Check the internet connection of the EMS host.")
    if issued is None:
        diagnose_add(checks, "data", "warning", "forecast_not_ready", f"The forecast has issued nothing yet (state {payload.get('state')}).", state=payload.get("state"))
        return
    age = now - float(issued)
    if age > FORECAST_STALE_SECONDS:
        diagnose_add(checks, "data", "warning", "forecast_stale", f"The last forecast is {round(age / 3600, 1)} h old.", age_seconds=round(age))
        return
    days = snapshot.get("days") or []
    level = days[0].get("level") if days else None
    diagnose_add(checks, "data", "ok", "forecast_ok", f"The forecast is current (today's level {level}).", day_level=level)


def diagnose_section_title(section_id):
    labels = {
        "environment": "Environment",
        "project": "Project structure",
        "runtime_paths": "Runtime paths",
        "config": "Config",
        "runtime_state": "Runtime state",
        "data": "Data/database",
        "dashboard": "Dashboard",
        "docker": "Docker",
        "hardware": "Hardware",
        "control": "Control diagnostics",
        "control_quality": "Control quality",
    }
    return labels.get(section_id, section_id.replace("_", " ").title())


def diagnose_status_from_checks(checks):
    if any(check.get("level") == "error" for check in checks):
        return "error"
    if any(check.get("level") == "warning" for check in checks):
        return "warning"
    return "ok"


def diagnose_slug(value):
    slug = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return slug or "unknown_root_cause"


def diagnose_standard_root_cause(value, source="diagnose"):
    if isinstance(value, dict):
        code = str(value.get("code") or diagnose_slug(value.get("title") or value.get("message") or source))
        severity = str(value.get("severity") or "warning").lower()
        if severity not in ROOT_CAUSE_SEVERITIES:
            severity = "warning"
        title = str(value.get("title") or code.replace("_", " ").title())
        message = str(value.get("message") or title)
        suggested = str(
            value.get("suggested_next_check")
            or "Review the related diagnose section for details."
        )
    else:
        title = str(value)
        code = diagnose_slug(title)
        severity = "warning"
        message = title
        suggested = "Review the related diagnose section for details."
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "message": message,
        "suggested_next_check": suggested,
    }


def diagnose_dedupe_root_causes(root_causes):
    deduped = []
    seen = set()
    for cause in root_causes:
        standard = diagnose_standard_root_cause(cause)
        key = (
            standard["code"],
            standard["severity"],
            standard["title"],
            standard["message"],
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(standard)
    return deduped


def diagnose_build_sections(checks):
    sections = []
    for section_id in sorted({check.get("section", "unknown") for check in checks}):
        section_checks = [check for check in checks if check.get("section") == section_id]
        sections.append(asdict(DiagnosisSection(
            id=section_id,
            title=diagnose_section_title(section_id),
            status=diagnose_status_from_checks(section_checks),
            metrics={
                "ok": sum(1 for check in section_checks if check.get("level") == "ok"),
                "warning": sum(1 for check in section_checks if check.get("level") == "warning"),
                "error": sum(1 for check in section_checks if check.get("level") == "error"),
            },
            warnings=[
                check.get("message")
                for check in section_checks
                if check.get("level") == "warning"
            ],
            errors=[
                check.get("message")
                for check in section_checks
                if check.get("level") == "error"
            ],
        )))
    return sections


def diagnose_builtin_mqtt(checks, config_data, config_path, runtime_path):
    """The built-in broker as the Admin switched it, and what the MQTT mapping reports.

    Read-only: the EMS never switches the broker. The findings become warnings
    and root causes; a broker nobody uses is no finding at all.
    """

    config_dir = os.path.dirname(os.path.abspath(str(config_path or resolve_config_path())))
    data_dir = os.path.dirname(os.path.abspath(str(runtime_path)))
    causes = builtin_broker_root_causes(
        config_data, config_dir, data_dir, install_root=BASE_DIR, runtime_path=str(runtime_path) if runtime_path else None
    )
    for cause in causes:
        diagnose_add(
            checks,
            "config",
            "warning",
            cause["code"],
            cause["title"],
            root_cause_code=cause["code"],
            suggested_next_check=cause["suggested_next_check"],
        )
    return {
        "enabled": broker_enabled(config_dir),
        "profile_users": builtin_profile_users(
            config_data, config_dir, install_root=BASE_DIR, runtime_path=str(runtime_path) if runtime_path else None
        ),
        "root_causes": causes,
    }


def diagnose_finalize_report(report):
    if report.get("control") and isinstance(report["control"].get("root_causes"), list):
        report["control"]["root_causes"] = diagnose_dedupe_root_causes(
            report["control"]["root_causes"]
        )
    if report.get("control_quality") and isinstance(report["control_quality"].get("root_causes"), list):
        report["control_quality"]["root_causes"] = diagnose_dedupe_root_causes(
            report["control_quality"]["root_causes"]
        )

    root_causes = []
    if report.get("runtime_state"):
        root_causes.extend(report["runtime_state"].get("root_causes", []))
    if report.get("control"):
        root_causes.extend(report["control"].get("root_causes", []))
    if report.get("control_quality"):
        root_causes.extend(report["control_quality"].get("root_causes", []))
    if report.get("builtin_mqtt"):
        root_causes.extend(report["builtin_mqtt"].get("root_causes", []))
    root_causes = diagnose_dedupe_root_causes(root_causes)

    warnings = [
        check.get("message")
        for check in report.get("checks", [])
        if check.get("level") == "warning"
    ]
    errors = [
        check.get("message")
        for check in report.get("checks", [])
        if check.get("level") == "error"
    ]
    sections = diagnose_build_sections(report.get("checks", []))
    model = DiagnosisResult(
        version=DIAGNOSE_SCHEMA_VERSION,
        timestamp=report.get("generated_at"),
        status=report.get("status", "unknown"),
        sections=sections,
        metrics=report.get("summary", {}),
        root_causes=root_causes,
        warnings=warnings,
        errors=errors,
    )

    build = collect_build_info()
    report["schema_version"] = DIAGNOSE_SCHEMA_VERSION
    report["ems_version"] = build["ems_version"]
    # ``build_serial`` is intentionally omitted: the diagnose output is run
    # through secret redaction, which treats any ``*serial*`` field as sensitive.
    report["build"] = {
        "release_version": build["release_version"],
        "build_label": build["build_label"],
        "git_commit_short": build["git_commit_short"],
        "git_branch": build["git_branch"],
        "git_describe": build["git_describe"],
        "git_dirty": build["git_dirty"],
        "channel": build["channel"],
        "build_id": build["build_id"],
    }
    report["diagnosis"] = asdict(model)
    report["sections"] = sections
    report["metrics"] = report.get("summary", {})
    report["root_causes"] = root_causes
    report["warnings"] = warnings
    report["errors"] = errors
    return report


def diagnose_json_file(path):
    if not os.path.exists(path):
        return None, "missing"
    try:
        with open(path) as f:
            return json.load(f), None
    except Exception as exc:
        return None, str(exc)


def diagnose_read_json_if_nonempty(path):
    if not os.path.exists(path):
        return None
    try:
        if os.path.getsize(path) == 0:
            return None
        with open(path) as f:
            json.load(f)
        return None
    except Exception as exc:
        return str(exc)


def diagnose_check_path(checks, section, code_prefix, path, label, *,
                        expect_file=False, expect_dir=False,
                        require_exists=True, check_read=False,
                        check_write=False, missing_level="error"):
    if os.path.exists(path):
        diagnose_add(
            checks,
            section,
            "ok",
            f"{code_prefix}_exists",
            f"{label} exists: {path}",
            path=path,
        )
    elif require_exists:
        diagnose_add(
            checks,
            section,
            missing_level,
            f"{code_prefix}_missing",
            f"{label} missing: {path}",
            path=path,
        )
        return
    else:
        diagnose_add(
            checks,
            section,
            "warning",
            f"{code_prefix}_missing",
            f"{label} does not exist: {path}",
            path=path,
        )
        return

    if expect_file and not os.path.isfile(path):
        diagnose_add(
            checks,
            section,
            "error",
            f"{code_prefix}_not_file",
            f"{label} is not a file: {path}",
            path=path,
        )
    if expect_dir and not os.path.isdir(path):
        diagnose_add(
            checks,
            section,
            "error",
            f"{code_prefix}_not_dir",
            f"{label} is not a directory: {path}",
            path=path,
        )
    if check_read:
        level = "ok" if os.access(path, os.R_OK) else "error"
        diagnose_add(
            checks,
            section,
            level,
            f"{code_prefix}_readable",
            f"{label} readable: {path}" if level == "ok" else f"{label} not readable: {path}",
            path=path,
        )
    if check_write:
        level = "ok" if os.access(path, os.W_OK) else "error"
        diagnose_add(
            checks,
            section,
            level,
            f"{code_prefix}_writable",
            f"{label} writable: {path}" if level == "ok" else f"{label} not writable: {path}",
            path=path,
        )


def diagnose_parent_path(checks, section, code_prefix, path, label,
                         *, check_write=False, missing_level="error"):
    parent = os.path.dirname(path) or "."
    diagnose_check_path(
        checks,
        section,
        f"{code_prefix}_parent",
        parent,
        f"{label} parent directory",
        expect_dir=True,
        check_write=check_write,
        missing_level=missing_level,
    )


MQTT_CONTROL_UNUSED_DEVICE_KEYS = frozenset({"ip", "sn", "smart_mode", "min_soc", "max_soc", "winter_policy"})


def diagnose_device_template(item, template_device):
    """The part of the template's device entry that applies to ``item``, or ``None``.

    The template describes a device the EMS controls over its local API. An
    entry the EMS only reads -- an E3/DC, an external device, a telemetry-only
    Zendure MQTT device -- uses none of its control keys, and its own
    validation names a missing name or address. A device controlled over
    MQTT is reached through its broker and addressed by its MQTT route, never
    by ``ip`` or ``sn``, and gets no state reconciliation, so the keys that
    only feed it -- ``smart_mode``, the SoC limits, the winter policy -- are
    never used either.
    """

    if is_read_only_device_config(item):
        return None
    if not zendure_mqtt_entries.is_mqtt_telemetry_device_config(item):
        return template_device
    if not zendure_mqtt_entries.is_control_zendure_mqtt_device_config(item):
        return None
    return {key: value for key, value in template_device.items() if key not in MQTT_CONTROL_UNUSED_DEVICE_KEYS}


def diagnose_missing_template_keys(config_data, template_data):
    template_data = config_mod.without_keys_the_upgrade_leaves_out(template_data)
    missing = []

    def walk(current, template, prefix):
        if isinstance(template, dict):
            current_dict = current if isinstance(current, dict) else {}
            for key, value in template.items():
                if str(key).startswith("_comment") or (not prefix and key == CONFIG_REVISION_KEY):
                    continue
                path = f"{prefix}.{key}" if prefix else str(key)
                if key not in current_dict:
                    missing.append(path)
                    continue
                walk(current_dict[key], value, path)
            return

        if (
            isinstance(template, list)
            and template
            and isinstance(template[0], dict)
            and isinstance(current, list)
        ):
            for index, item in enumerate(current):
                if not isinstance(item, dict):
                    continue
                item_template = diagnose_device_template(item, template[0]) if prefix == "devices" else template[0]
                if item_template is not None:
                    walk(item, item_template, f"{prefix}.{index}")

    walk(config_data, template_data, "")
    return sorted(missing)


def diagnose_container_mode():
    sources = []

    if os.path.exists("/.dockerenv"):
        sources.append({
            "source": "/.dockerenv",
            "type": "file",
            "reason": "Docker marker file exists",
        })

    for cgroup_path in ("/proc/1/cgroup", "/proc/self/cgroup"):
        try:
            with open(cgroup_path) as f:
                content = f.read()
        except OSError:
            continue
        lowered = content.lower()
        matches = [
            token
            for token in ("docker", "containerd", "kubepods", "libpod", "podman")
            if token in lowered
        ]
        if matches:
            sources.append({
                "source": cgroup_path,
                "type": "cgroup",
                "reason": "Container cgroup token found",
                "tokens": matches,
            })

    for path in ("/app/config", "/app/data"):
        if os.path.exists(path):
            sources.append({
                "source": path,
                "type": "path",
                "reason": "Container-style EMS path exists",
            })

    if sources:
        return "container", sources
    return "native", []


_POSIX_TZ_SPEC = re.compile(r"^(?:[A-Za-z]{3,}|<[A-Za-z0-9+-]{3,}>)[+-]?\d")
_INVERTED_OFFSET = re.compile(r"^(?:GMT|UTC)[+-]0*[1-9]", re.IGNORECASE)
_UTC_NAMES = frozenset(
    ("UTC", "UCT", "Universal", "Zulu", "Etc/UTC", "Etc/UCT", "Etc/Universal", "Etc/Zulu")
)
_ZONE_FILE_LIMIT = 1 << 20


class _ExactReads(io.BytesIO):
    """A zone file in memory that ends a read short of its size with an error.

    zoneinfo reads the footer byte by byte until a newline; at the end of a
    file that has none it would read nothing forever.
    """

    def read(self, size=-1):
        data = super().read(size)
        if size is not None and size >= 0 and len(data) < size:
            raise EOFError("the zone file ends early")
        return data


def diagnose_zone_offsets(path):
    """The UTC offsets a zone file gives in January and July, or None for no zone file.

    Opened without blocking and judged only as a regular file, so a FIFO or a
    device named by TZ cannot stall a dashboard request thread. The file's
    content decides, not its name: a host /etc/localtime mounted into the
    container is the host's zone, whatever path it was mounted over. A footer
    that does not end in a newline loses its last byte, as glibc drops it, and
    a file cut short is no zone file here; glibc may still run such a file on
    its transitions, so the answer errs towards a warning.
    """

    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except (OSError, ValueError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(os.dup(fd), "rb") as handle:
            data = handle.read(_ZONE_FILE_LIMIT)
        if not data.startswith(b"TZif"):
            return None
        if data[4:5] not in (b"", b"\0") and not data.endswith(b"\n"):
            data = data[:-1] + b"\n"
        zone = zoneinfo.ZoneInfo.from_file(_ExactReads(data))
        year = datetime.now().year
        return {zone.utcoffset(datetime(year, month, 15)) for month in (1, 7)}
    except Exception:
        return None
    finally:
        os.close(fd)


def _names_utc(name):
    return any(name == utc or name.endswith("/" + utc) for utc in _UTC_NAMES)


def _offset_text(offsets):
    def one(offset):
        minutes = int(offset.total_seconds()) // 60
        sign = "+" if minutes >= 0 else "-"
        return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"

    return " / ".join(one(offset) for offset in sorted(offsets))


def _on_utc_hours(offsets):
    return offsets == {timedelta(0)}


def windows_text():
    return "hour-based control windows (winter adjust_hour, full-charge force_time)"


def diagnose_timezone(checks, mode, *, environ=None, zoneinfo_dir=None, localtime="/etc/localtime", chosen=(None, None)):
    """Which zone the local-hour control windows open in, judged as glibc reads TZ.

    A name glibc finds no zone file for, and that is no POSIX zone
    specification, runs on UTC without a word. A zone the EMS sets itself at
    its start (``chosen``: ems.time_zone.chosen_zone, the setting or the
    host's) decides instead of this process's TZ.
    """

    name, source = chosen
    if name and source == "host" and name in UTC_NAMES:
        diagnose_add(checks, "environment", "warning", "timezone", f"The host's zone is {name}, so {windows_text()} open on UTC hours", hint="Set system.timezone to a zone name such as Europe/Berlin (Admin console: Settings > Expert > System).", docs="docs/technical/configuration.md", timezone=name, source=source)
        return
    if name:
        origin = "system.timezone" if source == "setting" else "the host's zone (data/host-timezone)"
        diagnose_add(checks, "environment", "ok", "timezone", f"Local time zone: {name}, from {origin}, taken at the EMS's start", timezone=name, source=source)
        return
    environ = os.environ if environ is None else environ
    zone = str(environ.get("TZ") or "")
    windows = windows_text()
    docs = "docs/docker.md#time-zone"
    if not zone and "TZ" in environ:
        diagnose_add(checks, "environment", "warning", "timezone", f"TZ is set but empty, so {windows} open on UTC hours", hint="Set TZ in .env to a zone name such as Europe/Berlin; see docs/docker.md#time-zone.", docs=docs, timezone="")
        return
    if not zone:
        mounted = diagnose_zone_offsets(localtime) if mode == "container" else None
        if mode != "container":
            diagnose_add(checks, "environment", "ok", "timezone", f"Local time zone: {time.strftime('%Z')}")
        elif mounted is not None and not _on_utc_hours(mounted):
            diagnose_add(checks, "environment", "ok", "timezone", f"Local time zone: the one {localtime} holds")
        else:
            diagnose_add(checks, "environment", "warning", "timezone", f"No TZ reaches this container, so {windows} open on UTC hours", hint="Set TZ in .env and pass it to the ems service; see docs/docker.md#time-zone.", docs=docs)
        return
    name = zone[1:] if zone.startswith(":") else zone
    if _INVERTED_OFFSET.match(name):
        diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} counts its offset the POSIX way, west of UTC as positive, so {windows} open hours away from what it reads like", hint="In a POSIX zone string the sign counts west of UTC, so GMT+1 is one hour behind it. Use a city zone such as Europe/Berlin, or Etc/GMT-1 for one hour ahead.", docs=docs, timezone=zone)
        return
    if name.startswith("/"):
        offsets = diagnose_zone_offsets(name)
        if offsets is not None and _names_utc(name) and not _on_utc_hours(offsets):
            diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} names UTC, but its zone file holds another zone, so {windows} open on that zone's hours", hint="A host /etc/localtime mounted into the container lands on the image's UTC file. Set TZ in .env to the zone you mean and drop the mount; see docs/docker.md#time-zone.", docs=docs, timezone=zone)
            return
        if offsets is None:
            diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} names no zone file, so {windows} open on UTC hours", docs=docs, timezone=zone)
        elif mode == "container" and _on_utc_hours(offsets):
            diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} names a zone file on UTC hours, in a container the image's own rather than the host's", hint="Set TZ to the zone name itself, such as Europe/Berlin; see docs/docker.md#time-zone.", docs=docs, timezone=zone)
        else:
            diagnose_add(checks, "environment", "ok", "timezone", f"Local time zone: {zone} ({_offset_text(offsets)})", timezone=zone)
        return
    directory = zoneinfo_dir or environ.get("TZDIR") or "/usr/share/zoneinfo"
    offsets = diagnose_zone_offsets(os.path.join(directory, name))
    if offsets is None and not _POSIX_TZ_SPEC.match(name):
        diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} is not a time zone this system knows, so {windows} open on UTC hours", hint="Use a current IANA name such as Europe/Berlin; legacy names like US/Eastern are not installed.", docs=docs, timezone=zone)
        return
    if _names_utc(name) and offsets is not None and not _on_utc_hours(offsets):
        diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} names UTC, but its zone file holds another zone, so {windows} open on that zone's hours", hint="A host /etc/localtime mounted into the container lands on the image's UTC file. Set TZ in .env to the zone you mean and drop the mount; see docs/docker.md#time-zone.", docs=docs, timezone=zone)
        return
    if mode == "container" and offsets is not None and _on_utc_hours(offsets):
        mounted = diagnose_zone_offsets(localtime)
        if mounted is not None and not _on_utc_hours(mounted):
            diagnose_add(checks, "environment", "warning", "timezone", f"TZ={zone} wins over the zone mounted at {localtime}, so {windows} open on UTC hours", hint="Set TZ in .env to the host's zone, such as Europe/Berlin; see docs/docker.md#time-zone.", docs=docs, timezone=zone)
            return
    label = f"{zone} ({_offset_text(offsets)})" if offsets else zone
    diagnose_add(checks, "environment", "ok", "timezone", f"Local time zone: {label}", timezone=zone)


def diagnose_path_within(path, parent):
    if not path:
        return False
    try:
        return os.path.commonpath([
            os.path.abspath(path),
            os.path.abspath(parent),
        ]) == os.path.abspath(parent)
    except ValueError:
        return False


def diagnose_uid_gid(path):
    try:
        stat_result = os.stat(path)
    except OSError as exc:
        return None, str(exc)
    return {
        "uid": stat_result.st_uid,
        "gid": stat_result.st_gid,
    }, None


def diagnose_float(value):
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def diagnose_int(value):
    parsed = diagnose_float(value)
    if parsed is None or int(parsed) != parsed:
        return None
    return int(parsed)


def diagnose_bool(value):
    return isinstance(value, bool)


def diagnose_clamped_int(value, default, minimum=None, maximum=None):
    parsed = diagnose_int(value)
    if parsed is None:
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def diagnose_normalize_force_time(value):
    text = str(value or BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["force_time"]).strip()
    parts = text.split(":")
    if len(parts) != 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def diagnose_battery_full_charge_assist_config(config_data):
    raw = {}
    if isinstance(config_data, dict) and isinstance(
        config_data.get("battery_full_charge_assist"),
        dict
    ):
        raw = config_data.get("battery_full_charge_assist")
    merged = {
        **BATTERY_FULL_CHARGE_ASSIST_DEFAULTS,
        **raw,
    }
    return {
        "enabled": bool(merged.get("enabled", False)),
        "interval_days": diagnose_clamped_int(
            merged.get("interval_days"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["interval_days"],
            minimum=1,
        ),
        "assist_window_days": diagnose_clamped_int(
            merged.get("assist_window_days"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_window_days"],
            minimum=0,
        ),
        "assist_start_soc": diagnose_clamped_int(
            merged.get("assist_start_soc"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_start_soc"],
            minimum=0,
            maximum=100,
        ),
        "force_time": diagnose_normalize_force_time(merged.get("force_time")),
        "ac_charge_power": diagnose_clamped_int(
            merged.get("ac_charge_power"),
            BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["ac_charge_power"],
            minimum=0,
        ),
        "enable_ac_charge_mode": bool(merged.get("enable_ac_charge_mode", True)),
        "state_database_path": str(storage_mod.path_setting(config_data, "state_database_path")),
    }


def diagnose_config_device_names(config_data):
    devices = config_data.get("devices", []) if isinstance(config_data, dict) else []
    if not isinstance(devices, list):
        return []
    return [
        str(item.get("name"))
        for item in devices
        if isinstance(item, dict) and item.get("name")
    ]


def diagnose_controllable_config_device_names(config_data):
    """Config device names that the EMS keeps in runtime-state (controllable).

    Telemetry-only Zendure MQTT devices carry no controllable runtime settings
    and deliberately never get a runtime-state entry, so they must not be
    reported as missing from runtime-state.
    """

    devices = config_data.get("devices", []) if isinstance(config_data, dict) else []
    if not isinstance(devices, list):
        return []
    from ems.config import (
        http_control_device_configs,
        mqtt_control_device_configs,
    )

    controllable = (
        http_control_device_configs(devices)
        + mqtt_control_device_configs(devices)
    )
    return [
        str(item.get("name"))
        for item in controllable
        if isinstance(item, dict) and item.get("name")
    ]


def diagnose_path_is_clean(path):
    if not isinstance(path, str) or not path.strip():
        return False
    return "\x00" not in path and os.path.normpath(path)


def diagnose_git_info(checks):
    git_dir = os.path.join(BASE_DIR, ".git")
    if not os.path.exists(git_dir):
        return

    head_path = os.path.join(git_dir, "HEAD")
    branch = None
    commit = None
    try:
        with open(head_path) as f:
            head = f.read().strip()
        if head.startswith("ref: "):
            ref = head.removeprefix("ref: ").strip()
            branch = ref.rsplit("/", 1)[-1]
            ref_path = os.path.join(git_dir, *ref.split("/"))
            if os.path.exists(ref_path):
                with open(ref_path) as f:
                    commit = f.read().strip()
        elif head:
            commit = head
    except OSError:
        pass

    if branch:
        diagnose_add(checks, "project", "ok", "git_branch", f"Git branch: {branch}", branch=branch)
    if commit:
        diagnose_add(checks, "project", "ok", "git_commit", f"Git commit: {commit[:12]}", commit=commit[:40])

    git_exe = shutil.which("git")
    if not git_exe:
        return
    try:
        result = subprocess.run(
            [git_exe, "status", "--porcelain"],
            cwd=BASE_DIR,
            text=True,
            capture_output=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if result.returncode == 0 and result.stdout.strip():
        diagnose_add(checks, "project", "warning", "git_dirty", "Git working tree has local changes")
    elif result.returncode == 0:
        diagnose_add(checks, "project", "ok", "git_clean", "Git working tree is clean")


def diagnose_template_placeholders(checks, config_data):
    paths = config_mod.stored_config_placeholder_paths(config_data)
    if paths is None:
        diagnose_add(checks, "config", "warning", "template_placeholders_unknown", "config.json is nested too deeply to check whether it keeps EMS in safe mode")
        return
    if not paths:
        diagnose_add(checks, "config", "ok", "template_placeholders_none", "Nothing in config.json keeps EMS in safe mode")
        return
    diagnose_add(
        checks,
        "config",
        "warning",
        "template_placeholders_safe_mode",
        "EMS runs in safe mode and writes nothing until these config.json fields have a real value: "
        + ", ".join(config_mod.placeholder_field_labels(config_data, paths)),
        hint="Replace them with the values of this installation, then restart EMS.",
        docs="docs/user/safety.md",
        paths=paths,
    )


def diagnose_config_plausibility(checks, args, config_data, runtime_data=None):
    if not isinstance(config_data, dict):
        return

    system = config_data.get("system", {})
    if not isinstance(system, dict):
        diagnose_add(checks, "config", "error", "system_not_object", "system config must be an object")
        system = {}

    max_total_power = diagnose_float(system.get("max_total_power"))
    if max_total_power is None or max_total_power <= 0:
        diagnose_add(checks, "config", "error", "system_max_total_power_invalid", "system.max_total_power must be numeric and positive")
    else:
        diagnose_add(checks, "config", "ok", "system_max_total_power_valid", "system.max_total_power is numeric and positive")
        if max_total_power > 800:
            diagnose_add(
                checks,
                "config",
                "warning",
                "system_max_total_power_high",
                "system.max_total_power exceeds 800 W; BKW AC limits may be exceeded depending on setup",
                value=max_total_power,
            )

    min_output_limit = diagnose_float(system.get("min_output_limit"))
    if "min_output_limit" not in system:
        pass
    elif min_output_limit is None or min_output_limit < 0:
        diagnose_add(checks, "config", "error", "system_min_output_limit_invalid", "system.min_output_limit must be numeric and non-negative")
    else:
        diagnose_add(checks, "config", "ok", "system_min_output_limit_valid", "system.min_output_limit is numeric and non-negative")

    loop_interval = diagnose_float(system.get("loop_interval"))
    if "loop_interval" not in system:
        pass
    elif loop_interval is None or loop_interval <= 0:
        diagnose_add(checks, "config", "error", "system_loop_interval_invalid", "system.loop_interval must be numeric and > 0")
    else:
        diagnose_add(checks, "config", "ok", "system_loop_interval_valid", "system.loop_interval is numeric and > 0")
        if loop_interval < 1:
            diagnose_add(checks, "config", "warning", "system_loop_interval_low", "system.loop_interval is below 1 second", value=loop_interval)
        if loop_interval > 60:
            diagnose_add(checks, "config", "warning", "system_loop_interval_high", "system.loop_interval is above 60 seconds", value=loop_interval)

    runtime_path_value = storage_mod.configured(config_data, "runtime_state_path") or config_mod.STORAGE_DEFAULTS["runtime_state_path"]
    if diagnose_path_is_clean(runtime_path_value):
        diagnose_add(checks, "config", "ok", "runtime_state_path_valid", "storage.runtime_state_path resolves cleanly")
    else:
        diagnose_add(checks, "config", "error", "runtime_state_path_invalid", "storage.runtime_state_path must be a non-empty clean path")

    energy_savings = config_data.get("energy_savings", {})
    dashboard_config = config_data.get("dashboard", {})
    if not isinstance(energy_savings, dict):
        diagnose_add(checks, "config", "error", "energy_savings_not_object", "energy_savings must be an object")
    elif not isinstance(dashboard_config, dict):
        diagnose_add(checks, "config", "error", "dashboard_not_object", "dashboard must be an object")
    elif config_mod.safe_bool(energy_savings.get("enabled", True), True):
        write_interval = diagnose_float(dashboard_config.get(
            "write_interval_seconds", config_mod.DASHBOARD_DEFAULTS["write_interval_seconds"]
        ))
        max_sample_delta = diagnose_float(
            energy_savings.get(
                "max_sample_delta_seconds", config_mod.ENERGY_SAVINGS_DEFAULTS["max_sample_delta_seconds"]
            )
        )
        # The controller can only write on a loop tick, so a 16 s write
        # interval on a 5 s loop stores a sample every 20 s, not every 16.
        loop_tick = diagnose_loop_interval(config_data, runtime_data or {})
        if write_interval is not None and loop_tick and loop_tick > 0:
            # Zero or anything below one tick means "every loop", which is a
            # tick apart, not nothing apart.
            write_interval = max(
                math.ceil(write_interval / loop_tick) * loop_tick,
                loop_tick,
            )
        if write_interval is None or max_sample_delta is None:
            diagnose_add(
                checks,
                "config",
                "error",
                "energy_sample_window_invalid",
                "dashboard.write_interval_seconds and "
                "energy_savings.max_sample_delta_seconds must be numeric",
            )
        elif write_interval >= max_sample_delta:
            # Every interval between two stored samples is then at or beyond
            # the window the statistics accept, so nothing is integrated and
            # every energy figure stays at zero without saying why. Equality is
            # included because loop jitter decides each sample at that point.
            diagnose_add(
                checks,
                "config",
                "warning",
                "energy_sample_window_below_write_interval",
                "energy_savings.max_sample_delta_seconds does not exceed the "
                "effective dashboard write interval; little or no energy is recorded",
                write_interval_seconds=write_interval,
                max_sample_delta_seconds=max_sample_delta,
            )
        else:
            diagnose_add(
                checks,
                "config",
                "ok",
                "energy_sample_window_valid",
                "energy_savings.max_sample_delta_seconds covers the dashboard write interval",
            )

        # The same constant decides whether a device reading counts as measured
        # at all, so its degenerate settings zero -- or inflate -- the statistics
        # as quietly as the sample window does. Read it the way the controller
        # does: unparsable falls back to the default, negative clamps to zero.
        telemetry_window = diagnose_telemetry_window(config_data, runtime_data)
        plausible_window = max(
            ENERGY_TELEMETRY_WINDOW_MAX_PLAUSIBLE_SECONDS,
            (loop_tick or 0) * ENERGY_TELEMETRY_WINDOW_MAX_PLAUSIBLE_INTERVALS,
        )
        if telemetry_window <= 0:
            diagnose_add(
                checks,
                "config",
                "warning",
                "energy_telemetry_window_disabled",
                "system.output_control.telemetry_max_age_seconds is not positive; "
                "every device reading counts as stale and no energy is recorded",
                telemetry_max_age_seconds=telemetry_window,
            )
        elif loop_tick and loop_tick > 0 and telemetry_window < loop_tick:
            diagnose_add(
                checks,
                "config",
                "warning",
                "energy_telemetry_window_below_loop_interval",
                "system.output_control.telemetry_max_age_seconds is shorter than one "
                "loop interval; a single missed read already interrupts the statistics",
                telemetry_max_age_seconds=telemetry_window,
                loop_interval=loop_tick,
            )
        elif telemetry_window > plausible_window:
            diagnose_add(
                checks,
                "config",
                "warning",
                "energy_telemetry_window_far_above_loop_interval",
                "system.output_control.telemetry_max_age_seconds is far above the loop "
                "interval; a silent device keeps contributing its last reading for that "
                "long, so the statistics count energy it did not deliver",
                telemetry_max_age_seconds=telemetry_window,
                plausible_maximum_seconds=plausible_window,
                loop_interval=loop_tick,
            )
        else:
            diagnose_add(
                checks,
                "config",
                "ok",
                "energy_telemetry_window_valid",
                "system.output_control.telemetry_max_age_seconds covers the loop interval",
            )

    assist = config_data.get("battery_full_charge_assist", {})
    if not isinstance(assist, dict):
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_not_object", "battery_full_charge_assist must be an object")
        assist = {}
    else:
        diagnose_add(checks, "config", "ok", "battery_full_charge_assist_object", "battery_full_charge_assist config is an object")

    if "enabled" in assist and not diagnose_bool(assist.get("enabled")):
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_enabled_invalid", "battery_full_charge_assist.enabled must be boolean")

    interval_days = diagnose_int(assist.get("interval_days", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["interval_days"]))
    if interval_days is None or interval_days < 1:
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_interval_invalid", "battery_full_charge_assist.interval_days must be an integer >= 1")

    window_days = diagnose_int(assist.get("assist_window_days", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_window_days"]))
    if window_days is None or window_days < 0:
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_window_invalid", "battery_full_charge_assist.assist_window_days must be an integer >= 0")

    assist_start_soc = diagnose_int(assist.get("assist_start_soc", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_start_soc"]))
    if assist_start_soc is None or not (0 <= assist_start_soc <= 100):
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_start_soc_invalid", "battery_full_charge_assist.assist_start_soc must be an integer from 0 to 100")

    if diagnose_normalize_force_time(assist.get("force_time", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["force_time"])) is None:
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_force_time_invalid", "battery_full_charge_assist.force_time must use HH:MM format")

    ac_charge_power = diagnose_int(assist.get("ac_charge_power", BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["ac_charge_power"]))
    if ac_charge_power is None or ac_charge_power < 0:
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_ac_charge_power_invalid", "battery_full_charge_assist.ac_charge_power must be an integer >= 0")

    state_database_path = storage_mod.path_setting(config_data, "state_database_path")
    if diagnose_path_is_clean(state_database_path):
        diagnose_add(checks, "config", "ok", "battery_full_charge_assist_state_database_path_valid", "storage.state_database_path resolves cleanly")
    else:
        diagnose_add(checks, "config", "error", "battery_full_charge_assist_state_database_path_invalid", "storage.state_database_path must be a non-empty clean path")

    devices = config_data.get("devices")
    if not isinstance(devices, list):
        diagnose_add(checks, "config", "error", "devices_not_list", "devices must be a list")
        devices = []
    elif not devices:
        diagnose_add(checks, "config", "error", "devices_empty", "devices must contain at least one device")
    else:
        diagnose_add(checks, "config", "ok", "devices_non_empty", "devices contains at least one device")
        if zendure_mqtt_entries.has_runtime_control_device(config_data):
            diagnose_add(checks, "config", "ok", "control_devices_present", "at least one API or MQTT output-control device can join the EMS control loop")
        else:
            diagnose_add(checks, "config", "error", "no_control_devices", "devices contains only telemetry-only or disabled MQTT entries; add an API inverter or enable output control on a supported MQTT inverter")

    broker_sources = {
        ref: view.source
        for ref, view in zendure_mqtt_entries.zendure_mqtt_broker_profile_views(
            config_data.get("zendure_mqtt")
        ).items()
    }

    for index, item in enumerate(devices):
        if not isinstance(item, dict):
            diagnose_add(checks, "config", "error", "device_not_object", f"devices.{index} must be an object", index=index)
            continue
        if not zendure_mqtt_entries.config_entry_enabled(item):
            device_name = item.get("name") if isinstance(item.get("name"), str) else f"device-{index}"
            diagnose_add(
                checks,
                "config",
                "info",
                "device_disabled",
                f"{device_name} is disabled and does not join the EMS control loop",
                index=index,
            )
        unused_inputs_problem = unused_pv_inputs_problem(item)
        if unused_inputs_problem:
            diagnose_add(checks, "config", "warning", "device_unused_pv_inputs_invalid", f"devices.{index}.unused_pv_inputs {unused_inputs_problem}", index=index)
        if zendure_mqtt_entries.is_zendure_mqtt_device_config(item):
            diagnose_zendure_mqtt_device_config(
                checks, index, item, broker_sources=broker_sources
            )
            continue
        if zendure_mqtt_entries.is_external_mqtt_device_config(item):
            # Read over MQTT and never commanded: it has no ip/sn to report on,
            # and its own validator owns what can be wrong with it.
            for issue in zendure_mqtt_entries.validate_external_mqtt_device_config(
                item, broker_sources=broker_sources
            ):
                diagnose_add(
                    checks,
                    "config",
                    issue.get("severity", "error"),
                    issue.get("code", "external_mqtt_invalid"),
                    issue.get("message", ""),
                    index=index,
                )
            continue
        if is_e3dc_modbus_device_config(item):
            try:
                config_mod.e3dc_modbus_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "e3dc_modbus_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", "e3dc_modbus_device_read_only", f"devices.{index} is an E3/DC read over Modbus TCP; the EMS never controls it", index=index)
            continue
        if is_opendtu_http_device_config(item):
            try:
                config_mod.opendtu_http_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "opendtu_http_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", "opendtu_http_device_read_only", f"devices.{index} is an inverter read through an OpenDTU's web API; the EMS never controls it", index=index)
            continue
        if is_modbus_inverter_device_config(item):
            kind = device_config_type(item)
            try:
                config_mod.modbus_inverter_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", f"{kind}_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", f"{kind}_device_read_only", f"devices.{index} is a PV inverter read over its maker's Modbus register map; the EMS never controls it", index=index)
            continue
        if is_ahoydtu_http_device_config(item):
            try:
                config_mod.ahoydtu_http_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "ahoydtu_http_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", "ahoydtu_http_device_read_only", f"devices.{index} is an inverter read through an AhoyDTU's web API; the EMS never controls it", index=index)
            continue
        if is_apsystems_ez1_device_config(item):
            try:
                config_mod.apsystems_ez1_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "apsystems_ez1_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", "apsystems_ez1_device_read_only", f"devices.{index} is an APsystems EZ1 read over its local API; the EMS never controls it", index=index)
            continue
        if is_sunspec_modbus_device_config(item):
            try:
                config_mod.sunspec_modbus_device_settings(item)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "sunspec_modbus_device_invalid", f"devices.{index}: {exc}", index=index)
            else:
                diagnose_add(checks, "config", "ok", "sunspec_modbus_device_read_only", f"devices.{index} is a PV inverter read through its SunSpec models over Modbus TCP; the EMS never controls it", index=index)
            continue
        name = item.get("name")
        path = f"devices.{index}"
        if not isinstance(name, str) or not name.strip():
            diagnose_add(checks, "config", "error", "device_name_missing", f"{path}.name must be non-empty", index=index)
        max_power = diagnose_float(item.get("max_power", 0))
        if max_power is None or max_power < 0:
            diagnose_add(checks, "config", "error", "device_max_power_invalid", f"{path}.max_power must be numeric and non-negative", index=index)
        elif max_power > 800:
            diagnose_add(checks, "config", "warning", "device_max_power_high", f"{path}.max_power exceeds 800 W", index=index)
        pv_priority_factor = item.get("pv_priority_factor")
        if pv_priority_factor is not None:
            parsed = diagnose_float(pv_priority_factor)
            if parsed is None:
                diagnose_add(checks, "config", "error", "device_pv_priority_factor_invalid", f"{path}.pv_priority_factor must be numeric", index=index)
            elif parsed <= 0:
                diagnose_add(checks, "config", "warning", "device_pv_priority_factor_non_positive", f"{path}.pv_priority_factor should be positive", index=index)

    # Name uniqueness spans every transport (API and MQTT entries alike); the
    # shared helper keeps diagnose in parity with the startup guard.
    for issue in zendure_mqtt_entries.find_duplicate_device_names(devices):
        diagnose_add(checks, "config", "error", issue["code"], issue["message"])

    for issue in zendure_mqtt_entries.find_duplicate_zendure_device_identities(
        devices, broker_sources=broker_sources
    ):
        diagnose_add(checks, "config", "error", issue["code"], issue["message"])

    dashboard = config_data.get("dashboard", {})
    if isinstance(dashboard, dict):
        dashboard = config_mod.normalize_dashboard_config(dashboard)
    if isinstance(dashboard, dict) and config_mod.safe_bool(
        dashboard.get("enabled"), False
    ):
        host = dashboard.get("host")
        port = diagnose_int(dashboard.get("port"))
        if not isinstance(host, str) or not host.strip():
            diagnose_add(checks, "config", "error", "dashboard_host_missing", "dashboard.host must be configured when dashboard is enabled")
        else:
            diagnose_add(checks, "config", "ok", "dashboard_host_present", "dashboard.host is configured")
        if port is None or not (1 <= port <= 65535):
            diagnose_add(checks, "config", "error", "dashboard_port_invalid", "dashboard.port must be an integer from 1 to 65535")
        else:
            diagnose_add(checks, "config", "ok", "dashboard_port_valid", "dashboard.port is valid")
        auth_path = resolve_dashboard_auth_path(args, config_data)
        auth_configured = dashboard_auth.auth_configured(auth_path)
        ssl_enabled = config_mod.safe_bool(dashboard.get("ssl_enabled"), False)
        if host == "0.0.0.0" and not ssl_enabled and not auth_configured:
            diagnose_add(
                checks,
                "config",
                "warning",
                "dashboard_open_without_https_auth",
                "Dashboard binds to 0.0.0.0 without HTTPS and without configured auth",
                docs="docs/dashboard.md",
            )

    diagnose_grid_meter_config(checks, config_data)
    diagnose_zendure_mqtt_runtime(checks, config_data)


def diagnose_control_ready_telemetry_only(item, *, broker_sources=None):
    """True for an enabled MQTT entry that could control but is telemetry-only.

    This is the state a transport switch used to leave behind silently: the
    pinned hardware profile resolves to a supported write method on this
    device's broker source, yet the entry never joins the control loop. A
    disabled entry is excluded — its inactivity is the operator's explicit
    decision, not an unnoticed downgrade.
    """

    from ems.zendure_mqtt.capability import mqtt_output_control_capability

    if not zendure_mqtt_entries.is_telemetry_only_zendure_mqtt_device_config(item):
        return False
    if not zendure_mqtt_entries.config_entry_enabled(item):
        return False
    mqtt = item.get("mqtt") if isinstance(item.get("mqtt"), dict) else {}
    capability = mqtt_output_control_capability(
        topic_family=zendure_mqtt_entries.zendure_mqtt_topic_family(item),
        hardware_profile=zendure_mqtt_entries.zendure_mqtt_hardware_profile(item),
        broker_source=zendure_mqtt_entries.zendure_mqtt_effective_broker_source(
            item, broker_sources
        ),
        write_protocol=mqtt.get("write_protocol"),
    )
    return bool(capability.supported)


def diagnose_zendure_mqtt_device_config(checks, index, item, *, broker_sources=None):
    path = f"devices.{index}"
    name = item.get("name") if isinstance(item.get("name"), str) else f"device-{index}"
    control = zendure_mqtt_entries.is_control_zendure_mqtt_device_config(item)
    if control:
        issues = zendure_mqtt_entries.validate_zendure_mqtt_control_device_config(
            item, broker_sources=broker_sources
        )
    else:
        issues = zendure_mqtt_entries.validate_zendure_mqtt_device_config(
            item, broker_sources=broker_sources
        )
    if not issues:
        if control:
            diagnose_add(
                checks,
                "config",
                "ok",
                "zendure_mqtt_control_capable",
                f"{name} is a control-capable Zendure MQTT device; output write is enabled",
                index=index,
            )
            broker_ref = zendure_mqtt_entries.zendure_mqtt_broker_ref(item)
            if (broker_sources or {}).get(broker_ref) == "zendure_cloud_mqtt":
                diagnose_add(
                    checks,
                    "config",
                    "info",
                    "zendure_cloud_mqtt_single_controller",
                    f"{name} is controlled over Zendure Cloud MQTT: run only one "
                    "controller — disable Zendure HEMS, Smart Matching, Zendure "
                    "schedules and other systems that write inverter power",
                    index=index,
                )
        elif diagnose_control_ready_telemetry_only(
            item, broker_sources=broker_sources
        ):
            diagnose_add(
                checks,
                "config",
                "warning",
                "zendure_mqtt_control_ready_but_telemetry_only",
                f"{name} supports output control but is configured telemetry-only; "
                "enable output control in Admin Maintenance to let EMS regulate it",
                index=index,
            )
        else:
            diagnose_add(
                checks,
                "config",
                "ok",
                "zendure_mqtt_telemetry_only",
                f"{name} is a telemetry-only Zendure MQTT device; output write is disabled",
                index=index,
            )
        return
    for issue in issues:
        diagnose_add(
            checks,
            "config",
            "error" if issue["severity"] == "error" else "warning",
            f"zendure_mqtt_{issue['code']}",
            f"{path}: {issue['message']}",
            index=index,
        )


def diagnose_zendure_mqtt_runtime(checks, config_data):
    """Read-only report on the telemetry-only Zendure MQTT runtime config.

    Reports how many valid telemetry-only devices are configured and whether the
    broker runtime is inactive, misconfigured or ready. The feature itself is
    always on; without a broker host it is simply inactive. Broker credentials
    are never echoed; only the sanitized host:port endpoint is shown.
    """

    if not isinstance(config_data, dict):
        return

    from ems.zendure_mqtt.config_entries import DEFAULT_BROKER_REF
    from ems.zendure_mqtt.runtime import (
        classify_zendure_mqtt_devices,
        load_zendure_mqtt_broker_configs,
        load_zendure_mqtt_runtime_config,
    )

    raw = config_data.get("zendure_mqtt")
    brokers, broker_errors, _stale = load_zendure_mqtt_broker_configs(raw)
    known_refs = set(brokers) | {DEFAULT_BROKER_REF}
    brokers_defined = isinstance(raw, dict) and isinstance(raw.get("brokers"), dict) and bool(raw["brokers"])
    valid, invalid = classify_zendure_mqtt_devices(
        config_data.get("devices"),
        known_broker_refs=known_refs,
        brokers_defined=brokers_defined,
        broker_sources={ref: broker.source for ref, broker in brokers.items()},
    )
    runtime_config, config_error = load_zendure_mqtt_runtime_config(raw)

    feature_in_use = bool(valid) or bool(invalid) or bool(raw) or config_error
    if not feature_in_use:
        return

    diagnose_add(
        checks,
        "config",
        "ok" if valid else "info",
        "zendure_mqtt_telemetry_device_count",
        f"{len(valid)} telemetry-only Zendure MQTT device(s) configured; output write disabled",
        count=len(valid),
    )

    if invalid:
        diagnose_add(
            checks,
            "config",
            "warning",
            "zendure_mqtt_invalid_device_count",
            f"{len(invalid)} Zendure MQTT device entry(ies) failed validation and are excluded from telemetry",
            count=len(invalid),
        )
        for device in invalid:
            for issue in device.issues:
                if not isinstance(issue, dict) or not issue.get("code"):
                    continue
                diagnose_add(
                    checks,
                    "config",
                    "error" if issue.get("severity") == "error" else "warning",
                    f"zendure_mqtt_{issue['code']}",
                    f"{device.name}: {issue.get('message', issue['code'])}",
                    broker_ref=device.broker_ref,
                )

    # ``default`` is reserved for the implicit legacy top-level broker; a named
    # zendure_mqtt.brokers.default is a config error the runtime would not honour.
    for issue in zendure_mqtt_entries.find_reserved_mqtt_broker_ref_issues(
        config_data
    ):
        diagnose_add(
            checks,
            "config",
            "error",
            issue["code"],
            issue["message"],
        )

    # Enabled telemetry devices must reference a usable broker profile. Codes are
    # already sanitized (index + broker ref only, no serials/hosts/credentials).
    for issue in zendure_mqtt_entries.find_zendure_mqtt_broker_profile_issues(
        config_data
    ):
        diagnose_add(
            checks,
            "config",
            "error",
            issue["code"],
            issue["message"],
        )

    # Every configured MQTT credentials_ref (broker profile or grid meter) must
    # be canonical and belong to one credential source — the same contract
    # Admin Preview and Apply enforce, so diagnose agrees with them. Messages
    # carry only the non-secret reference/source names.
    from ems.mqtt_credentials import find_mqtt_credential_consumer_issues

    for issue in find_mqtt_credential_consumer_issues(config_data):
        diagnose_add(
            checks,
            "config",
            "error",
            issue["code"],
            issue["message"],
        )

    # Per-device snapshot status. Diagnose runs offline with no broker, so live
    # devices report "unseen"; identifiers are reduced to set/missing so no
    # serial or device id leaks into the report.
    for device in valid:
        diagnose_add(
            checks,
            "config",
            "info",
            "zendure_mqtt_telemetry_device",
            f"{device.name}: telemetry-only Zendure MQTT device "
            f"(topic_family={device.topic_family or 'unknown'}); no live telemetry observed",
            name=device.name,
            topic_family=device.topic_family,
            identifier="set" if device.identifier else "missing",
            broker_ref=device.broker_ref,
            source=device.source,
            status="unseen",
            write_output_limit=False,
        )

    if brokers_defined:
        for ref in sorted(broker_errors):
            diagnose_add(
                checks,
                "config",
                "error",
                "zendure_mqtt_broker_config_invalid",
                f"Zendure MQTT broker '{ref}' config is invalid: {broker_errors[ref]}",
                broker_ref=ref,
            )
        for ref in sorted(brokers):
            cfg = brokers[ref]
            endpoint = zendure_mqtt_entries.format_mqtt_endpoint(cfg.host, cfg.port)
            if not cfg.host:
                diagnose_add(
                    checks,
                    "config",
                    "warning",
                    "zendure_mqtt_broker_endpoint_missing",
                    f"Zendure MQTT broker '{ref}' has no broker host configured; it will not start",
                    broker_ref=ref,
                )
            elif endpoint is None:
                # Host present but not a bare hostname/IP: never echo it, a
                # credential could be smuggled through the host field.
                diagnose_add(
                    checks,
                    "config",
                    "error",
                    "zendure_mqtt_broker_host_invalid",
                    f"Zendure MQTT broker '{ref}' has an invalid broker host; it will not start",
                    broker_ref=ref,
                )
            elif not cfg.enabled:
                diagnose_add(
                    checks,
                    "config",
                    "info",
                    "zendure_mqtt_broker_disabled",
                    f"Zendure MQTT broker '{ref}' is disabled",
                    broker_ref=ref,
                    source=cfg.source,
                )
            else:
                diagnose_add(
                    checks,
                    "config",
                    "ok",
                    "zendure_mqtt_broker_configured",
                    f"Zendure MQTT broker '{ref}' configured for {endpoint} "
                    f"({cfg.source or 'unknown source'}); read-only",
                    broker_ref=ref,
                    source=cfg.source,
                    endpoint=endpoint,
                )
        return

    if config_error:
        diagnose_add(
            checks,
            "config",
            "error",
            "zendure_mqtt_runtime_config_invalid",
            f"Zendure MQTT telemetry runtime config is invalid: {config_error}",
        )
        return

    if not runtime_config.enabled:
        # The feature is always on; an active config requires a broker host, so
        # "not enabled" here means exactly "no broker host configured".
        diagnose_add(
            checks,
            "config",
            "info",
            "zendure_mqtt_runtime_inactive",
            "Zendure MQTT telemetry is inactive: no broker host is configured",
        )
        return

    endpoint = zendure_mqtt_entries.format_mqtt_endpoint(
        runtime_config.host, runtime_config.port
    )
    if endpoint is None:
        # Host present but not a bare hostname/IP: never echo it, a credential
        # could be smuggled through the host field.
        diagnose_add(
            checks,
            "config",
            "error",
            "zendure_mqtt_runtime_host_invalid",
            "Zendure MQTT telemetry runtime has an invalid broker host; it will not start",
        )
        return

    subscriptions = runtime_config.client_config().resolved_subscriptions()
    diagnose_add(
        checks,
        "config",
        "ok",
        "zendure_mqtt_runtime_configured",
        f"Zendure MQTT telemetry runtime configured for broker {endpoint} "
        f"({len(subscriptions)} subscription filter(s)); read-only",
        endpoint=endpoint,
        subscription_count=len(subscriptions),
    )


def diagnose_grid_meter_config(checks, config_data):
    config_data, _rewritten = config_mod.rewrite_retired_config_shapes(config_data)
    grid_meter = config_data.get("grid_meter") if isinstance(config_data, dict) else None
    if not isinstance(grid_meter, dict):
        diagnose_add(checks, "config", "warning", "grid_meter_missing", "grid_meter config is missing or not an object")
        return

    meter_type = str(grid_meter.get("type", "shelly")).strip().lower()
    model, transport = config_mod.grid_meter_model_transport(meter_type)
    type_message = f"Grid meter type: {meter_type}"
    if model and transport:
        type_message = f"{type_message} ({model} via {transport})"
    diagnose_add(
        checks,
        "config",
        "ok",
        "grid_meter_type",
        type_message,
        type=meter_type,
        model=model,
        transport=transport,
    )
    if meter_type in (
        "shelly",
        "shelly_3em_gen1",
        "ecotracker",
        config_mod.ZENDURE_GRID_METER_HTTP_GRID_METER_TYPE,
        config_mod.ZENDURE_SMARTMETER_3CT_HTTP_GRID_METER_TYPE,
        config_mod.ZENDURE_SMARTMETER_D0_HTTP_GRID_METER_TYPE,
    ):
        if grid_meter.get("ip"):
            diagnose_add(checks, "config", "ok", "grid_meter_ip_present", f"{meter_type} grid meter IP is configured")
        else:
            diagnose_add(checks, "config", "error", "grid_meter_ip_missing", f"{meter_type} grid meter requires grid_meter.ip")
    elif meter_type == config_mod.HOMEWIZARD_P1_GRID_METER_TYPE:
        try:
            config_mod.homewizard_p1_grid_meter_settings(grid_meter)
            config_mod.check_homewizard_p1_pairing_name(grid_meter)
        except ValueError as exc:
            diagnose_add(checks, "config", "error", "grid_meter_homewizard_p1_invalid", f"HomeWizard P1 Meter settings are invalid: {exc}", hint=_HOMEWIZARD_PAIR_HINT)
        else:
            diagnose_add(checks, "config", "ok", "grid_meter_homewizard_p1_paired", "HomeWizard P1 Meter address, serial and token are configured")
    elif meter_type == "tasmota_http":
        if grid_meter.get("url") or grid_meter.get("ip"):
            diagnose_add(checks, "config", "ok", "grid_meter_endpoint_present", "Tasmota HTTP grid meter endpoint is configured")
        else:
            diagnose_add(checks, "config", "error", "grid_meter_endpoint_missing", "Tasmota HTTP grid meter requires grid_meter.url or grid_meter.ip")
        if grid_meter.get("power_path"):
            diagnose_add(checks, "config", "ok", "grid_meter_power_path_present", "Tasmota HTTP grid_meter.power_path is configured")
        else:
            diagnose_add(checks, "config", "error", "grid_meter_power_path_missing", "Tasmota HTTP grid meter requires grid_meter.power_path")
    elif meter_type in config_mod.MQTT_GRID_METER_TYPES:
        raw_settings = config_mod.grid_meter_mqtt_settings(grid_meter)
        label = (
            "Zendure SmartMeter D0"
            if meter_type == config_mod.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE
            else "MQTT grid meter"
        )
        broker_ref = raw_settings.get("broker_ref")
        mqtt_settings = raw_settings
        if isinstance(broker_ref, str) and broker_ref.strip():
            try:
                # Resolving surfaces the effective connection and validates the
                # ref (unknown/disabled/incomplete/cloud source) without secrets.
                mqtt_settings = config_mod.resolve_grid_meter_mqtt_settings(config_data)
                diagnose_add(
                    checks, "config", "ok", "grid_meter_broker_ref",
                    f"{label} uses broker profile '{broker_ref.strip()}'",
                    broker_ref=broker_ref.strip(),
                    resolved_host=mqtt_settings.get("host"),
                    resolved_port=mqtt_settings.get("port"),
                )
            except ValueError as exc:
                diagnose_add(
                    checks, "config", "error", "grid_meter_broker_ref_invalid",
                    str(exc), broker_ref=broker_ref.strip(),
                )
                return
        if mqtt_settings.get("host"):
            diagnose_add(checks, "config", "ok", "grid_meter_mqtt_host_present", f"{label} broker host is configured")
        else:
            diagnose_add(checks, "config", "error", "grid_meter_mqtt_host_missing", f"{label} requires grid_meter.mqtt.host")
        if mqtt_settings.get("topic"):
            diagnose_add(checks, "config", "ok", "grid_meter_mqtt_topic_present", f"{label} topic is configured")
        else:
            diagnose_add(checks, "config", "error", "grid_meter_mqtt_topic_missing", f"{label} requires grid_meter.mqtt.topic")
        payload_format = str(mqtt_settings.get("payload_format") or "number").strip().lower()
        if payload_format in ("number", "json"):
            diagnose_add(checks, "config", "ok", "grid_meter_mqtt_payload_format", f"MQTT payload format: {payload_format}", payload_format=payload_format)
        else:
            diagnose_add(checks, "config", "error", "grid_meter_mqtt_payload_format_invalid", "MQTT grid meter payload_format must be number or json", payload_format=payload_format)
        if meter_type == config_mod.ZENDURE_SMARTMETER_D0_GRID_METER_TYPE and payload_format != "number":
            diagnose_add(checks, "config", "error", "grid_meter_mqtt_payload_format_invalid", "Zendure SmartMeter D0 requires payload_format number", payload_format=payload_format)
        if payload_format == "json" and not mqtt_settings.get("value_path"):
            diagnose_add(checks, "config", "error", "grid_meter_mqtt_value_path_missing", "MQTT JSON grid meter requires grid_meter.mqtt.value_path")
        if meter_type == "mqtt":
            try:
                config_mod.mqtt_grid_meter_value_scale(mqtt_settings)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "grid_meter_mqtt_value_scale_invalid", str(exc))
        tls_enabled = config_mod.safe_bool(mqtt_settings.get("tls"), False)
        tls_insecure = config_mod.safe_bool(mqtt_settings.get("tls_insecure"), False)
        if tls_enabled and tls_insecure:
            diagnose_add(
                checks, "config", "warning", "grid_meter_mqtt_tls_insecure",
                f"{label} uses TLS with certificate verification disabled (tls_insecure)",
                tls=True, tls_insecure=True,
            )
        else:
            diagnose_add(
                checks, "config", "ok", "grid_meter_mqtt_tls",
                f"{label} TLS: {'enabled' if tls_enabled else 'disabled'}",
                tls=tls_enabled, tls_insecure=False,
            )
    elif meter_type in config_mod.GRID_METER_READER_SETTINGS:
        label = GRID_METER_PROVIDERS[meter_type]
        try:
            config_mod.GRID_METER_READER_SETTINGS[meter_type](grid_meter)
        except ValueError as exc:
            diagnose_add(checks, "config", "error", "grid_meter_settings_invalid", f"{label} settings are invalid: {exc}", type=meter_type)
        else:
            diagnose_add(checks, "config", "ok", "grid_meter_settings_complete", f"{label} settings are complete", type=meter_type)
    elif meter_type == config_mod.E3DC_MODBUS_GRID_METER_TYPE:
        if not str(grid_meter.get("ip") or "").strip():
            diagnose_add(checks, "config", "error", "grid_meter_ip_missing", f"{meter_type} grid meter requires grid_meter.ip")
        else:
            diagnose_add(checks, "config", "ok", "grid_meter_ip_present", f"{meter_type} grid meter IP is configured")
            try:
                config_mod.e3dc_modbus_grid_meter_settings(grid_meter)
            except ValueError as exc:
                diagnose_add(checks, "config", "error", "grid_meter_e3dc_modbus_invalid", f"E3/DC Modbus grid meter settings are invalid: {exc}")
    elif meter_type == config_mod.TIBBER_PULSE_GRID_METER_TYPE:
        try:
            config_mod.tibber_pulse_grid_meter_settings(grid_meter)
        except ValueError as exc:
            diagnose_add(checks, "config", "error", "grid_meter_tibber_pulse_invalid", f"Tibber Pulse grid meter settings are invalid: {exc}")
        else:
            diagnose_add(checks, "config", "ok", "grid_meter_tibber_pulse_configured", "Tibber Pulse bridge address and password reference are configured")
        diagnose_add(
            checks, "config", "info", "grid_meter_tibber_pulse_experimental",
            "The Tibber Pulse bridge is an experimental grid meter: it answers slowly, "
            "new values arrive only every 2-3 s, and Tibber can change its local "
            "interface with any firmware update",
        )
    else:
        diagnose_add(checks, "config", "warning", "grid_meter_type_unknown", f"Unknown grid meter type: {meter_type}", type=meter_type)


RUNTIME_STATE_UNUSABLE_CAUSE = {
    "code": "runtime_state_unusable",
    "severity": "error",
    "title": "Control started off: runtime-state.json was unusable",
    "message": "When the EMS started, neither runtime-state.json nor its last good copy "
    "could be read, so it runs on built-in defaults with control switched off. Operating "
    "settings saved before (device roles, AC charging, power limits) may be lost.",
    "suggested_next_check": "Check the operating settings in the dashboard, or restore a "
    "backup, then switch control on; this clears once control is on.",
}


def diagnose_runtime_state_plausibility(checks, runtime_path, config_data):
    """Add the runtime state's checks to ``checks``; return its root causes.

    A control-off start (``CONTROL_OFF_START_KEY`` while control reads off)
    is the one: the EMS writes nothing until someone switches control on.
    """

    if not os.path.exists(runtime_path) or os.path.getsize(runtime_path) == 0:
        return []

    runtime_data, runtime_error = diagnose_json_file(runtime_path)
    if runtime_error:
        return []
    if not isinstance(runtime_data, dict):
        diagnose_add(checks, "runtime_state", "error", "runtime_state_not_object", "runtime-state.json root must be a JSON object")
        return []
    diagnose_add(checks, "runtime_state", "ok", "runtime_state_object", "runtime-state.json root is a JSON object")
    causes = []
    system_state = runtime_data.get("system") if isinstance(runtime_data.get("system"), dict) else {}
    if runtime_data.get(CONTROL_OFF_START_KEY) and not config_mod.safe_bool(system_state.get("enabled"), False):
        cause = dict(RUNTIME_STATE_UNUSABLE_CAUSE)
        causes.append(cause)
        diagnose_add(
            checks,
            "runtime_state",
            "error",
            cause["code"],
            cause["title"],
            root_cause_code=cause["code"],
            suggested_next_check=cause["suggested_next_check"],
        )

    system = runtime_data.get("system")
    if isinstance(system, dict):
        if "enabled" in system and not diagnose_bool(system.get("enabled")):
            diagnose_add(checks, "runtime_state", "error", "runtime_system_enabled_invalid", "runtime system.enabled must be boolean")
        elif "enabled" in system:
            diagnose_add(checks, "runtime_state", "ok", "runtime_system_enabled_valid", "runtime system.enabled is boolean")
        max_total = diagnose_float(system.get("max_total_power")) if "max_total_power" in system else None
        if "max_total_power" in system and (max_total is None or max_total < 0):
            diagnose_add(checks, "runtime_state", "error", "runtime_system_max_total_power_invalid", "runtime system.max_total_power must be numeric and non-negative")
        min_output = diagnose_float(system.get("min_output_limit")) if "min_output_limit" in system else None
        if "min_output_limit" in system and (min_output is None or min_output < 0):
            diagnose_add(checks, "runtime_state", "error", "runtime_system_min_output_limit_invalid", "runtime system.min_output_limit must be numeric and non-negative")

    config_names = set(diagnose_config_device_names(config_data))
    runtime_devices = runtime_data.get("devices")
    if isinstance(runtime_devices, dict):
        runtime_names = set(runtime_devices)
        for name in sorted(runtime_names - config_names):
            diagnose_add(checks, "runtime_state", "warning", "runtime_device_unknown", f"Runtime-state contains device not present in config: {name}", device=name)
        controllable_names = set(diagnose_controllable_config_device_names(config_data))
        for name in sorted(controllable_names - runtime_names):
            diagnose_add(checks, "runtime_state", "warning", "runtime_device_missing", f"Config device missing from runtime-state: {name}", device=name)
        config_limits = {}
        for item in config_data.get("devices", []) if isinstance(config_data, dict) else []:
            if isinstance(item, dict) and item.get("name"):
                parsed = diagnose_float(item.get("max_power"))
                if parsed is not None:
                    config_limits[str(item["name"])] = parsed
        for name, device in runtime_devices.items():
            if not isinstance(device, dict):
                diagnose_add(checks, "runtime_state", "error", "runtime_device_not_object", f"Runtime device {name} must be an object", device=name)
                continue
            if "enabled" in device and not diagnose_bool(device.get("enabled")):
                diagnose_add(checks, "runtime_state", "error", "runtime_device_enabled_invalid", f"Runtime device {name}.enabled must be boolean", device=name)
            max_power = diagnose_float(device.get("max_power")) if "max_power" in device else None
            if "max_power" in device and (max_power is None or max_power < 0):
                diagnose_add(checks, "runtime_state", "error", "runtime_device_max_power_invalid", f"Runtime device {name}.max_power must be numeric and non-negative", device=name)
            if max_power is not None and name in config_limits and max_power > config_limits[name]:
                diagnose_add(checks, "runtime_state", "warning", "runtime_device_max_power_above_config", f"Runtime device {name}.max_power exceeds configured max_power", device=name)
    elif runtime_devices is not None:
        diagnose_add(checks, "runtime_state", "error", "runtime_devices_not_object", "runtime devices must be an object")

    timestamp = runtime_data.get("timestamp") or runtime_data.get("updated_at")
    if isinstance(timestamp, str):
        parsed = diagnose_parse_timestamp(timestamp)
        if parsed:
            age_seconds = (datetime.now(timezone.utc) - parsed).total_seconds()
            if age_seconds > 3600:
                diagnose_add(checks, "runtime_state", "warning", "runtime_state_stale", "runtime-state timestamp is older than 1 hour", age_seconds=round(age_seconds, 1))
    return causes


def diagnose_parse_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def diagnose_battery_state_database_path(config_data):
    return resolve_project_path(storage_mod.path_setting(config_data, "state_database_path"))


def diagnose_read_battery_full_charge_rows(database_path):
    if not database_path or not os.path.exists(database_path):
        return {}, "missing"

    try:
        uri = "file:" + os.path.abspath(database_path) + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT *
                FROM battery_full_charge_state
                ORDER BY device
                """
            ).fetchall()
    except sqlite3.Error as exc:
        return {}, str(exc)

    result = {}
    for row in rows:
        item = dict(row)
        for key in (
            "has_battery",
            "full_charge_assist_active",
            "restore_pending",
            "ac_mode_restore_pending",
            "max_soc_request_pending",
            "ac_input_request_pending",
        ):
            item[key] = bool(item.get(key))
        result[item["device"]] = item
    return result, None


def diagnose_battery_full_charge_held_by(config_data, item, control_enabled):
    """What keeps the assist from writing to a ``devices[]`` entry, as far as diagnose can see.

    The state write gate of the entry's transport as the EMS resolves it from
    the stored config (:func:`ems.config.resolve_config_state_write_gate`),
    and control switched off: ``control_enabled`` is false while the system's
    or the device's ``enabled`` switch is off (:func:`diagnose_control_enabled`,
    :func:`diagnose_device_control_enabled`). The running EMS also holds it
    while a gate is shut from the command line, or the device's report lacks
    a field the assist writes, which diagnose does not see.
    """

    if zendure_mqtt_entries.is_zendure_mqtt_device_config(item):
        return "transport_state_reconciliation_unsupported"
    gate = config_mod.resolve_config_state_write_gate(
        config_data,
        zendure_mqtt_entries.control_gate_for_config_device(config_data, item),
    )
    if not gate.allowed or not control_enabled:
        return "state_writes_not_allowed"
    return None


def diagnose_battery_full_charge_status(device_state, assist_config, now, held_by=None):
    if not device_state:
        return "unknown"
    if not device_state.get("has_battery"):
        return "ignored"
    if held_by == "transport_state_reconciliation_unsupported":
        return "not available over MQTT"
    if device_state.get("full_charge_assist_active"):
        if not assist_config.get("enabled"):
            return "disabled, abort pending"
        if held_by is not None:
            return "active, waiting for state writes"
        if full_charge_assist_solar_phase(device_state, assist_config, now):
            if assist_config.get("enable_ac_charge_mode", True):
                return f"active, charging from PV until {assist_config.get('force_time')}"
            return "active, charging from PV"
        return "active"
    if device_state.get("ac_mode_restore_pending"):
        if not assist_config.get("enabled"):
            return "disabled, restore pending"
        return "restoring output mode"
    if device_state.get("restore_pending"):
        if not assist_config.get("enabled"):
            return "disabled, restore pending"
        return "restore pending"

    next_due_at = diagnose_parse_timestamp(device_state.get("next_due_at"))
    if not next_due_at:
        return "due"
    if next_due_at <= now:
        return "overdue"
    if next_due_at <= now + timedelta(
        days=assist_config.get(
            "assist_window_days", config_mod.BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["assist_window_days"]
        )
    ):
        return "due soon"
    return "ok"


def diagnose_battery_full_charge_assist_report(config_data, runtime_data):
    """The assist's settings and per-device state, its status read with ``runtime_data``'s switches."""

    assist_config = config_mod.full_charge_assist_over(diagnose_battery_full_charge_assist_config(config_data), runtime_data)
    database_path = diagnose_battery_state_database_path(config_data)
    rows, error = diagnose_read_battery_full_charge_rows(database_path)
    devices = []
    now = datetime.now(timezone.utc)

    system_enabled = diagnose_control_enabled(
        runtime_data, config_mod.config_control_flags(config_data)
    )
    entries = {}
    configured = config_data.get("devices") if isinstance(config_data, dict) else None
    for item in configured if isinstance(configured, list) else []:
        if isinstance(item, dict) and item.get("name"):
            entries.setdefault(str(item["name"]), item)

    not_controlled = {
        str(item.get("name"))
        for item in (config_data.get("devices", []) if isinstance(config_data, dict) else [])
        if is_read_only_device_config(item) or not zendure_mqtt_entries.config_entry_enabled(item)
    }
    for name in diagnose_config_device_names(config_data):
        if name in not_controlled:
            continue
        state = rows.get(name, {})
        devices.append({
            "device": name,
            "battery": bool(state.get("has_battery", False)),
            "packNum": state.get("last_seen_pack_num"),
            "last_full_charge": state.get("last_full_charge_at"),
            "next_due": state.get("next_due_at"),
            "firmware_socLimit": state.get("last_seen_soc_limit"),
            "socStatus": state.get("last_seen_soc_status"),
            "batCalTime": state.get("last_seen_battery_calibration_time"),
            "soc": state.get("last_seen_soc"),
            "max_soc": state.get("last_seen_max_soc"),
            "acMode": state.get("last_seen_ac_mode"),
            "acStatus": state.get("last_seen_ac_status"),
            "assist_active": bool(state.get("full_charge_assist_active", False)),
            "restore_pending": bool(state.get("restore_pending", False)),
            "ac_mode_restore_pending": bool(state.get("ac_mode_restore_pending", False)),
            "max_soc_request_pending": bool(state.get("max_soc_request_pending", False)),
            "ac_input_request_pending": bool(state.get("ac_input_request_pending", False)),
            "status": diagnose_battery_full_charge_status(
                state,
                assist_config,
                now,
                held_by=diagnose_battery_full_charge_held_by(
                    config_data,
                    entries.get(name),
                    system_enabled
                    and diagnose_device_control_enabled(runtime_data, name),
                ),
            ),
        })

    return {
        "enabled": assist_config["enabled"],
        "interval_days": assist_config["interval_days"],
        "assist_window_days": assist_config["assist_window_days"],
        "assist_start_soc": assist_config["assist_start_soc"],
        "force_time": assist_config["force_time"],
        "ac_charge_power": assist_config["ac_charge_power"],
        "enable_ac_charge_mode": assist_config["enable_ac_charge_mode"],
        "state_database_path": database_path,
        "state_database_error": error,
        "devices": devices,
    }


def diagnose_database_deep(checks, database_path):
    if not database_path:
        return
    diagnose_check_path(
        checks,
        "data",
        "dashboard_database_file",
        database_path,
        "dashboard database",
        expect_file=True,
        require_exists=False,
        check_read=True,
    )
    if not os.path.exists(database_path):
        return

    try:
        uri = "file:" + os.path.abspath(database_path) + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=2) as con:
            result = con.execute("PRAGMA integrity_check").fetchone()
            integrity = result[0] if result else ""
            if integrity == "ok":
                diagnose_add(checks, "data", "ok", "sqlite_integrity_ok", "SQLite integrity_check returned ok")
            else:
                diagnose_add(checks, "data", "error", "sqlite_integrity_failed", "SQLite integrity_check did not return ok", result=str(integrity)[:120])

            rows = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            tables = {row[0] for row in rows}
            expected = {
                "snapshots",
                "telemetry",
                "device_state",
                "rule_state",
                "daily_energy_stats",
                "energy_integration_state",
                "energy_channel_coverage",
                "energy_channel_gap",
            }
            for table in sorted(expected):
                level = "ok" if table in tables else "warning"
                diagnose_add(checks, "data", level, "sqlite_table_present" if level == "ok" else "sqlite_table_missing", f"SQLite table {table}: {'present' if level == 'ok' else 'missing'}", table=table)

            interesting = {
                "snapshots": "timestamp",
                "telemetry": "timestamp",
                "daily_energy_stats": "updated_at",
                "device_state": "updated_at",
            }
            any_rows = False
            for table, timestamp_col in interesting.items():
                if table not in tables:
                    continue
                count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                any_rows = any_rows or count > 0
                latest = None
                try:
                    latest_row = con.execute(f"SELECT MAX({timestamp_col}) FROM {table}").fetchone()
                    latest = latest_row[0] if latest_row else None
                except sqlite3.Error:
                    latest = None
                diagnose_add(checks, "data", "ok", "sqlite_table_rows", f"SQLite table {table} rows: {count}", table=table, rows=count, latest=latest)
                parsed = diagnose_parse_timestamp(latest) if isinstance(latest, str) else None
                if parsed and (datetime.now(timezone.utc) - parsed).total_seconds() > 3600:
                    diagnose_add(checks, "data", "warning", "sqlite_table_stale", f"SQLite table {table} latest row is older than 1 hour", table=table)
            if not any_rows:
                diagnose_add(checks, "data", "warning", "sqlite_no_energy_rows", "Dashboard database exists but contains no snapshot/energy rows")
    except sqlite3.Error as exc:
        diagnose_add(checks, "data", "error", "sqlite_open_failed", f"Cannot open dashboard database read-only: {exc}")


def diagnose_dashboard_deep(checks, config_data):
    dashboard = config_data.get("dashboard", {}) if isinstance(config_data, dict) else {}
    if not isinstance(dashboard, dict) or not config_mod.safe_bool(dashboard.get("enabled"), False):
        return

    port, ssl_enabled = config_mod.dashboard_endpoint(dashboard)
    if ssl_enabled:
        for key in ("ssl_cert_file", "ssl_key_file"):
            path = resolve_project_path(str(dashboard.get(key, "")))
            diagnose_check_path(checks, "dashboard", key, path, f"dashboard {key}", expect_file=True, check_read=True)

    host = str(dashboard.get("host", "") or "")
    if not 1 <= port <= 65535:
        return
    if host in ("0.0.0.0", "::", ""):
        probe_host = "127.0.0.1"
    elif host in ("127.0.0.1", "localhost", "::1"):
        probe_host = host
    else:
        diagnose_add(checks, "dashboard", "warning", "dashboard_probe_skipped", "Dashboard host is not loopback; local endpoint check skipped", host=host)
        return
    scheme = "https" if ssl_enabled else "http"
    url = f"{scheme}://{probe_host}:{port}/"
    try:
        with urlopen(Request(url, headers={"User-Agent": "emsctl-diagnose"}), timeout=2) as response:
            diagnose_add(
                checks,
                "dashboard",
                "ok",
                "dashboard_endpoint_reachable",
                f"Dashboard local endpoint reachable: HTTP {response.status}",
                status_code=response.status,
                content_type=response.headers.get("content-type"),
            )
    except HTTPError as exc:
        diagnose_add(checks, "dashboard", "warning", "dashboard_endpoint_http_error", f"Dashboard local endpoint returned HTTP {exc.code}", status_code=exc.code)
    except (OSError, URLError) as exc:
        diagnose_add(checks, "dashboard", "warning", "dashboard_endpoint_unreachable", f"Dashboard local endpoint not reachable: {exc.__class__.__name__}")


def diagnose_docker_deep(checks):
    compose_files = [
        name
        for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "docker-compose.example.yml")
        if os.path.exists(os.path.join(BASE_DIR, name))
    ]
    docker_exe = shutil.which("docker")
    if not docker_exe:
        diagnose_add(checks, "docker", "info", "docker_cli_missing", "Docker CLI not found; host Docker checks skipped")
        return
    diagnose_add(checks, "docker", "ok", "docker_cli_found", "Docker CLI found")
    if not compose_files:
        diagnose_add(checks, "docker", "info", "compose_file_missing", "No Docker Compose file found in project directory; host Docker checks skipped")
        return
    diagnose_add(checks, "docker", "ok", "compose_file_found", f"Compose file found: {compose_files[0]}", file=compose_files[0])
    try:
        result = subprocess.run(
            [docker_exe, "compose", "ps", "--format", "json"],
            cwd=BASE_DIR,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        diagnose_add(checks, "docker", "warning", "docker_compose_ps_failed", f"docker compose ps failed: {exc.__class__.__name__}")
        return
    if result.returncode == 0:
        output = result.stdout.strip()
        diagnose_add(checks, "docker", "ok", "docker_compose_ps", "docker compose ps completed", output_preview=output[:500])
    else:
        diagnose_add(checks, "docker", "warning", "docker_compose_ps_failed", "docker compose ps returned non-zero", stderr_preview=result.stderr[:500])


def diagnose_http_json(url, headers=None, timeout=2):
    request = Request(url, headers=headers or {"User-Agent": "emsctl-diagnose"})
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(1024 * 1024)
        payload = json.loads(raw.decode("utf-8"))
        return response.status, payload


GRID_METER_PROVIDERS = {
    "shelly": "Shelly",
    "shelly_3em_gen1": "Shelly 3EM Gen1",
    "ecotracker": "EcoTracker",
    config_mod.HOMEWIZARD_P1_GRID_METER_TYPE: "HomeWizard P1",
    config_mod.POWERFOX_GRID_METER_TYPE: "powerfox poweropti",
    config_mod.DSMR_P1_TCP_GRID_METER_TYPE: "DSMR P1",
    config_mod.SUNSPEC_MODBUS_GRID_METER_TYPE: "SunSpec meter",
    **{meter_type: profile.label for meter_type, profile in config_mod.MODBUS_METER_PROFILES.items()},
    "tasmota_http": "Tasmota",
    "mqtt": "MQTT",
    "zendure_smartmeter_d0": "Zendure SmartMeter D0",
    config_mod.E3DC_MODBUS_GRID_METER_TYPE: "E3/DC",
    config_mod.TIBBER_PULSE_GRID_METER_TYPE: "Tibber Pulse",
}


_HOMEWIZARD_DSMR5_VERSION = 50
_HOMEWIZARD_DSMR4_LOOP_INTERVAL_MIN_S = 11
_HOMEWIZARD_DSMR4_HINT = (
    "Set the loop interval to 11 s or more in the Admin Console or with "
    "'python3 emsctl.py system loop-interval 11' (runtime-state overrides a hand edit of "
    "config.json), and system.output_control.telemetry_max_age_seconds to at least twice "
    "that, for example 22, so one missed read does not count as stale."
)
_HOMEWIZARD_TELEMETRY_HINT = (
    "Set system.output_control.telemetry_max_age_seconds to at least twice the loop "
    "interval, so one missed read does not count as stale."
)


_HOMEWIZARD_PAIR_HINT = "Pair the meter in the Admin Console or with 'python3 emsctl.py config init'."
_HOMEWIZARD_REASON_HINTS = {
    "unauthorized": "The meter no longer accepts the token. " + _HOMEWIZARD_PAIR_HINT,
    "other_meter": "Another P1 Meter now has this address: enter the address the paired meter has now, or pair the new one.",
    "not_a_p1_meter": "The device at grid_meter.ip is not a HomeWizard P1 Meter; check the address.",
}


def _diagnose_homewizard_p1(checks, grid_meter, grid_tracker, loop_interval, telemetry_window):
    from ems.clients import _parse_homewizard_p1_measurement
    from ems.homewizard import HomeWizardError, HomeWizardP1Api

    try:
        settings = config_mod.homewizard_p1_grid_meter_settings(grid_meter)
    except ValueError as exc:
        grid_tracker.record_failure(error=exc, latency_ms=0.0)
        diagnose_add(checks, "hardware", "warning", "homewizard_p1_unpaired", f"HomeWizard P1 Meter read-only probe skipped: {exc}", hint=_HOMEWIZARD_PAIR_HINT)
        return
    api = HomeWizardP1Api(settings["host"], serial=settings["serial"], token=settings["token"], port=settings["port"])
    start = time.monotonic()
    try:
        payload = api.measurement()
        power, timestamp = _parse_homewizard_p1_measurement(payload)
    except (HomeWizardError, ValueError) as exc:
        _diagnose_record_probe(grid_tracker, start, exc)
        reason = getattr(exc, "reason", "invalid_answer")
        diagnose_add(
            checks, "hardware", "warning", "homewizard_p1_read_failed",
            f"HomeWizard P1 Meter read-only probe failed: {exc}",
            hint=_HOMEWIZARD_REASON_HINTS.get(reason),
            reason=reason,
        )
        return
    finally:
        api.close()
    _diagnose_record_probe(grid_tracker, start)
    protocol_version = payload.get("protocol_version")
    diagnose_add(checks, "hardware", "ok", "homewizard_p1_read_ok", "HomeWizard P1 Meter local API v2 returned parseable power", power_w=power, timestamp=timestamp, protocol_version=protocol_version, serial=settings["serial"])
    if type(protocol_version) is int and protocol_version < _HOMEWIZARD_DSMR5_VERSION:
        message = f"The smart meter speaks DSMR {protocol_version / 10:g} and sends a new reading only every 10 s"
        counts_twice = timestamp is None and loop_interval < _HOMEWIZARD_DSMR4_LOOP_INTERVAL_MIN_S
        if counts_twice:
            message += (
                ", and the P1 Meter sends no time stamp to tell its readings apart, so with a "
                f"loop interval of {loop_interval:g} s one reading reaches two control cycles "
                "and its correction counts twice"
            )
        elif telemetry_window < 2 * loop_interval:
            message += (
                f"; the loop interval of {loop_interval:g} s is fine, but "
                f"system.output_control.telemetry_max_age_seconds at {telemetry_window:g} s is "
                "below twice that, so one missed read already counts as stale"
            )
        elif timestamp is not None:
            message += "; its time stamp tells each new reading, and the EMS regulates once per reading"
        else:
            message += f"; the loop interval of {loop_interval:g} s reads each reading once"
        settled = not counts_twice and telemetry_window >= 2 * loop_interval
        diagnose_add(
            checks, "hardware", "info" if settled else "warning", "homewizard_p1_slow_meter", message,
            hint=None if settled else _HOMEWIZARD_DSMR4_HINT if counts_twice else _HOMEWIZARD_TELEMETRY_HINT,
            protocol_version=protocol_version,
            loop_interval=loop_interval,
            telemetry_max_age_seconds=telemetry_window,
        )


_DSMR_PROBE_WAIT_S = 11.0


def _diagnose_by_one_reading(checks, meter_type, grid_meter, grid_tracker):
    """Read the meter once with the EMS's own reader, which never writes to it."""

    from ems.clients import close_grid_meter_client, create_grid_meter_client, create_session

    label = GRID_METER_PROVIDERS[meter_type]
    session = create_session()
    try:
        client = create_grid_meter_client(grid_meter, session)
    except ValueError as exc:
        session.close()
        diagnose_add(checks, "hardware", "warning", "grid_meter_probe_skipped", f"{label} read-only probe skipped: {exc}", type=meter_type)
        return grid_tracker
    if meter_type == config_mod.DSMR_P1_TCP_GRID_METER_TYPE:
        client.reader.timeout = _DSMR_PROBE_WAIT_S
    try:
        power = client.get_power()
    finally:
        close_grid_meter_client(client)
        session.close()
    if client.health.consecutive_failures:
        diagnose_add(checks, "hardware", "warning", "grid_meter_read_failed", f"{label} read-only probe failed: {client.health.last_error}", type=meter_type)
    else:
        diagnose_add(checks, "hardware", "ok", "grid_meter_read_ok", f"{label} returned parseable power", type=meter_type, power_w=power)
    return client.health


def _diagnose_record_probe(tracker, start, error=None):
    latency_ms = (time.monotonic() - start) * 1000.0
    if error is None:
        tracker.record_success(latency_ms)
    else:
        tracker.record_failure(error=error, latency_ms=latency_ms)


_E3DC_MODBUS_SWITCH_HINT = (
    "Enable both switches on the E3/DC: Smart-Funktionen > Smart Home > "
    "Modbus, and on the next page ModBus TCP with protocol E3DC. The EMS "
    "must be in the same subnet."
)


def _diagnose_e3dc_modbus_read(settings, *, read_inverter):
    """One read through the EMS's own E3/DC session, never a write."""

    from ems.e3dc_runtime import E3dcModbusSession

    session = E3dcModbusSession(
        settings["host"], port=settings["port"], unit_id=settings["unit_id"]
    )
    session.read_inverter = read_inverter
    try:
        reading, error = session.reading_for_cycle()
        address_offset = session.mapping.address_offset if session.mapping else None
    finally:
        session.close()
    return session, reading, error, address_offset


def _diagnose_tibber_pulse(checks, grid_meter, grid_tracker):
    import requests

    from ems import sml
    from ems.mqtt_credentials import FileBridgePasswordResolver
    from ems.tibber_pulse import BridgeError, TibberPulseBridge, grid_power_from_telegram

    try:
        settings = config_mod.tibber_pulse_grid_meter_settings(grid_meter)
        password = FileBridgePasswordResolver().resolve(settings["credentials_ref"])
    except ValueError as exc:
        grid_tracker.record_failure(error=exc, latency_ms=0.0)
        diagnose_add(checks, "hardware", "warning", "grid_meter_tibber_pulse_invalid", f"Tibber Pulse read-only probe skipped: {exc}")
        return grid_tracker
    bridge = TibberPulseBridge(settings["host"], password, port=settings["port"], node_id=settings["node_id"])

    def read_power():
        try:
            return grid_power_from_telegram(bridge.read_telegram())[0]
        except sml.SmlError as exc:
            if exc.reason not in sml.FRAME_DAMAGE:
                raise
            return grid_power_from_telegram(bridge.read_telegram())[0]

    start = time.monotonic()
    try:
        power = read_power()
    except (requests.RequestException, BridgeError, sml.SmlError) as exc:
        _diagnose_record_probe(grid_tracker, start, exc)
        reason = getattr(exc, "reason", exc.__class__.__name__)
        diagnose_add(checks, "hardware", "warning", "tibber_pulse_read_failed", f"Tibber Pulse read-only probe failed: {reason}", reason=reason)
    else:
        _diagnose_record_probe(grid_tracker, start)
        diagnose_add(checks, "hardware", "ok", "tibber_pulse_read_ok", "The Tibber Pulse bridge returned a valid SML telegram with the grid power", power_w=round(power, 1))
    finally:
        bridge.close()
    return grid_tracker


def _diagnose_e3dc_modbus(checks, grid_meter, grid_tracker):
    try:
        settings = config_mod.e3dc_modbus_grid_meter_settings(grid_meter)
    except ValueError as exc:
        grid_tracker.record_failure(error=exc, latency_ms=0.0)
        diagnose_add(checks, "hardware", "warning", "grid_meter_e3dc_modbus_invalid", f"E3/DC Modbus read-only probe skipped: {exc}")
        return grid_tracker

    session, reading, error, address_offset = _diagnose_e3dc_modbus_read(
        settings, read_inverter=False
    )
    if reading is not None:
        grid_tracker.record_success(reading.round_trip_ms)
        diagnose_add(
            checks,
            "hardware",
            "ok",
            "e3dc_modbus_read_ok",
            "E3/DC answered over Modbus TCP and returned the grid power",
            power_w=round(reading.grid_w, 1),
            address_offset=address_offset,
            model=session.device_info.get("model"),
            firmware=session.device_info.get("firmware_release"),
        )
    else:
        grid_tracker.record_failure(error=error, latency_ms=None)
        diagnose_add(
            checks,
            "hardware",
            "warning",
            "e3dc_modbus_read_failed",
            f"E3/DC Modbus read-only probe failed: {error}",
            hint=_E3DC_MODBUS_SWITCH_HINT,
        )
    return grid_tracker


def _diagnose_http_inverter(checks, device, name, *, label, code, settings, reader, read_ok, off, failed_hint=None):
    """Read one inverter over its device's web API, once, as the EMS would."""

    read_tracker = CommHealth(name, kind="read")
    try:
        parsed = settings(device)
    except ValueError as exc:
        read_tracker.record_failure(error=exc, latency_ms=None)
        diagnose_add(checks, "hardware", "warning", f"{code}_device_invalid", f"{label} device {name} probe skipped: {exc}", device=name)
        return read_tracker

    started = time.monotonic()
    probe = reader()(parsed)
    probe.poll_once()
    status = probe.status()
    latency_ms = (time.monotonic() - started) * 1000.0
    if status.online:
        read_tracker.record_success(latency_ms)
        reading = status.reading
        diagnose_add(
            checks, "hardware", "ok", f"{code}_device_read_ok",
            f"{label} device {name} {read_ok}",
            device=name, output_w=round(reading.output_w, 1), solar_w=round(reading.solar_w, 1),
            strings=len(reading.pv_inputs_w), limit_w=reading.limit_w,
        )
    elif status.measured_zero:
        read_tracker.record_success(latency_ms)
        diagnose_add(checks, "hardware", "info", f"{code}_inverter_unreachable", f"{label} device {name} {off}", device=name)
    else:
        read_tracker.record_failure(error=status.error, latency_ms=None)
        hint = {"hint": failed_hint} if failed_hint else {}
        diagnose_add(
            checks, "hardware", "warning", f"{code}_device_read_failed",
            f"{label} device {name} could not be read: {status.error}",
            device=name, **hint,
        )
    return read_tracker


def _opendtu_reader():
    from ems.opendtu_http import OpenDtuDevice

    return OpenDtuDevice


def _ahoydtu_reader():
    from ems.ahoydtu_http import AhoyDtuDevice

    return AhoyDtuDevice


def _ez1_reader():
    from ems.apsystems_ez1 import Ez1Device

    return Ez1Device


_diagnose_opendtu_http_device = functools.partial(
    _diagnose_http_inverter, label="OpenDTU", code="opendtu_http",
    settings=config_mod.opendtu_http_device_settings, reader=_opendtu_reader,
    read_ok="returned the inverter's AC power and its strings",
    off="answered, but does not reach the inverter; normal at night",
)
_diagnose_ahoydtu_http_device = functools.partial(
    _diagnose_http_inverter, label="AhoyDTU", code="ahoydtu_http",
    settings=config_mod.ahoydtu_http_device_settings, reader=_ahoydtu_reader,
    read_ok="returned the inverter's AC power and its strings",
    off="answered, but does not reach the inverter; normal at night",
)
_diagnose_apsystems_ez1_device = functools.partial(
    _diagnose_http_inverter, label="APsystems EZ1", code="apsystems_ez1",
    settings=config_mod.apsystems_ez1_device_settings, reader=_ez1_reader,
    read_ok="returned the power of its inputs",
    off="does not answer after it last produced next to nothing; normal at night, when it has no power",
    failed_hint="An EZ1 answers only while its panels give it power, and only with Local Mode on in the APsystems app; at night this is expected.",
)


def _diagnose_sunspec_modbus_device(checks, device, name):
    """Read one SunSpec inverter, once, as the EMS would, over a connection of its own."""

    read_tracker = CommHealth(name, kind="read")
    try:
        settings = config_mod.sunspec_modbus_device_settings(device)
    except ValueError as exc:
        read_tracker.record_failure(error=exc, latency_ms=None)
        diagnose_add(checks, "hardware", "warning", "sunspec_modbus_device_invalid", f"SunSpec device {name} probe skipped: {exc}", device=name)
        return read_tracker

    from ems.sunspec import SunSpecLink
    from ems.sunspec_inverter import SunSpecInverterDevice

    link = SunSpecLink(settings["host"], settings["port"])
    started = time.monotonic()
    reader = SunSpecInverterDevice(settings, link.unit(settings["unit_id"]))
    try:
        reader.poll_once()
    finally:
        link.close()
    status = reader.status()
    latency_ms = (time.monotonic() - started) * 1000.0
    if status.online:
        read_tracker.record_success(latency_ms)
        reading = status.reading
        diagnose_add(
            checks, "hardware", "ok", "sunspec_modbus_device_read_ok",
            f"SunSpec device {name} returned the inverter's AC power ({reading.state or 'state not reported'})",
            device=name, output_w=round(reading.output_w, 1),
            solar_w=None if reading.solar_w is None else round(reading.solar_w, 1),
            strings=len(reading.pv_inputs_w), energy_wh=reading.energy_wh,
            temperature_c=reading.temperature_c, state=reading.state,
        )
    else:
        read_tracker.record_failure(error=status.error, latency_ms=None)
        diagnose_add(
            checks, "hardware", "warning", "sunspec_modbus_device_read_failed",
            f"SunSpec device {name} could not be read: {status.error}",
            device=name,
        )
    return read_tracker


def _diagnose_modbus_inverter_device(checks, device, name):
    """Read one inverter over its maker's Modbus register map, once, as the EMS would, over a connection of its own."""

    from ems.modbus_inverters import KINDS

    code = device_config_type(device)
    kind = KINDS[code]
    read_tracker = CommHealth(name, kind="read")
    try:
        settings = config_mod.modbus_inverter_device_settings(device)
    except ValueError as exc:
        read_tracker.record_failure(error=exc, latency_ms=None)
        diagnose_add(checks, "hardware", "warning", f"{code}_device_invalid", f"{kind.label} device {name} probe skipped: {exc}", device=name)
        return read_tracker

    from ems.sunspec import SunSpecLink
    from ems.sunspec_inverter import SunSpecInverterDevice

    link = SunSpecLink(settings["host"], settings["port"])
    started = time.monotonic()
    reader = SunSpecInverterDevice(settings, link.unit(settings["unit_id"]), locate=kind.locate, read=kind.read, event=code)
    try:
        reader.poll_once()
    finally:
        link.close()
    status = reader.status()
    latency_ms = (time.monotonic() - started) * 1000.0
    if status.online:
        read_tracker.record_success(latency_ms)
        reading = status.reading
        diagnose_add(
            checks, "hardware", "ok", f"{code}_device_read_ok",
            f"{kind.label} device {name} returned the inverter's power",
            device=name, output_w=round(reading.output_w, 1),
            solar_w=None if reading.solar_w is None else round(reading.solar_w, 1),
            strings=len(reading.pv_inputs_w), energy_wh=reading.energy_wh,
        )
    else:
        read_tracker.record_failure(error=status.error, latency_ms=None)
        diagnose_add(
            checks, "hardware", "warning", f"{code}_device_read_failed",
            f"{kind.label} device {name} could not be read: {status.error}",
            device=name,
        )
    return read_tracker


def _diagnose_e3dc_modbus_device(checks, device, name):
    read_tracker = CommHealth(name, kind="read")
    try:
        settings = config_mod.e3dc_modbus_device_settings(device)
    except ValueError as exc:
        read_tracker.record_failure(error=exc, latency_ms=None)
        diagnose_add(checks, "hardware", "warning", "e3dc_modbus_device_invalid", f"E3/DC device {name} probe skipped: {exc}", device=name)
        return read_tracker

    _, reading, error, _ = _diagnose_e3dc_modbus_read(settings, read_inverter=True)
    if reading is not None and reading.inverter_w is None:
        read_tracker.record_failure(error="inverter block unavailable", latency_ms=None)
        diagnose_add(
            checks,
            "hardware",
            "warning",
            "e3dc_modbus_device_inverter_unavailable",
            f"E3/DC device {name} answered, but not for its inverter block (41000): the "
            "dashboard shows it offline and energy statistics pause while that lasts",
            device=name,
            grid_w=round(reading.grid_w, 1),
        )
    elif reading is not None:
        read_tracker.record_success(reading.round_trip_ms)
        diagnose_add(
            checks,
            "hardware",
            "ok",
            "e3dc_modbus_device_read_ok",
            f"E3/DC device {name} returned PV, battery, inverter and grid power",
            device=name,
            pv_w=round(reading.pv_w, 1),
            battery_w=round(reading.battery_w, 1),
            inverter_w=round(reading.inverter_w, 1) if reading.inverter_w is not None else None,
            grid_w=round(reading.grid_w, 1),
            soc=reading.soc,
        )
    else:
        read_tracker.record_failure(error=error, latency_ms=None)
        diagnose_add(
            checks,
            "hardware",
            "warning",
            "e3dc_modbus_device_read_failed",
            f"E3/DC device {name} read-only probe failed: {error}",
            device=name,
            hint=_E3DC_MODBUS_SWITCH_HINT,
        )
    return read_tracker


READ_ONLY_HARDWARE_PROBES = {
    E3DC_MODBUS_DEVICE_TYPE: _diagnose_e3dc_modbus_device,
    OPENDTU_HTTP_DEVICE_TYPE: _diagnose_opendtu_http_device,
    SUNSPEC_MODBUS_DEVICE_TYPE: _diagnose_sunspec_modbus_device,
    AHOYDTU_HTTP_DEVICE_TYPE: _diagnose_ahoydtu_http_device,
    APSYSTEMS_EZ1_DEVICE_TYPE: _diagnose_apsystems_ez1_device,
    **{device_type: _diagnose_modbus_inverter_device for device_type in sorted(MODBUS_INVERTER_DEVICE_TYPES)},
}


def _diagnose_marstek_device(checks, device, name):
    """Ask a Marstek Venus ``Marstek.GetDevice`` once over its Local API; only reads are sent."""

    read_tracker = CommHealth(name, kind="read")
    host = str(device.get("ip") or "").strip()
    port = device.get("port") or marstek.DEFAULT_PORT
    if not host:
        diagnose_add(checks, "hardware", "warning", "marstek_device_config_incomplete", f"Marstek device {name} has no ip")
        return read_tracker
    start = time.monotonic()
    found = marstek.identify(host, port, timeout=2.0)
    latency_ms = (time.monotonic() - start) * 1000.0
    if found is None:
        read_tracker.record_failure(error="no_answer", latency_ms=latency_ms)
        diagnose_add(checks, "hardware", "warning", "marstek_device_unreachable",
                     f"Marstek device {name} does not answer its Local API on {host}:{port}; switch the Local API on in the Marstek app")
        return read_tracker
    read_tracker.record_success(latency_ms)
    diagnose_add(checks, "hardware", "ok", "marstek_device_reachable", f"Marstek device {name} answers its Local API ({found[0]})")
    return read_tracker


def _diagnose_anker_device(checks, device, name):
    """Read an Anker SOLIX battery's serial number once over Modbus TCP; only reads are sent."""

    read_tracker = CommHealth(name, kind="read")
    host = str(device.get("ip") or "").strip()
    port = device.get("port") or anker.DEFAULT_PORT
    unit_id = device.get("unit_id") or anker.DEFAULT_UNIT_ID
    if not host:
        diagnose_add(checks, "hardware", "warning", "anker_device_config_incomplete", f"Anker device {name} has no ip")
        return read_tracker
    start = time.monotonic()
    found = anker.identify(host, port, unit_id, timeout=2.0)
    latency_ms = (time.monotonic() - start) * 1000.0
    if found is None:
        read_tracker.record_failure(error="no_answer", latency_ms=latency_ms)
        diagnose_add(checks, "hardware", "warning", "anker_device_unreachable",
                     f"Anker device {name} does not answer as an Anker SOLIX battery on {host}:{port}; switch Modbus TCP on in the Anker app")
        return read_tracker
    read_tracker.record_success(latency_ms)
    diagnose_add(checks, "hardware", "ok", "anker_device_reachable", f"Anker device {name} answers over Modbus TCP ({found[0]})")
    return read_tracker


def diagnose_hardware(checks, config_data, runtime_data=None):
    health = {"grid_meter": None, "devices": []}
    if not isinstance(config_data, dict):
        return health
    config_data, _rewritten = config_mod.rewrite_retired_config_shapes(config_data)
    grid_meter = config_data.get("grid_meter")
    if not isinstance(grid_meter, dict):
        grid_meter = {}
    meter_type = str(grid_meter.get("type", "shelly")).strip().lower() if isinstance(grid_meter, dict) else "unknown"

    provider = GRID_METER_PROVIDERS.get(meter_type, meter_type or "unknown")
    grid_tracker = CommHealth(provider, kind="read")

    if meter_type == "shelly" and grid_meter.get("ip"):
        url = f"http://{grid_meter['ip']}/rpc/Shelly.GetStatus"
        start = time.monotonic()
        try:
            status, payload = diagnose_http_json(url)
            from ems.clients import _parse_shelly_power
            power = _parse_shelly_power(payload, channels=grid_meter.get("channels"))
            _diagnose_record_probe(grid_tracker, start)
            diagnose_add(checks, "hardware", "ok", "shelly_read_ok", "Shelly read-only status endpoint returned parseable power", status_code=status, power_w=power)
        except Exception as exc:
            _diagnose_record_probe(grid_tracker, start, exc)
            diagnose_add(checks, "hardware", "warning", "shelly_read_failed", f"Shelly read-only probe failed: {exc.__class__.__name__}")
    elif meter_type == "shelly_3em_gen1" and grid_meter.get("ip"):
        url = f"http://{grid_meter['ip']}/status"
        start = time.monotonic()
        try:
            status, payload = diagnose_http_json(url)
            from ems.clients import _parse_shelly_3em_gen1_power
            power = _parse_shelly_3em_gen1_power(payload, channels=grid_meter.get("channels"))
            _diagnose_record_probe(grid_tracker, start)
            diagnose_add(checks, "hardware", "ok", "shelly_3em_gen1_read_ok", "Shelly 3EM Gen1 read-only status endpoint returned parseable power", status_code=status, power_w=power)
        except Exception as exc:
            _diagnose_record_probe(grid_tracker, start, exc)
            diagnose_add(checks, "hardware", "warning", "shelly_3em_gen1_read_failed", f"Shelly 3EM Gen1 read-only probe failed: {exc.__class__.__name__}")
    elif meter_type == "ecotracker" and grid_meter.get("ip"):
        url = f"http://{grid_meter['ip']}/v1/json"
        start = time.monotonic()
        try:
            status, payload = diagnose_http_json(url)
            from ems.clients import _parse_ecotracker_power
            power = _parse_ecotracker_power(payload)
            _diagnose_record_probe(grid_tracker, start)
            diagnose_add(checks, "hardware", "ok", "ecotracker_read_ok", "EcoTracker read-only endpoint returned parseable power", status_code=status, power_w=power)
        except Exception as exc:
            _diagnose_record_probe(grid_tracker, start, exc)
            diagnose_add(checks, "hardware", "warning", "ecotracker_read_failed", f"EcoTracker read-only probe failed: {exc.__class__.__name__}")
    elif meter_type == config_mod.HOMEWIZARD_P1_GRID_METER_TYPE and grid_meter.get("ip"):
        loop_interval = diagnose_loop_interval(config_data, runtime_data or {})
        telemetry_window = diagnose_telemetry_window(config_data, runtime_data)
        _diagnose_homewizard_p1(checks, grid_meter, grid_tracker, loop_interval or 5, telemetry_window)
    elif meter_type == "tasmota_http" and (grid_meter.get("url") or grid_meter.get("ip")):
        url = str(grid_meter.get("url") or "").strip() or f"http://{grid_meter['ip']}/cm?cmnd=Status%2010"
        start = time.monotonic()
        try:
            status, payload = diagnose_http_json(url)
            from ems.clients import _parse_tasmota_http_power
            power = _parse_tasmota_http_power(
                payload, str(grid_meter.get("power_path") or ""), str(grid_meter.get("export_path") or "")
            )
            _diagnose_record_probe(grid_tracker, start)
            diagnose_add(checks, "hardware", "ok", "tasmota_read_ok", "Tasmota read-only status endpoint returned parseable power", status_code=status, power_w=power)
        except Exception as exc:
            _diagnose_record_probe(grid_tracker, start, exc)
            diagnose_add(checks, "hardware", "warning", "tasmota_read_failed", f"Tasmota read-only probe failed: {exc.__class__.__name__}")
    elif meter_type in config_mod.MQTT_GRID_METER_TYPES:
        try:
            mqtt_settings = config_mod.resolve_grid_meter_mqtt_settings(config_data)
        except ValueError as exc:
            mqtt_settings = {}
            diagnose_add(checks, "hardware", "warning", "grid_meter_broker_unresolved", f"The grid meter's MQTT broker could not be resolved: {exc}", type=meter_type)
        host = str(mqtt_settings.get("host") or "").strip()
        if not host:
            diagnose_add(checks, "hardware", "warning", "grid_meter_probe_skipped", "The MQTT grid meter has no broker host to probe", type=meter_type)
        else:
            start = time.monotonic()
            try:
                port = int(float(mqtt_settings.get(
                    "port", config_mod.default_mqtt_port(config_mod.safe_bool(mqtt_settings.get("tls"), False))
                )))
                with socket.create_connection((host, port), timeout=2):
                    pass
                _diagnose_record_probe(grid_tracker, start)
                diagnose_add(
                    checks,
                    "hardware",
                    "ok",
                    "mqtt_broker_connect_ok",
                    "MQTT broker TCP connection succeeded",
                    host=host,
                    port=port,
                )
            except Exception as exc:
                _diagnose_record_probe(grid_tracker, start, exc)
                diagnose_add(
                    checks,
                    "hardware",
                    "warning",
                    "mqtt_broker_connect_failed",
                    f"MQTT broker TCP probe failed: {exc.__class__.__name__}",
                )
    elif meter_type == config_mod.E3DC_MODBUS_GRID_METER_TYPE and grid_meter.get("ip"):
        grid_tracker = _diagnose_e3dc_modbus(checks, grid_meter, grid_tracker)
    elif meter_type in config_mod.GRID_METER_READER_SETTINGS and grid_meter.get("ip"):
        grid_tracker = _diagnose_by_one_reading(checks, meter_type, grid_meter, grid_tracker)
    elif meter_type == config_mod.TIBBER_PULSE_GRID_METER_TYPE and grid_meter.get("ip"):
        grid_tracker = _diagnose_tibber_pulse(checks, grid_meter, grid_tracker)
    else:
        diagnose_add(checks, "hardware", "warning", "grid_meter_probe_skipped", f"No read-only grid meter probe implemented for type: {meter_type}", type=meter_type)

    grid_snapshot = grid_tracker.snapshot()
    grid_snapshot["provider"] = provider
    health["grid_meter"] = grid_snapshot

    for index, device in enumerate(config_data.get("devices", [])):
        if not isinstance(device, dict) or not zendure_mqtt_entries.config_entry_enabled(device):
            continue
        if zendure_mqtt_entries.is_mqtt_telemetry_device_config(device):
            continue
        name = str(device.get("name") or f"device-{index}")
        if is_read_only_device_config(device):
            probe = READ_ONLY_HARDWARE_PROBES[device_config_type(device)]
            read_tracker = probe(checks, device, name)
            health["devices"].append({"name": name, "read": read_tracker.snapshot(), "write": None})
            continue
        if marstek.is_marstek_device_config(device):
            read_tracker = _diagnose_marstek_device(checks, device, name)
            health["devices"].append({"name": name, "read": read_tracker.snapshot(), "write": None})
            continue
        if anker.is_anker_device_config(device):
            read_tracker = _diagnose_anker_device(checks, device, name)
            health["devices"].append({"name": name, "read": read_tracker.snapshot(), "write": None})
            continue
        read_tracker = CommHealth(name, kind="read")
        missing = [
            key
            for key in ("ip", "sn")
            if not device.get(key)
        ]
        if missing:
            diagnose_add(checks, "hardware", "warning", "zendure_device_config_incomplete", f"Zendure device {name} missing required config: {', '.join(missing)}", device=name, missing=missing)
            health["devices"].append({"name": name, "read": read_tracker.snapshot(), "write": None})
            continue
        diagnose_add(checks, "hardware", "ok", "zendure_device_config_complete", f"Zendure device {name} has required read config", device=name, serial_configured=True)
        url = f"http://{device['ip']}/properties/report"
        start = time.monotonic()
        reported = None
        try:
            status, payload = diagnose_http_json(url)
            from ems.clients import parse_device
            parse_device(payload)
            reported = diagnose_reported_property_names(payload)
            _diagnose_record_probe(read_tracker, start)
            diagnose_add(checks, "hardware", "ok", "zendure_read_ok", f"Zendure device {name} read-only report endpoint returned parseable payload", device=name, status_code=status)
            if reported["unmapped"]:
                diagnose_add(checks, "hardware", "info", "zendure_unmapped_properties", f"Zendure device {name} reports {len(reported['unmapped'])} propert{'y' if len(reported['unmapped']) == 1 else 'ies'} the EMS does not read", device=name, unmapped=reported["unmapped"])
        except Exception as exc:
            _diagnose_record_probe(read_tracker, start, exc)
            diagnose_add(checks, "hardware", "warning", "zendure_read_failed", f"Zendure device {name} read-only probe failed: {exc.__class__.__name__}", device=name)
        health["devices"].append({"name": name, "read": read_tracker.snapshot(), "write": None, "reported_properties": reported})

    return health


def diagnose_reported_property_names(payload):
    """Which property names a device reports, and which of them nothing reads.

    Names only -- never values, so this carries no serial, token or reading and
    stays safe in a support bundle. It exists because the EMS cannot notice a
    field it was never taught: ``gridInputPower`` sat in a hardware capture for a
    day while four surfaces showed a charging device as idle. An inventory from
    an unfamiliar model is the cheapest way to find the next one, and it is what
    ``tests/test_declared_config_reaches_the_device.py`` grows from.

    A number is probed with several values, one of them a plausible device
    temperature: a reader that discards a value no device can report would
    otherwise look as though it read nothing.
    """

    properties = payload.get("properties") if isinstance(payload, dict) else None
    if not isinstance(properties, dict):
        return {"reported": [], "unmapped": []}

    from ems.clients import parse_device

    names = sorted(str(key) for key in properties)
    # A name is "read" when *changing* it changes what parse_device produces.
    #
    # Removing it instead looks equivalent and is not: every reader here is
    # written ``props.get(name) or 0``, so dropping a field that currently reads
    # zero produces the identical state and the field looks unread. On a device
    # sitting idle that is most of them -- a real report listed gridInputPower,
    # acStatus and solarInputPower as unread purely because they were zero,
    # which is precisely the advice this is meant to give an operator.
    baseline = parse_device(payload)
    unmapped = []
    for name in names:
        current = properties[name]
        numeric = isinstance(current, (int, float)) and not isinstance(current, bool)
        probes = (987654, 123456, 2981) if numeric else ("?", 987654, 2981)
        if not any(
            parse_device({**payload, "properties": {**properties, name: probe}}) != baseline
            for probe in probes
            if probe != current
        ):
            unmapped.append(name)
    return {"reported": names, "unmapped": unmapped}


def _diagnose_key_tokens(key):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key))
    return [token for token in re.split(r"[^a-z0-9]+", text.lower()) if token]


def diagnose_redact_key(key):
    """Whether a key names a secret or an identity, read as whole words.

    A substring match blanked ``control_snapshot`` for its ``sn`` and
    ``authority`` for its ``auth``, so the diagnose page lost whole blocks.
    """

    tokens = _diagnose_key_tokens(key)
    if any(token in DIAGNOSE_REDACT_KEYWORDS for token in tokens):
        return True
    pairs = set(zip(tokens, tokens[1:]))
    return any(pair in pairs for pair in DIAGNOSE_REDACT_TOKEN_PAIRS)


def diagnose_redact_value(value):
    if isinstance(value, dict):
        return {
            key: "<redacted>" if diagnose_redact_key(key) else diagnose_redact_value(child)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [diagnose_redact_value(item) for item in value]
    return value


def diagnose_redact_text(text):
    redacted = text
    redacted = re.sub(r"(?i)(https?://)([^/\s:@\"]+):([^@\s/\"]+)@", r"\1<redacted>:<redacted>@", redacted)
    redacted = re.sub(r"(?i)(token|password|passwd|secret|authorization|bearer|cookie|session|auth)([\"'\s:=]+)([^\"'\s,}]+)", r"\1\2<redacted>", redacted)
    redacted = re.sub(r"(?i)(sn|serial|device_id|api[_-]?key)([\"'\s:=]+)([^\"'\s,}]+)", r"\1\2<redacted>", redacted)
    return redacted


_DIAGNOSE_REDACT_TEXT_KEY = re.compile(
    r"(?i)(token|password|passwd|secret|authorization|bearer|cookie|session|auth"
    r"|sn|serial|device_id|api[_-]?key)$"
)


def diagnose_redact_json_text(value):
    """Serialize ``value`` as JSON with the text-redaction rules applied per field.

    Scalars under a key the text rules name are replaced and every string is
    text-redacted, so the result is always valid JSON.
    """

    def redact(item):
        if isinstance(item, dict):
            return {
                key: (
                    "<redacted>"
                    if _DIAGNOSE_REDACT_TEXT_KEY.search(str(key))
                    and not isinstance(child, (dict, list))
                    else redact(child)
                )
                for key, child in item.items()
            }
        if isinstance(item, list):
            return [redact(child) for child in item]
        if isinstance(item, str):
            return diagnose_redact_text(item)
        return item

    return json.dumps(redact(value), indent=2, sort_keys=True)


def diagnose_redact_report_for_http(report):
    external = sanitize_external_mqtt_status(report, drop_secrets=False)
    return diagnose_redact_text_values(diagnose_redact_value(external))


def diagnose_redact_text_values(value):
    if isinstance(value, dict):
        return {
            key: diagnose_redact_text_values(child)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [diagnose_redact_text_values(item) for item in value]
    if isinstance(value, str):
        return diagnose_redact_text(value)
    return value


def diagnose_support_bundle_path(output):
    """Where a support bundle goes when ``--output`` is not given.

    ``data/support/`` is the one place every install keeps on the host: in
    Docker only ``config/`` and ``data/`` are mounted, so the working
    directory ``/app`` vanished with the container.
    """

    if output:
        return output
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return os.path.join(
        str(resolve_data_dir()), "support", f"ems-diagnose-{timestamp}.zip"
    )


def diagnose_nested_get(data, paths, default=None):
    for path in paths:
        current = data
        found = True
        for part in path:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                found = False
                break
        if found:
            return current
    return default


def diagnose_number_from(data, paths, default=None):
    value = diagnose_nested_get(data, paths, default=None)
    parsed = diagnose_float(value)
    return default if parsed is None else parsed


def diagnose_sum_devices(devices, keys):
    if not isinstance(devices, dict):
        return None
    total = 0.0
    found = False
    for device in devices.values():
        if not isinstance(device, dict):
            continue
        for key in keys:
            parsed = diagnose_float(device.get(key))
            if parsed is not None:
                total += parsed
                found = True
                break
    return total if found else None


def diagnose_format_watts(value):
    if value is None:
        return "unknown"
    rounded = int(round(value))
    suffix = ""
    if rounded > 0:
        suffix = " import"
    elif rounded < 0:
        suffix = " export"
    return f"{rounded} W{suffix}"


def diagnose_format_installation_limit(snapshot):
    """The installation's charge limit as the loop applies it.

    ``ac_charge_installation_limit_w`` is :func:`ems.config.installation_charge_limit_w`
    of the configured ``ac_charge_system_limit_w``: None for none, 0 for a
    value the loop charges nothing on.
    """

    limit = snapshot.get("ac_charge_installation_limit_w")
    if limit is None:
        return "none (each device's own ceiling)"
    if limit == 0:
        return "charges nothing (no number of watts from 1)"
    return diagnose_format_threshold_watts(limit)


def diagnose_format_threshold_watts(value):
    """A configured limit, without the import/export suffix a reading carries.

    ``diagnose_format_watts`` labels the sign because a meter value means a
    direction. A threshold has no direction of its own -- calling a 150 W
    surplus threshold "150 W import" says the opposite of what it gates.
    """

    if value is None:
        return "unknown"
    return f"{int(round(value))} W"


def diagnose_control_load_runtime(runtime_path):
    if not runtime_path or not os.path.exists(runtime_path):
        return {}, "missing"
    data, error = diagnose_json_file(runtime_path)
    if error:
        return {}, error
    return data if isinstance(data, dict) else {}, None


def diagnose_runtime_section(runtime_data, name):
    section = runtime_data.get(name) if isinstance(runtime_data, dict) else None
    return section if isinstance(section, dict) else {}


def diagnose_control_enabled(runtime_data, flags):
    """``system.enabled`` as the EMS reads it: runtime-state over the stored config's flag.

    ``flags`` is :func:`ems.config.config_control_flags` of the stored config;
    the value is parsed as ``EMSController.runtime_system_bool`` parses it.
    """

    return config_mod.safe_bool(
        diagnose_runtime_section(runtime_data, "system").get("enabled"),
        flags["enabled"],
    )


def diagnose_device_control_enabled(runtime_data, name):
    """A device's ``enabled`` switch as the EMS reads it: runtime-state, else on."""

    device = diagnose_runtime_section(runtime_data, "devices").get(name)
    device = device if isinstance(device, dict) else {}
    return config_mod.safe_bool(device.get("enabled"), True)


def diagnose_telemetry_window(config_data, runtime_data):
    """``telemetry_max_age_seconds`` as the controller reads it, the runtime state's over the config's: unparsable is 10, negative is 0."""

    system, _ac_charge_control = config_mod.control_tuning_sections(config_data, runtime_data)
    output_control = system["output_control"]
    window = diagnose_float(output_control.get(
        "telemetry_max_age_seconds", config_mod.OUTPUT_CONTROL_DEFAULTS["telemetry_max_age_seconds"]
    ))
    return max(0.0, 10.0 if window is None else window)


def diagnose_loop_interval(config_data, runtime_data):
    system_runtime = runtime_data.get("system") if isinstance(runtime_data.get("system"), dict) else {}
    system_config = config_data.get("system") if isinstance(config_data.get("system"), dict) else {}
    return diagnose_float(system_runtime.get("loop_interval", system_config.get("loop_interval")))


def diagnose_live_threshold_seconds(loop_interval):
    return max(60.0, (loop_interval or 5) * 3)


def diagnose_live_dir(config_data, runtime_path):
    """The live directory the running EMS writes its snapshot to, for ``config_data`` and ``runtime_path`` (ems.storage.live_dir)."""

    if not runtime_path:
        return None
    return storage_mod.live_dir(config_data if isinstance(config_data, dict) else {}, runtime_path, BASE_DIR)


def diagnose_storage(checks, config_data, runtime_path):
    """Where every write target goes and on which filesystem, and what the memory says about it.

    docs/technical/storage.md: the live files may live in RAM, the runtime
    state, the dashboard history and the EMS state database lose what the
    target names at every reboot there. A RAM disk takes the memory the
    system runs in (ems.storage.ram_findings): one that may grow past a
    quarter of it, one nearly full and a memory nearly used up are warned of.
    """

    try:
        _diagnose_storage(checks, config_data, runtime_path)
    except Exception as exc:
        diagnose_add(checks, "data", "warning", "storage_unreadable", f"Where the write targets go could not be read: {exc}")


def _storage_resolvers(config_data, runtime_path):
    return {
        "live_dir": lambda: diagnose_live_dir(config_data, runtime_path),
        "runtime_state_path": lambda: runtime_path,
        "history_database_path": lambda: resolve_project_path(storage_mod.path_setting(config_data, "history_database_path")),
        "state_database_path": lambda: resolve_project_path(storage_mod.path_setting(config_data, "state_database_path")),
        "frost_trace_dir": lambda: diagnose_frost_trace_dir(config_data, runtime_path),
    }


def storage_overview(config_data, runtime_path, mountinfo=None):
    """Every write target as the EMS writes it now, for the Admin console's Storage settings (docs/technical/storage.md).

    One entry per target of ems.storage.TARGETS, in its order: its key and
    kind, the path it runs, whether the EMS writes it now, and where that path
    is: the filesystem and mount point that take it, whether that is RAM
    (tmpfs or ramfs), and the bytes its files hold now. The frost trace's
    entry names its place, whether the recorder is on, and the path of the
    trace it keeps on disk while it writes to RAM; its path is where it writes
    while on. The EMS answers it, so a RAM directory inside its container is
    seen as it is.
    """

    config_data, _rewritten = config_mod.rewrite_retired_config_shapes(config_data if isinstance(config_data, dict) else {})
    resolvers = _storage_resolvers(config_data, runtime_path)
    written = set(storage_mod.written_targets(config_data))
    targets = []
    for target in storage_mod.TARGETS:
        entry = {"key": target.key, "kind": target.kind}
        if target.key == "frost_trace_dir":
            placed = diagnose_frost_placement(config_data, runtime_path) if runtime_path else None
            path = placed.path.parent if placed else None
            entry.update(
                location=frost_recorder.chosen_location(
                    storage_mod.setting(config_data, storage_mod.FROST_TRACE_LOCATION),
                    _runtime_frost_location(runtime_path),
                ),
                recorder=bool(placed and placed.enabled),
                kept=os.fspath(placed.kept.parent) if placed and placed.kept else None,
                written=bool(placed and placed.enabled),
            )
        else:
            path = resolvers[target.key]()
            entry["written"] = bool(path) and target.key in written
        entry["path"] = os.fspath(path) if path else None
        if path:
            mount_point, filesystem = storage_mod.mount_of(path, mountinfo or storage_mod.MOUNTINFO)
            entry.update(
                mount_point=mount_point,
                filesystem=filesystem,
                ram=filesystem in storage_mod.VOLATILE_FILESYSTEMS,
                bytes=storage_mod.target_bytes(target, path),
            )
        targets.append(entry)
    return {"targets": targets}


def _runtime_frost_location(runtime_path):
    runtime_data, _error = diagnose_json_file(runtime_path) if runtime_path else (None, None)
    held = runtime_data.get(config_mod.diagnostics_section.SECTION) if isinstance(runtime_data, dict) else None
    return held.get("frost_recorder_location") if isinstance(held, dict) else None


def _diagnose_storage(checks, config_data, runtime_path):
    resolvers = _storage_resolvers(config_data, runtime_path)
    written = storage_mod.written_targets(config_data)
    paths = {target.key: resolvers[target.key]() for target in storage_mod.TARGETS if target.key in written}
    volatile = {target.key: filesystem for target, _path, filesystem in storage_mod.volatile_targets(paths)}
    for target in storage_mod.TARGETS:
        path = paths.get(target.key)
        if not path:
            continue
        if target.key in volatile:
            diagnose_add(
                checks,
                "data",
                "warning",
                "storage_volatile",
                f"{target.label} is written to RAM ({volatile[target.key]}): a reboot loses {target.loss}",
                hint=f"Set storage.{target.key} to a path on storage that survives a reboot (SD card, USB)",
                docs="docs/technical/storage.md",
                target=target.key,
                path=str(path),
                filesystem=volatile[target.key],
            )
            continue
        filesystem = storage_mod.mount_filesystem(path)
        diagnose_add(
            checks,
            "data",
            "ok",
            "storage_target",
            f"{target.label}: {path} ({filesystem or 'filesystem unknown'})",
            target=target.key,
            path=str(path),
            filesystem=filesystem,
        )
    for level, code, message, details in storage_mod.ram_findings(paths):
        diagnose_add(checks, "data", level, code, message, docs="docs/technical/storage.md", **details)


def diagnose_frost_placement(config_data, runtime_path):
    """Where the running EMS keeps the frost trace (ems.frost_recorder.placement).

    Its switch as the runtime state's diagnostics section holds it over the
    config's, its place as the config's storage section names it, in the
    shapes this release reads (an earlier build's runtime choice where it
    names none, ems.frost_recorder.chosen_location).
    """

    config_data, _rewritten = config_mod.rewrite_retired_config_shapes(config_data if isinstance(config_data, dict) else {})
    section = config_mod.diagnostics_section.SECTION
    settings = dict(config_data[section]) if isinstance(config_data.get(section), dict) else {}
    runtime_data, _error = diagnose_json_file(runtime_path)
    held = runtime_data.get(section) if isinstance(runtime_data, dict) else None
    if isinstance(held, dict):
        settings.update(held)
    own = storage_mod.configured(config_data, "frost_trace_dir")
    return frost_recorder.placement(
        {
            **config_mod.diagnostics_operating_values(settings),
            "frost_recorder_location": frost_recorder.chosen_location(
                storage_mod.setting(config_data, storage_mod.FROST_TRACE_LOCATION),
                held.get("frost_recorder_location") if isinstance(held, dict) else None,
            ),
        },
        runtime_path,
        storage_mod.resolved(own, BASE_DIR) if own else None,
    )


def diagnose_frost_trace_dir(config_data, runtime_path):
    """The directory the frost recorder writes to while it is on, else ``None``."""

    if not runtime_path:
        return None
    placed = diagnose_frost_placement(config_data, runtime_path)
    return str(placed.path.parent) if placed.enabled else None


def diagnose_live_snapshot(runtime_path, loop_interval=None, live_dir=None):
    """Read the control snapshot the running EMS writes to its live directory.

    ``live_dir`` defaults to ``live/`` beside the runtime state; a snapshot a
    release before the storage section wrote beside it is read while it is
    the only one (readable_live_file). Only a fresh snapshot lends its values
    to the report. A missing, unreadable or stale one leaves ``data`` empty,
    so a stopped EMS is never analysed as if it were regulating now.
    """

    path = None
    if runtime_path:
        current = resolve_control_status_path(runtime_path, live_dir)
        path = str(readable_live_file(current.parent, os.path.dirname(os.path.abspath(runtime_path)), CONTROL_STATUS_FILENAME))
    live = {
        "status": "missing",
        "path": path,
        "data": {},
        "written_at": None,
        "age_seconds": None,
        "threshold_seconds": round(diagnose_live_threshold_seconds(loop_interval), 1),
        "failed_cycles": None,
        "error": None,
    }
    if not path:
        return live
    payload, error = diagnose_json_file(path)
    if error == "missing":
        return live
    written = (
        diagnose_parse_timestamp(payload.get("written_at"))
        if isinstance(payload, dict)
        else None
    )
    if error or written is None or payload.get("schema_version") != CONTROL_STATUS_SCHEMA_VERSION:
        live.update(
            status="unreadable",
            error=error or f"not a control snapshot of schema version {CONTROL_STATUS_SCHEMA_VERSION}",
        )
        return live

    threshold = diagnose_live_threshold_seconds(
        diagnose_float(payload.get("loop_interval_s")) or loop_interval
    )
    age = (datetime.now(timezone.utc) - written).total_seconds()
    fresh = abs(age) <= threshold
    cycle = payload.get("cycle") if isinstance(payload.get("cycle"), dict) else {}
    live.update(
        status="fresh" if fresh else "stale",
        data=payload if fresh else {},
        written_at=payload["written_at"],
        age_seconds=round(age, 1),
        threshold_seconds=round(threshold, 1),
        failed_cycles=diagnose_int(cycle.get("failed_cycles")),
    )
    return live


def diagnose_live_block(live_data, name):
    block = live_data.get(name)
    return block if isinstance(block, dict) else {}


def diagnose_live_devices(live_data):
    return {
        str(name): device
        for name, device in diagnose_live_block(live_data, "devices").items()
        if isinstance(device, dict)
    }


def diagnose_live_snapshot_root_causes(live):
    status = live["status"]
    if status == "fresh":
        failed = live.get("failed_cycles") or 0
        if not failed:
            return []
        return [diagnose_quality_root_cause(
            "control_cycles_failing",
            "warning",
            "Control cycles are failing",
            f"The last {failed} control cycles raised an error. Each stops where it raised "
            "and runs the steps before that point again; a device it no longer reaches "
            "holds the limit it was last given. From the third failed cycle in a row the "
            "EMS returns each device it was charging, again once per resend window "
            "while the charge holds.",
            "Look for event=control_cycle_failed in the EMS log.",
        )]
    if status == "stale":
        return [diagnose_quality_root_cause(
            "live_control_snapshot_stale",
            "warning",
            "Live control snapshot is stale",
            f"The EMS last published a control cycle {live['age_seconds']} s ago, "
            f"more than {live['threshold_seconds']} s: it is stopped or its loop is stuck.",
            "Check that the EMS process or container is running, then read its log.",
        )]
    if status == "unreadable":
        return [diagnose_quality_root_cause(
            "live_control_snapshot_unreadable",
            "warning",
            "Live control snapshot unreadable",
            f"{live['path']} could not be read: {live['error']}.",
            "Look for event=control_status_write_failed in the EMS log and check the data directory.",
        )]
    return [diagnose_quality_root_cause(
        "live_control_snapshot_missing",
        "warning",
        "No live control snapshot",
        f"{live['path']} does not exist: the EMS is not running with this runtime-state, "
        "or has not finished a control cycle yet.",
        "Start the EMS and run diagnose again after one loop interval.",
    )]


def diagnose_control_snapshot(config_data, runtime_data, live_data, runtime_path, *, config_readable=True):
    devices = runtime_data.get("devices", {}) if isinstance(runtime_data.get("devices"), dict) else {}
    system_runtime = runtime_data.get("system", {}) if isinstance(runtime_data.get("system"), dict) else {}
    system_config = config_data.get("system", {}) if isinstance(config_data.get("system"), dict) else {}
    winter_runtime = runtime_data.get("winter", {}) if isinstance(runtime_data.get("winter"), dict) else {}
    winter_config = config_data.get("winter", {}) if isinstance(config_data.get("winter"), dict) else {}
    control = diagnose_live_block(live_data, "control")

    filtered_grid = diagnose_float(control.get("filtered_load_w"))
    tuned_system, _ac_charge_control = config_mod.control_tuning_sections(config_data, runtime_data)
    deadband_w = diagnose_float(
        diagnose_nested_get(
            {"system": tuned_system},
            [
                ("system", "output_control", "load_deadband_w"),
                ("system", "deadband"),
            ],
            default=10,
        )
    )
    if deadband_w is None:
        deadband_w = 10.0
    grid_target_w = diagnose_float(control.get("grid_target_w"))
    deadband_active = (
        abs(filtered_grid - (grid_target_w or 0.0)) <= deadband_w
        if filtered_grid is not None
        else None
    )
    flags = config_mod.config_control_flags(config_data if config_readable else None)
    placeholders = (
        config_mod.stored_config_placeholder_paths(config_data) if config_readable else []
    )

    return {
        "grid_power_w": diagnose_float(control.get("grid_power_w")),
        "filtered_grid_power_w": filtered_grid,
        "grid_target_w": grid_target_w,
        "target_output_w": diagnose_float(control.get("effective_target_total_w")),
        "final_output_w": diagnose_sum_devices(diagnose_live_devices(live_data), ("output_w",)),
        "deadband_active": deadband_active,
        "deadband_w": deadband_w,
        "control_enabled": diagnose_control_enabled(runtime_data, flags),
        "dry_run": flags["dry_run"],
        "template_placeholders": placeholders or [],
        "winter_mode": bool(winter_runtime.get("enabled", winter_config.get("enabled", False))),
        **diagnose_ac_charging_snapshot(config_data, runtime_data, devices),
        "system_limit_w": diagnose_float(system_runtime.get("max_total_power", system_config.get("max_total_power"))),
        "min_output_limit_w": diagnose_float(system_runtime.get("min_output_limit", system_config.get("min_output_limit"))),
        "loop_interval_s": diagnose_loop_interval(config_data, runtime_data),
        "runtime_state_path": runtime_path,
    }


def diagnose_ac_charging_snapshot(config_data, runtime_data, runtime_devices):
    """What AC charging is configured to do, for the tool an operator reaches for.

    The *live* direction is deliberately not here: the regulator never writes it
    to runtime-state, because a decision rebuilt every loop must not become
    indistinguishable from something a person chose. Everything else is
    readable, and without it `diagnose --control` said nothing at all about the
    one feature that can spend energy -- so "why is my system drawing from the
    grid?" was not answerable from the operator's own diagnostic tool.

    Runtime state wins over config, mirroring what the control loop resolves, or
    this would report a feature as on that an operator switched off an hour ago.
    The installation limit has no runtime value; the loop reads it from config.
    """

    section = runtime_data.get("ac_charge_control")
    section = section if isinstance(section, dict) else {}
    configured = config_data.get("ac_charge_control")
    configured = configured if isinstance(configured, dict) else {}

    if "enabled" in section:
        enabled = bool(section.get("enabled"))
    else:
        enabled = bool(
            configured.get(
                "enabled", config_mod.AC_CHARGE_CONTROL_DEFAULTS["enabled"]
            )
        )

    start = diagnose_float(section.get("charge_start_w", configured.get("charge_start_w")))
    system_limit = configured.get(
        "max_total_charge_power_w",
        config_mod.AC_CHARGE_CONTROL_DEFAULTS["max_total_charge_power_w"],
    )
    hysteresis = diagnose_float(
        section.get("charge_hysteresis_w", configured.get("charge_hysteresis_w"))
    )
    stop = None
    if start is not None and hysteresis is not None:
        stop = max(0.0, start - hysteresis)
    runtime_system = runtime_data.get("system") if isinstance(runtime_data.get("system"), dict) else {}
    configured_system = config_data.get("system") if isinstance(config_data.get("system"), dict) else {}
    charge_target = config_mod.grid_target_w(
        runtime_system.get("grid_target_charge_w", configured_system.get("grid_target_charge_w"))
    )
    raised = stop is not None and -charge_target > stop
    if raised:
        from ems.ac_charge_control import charge_thresholds_w

        start, stop = charge_thresholds_w(start, stop, charge_target)

    permitted = []
    refused = []
    for item in config_data.get("devices") or []:
        if not isinstance(item, dict) or not zendure_mqtt_entries.config_entry_enabled(item):
            continue
        name = item.get("name")
        if not name:
            continue
        runtime_device = runtime_devices.get(name)
        runtime_device = runtime_device if isinstance(runtime_device, dict) else {}
        if "ac_charge_enabled" in runtime_device:
            allowed = bool(runtime_device.get("ac_charge_enabled"))
        else:
            allowed = bool(item.get("ac_charge_enabled", True))
        if not allowed:
            continue
        refusal = diagnose_ac_charge_model_refusal(item)
        if refusal:
            refused.append({"device": name, "reason": refusal})
        else:
            permitted.append(name)

    return {
        "ac_charging_enabled": enabled,
        "ac_charge_start_w": start,
        "ac_charge_stop_w": stop,
        "ac_charge_grid_target_w": charge_target,
        "ac_charge_band_raised_by_grid_target": raised,
        "ac_charge_system_limit_w": diagnose_float(system_limit),
        "ac_charge_installation_limit_w": config_mod.installation_charge_limit_w(
            system_limit
        ),
        "ac_charge_permitted_devices": permitted,
        "ac_charge_refused_devices": refused,
    }


def diagnose_ac_charge_model_refusal(item):
    """Why a device's configured model refuses every charge, when config can tell.

    Config can tell for a pinned model and for an MQTT entry, whose pin is the
    only model it has. A local-API device without a pin is identified by its
    own report, which only the running EMS sees; what that report leaves out
    is logged as ``ac_charge_refused``.
    """

    from ems.mqtt_control.zendure_profiles import (
        OPERATION_CHARGE,
        hardware_profile_by_name,
    )

    mqtt = zendure_mqtt_entries.is_mqtt_telemetry_device_config(item)
    if mqtt and not zendure_mqtt_entries.is_control_zendure_mqtt_device_config(item):
        return "telemetry_only"
    pinned = (
        zendure_mqtt_entries.zendure_mqtt_hardware_profile(item)
        if mqtt
        else item.get("hardware_profile")
    )
    profile = hardware_profile_by_name(pinned) if pinned else None
    if profile is None:
        return "model_unidentified" if mqtt else None
    if not profile.supports_operation(OPERATION_CHARGE):
        return "model_cannot_charge"
    return None


SLOWER_THAN_LOOP_MIN_SAMPLES = 6
_DEAD_TIME_HINT = (
    "Each held reading delays the regulation by a cycle. Set "
    "system.output_control.write_dead_time_seconds no longer than the devices take to follow a "
    "write, or 0; a system.loop_interval longer than the dead time plus the time a cycle takes "
    "also leaves fewer readings unused. A device switching into or out of an AC charge holds "
    "readings by system.output_control.direction_change_dead_time_seconds until it is seen there."
)


def diagnose_live_grid_samples(live_data):
    samples = []
    for item in live_data.get("grid_samples") or []:
        if not isinstance(item, dict):
            continue
        value = diagnose_float(item.get("grid_power_w"))
        if value is None:
            continue
        samples.append({
            "grid_power_w": value,
            "grid_target_w": diagnose_float(item.get("grid_target_w")) or 0.0,
            "timestamp": item.get("measured_at"),
            "cycle_at": item.get("cycle_at"),
            "reading_repeated": item.get("reading_repeated") is True,
            "reading_in_dead_time": item.get("reading_in_dead_time") is True,
        })
    return samples


def diagnose_control_samples(runtime_path, live, sample_seconds, loop_interval=None, live_dir=None):
    """Grid samples for the meter and quality analysis.

    Without a window these are the recent cycles the running EMS keeps in its
    snapshot. With one, the snapshot is read about once a second and the
    cycles fetched inside the window are collected. A snapshot that is not
    fresh yields none.
    """

    if live["status"] != "fresh":
        return []
    if sample_seconds <= 0:
        return diagnose_live_grid_samples(live["data"])

    started = datetime.now(timezone.utc)
    collected = {}
    count = max(1, min(sample_seconds, 60))
    deadline = time.monotonic() + sample_seconds
    for index in range(count):
        current = diagnose_live_snapshot(runtime_path, loop_interval, live_dir)
        for sample in diagnose_live_grid_samples(current["data"]):
            cycle_at = diagnose_parse_timestamp(sample["cycle_at"])
            if cycle_at is not None and cycle_at >= started:
                collected[cycle_at] = sample
        if index + 1 >= count or time.monotonic() >= deadline:
            break
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
    return [collected[key] for key in sorted(collected)]


def diagnose_meter_quality(samples, live_data=None, loop_interval=None):
    values = [
        sample["grid_power_w"]
        for sample in samples
        if diagnose_float(sample.get("grid_power_w")) is not None
    ]
    threshold = diagnose_live_threshold_seconds(loop_interval)
    failures = diagnose_int(
        diagnose_live_block(live_data or {}, "grid_meter").get("consecutive_read_failures")
    ) or 0
    if not values:
        return {
            "samples": 0,
            "warnings": ["No grid meter samples available"],
            "stale": failures >= 2,
            "noisy": False,
            "sign_changes": 0,
            "stale_reason": "read_failures" if failures >= 2 else None,
            "read_failures": failures,
            "repeated_readings": 0,
            "slower_than_loop": False,
            "dead_time_readings": 0,
            "mostly_in_dead_time": False,
        }
    sign_changes = 0
    previous_sign = 0
    for value in _deviations_from_target(samples):
        sign = 1 if value > 0 else -1 if value < 0 else 0
        if previous_sign and sign and sign != previous_sign:
            sign_changes += 1
        if sign:
            previous_sign = sign
    stdev = statistics.pstdev(values) if len(values) > 1 else 0.0
    warnings = []
    noisy = sign_changes >= max(4, len(values) // 3) or stdev > 50
    parsed_timestamps = [
        diagnose_parse_timestamp(sample.get("timestamp"))
        for sample in samples
        if isinstance(sample.get("timestamp"), str)
    ]
    parsed_timestamps = [timestamp for timestamp in parsed_timestamps if timestamp]
    unique_timestamps = {timestamp.isoformat() for timestamp in parsed_timestamps}
    value_unchanged = len(values) >= 3 and len(set(values)) == 1
    timestamp_unchanged = len(parsed_timestamps) >= 2 and len(unique_timestamps) == 1
    latest_timestamp = max(parsed_timestamps) if parsed_timestamps else None
    timestamp_age = (datetime.now(timezone.utc) - latest_timestamp).total_seconds() if latest_timestamp else None
    stale_reason = None
    if failures >= 2:
        stale_reason = "read_failures"
    elif timestamp_age is not None and timestamp_age > threshold:
        stale_reason = "measurement_timestamp_old"
    elif value_unchanged and timestamp_unchanged:
        stale_reason = "unchanged_value_and_timestamp"
    stale = stale_reason is not None
    repeated = sum(1 for sample in samples if sample.get("reading_repeated") is True)
    slower_than_loop = len(values) >= SLOWER_THAN_LOOP_MIN_SAMPLES and repeated * 2 > len(values)
    in_dead_time = sum(1 for sample in samples if sample.get("reading_in_dead_time") is True)
    mostly_in_dead_time = len(values) >= SLOWER_THAN_LOOP_MIN_SAMPLES and in_dead_time * 2 > len(values)
    if noisy:
        warnings.append("Meter signal appears noisy")
    if stale:
        warnings.append("Meter values appear stale")
    return {
        "samples": len(values),
        "average_w": round(sum(values) / len(values), 2),
        "min_w": min(values),
        "max_w": max(values),
        "stddev_w": round(stdev, 2),
        "sign_changes": sign_changes,
        "stale": stale,
        "noisy": noisy,
        "warnings": warnings,
        "stale_reason": stale_reason,
        "timestamp_age_seconds": round(timestamp_age, 1) if timestamp_age is not None else None,
        "read_failures": failures,
        "repeated_readings": repeated,
        "slower_than_loop": slower_than_loop,
        "dead_time_readings": in_dead_time,
        "mostly_in_dead_time": mostly_in_dead_time,
    }


def diagnose_control_distribution(config_data, runtime_data, live_data):
    runtime_devices = runtime_data.get("devices", {}) if isinstance(runtime_data.get("devices"), dict) else {}
    live_devices = diagnose_live_devices(live_data)
    config_limits = {}
    for item in config_data.get("devices", []) if isinstance(config_data, dict) else []:
        if (
            isinstance(item, dict)
            and item.get("name")
            and zendure_mqtt_entries.config_entry_enabled(item)
            and not is_read_only_device_config(item)
        ):
            config_limits[str(item["name"])] = diagnose_float(item.get("max_power"))

    distribution = []
    for name in sorted(set(config_limits) | set(live_devices)):
        device = live_devices.get(name, {})
        runtime_device = runtime_devices.get(name) if isinstance(runtime_devices.get(name), dict) else {}
        target = diagnose_float(device.get("allocated_target_w"))
        runtime_limit = diagnose_float(runtime_device.get("max_power"))
        limiting_reason = device.get("limiting_reason")
        if runtime_limit is not None and target is not None and target >= runtime_limit:
            reason = "limited by runtime max power"
        elif limiting_reason:
            reason = f"limited by {limiting_reason}"
        else:
            reason = "configured allocation"
        distribution.append({
            "device": name,
            "target_w": target,
            "output_w": diagnose_float(device.get("output_w")),
            "runtime_max_power_w": runtime_limit,
            "configured_max_power_w": config_limits.get(name),
            "output_limit_w": diagnose_float(device.get("output_limit_w")),
            "online": device.get("online"),
            "reason": reason,
        })

    pv_priority_balancing = any(
        diagnose_float(item.get("pv_priority_factor")) not in (None, 1.0)
        for item in runtime_devices.values()
        if isinstance(item, dict)
    )
    return {
        "devices": distribution,
        "reason": "PV priority balancing active" if pv_priority_balancing else "configured allocation",
        "active_rules": ["pv_priority_balancing"] if pv_priority_balancing else [],
    }


def diagnose_soc_analysis(config_data, runtime_data, live_data):
    configured_min = {}
    for item in config_data.get("devices", []) if isinstance(config_data, dict) else []:
        if isinstance(item, dict) and item.get("name"):
            configured_min[str(item["name"])] = diagnose_float(item.get("min_soc"))

    entries = []
    soc_values = []
    warnings = []
    protected = []
    for name, device in diagnose_live_devices(live_data).items():
        if device.get("battery") == BATTERY_ABSENT:
            continue
        soc = diagnose_float(device.get("soc"))
        min_soc = diagnose_float(device.get("min_soc"))
        if min_soc is None:
            min_soc = configured_min.get(name) or 0
        at_min = soc is not None and min_soc > 0 and soc <= min_soc
        if soc is not None:
            soc_values.append(soc)
        if at_min:
            protected.append(name)
        entries.append({
            "device": name,
            "soc": soc,
            "min_soc": min_soc,
            "min_soc_reached": at_min,
        })
    imbalance = None
    if len(soc_values) >= 2:
        imbalance = max(soc_values) - min(soc_values)
        if imbalance > 20:
            warnings.append("SOC difference exceeds 20%")
    if protected:
        warnings.append("Minimum SOC protection active")
    winter_active = bool(diagnose_nested_get(runtime_data, [("winter", "enabled")], default=diagnose_nested_get(config_data, [("winter", "enabled")], default=False)))
    if winter_active:
        warnings.append("Winter reserve active")
    return {
        "devices": entries,
        "soc_imbalance_percent": imbalance,
        "min_soc_protected_devices": protected,
        "winter_reserve_active": winter_active,
        "warnings": warnings,
    }


def diagnose_control_staleness(live):
    """The live snapshot's freshness, in the ``runtime_state`` block's shape."""

    checked = live["status"] in ("fresh", "stale")
    staleness = {
        "stale": live["status"] == "stale",
        "age_seconds": live["age_seconds"],
        "stale_source": "live_control_timestamp" if checked else "unavailable",
        "checked": checked,
        "threshold_seconds": live["threshold_seconds"],
        "snapshot_status": live["status"],
        "snapshot_path": live["path"],
        "failed_cycles": live["failed_cycles"],
    }
    if checked:
        staleness["timestamp"] = live["written_at"]
    elif live["status"] == "unreadable":
        staleness["note"] = f"Live control snapshot unreadable: {live['error']}"
    else:
        staleness["note"] = "No live control snapshot: the EMS is not running or has not finished a control cycle."
    return staleness


def diagnose_load_filter_smooths(config_data, runtime_data=None):
    """Whether the load filter the EMS runs changes a reading: the runtime state's over the config's, the shipped defaults where both say nothing."""

    system, _ac_charge_control = config_mod.control_tuning_sections(config_data, runtime_data)
    return config_mod.load_filter_smooths(system["output_control"])


def diagnose_control_report(config_data, runtime_path, sample_seconds=0, *, config_readable=True):
    runtime_data, runtime_error = diagnose_control_load_runtime(runtime_path)
    loop_interval = diagnose_loop_interval(config_data, runtime_data)
    live_dir = diagnose_live_dir(config_data, runtime_path)
    live = diagnose_live_snapshot(runtime_path, loop_interval, live_dir)
    live_data = live["data"]
    snapshot = diagnose_control_snapshot(
        config_data, runtime_data, live_data, runtime_path, config_readable=config_readable
    )
    samples = diagnose_control_samples(runtime_path, live, sample_seconds, loop_interval, live_dir)
    meter_quality = diagnose_meter_quality(samples, live_data, loop_interval)
    distribution = diagnose_control_distribution(config_data, runtime_data, live_data)
    soc_analysis = diagnose_soc_analysis(config_data, runtime_data, live_data)

    control_path = []
    mode = diagnose_live_block(live_data, "cycle").get("mode")
    grid = snapshot.get("grid_power_w")
    filtered = snapshot.get("filtered_grid_power_w")
    target = snapshot.get("target_output_w")
    final = snapshot.get("final_output_w")
    if mode:
        control_path.append(f"Controller mode: {mode}")
    if grid is not None:
        control_path.append(f"Grid {'import' if grid > 0 else 'export' if grid < 0 else 'neutral'} detected ({diagnose_format_watts(grid)})")
    meter = {} if mode == "night_min_soc_idle" else diagnose_live_block(live_data, "grid_meter")
    if meter.get("reading_in_dead_time") is True:
        control_path.append(
            "Reading held: it came before the last write, or a device's change of direction, could show in it"
        )
    elif meter.get("reading_repeated") is True:
        control_path.append("Reading already regulated on by an earlier cycle")
    elif filtered is not None and grid is not None and abs(filtered - grid) >= 1:
        if diagnose_load_filter_smooths(config_data, runtime_data):
            control_path.append(f"Filter adjusted measurement to {diagnose_format_watts(filtered)}")
        else:
            control_path.append(
                f"Regulated on {diagnose_format_watts(filtered)}, the reading less the writes it cannot show yet"
            )
    if snapshot.get("deadband_active") is True:
        control_path.append(f"Deadband active within +/-{int(snapshot.get('deadband_w') or 0)} W")
    elif snapshot.get("deadband_active") is False:
        control_path.append("Deadband not active")
    if target is not None:
        control_path.append(f"Target output calculated as {diagnose_format_watts(target)}")
    if distribution["devices"]:
        limited = [item["device"] for item in distribution["devices"] if "limited" in item["reason"]]
        control_path.append("Device limits restrict output: " + ", ".join(limited) if limited else "Device limits do not restrict output")
    if final is not None:
        control_path.append(f"Final output remains {diagnose_format_watts(final)}")

    deadband = {
        "active": snapshot.get("deadband_active"),
        "threshold_w": snapshot.get("deadband_w"),
        "frequent_transitions": meter_quality.get("sign_changes", 0) >= max(4, meter_quality.get("samples", 0) // 3),
        "oscillation_around_zero": meter_quality.get("sign_changes", 0) >= 4 and abs(meter_quality.get("average_w", 0) or 0) <= (snapshot.get("deadband_w") or 10) * 2,
    }

    write_path = []
    if snapshot["template_placeholders"]:
        write_path.append("Safe mode: template placeholders in config.json")
    if not snapshot.get("control_enabled", True):
        write_path.append("Control disabled")
    if snapshot.get("dry_run"):
        write_path.append("Dry run enabled")
    for item in distribution["devices"]:
        if item.get("online") is False:
            write_path.append(f"Device offline: {item['device']}")
    if not write_path:
        write_path.append("No local write-path blocker detected")

    root_causes = []
    if snapshot["template_placeholders"]:
        root_causes.append({
            "code": "template_placeholders_safe_mode",
            "severity": "warning",
            "title": "Template placeholders keep EMS in safe mode",
            "message": "EMS writes nothing until these config.json fields have a real value: "
            + ", ".join(
                config_mod.placeholder_field_labels(config_data, snapshot["template_placeholders"])
            ),
            "suggested_next_check": "Replace them with the values of this installation, then restart EMS.",
        })
    root_causes.extend(diagnose_live_snapshot_root_causes(live))
    if runtime_error == "missing":
        root_causes.append("Runtime state is missing")
    if not snapshot.get("control_enabled", True):
        root_causes.append("Control disabled")
    if snapshot.get("dry_run"):
        root_causes.append("Dry run enabled")
    if meter_quality.get("noisy"):
        root_causes.append("Grid meter signal appears noisy")
    if meter_quality.get("stale"):
        root_causes.append("Grid meter values are stale")
    if snapshot.get("deadband_active"):
        root_causes.append("Deadband currently holds output")
    if soc_analysis["min_soc_protected_devices"]:
        root_causes.append("Minimum SOC protection active")
    if soc_analysis.get("soc_imbalance_percent") is not None and soc_analysis["soc_imbalance_percent"] > 20:
        root_causes.append("SOC imbalance exceeds 20%")
    if target is not None and snapshot.get("system_limit_w") is not None and target >= snapshot["system_limit_w"]:
        root_causes.append("System output limited by runtime max_power")
    root_causes = diagnose_dedupe_root_causes(root_causes)

    return {
        "snapshot": snapshot,
        "meter_quality": meter_quality,
        "deadband": deadband,
        "control_path": control_path,
        "device_distribution": distribution,
        "soc_analysis": soc_analysis,
        "write_path": write_path,
        "root_causes": root_causes,
        "runtime_state": {
            **diagnose_control_staleness(live),
            "load_error": runtime_error,
        },
    }


def diagnose_control_add_checks(checks, control):
    runtime_state = control["runtime_state"]
    if not control["snapshot"].get("control_enabled", True):
        diagnose_add(checks, "control", "warning", "control_disabled", "Control disabled")
    if control["snapshot"].get("dry_run"):
        diagnose_add(checks, "control", "warning", "dry_run_enabled", "Dry run enabled")
    if runtime_state.get("stale"):
        diagnose_add(checks, "control", "warning", "control_runtime_state_stale", "Live control timestamp older than expected", **runtime_state)
    elif runtime_state.get("snapshot_status") == "unreadable":
        diagnose_add(checks, "control", "warning", "control_live_snapshot_unreadable", runtime_state["note"], **runtime_state)
    elif not runtime_state.get("checked"):
        diagnose_add(checks, "control", "warning", "control_live_snapshot_missing", runtime_state["note"], **runtime_state)
    if control["deadband"].get("active"):
        diagnose_add(checks, "control", "ok", "deadband_active", "Deadband active")
    if control["deadband"].get("frequent_transitions"):
        diagnose_add(checks, "control", "warning", "deadband_frequent_transitions", "Frequent deadband transitions detected")
    if control["meter_quality"].get("noisy"):
        diagnose_add(checks, "control", "warning", "meter_signal_noisy", "Meter signal appears noisy")
    if control["meter_quality"].get("stale"):
        diagnose_add(checks, "control", "warning", "meter_signal_stale", "Meter values appear stale")
    if control["meter_quality"].get("slower_than_loop"):
        diagnose_add(
            checks,
            "control",
            "ok",
            "meter_slower_than_loop",
            "Most control cycles reuse the meter's last reading; each reading is regulated on once",
            repeated_readings=control["meter_quality"]["repeated_readings"],
            samples=control["meter_quality"]["samples"],
        )
    if control["meter_quality"].get("mostly_in_dead_time"):
        diagnose_add(
            checks,
            "control",
            "info",
            "meter_readings_in_dead_time",
            "The write dead time or direction changes hold most new readings; the EMS regulates on fewer of them",
            hint=_DEAD_TIME_HINT,
            dead_time_readings=control["meter_quality"]["dead_time_readings"],
            samples=control["meter_quality"]["samples"],
        )
    if control["soc_analysis"].get("soc_imbalance_percent") is not None and control["soc_analysis"]["soc_imbalance_percent"] > 20:
        diagnose_add(checks, "control", "warning", "soc_imbalance_high", "SOC difference exceeds 20%", imbalance_percent=control["soc_analysis"]["soc_imbalance_percent"])
    for device in control["soc_analysis"].get("min_soc_protected_devices", []):
        diagnose_add(checks, "control", "ok", "min_soc_protection_active", f"Device {device} protected by minimum SOC", device=device)
    for cause in control["root_causes"]:
        cause = diagnose_standard_root_cause(cause)
        diagnose_add(
            checks,
            "control",
            "error" if cause["severity"] == "error" else "warning" if cause["severity"] == "warning" else "ok",
            "control_root_cause",
            f"Likely Cause: {cause['title']}",
            cause=cause,
            root_cause_code=cause["code"],
            suggested_next_check=cause["suggested_next_check"],
        )


def diagnose_ac_charging_text(snapshot):
    """Render the AC charging block, saying plainly when it is off."""

    if not snapshot.get("ac_charging_enabled"):
        return ["AC Charging:          disabled", ""]

    devices = snapshot.get("ac_charge_permitted_devices") or []
    refused = ", ".join(
        f"{item.get('device')} ({item.get('reason')})"
        for item in snapshot.get("ac_charge_refused_devices") or []
    )
    band = "unknown"
    start = snapshot.get("ac_charge_start_w")
    stop = snapshot.get("ac_charge_stop_w")
    if start is not None and stop is not None:
        band = (
            f"enters above {diagnose_format_threshold_watts(start)} of surplus, "
            f"leaves below {diagnose_format_threshold_watts(stop)}"
        )
        if snapshot.get("ac_charge_band_raised_by_grid_target"):
            band += ", raised by the charge grid target"

    return [
        "AC Charging:          enabled",
        f"  Band:               {band}",
        f"  Installation limit: {diagnose_format_installation_limit(snapshot)}",
        f"  Permitted devices:  {', '.join(devices) if devices else 'none'}",
        f"  Refused devices:    {refused or 'none'}",
        "  Refused at runtime: see event=ac_charge_refused for what a device does not report",
        "  Direction now:      see event=ac_charge_direction; not in runtime state",
        "",
    ]


def diagnose_live_snapshot_text(runtime_state):
    status = runtime_state.get("snapshot_status")
    if status == "fresh":
        return f"fresh, written {runtime_state.get('age_seconds')} s ago"
    if status == "stale":
        return (
            f"STALE, written {runtime_state.get('age_seconds')} s ago "
            f"(expected within {runtime_state.get('threshold_seconds')} s)"
        )
    if status == "unreadable":
        return f"UNREADABLE: {runtime_state.get('snapshot_path')}"
    return f"MISSING: {runtime_state.get('snapshot_path')} (is the EMS running?)"


def diagnose_control_text(control):
    snapshot = control["snapshot"]
    lines = [
        "Control Snapshot",
        "",
        f"Live Snapshot:        {diagnose_live_snapshot_text(control.get('runtime_state', {}))}",
        f"Grid Power:           {diagnose_format_watts(snapshot.get('grid_power_w'))}",
        f"Grid Target:          {diagnose_format_watts(snapshot.get('grid_target_w'))}",
        f"Regulated On:         {diagnose_format_watts(snapshot.get('filtered_grid_power_w'))}",
        f"Target Output:        {diagnose_format_watts(snapshot.get('target_output_w'))}",
        f"Final Output:         {diagnose_format_watts(snapshot.get('final_output_w'))}",
        "",
        f"Deadband:             {'active' if snapshot.get('deadband_active') else 'inactive' if snapshot.get('deadband_active') is False else 'unknown'}",
        f"Winter Mode:          {'enabled' if snapshot.get('winter_mode') else 'disabled'}",
        f"Control:              {'enabled' if snapshot.get('control_enabled') else 'disabled'}",
        f"Dry Run:              {'enabled' if snapshot.get('dry_run') else 'disabled'}",
        "",
        *diagnose_ac_charging_text(snapshot),
        "Decision Explanation",
        "",
    ]
    for index, item in enumerate(control["control_path"], start=1):
        lines.append(f"{index}. {item}")

    quality = control["meter_quality"]
    if quality.get("samples", 0):
        lines.extend([
            "",
            "Grid Meter Quality",
            "",
            f"Samples: {quality.get('samples')}",
            f"Average: {diagnose_format_watts(quality.get('average_w'))}",
            f"Min: {diagnose_format_watts(quality.get('min_w'))}",
            f"Max: {diagnose_format_watts(quality.get('max_w'))}",
            f"Sign Changes: {quality.get('sign_changes', 0)}",
        ])
        for warning in quality.get("warnings", []):
            lines.append(f"WARNING: {warning}")

    if control["device_distribution"].get("devices"):
        lines.extend(["", "Distribution", ""])
        for item in control["device_distribution"]["devices"]:
            lines.append(f"{item['device']}: {diagnose_format_watts(item.get('target_w'))} ({item['reason']})")
        lines.append("")
        lines.append("Reason:")
        lines.append(control["device_distribution"].get("reason", "configured allocation"))

    if control["soc_analysis"].get("warnings"):
        lines.extend(["", "SOC Diagnostics", ""])
        for warning in control["soc_analysis"]["warnings"]:
            lines.append(f"WARNING: {warning}")

    if control["write_path"]:
        lines.extend(["", "Write Path", ""])
        for item in control["write_path"]:
            lines.append(item)

    if control["root_causes"]:
        lines.extend(["", "Likely Causes", ""])
        for cause in control["root_causes"]:
            if isinstance(cause, dict):
                lines.append(f"- {cause['title']}: {cause['message']}")
                lines.append(f"  Next check: {cause['suggested_next_check']}")
            else:
                lines.append(f"- {cause}")

    return "\n".join(lines) + "\n"


def diagnose_battery_full_charge_assist_text(report):
    assist = report.get("battery_full_charge_assist") or {}
    lines = [
        "Battery full-charge assist:",
        f"  enabled: {str(bool(assist.get('enabled'))).lower()}",
        f"  interval: {assist.get('interval_days')} days",
        f"  assist window: {assist.get('assist_window_days')} days",
        f"  assist start SOC: {assist.get('assist_start_soc')} %",
        f"  force time: {assist.get('force_time') or 'invalid'}",
        f"  AC charge mode: {'enabled' if assist.get('enable_ac_charge_mode') else 'disabled'}",
        f"  AC charge power: {assist.get('ac_charge_power')} W",
        f"  state database: {assist.get('state_database_path')}",
        "",
        "Devices:",
    ]
    if assist.get("state_database_error") == "missing":
        lines.append("  state database: not initialized yet")
    elif assist.get("state_database_error"):
        lines.append(f"  state database error: {assist.get('state_database_error')}")

    for item in assist.get("devices", []):
        lines.extend([
            f"  {item['device']}:",
            f"    battery: {'yes' if item.get('battery') else 'no'}",
            f"    packNum: {item.get('packNum') if item.get('packNum') is not None else 'unknown'}",
            f"    last full charge: {item.get('last_full_charge') or 'unknown'}",
            f"    next due: {item.get('next_due') or 'unknown'}",
            f"    firmware socLimit: {item.get('firmware_socLimit') if item.get('firmware_socLimit') is not None else 'unknown'}",
            f"    socStatus: {item.get('socStatus') if item.get('socStatus') is not None else 'unknown'}",
            f"    batCalTime: {item.get('batCalTime') if item.get('batCalTime') is not None else 'unknown'}",
            f"    acMode: {item.get('acMode') if item.get('acMode') is not None else 'unknown'}",
            f"    acStatus: {item.get('acStatus') if item.get('acStatus') is not None else 'unknown'}",
            f"    assist active: {'yes' if item.get('assist_active') else 'no'}",
            f"    restore pending: {'yes' if item.get('restore_pending') else 'no'}",
            f"    ac mode restore pending: {'yes' if item.get('ac_mode_restore_pending') else 'no'}",
            f"    status: {item.get('status')}",
        ])

    return "\n".join(lines)


def diagnose_quality_root_cause(code, severity, title, message, suggested_next_check):
    severity = str(severity).lower()
    if severity not in ROOT_CAUSE_SEVERITIES:
        severity = "warning"
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "message": message,
        "suggested_next_check": suggested_next_check,
    }


def _deviations_from_target(samples):
    """Each sample's meter reading less the grid target in effect when it was taken."""

    return [
        diagnose_float(sample.get("grid_power_w")) - (diagnose_float(sample.get("grid_target_w")) or 0.0)
        for sample in samples
        if diagnose_float(sample.get("grid_power_w")) is not None
    ]


def diagnose_export_import_quality(samples):
    """How the meter kept to its aim, judged from the grid target in effect.

    The import and export fields describe the meter readings as they are.
    The fields named for the target measure each reading less the grid target
    in effect when it was taken, and the status and its warnings are judged on
    those: a held export target is no export peak, and an import target the
    regulation misses by going to 0 W is. At a grid target of 0 both are the
    same.
    """

    values = [
        diagnose_float(sample.get("grid_power_w"))
        for sample in samples
        if diagnose_float(sample.get("grid_power_w")) is not None
    ]
    deviations = _deviations_from_target(samples)
    targeted = any(diagnose_float(sample.get("grid_target_w")) for sample in samples)
    if not values:
        return {
            "status": "warning",
            "samples": 0,
            "message": "No grid power samples available",
        }

    sample_count = len(values)
    if targeted:
        peak_text, duration_text, average_text = (
            "Readings below the grid target by up to {} W detected.",
            "Time below the grid target is {}%.",
            "Average shortfall below the grid target is {} W.",
        )
    else:
        peak_text, duration_text, average_text = (
            "Export peaks up to {} W detected.",
            "Export duration is {}%.",
            "Average export is {} W.",
        )

    def share(items):
        return round((len(items) / sample_count) * 100, 2)

    imports = [value for value in values if value > NEAR_ZERO_BAND_W]
    exports = [value for value in values if value < -NEAR_ZERO_BAND_W]
    near_zero = [value for value in values if abs(value) <= NEAR_ZERO_BAND_W]
    above = [value for value in deviations if value > NEAR_ZERO_BAND_W]
    below = [value for value in deviations if value < -NEAR_ZERO_BAND_W]
    near = [value for value in deviations if abs(value) <= NEAR_ZERO_BAND_W]
    max_below = min(deviations)
    average_below = sum(below) / len(below) if below else 0
    below_duration = share(below)
    status = "ok"
    warnings = []
    if max_below <= -EXPORT_PEAK_ERROR_W:
        status = "error"
        warnings.append(peak_text.format(round(max_below)))
    elif max_below <= -EXPORT_PEAK_WARNING_W:
        status = "warning"
        warnings.append(peak_text.format(round(max_below)))
    if below_duration > EXPORT_DURATION_WARNING_PERCENT:
        status = "warning" if status == "ok" else status
        warnings.append(duration_text.format(below_duration))
    if abs(average_below) > EXPORT_AVERAGE_WARNING_W:
        status = "warning" if status == "ok" else status
        warnings.append(average_text.format(round(average_below)))

    return {
        "status": status,
        "samples": sample_count,
        "average_grid_power_w": round(sum(values) / sample_count, 2),
        "min_grid_power_w": min(values),
        "max_grid_power_w": max(values),
        "average_import_w": round(sum(imports) / len(imports), 2) if imports else 0,
        "average_export_w": round(sum(exports) / len(exports), 2) if exports else 0,
        "max_import_peak_w": max(values),
        "max_export_peak_w": min(values),
        "export_duration_percent": share(exports),
        "import_duration_percent": share(imports),
        "near_zero_duration_percent": share(near_zero),
        "measured_from_grid_target": targeted,
        "average_deviation_w": round(sum(deviations) / sample_count, 2),
        "max_above_target_w": max(deviations),
        "max_below_target_w": max_below,
        "average_below_target_w": round(average_below, 2),
        "below_target_duration_percent": below_duration,
        "above_target_duration_percent": share(above),
        "near_target_duration_percent": share(near),
        "warnings": warnings,
    }


def diagnose_quality_score(export_import):
    if not export_import.get("samples"):
        return {
            "score": None,
            "classification": "unknown",
            "average_absolute_deviation_w": None,
            "near_zero_percent": 0,
            "export_penalty": "unknown",
            "import_penalty": "unknown",
        }

    # Diagnostic score, not a certified measurement:
    # start at 100 and subtract bounded penalties for average grid deviation,
    # export duration, export peak severity, and import peaks. This keeps the
    # score intentionally coarse while making the dominant problem visible.
    avg_abs = abs(export_import["average_deviation_w"])
    near_zero = export_import["near_target_duration_percent"]
    export_peak = abs(min(0, export_import["max_below_target_w"]))
    import_peak = max(0, export_import["max_above_target_w"])
    export_duration = export_import["below_target_duration_percent"]
    deviation_penalty = min(35, avg_abs / 2)
    duration_penalty = min(25, export_duration * 0.4)
    export_peak_penalty = min(25, max(0, export_peak - NEAR_ZERO_BAND_W) / 8)
    import_peak_penalty = min(15, max(0, import_peak - 300) / 30)
    score = int(round(max(
        0,
        100 - deviation_penalty - duration_penalty - export_peak_penalty - import_peak_penalty,
    )))
    if score >= 95:
        classification = "excellent"
    elif score >= 85:
        classification = "good"
    elif score >= 70:
        classification = "acceptable"
    elif score >= 50:
        classification = "poor"
    else:
        classification = "critical"

    def penalty_label(value):
        if value < 5:
            return "low"
        if value < 15:
            return "medium"
        return "high"

    return {
        "score": score,
        "classification": classification,
        "average_absolute_deviation_w": round(avg_abs, 2),
        "near_zero_percent": near_zero,
        "export_penalty": penalty_label(duration_penalty + export_peak_penalty),
        "import_penalty": penalty_label(import_peak_penalty),
    }


def diagnose_quality_pv(config_data, runtime_data, live_data):
    live_devices = diagnose_live_devices(live_data)
    pv_total = diagnose_sum_devices(live_devices, ("pv_input_w",))
    if pv_total is None:
        return {
            "status": "info",
            "available": False,
            "message": "PV diagnostics skipped because required PV telemetry is not available.",
            "root_causes": [
                diagnose_quality_root_cause(
                    "missing_pv_telemetry",
                    "info",
                    "Missing PV telemetry",
                    "PV diagnostics skipped because required PV telemetry is not available.",
                    "Check that the EMS is running and that its devices report PV power.",
                )
            ],
        }

    home_output = diagnose_sum_devices(live_devices, ("output_w",))
    battery_charge = diagnose_sum_devices(live_devices, ("battery_charge_w",))
    system_limit = diagnose_number_from(runtime_data, [("system", "max_total_power")])
    if system_limit is None:
        system_limit = diagnose_nested_get(config_data, [("system", "max_total_power")])
        system_limit = diagnose_float(system_limit)
    max_device_limit = 0
    for item in config_data.get("devices", []) if isinstance(config_data, dict) else []:
        if (
            isinstance(item, dict)
            and zendure_mqtt_entries.config_entry_enabled(item)
            and not is_read_only_device_config(item)
        ):
            max_device_limit += diagnose_float(item.get("max_power")) or 0

    root_causes = []
    notes = []
    status = "ok"
    output = home_output or 0
    charge = battery_charge or 0
    if pv_total > 100 and output < min(pv_total * 0.3, 100) and charge < min(pv_total * 0.3, 100):
        status = "warning"
        notes.append("PV input is available, but home output and battery charge remain low.")
        root_causes.append(diagnose_quality_root_cause(
            "pv_available_but_not_used",
            "warning",
            "PV available but not used",
            "PV input is available, but home output and battery charge remain low.",
            "Check device output limits, SOC protection, device online state, and telemetry freshness.",
        ))
    if system_limit and output >= system_limit * 0.95 and pv_total > system_limit:
        notes.append("Output is limited by system max power.")
        root_causes.append(diagnose_quality_root_cause(
            "pv_limited_by_system_limit",
            "info",
            "PV limited by system limit",
            "PV input exceeds the configured system output limit.",
            "Check system.max_total_power and legal AC output limits.",
        ))
    if max_device_limit and output >= max_device_limit * 0.95 and pv_total > max_device_limit:
        notes.append("Output is limited by device max power.")
        root_causes.append(diagnose_quality_root_cause(
            "pv_limited_by_device_limit",
            "info",
            "PV limited by device limit",
            "PV input exceeds the sum of configured device max_power limits.",
            "Check per-device max_power and runtime max_power overrides.",
        ))
    if not notes:
        notes.append("PV usage looks plausible.")

    return {
        "status": status,
        "available": True,
        "pv_available_w": pv_total,
        "home_output_w": home_output,
        "battery_charge_w": battery_charge,
        "system_limit_w": system_limit,
        "device_limit_total_w": max_device_limit,
        "messages": notes,
        "root_causes": root_causes,
    }


def diagnose_quality_soc(config_data, runtime_data, live_data):
    runtime_devices = runtime_data.get("devices", {}) if isinstance(runtime_data.get("devices"), dict) else {}
    devices = {
        name: device
        for name, device in diagnose_live_devices(live_data).items()
        if diagnose_float(device.get("soc")) is not None
        and device.get("battery") != BATTERY_ABSENT
    }
    if not devices:
        return {
            "status": "info",
            "message": "SOC balancing skipped because SOC telemetry is not available.",
            "devices": [],
            "root_causes": [],
        }
    soc_values = [diagnose_float(device.get("soc")) for device in devices.values()]
    average_soc = sum(soc_values) / len(soc_values)
    highest = max(soc_values)
    lowest = min(soc_values)
    spread = highest - lowest
    root_causes = []
    status = "ok"
    if spread >= SOC_SPREAD_ERROR_PERCENT:
        status = "error"
        root_causes.append(diagnose_quality_root_cause(
            "soc_imbalance_detected",
            "error",
            "SOC imbalance detected",
            f"Battery SOC spread is {round(spread, 1)} %, above the error threshold.",
            "Check device runtime limits and SOC balancing configuration.",
        ))
    elif spread >= SOC_SPREAD_WARNING_PERCENT:
        status = "warning"
        root_causes.append(diagnose_quality_root_cause(
            "soc_imbalance_detected",
            "warning",
            "SOC imbalance detected",
            f"Battery SOC spread is {round(spread, 1)} %, above the warning threshold.",
            "Check device runtime limits and SOC balancing configuration.",
        ))

    rows = []
    for name, device in devices.items():
        soc = diagnose_float(device.get("soc"))
        runtime_device = runtime_devices.get(name) if isinstance(runtime_devices.get(name), dict) else {}
        runtime_max_power = diagnose_float(runtime_device.get("max_power"))
        min_soc = diagnose_float(device.get("min_soc")) or 0
        protected = min_soc > 0 and soc <= min_soc + LOW_SOC_PROTECTION_MARGIN_PERCENT
        rows.append({
            "device": name,
            "soc": soc,
            "output_w": diagnose_float(device.get("output_w")) or 0,
            "charge_w": diagnose_float(device.get("battery_charge_w")) or 0,
            "max_output_limit_w": (
                runtime_max_power
                if runtime_max_power is not None
                else diagnose_float(device.get("output_limit_w"))
            ),
            "min_soc": min_soc,
            "difference_to_average_soc": round(soc - average_soc, 2),
            "min_soc_protected": protected,
            "runtime_max_power_w": runtime_max_power,
        })
        if protected:
            root_causes.append(diagnose_quality_root_cause(
                "min_soc_protected_device",
                "info",
                "Device protected by minimum SOC",
                f"Device {name} is close to its configured minimum SOC.",
                "Check whether minimum SOC settings intentionally protect this battery.",
            ))

    if len(rows) >= 2:
        lowest_row = min(rows, key=lambda row: row["soc"])
        highest_row = max(rows, key=lambda row: row["soc"])
        if (
            spread >= SOC_SPREAD_WARNING_PERCENT
            and lowest_row["output_w"] > highest_row["output_w"] + 50
        ):
            status = "warning" if status == "ok" else status
            root_causes.append(diagnose_quality_root_cause(
                "lower_soc_device_overused",
                "warning",
                "Lower SOC device overused",
                "A lower-SOC device is contributing more output than a higher-SOC device.",
                "Check runtime device limits, online state, and SOC balancing rules.",
            ))

    return {
        "status": status,
        "average_soc": round(average_soc, 2),
        "highest_soc": highest,
        "lowest_soc": lowest,
        "soc_spread": round(spread, 2),
        "devices": rows,
        "root_causes": root_causes,
    }


def diagnose_control_quality_report(config_data, runtime_path, sample_seconds=0):
    runtime_data, _ = diagnose_control_load_runtime(runtime_path)
    loop_interval = diagnose_loop_interval(config_data, runtime_data)
    live_dir = diagnose_live_dir(config_data, runtime_path)
    live = diagnose_live_snapshot(runtime_path, loop_interval, live_dir)
    samples = diagnose_control_samples(runtime_path, live, sample_seconds, loop_interval, live_dir)
    export_import = diagnose_export_import_quality(samples)
    quality_score = diagnose_quality_score(export_import)
    pv = diagnose_quality_pv(config_data, runtime_data, live["data"])
    soc = diagnose_quality_soc(config_data, runtime_data, live["data"])
    root_causes = diagnose_live_snapshot_root_causes(live)
    if export_import.get("samples") and export_import.get("status") in ("warning", "error"):
        root_causes.append(diagnose_quality_root_cause(
            "export_peaks_detected",
            export_import["status"],
            "Export peaks detected",
            "The grid meter went below the grid target during the sample window."
            if export_import.get("measured_from_grid_target")
            else "Grid export peaks were detected during the sample window.",
            "Check grid meter freshness and current output/device limits.",
        ))
    if quality_score.get("classification") in ("poor", "critical"):
        root_causes.append(diagnose_quality_root_cause(
            "zero_export_quality_poor",
            "warning" if quality_score["classification"] == "poor" else "error",
            "Zero-export quality poor",
            f"Regulation quality is classified as {quality_score['classification']}.",
            "Review export/import metrics and meter quality before changing settings.",
        ))
    root_causes.extend(pv.get("root_causes", []))
    root_causes.extend(soc.get("root_causes", []))
    deduped = []
    seen = set()
    for cause in root_causes:
        key = (cause["code"], cause["severity"], cause["message"])
        if key not in seen:
            seen.add(key)
            deduped.append(cause)
    status_order = {"ok": 0, "info": 0, "warning": 1, "error": 2}
    status = "ok"
    for item in (export_import, pv, soc):
        if status_order.get(item.get("status"), 0) > status_order[status]:
            status = "error" if item.get("status") == "error" else "warning"
    for cause in deduped:
        if cause["severity"] == "error":
            status = "error"
        elif cause["severity"] == "warning" and status == "ok":
            status = "warning"
    return {
        "status": status,
        "sample_seconds": int(sample_seconds or 0),
        "export_import": export_import,
        "quality_score": quality_score,
        "pv_diagnostics": pv,
        "soc_balancing": soc,
        "root_causes": deduped,
    }


def diagnose_control_quality_add_checks(checks, report):
    for cause in report.get("root_causes", []):
        diagnose_add(
            checks,
            "control_quality",
            "error" if cause["severity"] == "error" else "warning" if cause["severity"] == "warning" else "ok",
            "control_quality_root_cause",
            f"{cause['title']}: {cause['message']}",
            root_cause_code=cause["code"],
            suggested_next_check=cause["suggested_next_check"],
        )


def diagnose_control_quality_text(report):
    export_import = report["export_import"]
    score = report["quality_score"]
    lines = ["Export / Import Quality", ""]
    if export_import.get("samples"):
        lines.extend([
            f"Samples:              {export_import['samples']}",
            f"Average Grid Power:   {diagnose_format_watts(export_import['average_grid_power_w'])}",
            f"Max Import:           {diagnose_format_watts(export_import['max_import_peak_w'])}",
            f"Max Export:           {diagnose_format_watts(export_import['max_export_peak_w'])}",
            f"Export Duration:      {round(export_import['export_duration_percent'])} %",
            f"Near Zero:            {round(export_import['near_zero_duration_percent'])} %",
        ])
        if export_import.get("measured_from_grid_target"):
            lines.extend([
                f"Max Above Target:     {round(export_import['max_above_target_w'])} W",
                f"Max Below Target:     {round(export_import['max_below_target_w'])} W",
                f"Below Target:         {round(export_import['below_target_duration_percent'])} %",
                f"Near Target:          {round(export_import['near_target_duration_percent'])} %",
            ])
        lines.extend([
            "",
            f"Result: {export_import['status'].upper()}",
        ])
        for warning in export_import.get("warnings", []):
            lines.append(f"WARNING: {warning}")
    else:
        lines.append("INFO: No grid power samples available.")

    lines.extend(["", "Regulation Quality", ""])
    if score.get("score") is None:
        lines.append("Quality Score:        unknown")
    else:
        lines.extend([
            "Target:               the grid target in effect" if export_import.get("measured_from_grid_target") else "Target:               0 W grid exchange",
            f"Average Deviation:    {diagnose_format_watts(score['average_absolute_deviation_w'])}",
            f"{'Near-Target Share:' if export_import.get('measured_from_grid_target') else 'Near-Zero Share:':<22}{round(score['near_zero_percent'])} %",
            f"Export Penalty:       {score['export_penalty']}",
            f"Quality Score:        {score['score']} / 100",
            f"Classification:       {score['classification']}",
        ])

    pv = report["pv_diagnostics"]
    lines.extend(["", "PV Diagnostics", ""])
    if not pv.get("available"):
        lines.append("INFO: PV diagnostics skipped because required PV telemetry is not available.")
    else:
        lines.extend([
            f"PV Available:         {diagnose_format_watts(pv.get('pv_available_w'))}",
            f"Home Output:          {diagnose_format_watts(pv.get('home_output_w'))}",
            f"Battery Charge:       {diagnose_format_watts(pv.get('battery_charge_w'))}",
            f"System Limit:         {diagnose_format_watts(pv.get('system_limit_w'))}",
            "",
            "Result:",
        ])
        lines.extend(pv.get("messages", []))

    soc = report["soc_balancing"]
    lines.extend(["", "SOC Balancing", ""])
    if not soc.get("devices"):
        lines.append("INFO: SOC balancing skipped because SOC telemetry is not available.")
    else:
        lines.extend([
            f"Average SOC:          {round(soc['average_soc'])} %",
            f"SOC Spread:           {round(soc['soc_spread'])} %",
            "",
        ])
        for row in soc["devices"]:
            lines.append(
                f"{row['device']}:                  {round(row['soc'])} %, output {round(row['output_w'])} W"
            )
        lines.append("")
        lines.append("Result:")
        lines.append("SOC balancing looks healthy." if soc["status"] == "ok" else f"SOC balancing status: {soc['status']}.")

    if report.get("root_causes"):
        lines.extend(["", "Likely Causes", ""])
        for cause in report["root_causes"]:
            lines.append(f"- {cause['title']}: {cause['message']}")
    return "\n".join(lines) + "\n"


def diagnose_frost_trace(config_data, runtime_path):
    """The frost recorder's trace where the diagnostics settings place it, oldest first, one redacted JSON line per entry.

    Read whether the recorder is on or off, so a trace it kept before it was
    switched off still comes along; while it writes to RAM, merged with the one
    it keeps on disk (ems.frost_recorder.Placement.traces). A line that is no entry, such as one a
    crash cut short, is left out (ems.frost_recorder.entries); so is a trace
    that is no regular file, and one in a RAM directory another user holds.
    """

    if not runtime_path:
        return ""
    found = []
    for current in diagnose_frost_placement(config_data, runtime_path).traces():
        if not frost_recorder.readable(current):
            continue
        for path in (frost_recorder.older_path(current), current):
            try:
                found += frost_recorder.entries(path)
            except OSError:
                continue
    entries = sorted((json.loads(line) for line in dict.fromkeys(found)), key=lambda entry: entry["at"])
    lines = [json.dumps(diagnose_redact_value(entry), sort_keys=True, separators=(",", ":")) for entry in entries]
    return "".join(f"{line}\n" for line in lines)


def diagnose_write_support_bundle(report, args, config_data, runtime_path):
    output_path = diagnose_support_bundle_path(args.output)
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    runtime_data = None
    if runtime_path and os.path.exists(runtime_path):
        runtime_data, _ = diagnose_json_file(runtime_path)

    external_report = sanitize_external_mqtt_status(
        report, sensitive_context=config_data
    )
    control_report = external_report.get("control") or {}
    control_quality_report = external_report.get("control_quality") or {}
    build = report.get("build") or {}
    metadata = {
        "bundle_version": SUPPORT_BUNDLE_VERSION,
        "generated_at": report.get("generated_at"),
        "ems_version": report.get("ems_version"),
        "build_label": build.get("build_label"),
        "schema_version": report.get("schema_version", DIAGNOSE_SCHEMA_VERSION),
    }

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(
            "diagnosis.txt", diagnose_redact_text(diagnose_text(external_report))
        )
        bundle.writestr(
            "diagnosis.json",
            diagnose_redact_json_text(external_report),
        )
        bundle.writestr(
            "control-diagnostics.json",
            diagnose_redact_json_text(control_report),
        )
        bundle.writestr(
            "control-diagnostics.txt",
            diagnose_redact_text(
                diagnose_control_text(control_report)
                if control_report
                else "Control diagnostics not enabled.\n"
            ),
        )
        bundle.writestr(
            "control-quality.json",
            diagnose_redact_json_text(control_quality_report),
        )
        bundle.writestr(
            "control-quality.txt",
            diagnose_redact_text(
                diagnose_control_quality_text(control_quality_report)
                if control_quality_report
                else "Control quality diagnostics not enabled.\n"
            ),
        )
        bundle.writestr(
            "redacted-config.json",
            json.dumps(
                diagnose_redact_value(
                    sanitize_external_mqtt_status(
                        config_data if isinstance(config_data, dict) else {}
                    )
                ),
                indent=2,
                sort_keys=True,
            ),
        )
        bundle.writestr(
            "runtime-state.json",
            json.dumps(
                diagnose_redact_value(
                    sanitize_external_mqtt_status(
                        runtime_data if isinstance(runtime_data, dict) else {},
                        sensitive_context=config_data,
                    )
                ),
                indent=2,
                sort_keys=True,
            ),
        )
        bundle.writestr("frost-trace.jsonl", diagnose_frost_trace(config_data, runtime_path))
        bundle.writestr(
            "bundle-metadata.json",
            json.dumps(metadata, indent=2, sort_keys=True),
        )
    return output_path


def diagnose_runtime_paths(checks, args):
    # Lazy import: ems.backup imports this module, so importing it at module top
    # would create a cycle.
    from ems import backup as backup_mod

    in_container = backup_mod.running_in_container()
    backup_default = backup_mod.default_backup_dir()
    config_path = args.config
    data_dir = (
        os.path.dirname(backup_default) or "/app/data"
        if in_container
        else os.path.join(BASE_DIR, "data")
    )

    diagnose_add(
        checks, "runtime_paths", "ok", "container_mode",
        f"container mode: {'yes' if in_container else 'no'}",
        container_mode=in_container,
    )
    if in_container:
        source = backup_mod.container_detection_source()
        if source:
            diagnose_add(
                checks, "runtime_paths", "ok", "container_detection",
                f"container detection: {source}", source=source,
            )
    diagnose_add(
        checks, "runtime_paths", "ok", "config_path",
        f"config: {config_path}", path=config_path,
    )
    diagnose_add(
        checks, "runtime_paths", "ok", "data_path",
        f"data: {data_dir}", path=data_dir,
    )
    diagnose_add(
        checks, "runtime_paths", "ok", "backup_default",
        f"backup default: {backup_default}", path=backup_default,
    )

    if in_container:
        host_backup_path = "data/backups"
        diagnose_add(
            checks, "runtime_paths", "ok", "backup_host_path",
            f"backup host path: {host_backup_path}", path=host_backup_path,
        )
        persistent = diagnose_path_within(backup_default, "/app/data")
        diagnose_add(
            checks, "runtime_paths", "ok", "backup_persistent",
            f"backup persistent: {'yes' if persistent else 'no'}",
            persistent=persistent,
        )
        if not persistent:
            diagnose_add(
                checks, "runtime_paths", "warning",
                "container_backup_not_persistent",
                "container backup default is not under /app/data; "
                "backups may not survive container recreation.",
                path=backup_default,
            )


def diagnose_config_missing_message(config_path):
    """What diagnose says of a missing ``config/config.json``: where a root ``config.json`` waits for the next EMS start."""

    message = f"config.json missing: {config_path}"
    config_dir = os.path.dirname(str(config_path))
    if os.path.basename(config_dir) == "config":
        waiting = root_config_waiting(os.path.dirname(config_dir))
        if waiting is not None:
            message += f"; a config.json is still at the install root ({waiting}), the next EMS start moves it there"
    return message


def diagnose_collect(args):
    checks = []
    mode, mode_sources = diagnose_container_mode()

    uid = os.getuid() if hasattr(os, "getuid") else None
    gid = os.getgid() if hasattr(os, "getgid") else None
    python_version = platform.python_version()
    python_info = sys.version_info
    diagnose_add(
        checks,
        "environment",
        "ok",
        "python_version",
        f"Python version: {python_version}",
        version=python_version,
    )
    if python_info >= (3, 10):
        diagnose_add(checks, "environment", "ok", "python_version_supported", "Python version is supported", version=python_version)
    else:
        diagnose_add(checks, "environment", "warning", "python_version_unsupported", "Python version is older than the supported baseline", version=python_version)
    diagnose_add(
        checks,
        "environment",
        "ok",
        "platform",
        f"Platform: {platform.platform()}",
        platform=platform.platform(),
        system=platform.system(),
        release=platform.release(),
    )
    diagnose_timezone(checks, mode, chosen=chosen_zone(read_config(args.config), resolve_data_dir(base_dir=BASE_DIR)))
    cwd = os.getcwd()
    diagnose_add(checks, "environment", "ok", "current_working_directory", f"Current working directory: {cwd}", cwd=cwd)
    if diagnose_path_within(cwd, BASE_DIR):
        diagnose_add(checks, "environment", "ok", "cwd_inside_project", "Current working directory is inside project base")
    else:
        diagnose_add(checks, "environment", "warning", "cwd_outside_project", "Current working directory is outside project base")
    if uid is not None and gid is not None:
        diagnose_add(checks, "environment", "ok", "current_user", f"Current user: uid={uid} gid={gid}", uid=uid, gid=gid)
        root_level = "warning" if uid == 0 else "ok"
        diagnose_add(checks, "environment", root_level, "process_root", "Process runs as root" if uid == 0 else "Process does not run as root", uid=uid)

    config_path = args.config
    template_path = str(resolve_template_path(base_dir=BASE_DIR))
    data_dir = os.path.join(BASE_DIR, "data")

    for code, path, label, required in (
        ("emsctl", os.path.join(BASE_DIR, "emsctl.py"), "emsctl.py", True),
        ("main_script", os.path.join(BASE_DIR, "ems-solarflow-api-control.py"), "ems-solarflow-api-control.py", True),
        ("requirements", os.path.join(BASE_DIR, "requirements.txt"), "requirements.txt", True),
        ("requirements_dev", os.path.join(BASE_DIR, "requirements-dev.txt"), "requirements-dev.txt", False),
        ("config", config_path, "config.json", True),
        ("config_template", template_path, "config.template.json", True),
    ):
        diagnose_check_path(checks, "project", code, path, label, expect_file=required, check_read=required, missing_level="error" if required else "info")

    diagnose_check_path(checks, "project", "data_dir", data_dir, "data directory", expect_dir=True, check_read=True, check_write=True, missing_level="warning")
    diagnose_git_info(checks)

    config_data, config_error = diagnose_json_file(config_path)
    config_readable = config_error is None and isinstance(config_data, dict)
    template_data, template_error = diagnose_json_file(template_path)

    if config_error is None:
        if isinstance(config_data, dict):
            diagnose_add(checks, "config", "ok", "config_valid_json", "config.json is valid JSON", path=config_path)
            if getattr(args, "config_waiting", False):
                diagnose_add(
                    checks,
                    "config",
                    "warning",
                    "config_at_install_root",
                    f"config.json is still at the install root ({config_path}); the next EMS start moves it to config/config.json",
                    path=config_path,
                )
            diagnose_template_placeholders(checks, config_data)
        else:
            diagnose_add(checks, "config", "error", "config_not_object", "config.json must contain a JSON object", path=config_path)
            config_data = {}
    elif config_error == "missing":
        diagnose_add(checks, "config", "error", "config_missing", diagnose_config_missing_message(config_path), path=config_path)
        config_data = {}
    else:
        diagnose_add(checks, "config", "error", "config_invalid_json", f"config.json is invalid JSON: {config_error}", path=config_path)
        config_data = {}

    if template_error is None:
        if isinstance(template_data, dict):
            diagnose_add(checks, "config", "ok", "template_valid_json", "config.template.json is valid JSON", path=template_path)
        else:
            diagnose_add(checks, "config", "error", "template_not_object", "config.template.json must contain a JSON object", path=template_path)
            template_data = {}
    elif template_error == "missing":
        diagnose_add(checks, "config", "error", "template_missing", f"config.template.json missing: {template_path}", path=template_path)
        template_data = {}
    else:
        diagnose_add(checks, "config", "error", "template_invalid_json", f"config.template.json is invalid JSON: {template_error}", path=template_path)
        template_data = {}

    if isinstance(config_data, dict) and isinstance(template_data, dict) and template_data:
        missing_keys = diagnose_missing_template_keys(config_data, template_data)
        if missing_keys:
            for key in missing_keys:
                diagnose_add(checks, "config", "warning", "missing_config_key", f"Missing config key: {key}", key=key)
        else:
            diagnose_add(checks, "config", "ok", "config_keys_complete", "config.json contains all template keys")

    runtime_path = resolve_runtime_path(args, config_data)
    diagnose_config_plausibility(checks, args, config_data, diagnose_control_load_runtime(runtime_path)[0])
    diagnose_forecast(checks, config_data, runtime_path)

    diagnose_parent_path(checks, "project", "runtime_state", runtime_path, "runtime-state path", check_write=True, missing_level="warning")
    battery_full_charge_report = diagnose_battery_full_charge_assist_report(
        config_data, diagnose_control_load_runtime(runtime_path)[0]
    )
    battery_state_database_path = battery_full_charge_report[
        "state_database_path"
    ]
    diagnose_parent_path(
        checks,
        "project",
        "battery_full_charge_state_database",
        battery_state_database_path,
        "battery full-charge assist state database",
        check_write=True,
        missing_level="warning"
    )

    database_path = storage_mod.configured(config_data, "history_database_path")
    if database_path:
        database_path = resolve_project_path(str(database_path))
        diagnose_parent_path(checks, "project", "dashboard_database", database_path, "dashboard database path", check_write=True, missing_level="warning")
    diagnose_storage(checks, config_data, runtime_path)

    diagnose_parent_path(checks, "runtime_state", "runtime_state", runtime_path, "runtime-state file", check_write=True, missing_level="warning")
    diagnose_check_path(checks, "runtime_state", "runtime_state_file", runtime_path, "runtime-state.json", expect_file=True, require_exists=False, check_read=True, check_write=True)
    runtime_json_error = diagnose_read_json_if_nonempty(runtime_path)
    if runtime_json_error is None and os.path.exists(runtime_path) and os.path.getsize(runtime_path) > 0:
        diagnose_add(checks, "runtime_state", "ok", "runtime_state_valid_json", "runtime-state.json is valid JSON", path=runtime_path)
    elif runtime_json_error:
        diagnose_add(checks, "runtime_state", "error", "runtime_state_invalid_json", f"runtime-state.json is invalid JSON: {runtime_json_error}", path=runtime_path)
    runtime_state_report = {
        "root_causes": diagnose_runtime_state_plausibility(checks, runtime_path, config_data),
    }
    builtin_mqtt = diagnose_builtin_mqtt(checks, config_data, config_path, runtime_path)

    if database_path:
        diagnose_parent_path(checks, "data", "dashboard_database", database_path, "dashboard database", check_write=True, missing_level="warning")
    if battery_state_database_path:
        diagnose_parent_path(checks, "data", "battery_full_charge_state_database", battery_state_database_path, "battery full-charge assist state database", check_write=True, missing_level="warning")

    if mode == "container":
        for source in mode_sources:
            diagnose_add(checks, "docker", "ok", "container_detected", f"Container detected via {source['source']}", **source)

        pid1_identity, pid1_error = diagnose_uid_gid("/proc/1")
        if pid1_identity:
            diagnose_add(checks, "docker", "ok", "pid1_user", f"PID 1 user: uid={pid1_identity['uid']} gid={pid1_identity['gid']}", **pid1_identity)
        else:
            diagnose_add(checks, "docker", "warning", "pid1_user_unavailable", f"PID 1 UID/GID unavailable: {pid1_error}")

        if uid is not None and gid is not None:
            diagnose_add(checks, "docker", "ok", "container_process_user", f"Current process user: uid={uid} gid={gid}", uid=uid, gid=gid)
            if uid == 0:
                diagnose_add(checks, "docker", "warning", "container_process_root", "Container process runs as root", uid=uid)

        for path, code in (("/app/config", "app_config"), ("/app/data", "app_data")):
            diagnose_check_path(checks, "docker", code, path, path, expect_dir=True, check_read=True, check_write=(path == "/app/data"), missing_level="warning")
            identity, error = diagnose_uid_gid(path)
            if identity:
                diagnose_add(checks, "docker", "ok", f"{code}_owner", f"{path} owner: uid={identity['uid']} gid={identity['gid']}", **identity)
            elif os.path.exists(path):
                diagnose_add(checks, "docker", "warning", f"{code}_owner_unavailable", f"{path} owner unavailable: {error}")

        diagnose_check_path(checks, "docker", "app_config_config", "/app/config/config.json", "/app/config/config.json", expect_file=True, check_read=True, missing_level="warning")

        for label, path in (
            ("runtime-state path", runtime_path),
            ("dashboard database path", database_path),
            ("battery full-charge state database path", battery_state_database_path),
        ):
            if not path:
                continue
            if diagnose_path_within(path, "/app/data"):
                diagnose_add(checks, "docker", "ok", "container_data_path", f"{label} resolves below /app/data: {path}", path=path)
            else:
                diagnose_add(checks, "docker", "warning", "container_data_path_outside_app_data", f"{label} does not resolve below /app/data: {path}", path=path)

    diagnose_runtime_paths(checks, args)

    if args.deep:
        diagnose_database_deep(checks, database_path)
        if config_readable:
            diagnose_dashboard_deep(checks, config_data)
        diagnose_docker_deep(checks)

    hardware_health = None
    if args.hardware:
        hardware_health = diagnose_hardware(
            checks, config_data, diagnose_control_load_runtime(runtime_path)[0]
        )

    control_report = None
    if args.control:
        control_report = diagnose_control_report(
            config_data,
            runtime_path,
            sample_seconds=max(0, args.sample_seconds or 0),
            config_readable=config_readable,
        )
        diagnose_control_add_checks(checks, control_report)

    control_quality_report = None
    if args.control_quality or args.quality:
        control_quality_report = diagnose_control_quality_report(
            config_data,
            runtime_path,
            sample_seconds=max(0, args.sample_seconds or 0),
        )
        diagnose_control_quality_add_checks(checks, control_quality_report)

    summary = {
        "ok": sum(1 for check in checks if check["level"] == "ok"),
        "warning": sum(1 for check in checks if check["level"] == "warning"),
        "error": sum(1 for check in checks if check["level"] == "error"),
    }
    status = "error" if summary["error"] else "warning" if summary["warning"] else "ok"
    report = {
        "status": status,
        "mode": mode,
        "mode_sources": mode_sources,
        "summary": summary,
        "options": {
            "deep": bool(args.deep),
            "hardware": bool(args.hardware),
            "support_bundle": bool(args.support_bundle),
            "control": bool(args.control),
            "control_quality": bool(args.control_quality or args.quality),
            "sample_seconds": int(args.sample_seconds or 0),
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": {
            "base_dir": BASE_DIR,
            "config_path": config_path,
            "runtime_state_path": runtime_path,
            "battery_full_charge_state_database_path": battery_state_database_path,
        },
        "checks": checks,
        "control": control_report,
        "control_quality": control_quality_report,
        "battery_full_charge_assist": battery_full_charge_report,
        "hardware_health": hardware_health,
        "builtin_mqtt": builtin_mqtt,
        "runtime_state": runtime_state_report,
    }
    return sanitize_external_mqtt_status(
        report, sensitive_context=config_data
    )


DIAGNOSE_SERVICE_DEFAULTS = {
    "deep": False,
    "hardware": False,
    "support_bundle": False,
    "control": False,
    "control_quality": False,
    "quality": False,
    "sample_seconds": 0,
}


def diagnose_service_args(args, **overrides):
    values = {
        "config": getattr(args, "config", None),
        "runtime_state": getattr(args, "runtime_state", None),
        "dashboard_auth": getattr(args, "dashboard_auth", None),
        **DIAGNOSE_SERVICE_DEFAULTS,
    }
    values.update(vars(args))
    values.update(overrides)

    # A support bundle collects everything, so it collects these too. Its file
    # list is documented and fixed, which reads as a promise of content: without
    # this, `--support-bundle` alone wrote `control-diagnostics.json` and
    # `control-quality.json` as empty objects, and the operator who followed the
    # documentation sent a bundle with nothing about the control behaviour in
    # it. Both are read-only, local, and cost nothing extra -- the quality
    # report reads embedded samples when no sampling window is asked for.
    if values.get("support_bundle"):
        values["control"] = True
        values["control_quality"] = True

    return argparse.Namespace(**values)


def run_diagnosis(args):
    return diagnose_finalize_report(diagnose_collect(diagnose_service_args(args)))


def run_install_diagnosis(args):
    return run_diagnosis(args)


def run_deep_diagnosis(args):
    return run_diagnosis(diagnose_service_args(args, deep=True))


def run_hardware_diagnosis(args):
    return run_diagnosis(diagnose_service_args(args, hardware=True))


def run_control_diagnosis(args):
    return run_diagnosis(diagnose_service_args(args, control=True))


def run_control_quality_diagnosis(args):
    return run_diagnosis(diagnose_service_args(args, control_quality=True, quality=False))


def diagnose_hardware_health_text(hardware_health):
    """Render the grid-meter and device communication health blocks."""

    lines = []
    grid = hardware_health.get("grid_meter")
    if grid:
        lines.extend(render_grid_meter_health(grid))
        lines.append("")
    lines.extend(render_device_health(hardware_health.get("devices") or []))
    return "\n".join(lines) + "\n"


def diagnose_text(report):
    mode_labels = {
        "native": "native installation",
        "container": "container",
        "unknown": "unknown",
    }
    order = ("environment", "project", "runtime_paths", "config", "runtime_state", "data", "dashboard", "docker", "hardware", "control", "control_quality")
    level_labels = {"ok": "OK", "warning": "WARN", "error": "ERROR"}

    lines = [
        "EMS Diagnose",
        "",
        f"Mode: {mode_labels.get(report['mode'], report['mode'])}",
        f"Deep checks: {'enabled' if report['options']['deep'] else 'disabled'}",
        f"Hardware checks: {'enabled' if report['options']['hardware'] else 'disabled'}",
        f"Control diagnostics: {'enabled' if report['options'].get('control') else 'disabled'}",
        f"Control quality: {'enabled' if report['options'].get('control_quality') else 'disabled'}",
        f"Support bundle: {'enabled' if report['options']['support_bundle'] else 'disabled'}",
    ]

    if report.get("control"):
        lines.append("")
        lines.append(diagnose_control_text(report["control"]).rstrip())
    if report.get("control_quality"):
        lines.append("")
        lines.append(diagnose_control_quality_text(report["control_quality"]).rstrip())
    if report.get("battery_full_charge_assist"):
        lines.append("")
        lines.append(
            diagnose_battery_full_charge_assist_text(report).rstrip()
        )

    for section in order:
        checks = [check for check in report["checks"] if check["section"] == section]
        if not checks:
            continue
        lines.append("")
        lines.append(diagnose_section_title(section))
        for check in checks:
            lines.append(f"[{level_labels.get(check['level'], check['level'].upper())}] {check['message']}")

    if report.get("hardware_health"):
        lines.append("")
        lines.append(diagnose_hardware_health_text(report["hardware_health"]).rstrip())

    lines.append("")
    lines.append(f"Result: {report['status']}")
    return "\n".join(lines) + "\n"

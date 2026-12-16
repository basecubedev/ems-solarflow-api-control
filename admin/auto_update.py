# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The automatic update: the Guided Upgrade the operator would start, on a schedule they set.

Off by default. When switched on under Features, the Admin console looks for
an update on the chosen days, once in each day's time window, at a minute it
drew at random once for this installation and keeps (so installations spread
over the window and the Updates page can name the next run exactly). It takes
the channel the operator chose -- the newest stable release, by default only
a fix release of the line that runs, or the rolling ``latest`` -- and starts
the same Guided Upgrade the Updates page starts, with the same defaults: the
backup first, the settings check, the diagnostics. Where the run needs an
operator (an MQTT migration to review, an unfinished Guided Setup, a move the
console will not make on its own), it is skipped and reported, and the next
window tries again. A run that fails pauses the automatic update until the
operator resumes it on the Updates page. With ``include_influxdb`` a finished
run is followed by the bundled InfluxDB upgrade the Updates page would offer.
The Appliance Manager never updates itself here.

The run is recorded in ``auto-update.json`` before it starts and again with
the Guided Upgrade's operation once the start answers, so the Admin that
replaces this one during the upgrade follows it to its end. An Admin stopped
between the two writes leaves a start without its operation: the next one
takes the Guided Upgrade to the same release as that run, and records the
start as interrupted when there is none within a quarter of an hour. Each day's
run is marked handled before anything is read, so a run never starts twice.

Import-side-effect-free: the service is handed what it reads and starts.
"""

import json
import random
import threading
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from admin.admin_update import TRANSITION_MODE_GUIDED_UPGRADE as GUIDED_UPGRADE_MODE
from ems.config_catalog import (
    AUTO_UPDATE_CHANNELS as CHANNELS,
    AUTO_UPDATE_FREQUENCIES as FREQUENCIES,
    AUTO_UPDATE_STABLE_RELEASES as STABLE_RELEASES,
    AUTO_UPDATE_WEEKDAYS as WEEKDAYS,
)
from ems.file_io import atomic_write_bytes

SECTION = "auto_update"
CHANNEL_STABLE, CHANNEL_LATEST = CHANNELS
STABLE_FIX, STABLE_ALL = STABLE_RELEASES
FREQUENCY_DAYS = {
    "weekly": None,
    "daily": WEEKDAYS,
    "weekdays": WEEKDAYS[:5],
    "weekend": WEEKDAYS[5:],
}
DEFAULTS = {
    "enabled": False,
    "channel": CHANNEL_STABLE,
    "stable_releases": STABLE_FIX,
    "frequency": "weekly",
    "day": "tue",
    "window_start": "00:00",
    "window_end": "05:00",
    "include_influxdb": False,
}
STATE_FILENAME = "auto-update.json"
STATE_VERSION = 1
FIXED_TIME_GRACE = timedelta(minutes=30)
RUN_DEADLINE = timedelta(hours=3)
START_GRACE = timedelta(minutes=15)
INFLUX_NOTHING_TO_DO = frozenset({"current", "newer", "not_installed", "disabled", "external", "unmanaged"})
TICK_SECONDS = 60
UPGRADE_OPTIONS = {
    "pull_image": True,
    "recreate": True,
    "backup": True,
    "config_check": True,
    "config_add_keys": True,
    "config_comments": True,
    "diagnostics": True,
}

OUTCOME_COMPLETED = "completed"
OUTCOME_UP_TO_DATE = "up_to_date"
OUTCOME_SKIPPED = "skipped"
OUTCOME_FAILED = "failed"
OUTCOMES = (OUTCOME_COMPLETED, OUTCOME_UP_TO_DATE, OUTCOME_SKIPPED, OUTCOME_FAILED)

PHASE_SYSTEM = "system"
PHASE_INFLUXDB = "influxdb"

NEEDS_OPERATOR = frozenset(
    {
        "mqtt_migration_review_stale",
        "acknowledgement_required",
        "setup_abandon_required",
        "setup_cleanup_required",
        "upgrade_direction_blocked",
        "upgrade_direction_unavailable",
        "system_build_verification_stale",
    }
)
BUSY = frozenset(
    {
        "system_transition_in_progress",
        "transition_active",
        "transition_context_mismatch",
        "influx_upgrade_running",
        "busy",
    }
)


def _clock_minutes(value):
    """Minutes after midnight for an ``HH:MM`` text, or ``None``."""

    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return None
    hours, minutes = value[:2], value[3:]
    if not (hours.isdigit() and minutes.isdigit()):
        return None
    hours, minutes = int(hours), int(minutes)
    if hours > 23 or minutes > 59:
        return None
    return hours * 60 + minutes


def valid_clock(value):
    """True for a wall-clock time ``HH:MM`` from 00:00 to 23:59."""

    return _clock_minutes(value) is not None


@dataclass(frozen=True)
class AutoUpdateSettings:
    """The ``auto_update`` section as the service reads it; a wrong value takes its default."""

    enabled: bool = DEFAULTS["enabled"]
    channel: str = DEFAULTS["channel"]
    stable_releases: str = DEFAULTS["stable_releases"]
    frequency: str = DEFAULTS["frequency"]
    day: str = DEFAULTS["day"]
    window_start: str = DEFAULTS["window_start"]
    window_end: str = DEFAULTS["window_end"]
    include_influxdb: bool = DEFAULTS["include_influxdb"]

    @classmethod
    def from_config(cls, config):
        section = config.get(SECTION) if isinstance(config, dict) else None
        section = section if isinstance(section, dict) else {}

        def pick(key, valid):
            value = section.get(key, DEFAULTS[key])
            return value if valid(value) else DEFAULTS[key]

        return cls(
            enabled=section.get("enabled") is True,
            channel=pick("channel", lambda value: value in CHANNELS),
            stable_releases=pick("stable_releases", lambda value: value in STABLE_RELEASES),
            frequency=pick("frequency", lambda value: value in FREQUENCIES),
            day=pick("day", lambda value: value in WEEKDAYS),
            window_start=pick("window_start", valid_clock),
            window_end=pick("window_end", valid_clock),
            include_influxdb=section.get("include_influxdb") is True,
        )

    @property
    def days(self):
        """The weekdays a run is due on."""

        return FREQUENCY_DAYS[self.frequency] or (self.day,)

    def view(self):
        return {
            "enabled": self.enabled,
            "channel": self.channel,
            "stable_releases": self.stable_releases,
            "frequency": self.frequency,
            "day": self.day,
            "days": list(self.days),
            "window_start": self.window_start,
            "window_end": self.window_end,
            "include_influxdb": self.include_influxdb,
        }


def _local(day, minutes, zone):
    moment = datetime.combine(day, time()) + timedelta(minutes=minutes)
    return moment.replace(tzinfo=zone) if zone is not None else moment.astimezone()


def slots_around(settings, now, fraction, zone):
    """Each run of the eight days from yesterday on: ``(slot, due_until, key)``, in order.

    A day's run is at its window's start plus the installation's fraction of
    the time that really passes in the window, and may still start until the
    window closes; a window of no length, as a spring clock change can make
    one, is a fixed time with a grace of half an hour. A window that ends
    before it starts runs past midnight and belongs to the day it starts.
    """

    start = _clock_minutes(settings.window_start)
    length = (_clock_minutes(settings.window_end) - start) % (24 * 60)
    local_today = now.astimezone(zone).date() if zone is not None else now.astimezone().date()
    found = []
    for shift in range(-1, 8):
        day = local_today + timedelta(days=shift)
        if WEEKDAYS[day.weekday()] not in settings.days:
            continue
        opens = _local(day, start, zone).astimezone(timezone.utc)
        closes = _local(day, start + length, zone).astimezone(timezone.utc)
        span = closes - opens
        if length and span > timedelta(0):
            slot = opens + timedelta(minutes=int(fraction * span.total_seconds() // 60))
            due_until = closes
        else:
            slot = opens
            due_until = opens + FIXED_TIME_GRACE
        shown = slot.astimezone(zone) if zone is not None else slot.astimezone()
        found.append((shown, due_until, day.isoformat()))
    return found


def due_slot(settings, now, fraction, zone, handled=None):
    """The run that may start now and is not ``handled`` yet, as ``(slot, key)``, or ``None``."""

    for slot, due_until, key in slots_around(settings, now, fraction, zone):
        if key != handled and slot <= now <= due_until:
            return slot, key
    return None


def next_run(settings, now, fraction, zone, handled=None):
    """When the next run starts: a due run not yet handled, else the next slot; ``None`` while off."""

    if not settings.enabled:
        return None
    for slot, due_until, key in slots_around(settings, now, fraction, zone):
        if key == handled:
            continue
        if slot > now or slot <= now <= due_until:
            return slot
    return None


def _version(tag):
    text = str(tag or "").strip()
    if not text.startswith("v"):
        return None
    parts = text[1:].split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _stable_candidates(by_tag):
    """The stable releases the listing offers as a forward move, newest first."""

    found = []
    for tag, item in by_tag.items():
        version = _version(tag)
        if (
            version is not None
            and item.get("channel") == "stable"
            and item.get("selectable") is True
            and not item.get("active")
            and item.get("upgrade_state") in (None, "upgrade_available")
        ):
            found.append((version, tag))
    return [tag for _version_key, tag in sorted(found, reverse=True)]


def choose_target(listing, settings):
    """The release to install now, as ``(tag, None)``, or ``(None, (outcome, message))``.

    Only what the Updates page itself offers as a forward move is taken: a
    selectable entry the console judged an upgrade. Stable follows the newest
    stable release the listing proposes; with ``fix`` the newest one of the
    line that runs, while a newer line waits. ``latest`` is taken when the
    catalogue names a newer rolling build than the one that runs, both by
    their build numbers.
    """

    releases = listing.get("releases") if isinstance(listing, dict) else None
    if not isinstance(releases, list):
        return None, (OUTCOME_SKIPPED, "The release catalogue could not be read.")
    by_tag = {item.get("tag"): item for item in releases if isinstance(item, dict)}
    if settings.channel == CHANNEL_LATEST:
        item = by_tag.get("latest") or {}
        if item.get("upgrade_state") == "already_current":
            return None, (OUTCOME_UP_TO_DATE, "The newest rolling build already runs.")
        build = (item.get("build") or {}).get("build_serial")
        running = (listing.get("running_build") or {}).get("build_serial")
        if not (isinstance(build, int) and isinstance(running, int)):
            return None, (
                OUTCOME_SKIPPED,
                "Whether a newer rolling build exists could not be told by its build number; update by hand once.",
            )
        if build <= running:
            return None, (OUTCOME_UP_TO_DATE, "No newer rolling build than the one that runs.")
        if item.get("selectable") is True and item.get("upgrade_state") == "upgrade_available":
            return "latest", None
        reason = item.get("reason") if item.get("selectable") is not True else None
        return None, (
            OUTCOME_SKIPPED,
            f"Rolling build {build} cannot be installed now" + (f": {reason}" if reason else "."),
        )
    tag = listing.get("latest_stable")
    if settings.stable_releases == STABLE_FIX:
        running = _version(listing.get("active_release"))
        if running is None:
            if not tag:
                return None, (OUTCOME_UP_TO_DATE, "No newer stable release.")
            return None, (
                OUTCOME_SKIPPED,
                f"{tag} is available, but the build that runs is no stable release; update by hand once.",
            )
        line = [found for found in _stable_candidates(by_tag) if _version(found)[:2] == running[:2] and _version(found) > running]
        if line:
            return line[0], None
        if tag and _version(tag) and _version(tag) > running:
            if _version(tag)[:2] != running[:2]:
                return None, (
                    OUTCOME_SKIPPED,
                    f"{tag} starts a new release line; update by hand after reading its release notes.",
                )
            return None, (OUTCOME_SKIPPED, (by_tag.get(tag) or {}).get("reason") or f"{tag} cannot be installed now.")
        return None, (OUTCOME_UP_TO_DATE, "No newer fix release of the line that runs.")
    if not tag:
        return None, (OUTCOME_UP_TO_DATE, "No newer stable release.")
    item = by_tag.get(tag) or {}
    if item.get("selectable") is not True or item.get("upgrade_state") not in (None, "upgrade_available"):
        return None, (OUTCOME_SKIPPED, item.get("reason") or f"{tag} cannot be installed now.")
    return tag, None


def _iso(moment):
    return moment.isoformat(timespec="seconds") if isinstance(moment, datetime) else None


class AutoUpdateStateStore:
    """``auto-update.json`` in the Admin's state directory: the drawn minute, the run and its outcome."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            data = {"version": STATE_VERSION}
        fraction = data.get("slot_fraction")
        if not isinstance(fraction, (int, float)) or isinstance(fraction, bool) or not 0 <= fraction < 1:
            data["slot_fraction"] = None
        for key in ("handled_slot", "paused", "running", "last_run"):
            data.setdefault(key, None)
        return data

    def write(self, data):
        payload = json.dumps(dict(data, version=STATE_VERSION), indent=2, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(self.path, (payload + "\n").encode("utf-8"))

    def update(self, change):
        with self._lock:
            data = self.read()
            change(data)
            self.write(data)
            return data


class AutoUpdateService:
    """Looks for an update when a run is due and starts it through the Guided Upgrade.

    ``read_config`` answers the installed ``config.json`` (a dict), ``zone``
    the time zone the schedule is kept in (``None``: the process's own),
    ``list_releases`` the upgrade listing the Updates page shows,
    ``validate(tag)`` and ``execute(body)`` the Updates page's two requests
    as ``(status, payload)``, ``alignment_status`` the transition status,
    ``job_status(operation_id)`` the EMS upgrade job's status or ``None``,
    ``influx_plan`` and ``influx_start(image)`` the InfluxDB upgrade's plan
    and start, ``influx_job_status(job_id)`` that job's status or ``None``.
    """

    def __init__(
        self,
        store,
        *,
        read_config,
        list_releases,
        validate,
        execute,
        alignment_status,
        job_status=lambda operation_id: None,
        influx_plan=None,
        influx_start=None,
        influx_job_status=lambda job_id: None,
        zone=lambda: None,
        now=lambda: datetime.now(timezone.utc),
        draw=random.random,
        log=lambda message: None,
    ):
        self.store = store
        self._read_config = read_config
        self._list_releases = list_releases
        self._validate = validate
        self._execute = execute
        self._alignment_status = alignment_status
        self._job_status = job_status
        self._influx_plan = influx_plan
        self._influx_start = influx_start
        self._influx_job_status = influx_job_status
        self._zone = zone
        self._now = now
        self._draw = draw
        self._log = log
        self._tick_lock = threading.Lock()

    def settings(self):
        try:
            config = self._read_config()
        except Exception:
            config = None
        return AutoUpdateSettings.from_config(config)

    def _fraction(self):
        state = self.store.read()
        if state["slot_fraction"] is not None:
            return state["slot_fraction"]

        def draw(data):
            if data["slot_fraction"] is None:
                data["slot_fraction"] = float(self._draw()) % 1.0

        return self.store.update(draw)["slot_fraction"]

    def _safe_zone(self):
        try:
            return self._zone()
        except Exception:
            return None

    def status(self):
        """What the Updates page and the feature show: on or off, the next run, the last, a pause."""

        settings = self.settings()
        now = self._now()
        zone = self._safe_zone()
        state = self.store.read()
        fraction = state["slot_fraction"]
        upcoming = None
        if settings.enabled and state["paused"] is None:
            upcoming = next_run(
                settings,
                now,
                fraction if fraction is not None else self._fraction(),
                zone,
                handled=state["handled_slot"],
            )
        return {
            "ok": True,
            "settings": settings.view(),
            "zone": getattr(zone, "key", None),
            "next_run": _iso(upcoming),
            "paused": state["paused"],
            "running": state["running"],
            "last_run": state["last_run"],
        }

    def resume(self):
        """The operator's resume: a pause ends; the next due run starts as usual."""

        state = self.store.read()
        if state["paused"] is None:
            return False

        def clear(data):
            data["paused"] = None

        self.store.update(clear)
        self._log("auto update resumed by the operator")
        return True

    def tick(self):
        """One look: follow a run that was started, else start one that is due. Never raises."""

        if not self._tick_lock.acquire(blocking=False):
            return None
        try:
            return self._tick()
        except Exception as exc:
            self._log(f"auto update check failed: {exc}")
            return None
        finally:
            self._tick_lock.release()

    def _tick(self):
        state = self.store.read()
        running = state["running"]
        if running:
            try:
                return self._follow(running)
            except Exception as exc:
                if not self._overdue(running):
                    raise
                return self._finish(
                    OUTCOME_FAILED,
                    f"The update to {running.get('target')} could not be followed: {exc}",
                    target=running.get("target"),
                    slot=running.get("slot"),
                    pause=True,
                )
        settings = self.settings()
        if not settings.enabled or state["paused"] is not None:
            return None
        now = self._now()
        due = due_slot(settings, now, self._fraction(), self._safe_zone(), handled=state["handled_slot"])
        if due is None:
            return None
        _slot, key = due

        def handle(data):
            data["handled_slot"] = key

        self.store.update(handle)
        return self._start(settings, key)

    def _finish(self, outcome, message, *, target=None, slot=None, pause=False):
        record = {
            "at": _iso(self._now()),
            "outcome": outcome,
            "message": message,
            "target": target,
            "slot": slot,
        }

        def change(data):
            data["running"] = None
            data["last_run"] = record
            if pause:
                data["paused"] = {
                    "at": record["at"],
                    "message": message,
                    "target": target,
                }

        self.store.update(change)
        self._log(f"auto update {outcome}: {message}")
        return outcome

    def _set_running(self, record):
        def change(data):
            data["running"] = record

        self.store.update(change)

    def _start(self, settings, key):
        try:
            transition = self._alignment_status() or {}
        except Exception:
            transition = {"ok": False}
        previous = (transition.get("transition") or {}).get("operation_id")
        if transition.get("ok") is False or transition.get("active"):
            return self._finish(
                OUTCOME_SKIPPED,
                "Nothing was started: another update or setup is in progress, or its state could not be read.",
                slot=key,
            )
        try:
            listing = self._list_releases()
        except Exception:
            listing = None
        tag, refusal = choose_target(listing, settings)
        if tag is None:
            outcome, message = refusal
            return self._finish(outcome, message, slot=key)
        status, verdict = self._validate(tag)
        if status != 200 or not _accepted(verdict):
            reason = _reason(verdict)
            return self._finish(
                OUTCOME_SKIPPED,
                _message(verdict) or f"{tag} could not be verified ({reason}).",
                target=tag,
                slot=key,
            )
        body = {
            "confirm": True,
            "target_release": tag,
            "options": dict(UPGRADE_OPTIONS),
            "migration_revision": None,
            "selection_fingerprint": verdict["selection_fingerprint"],
        }
        starting = {
            "phase": PHASE_SYSTEM,
            "operation_id": None,
            "target": tag,
            "slot": key,
            "started_at": _iso(self._now()),
            "include_influxdb": settings.include_influxdb,
            "previous_operation_id": previous,
        }
        self._set_running(starting)
        status, answer = self._execute(body)
        operation_id = _operation_of(answer)
        if status == 202 and operation_id:
            self._set_running(dict(starting, operation_id=operation_id))
            self._log(f"auto update started: {tag}")
            return "started"
        reason = _reason(answer)
        if reason in NEEDS_OPERATOR:
            return self._finish(
                OUTCOME_SKIPPED,
                f"{tag} needs a decision on the Updates page: {_message(answer) or reason}",
                target=tag,
                slot=key,
            )
        if reason in BUSY:
            return self._finish(
                OUTCOME_SKIPPED,
                f"{tag} was not started: another update or setup is in progress.",
                target=tag,
                slot=key,
            )
        return self._finish(
            OUTCOME_FAILED,
            f"{tag} could not be started: {_message(answer) or reason}",
            target=tag,
            slot=key,
            pause=True,
        )

    def _age(self, running):
        try:
            started = datetime.fromisoformat(running.get("started_at"))
        except (TypeError, ValueError):
            return None
        return self._now() - started

    def _overdue(self, running):
        age = self._age(running)
        return age is None or age > RUN_DEADLINE

    def _follow(self, running):
        if running.get("phase") == PHASE_INFLUXDB:
            return self._follow_influx(running)
        target = running.get("target")
        slot = running.get("slot")
        status = self._alignment_status() or {}
        if status.get("ok") is False:
            if self._overdue(running):
                return self._finish(
                    OUTCOME_FAILED, f"The update to {target} could not be followed.", target=target, slot=slot, pause=True
                )
            return None
        transition = status.get("transition") or {}
        operation_id = running.get("operation_id")
        if not operation_id:
            return self._adopt(running, transition)
        if transition.get("operation_id") != operation_id:
            if self._job_status(operation_id) == "succeeded":
                return self._completed(running)
            return self._finish(
                OUTCOME_FAILED,
                f"The update to {target} was replaced by another operation before it finished.",
                target=target,
                slot=slot,
                pause=True,
            )
        stage = transition.get("stage")
        if stage == "completed":
            return self._completed(running)
        job = self._job_status(operation_id)
        if stage in ("failed_recoverable", "cancelled") or transition.get("expired") is True or job == "failed":
            return self._finish(
                OUTCOME_FAILED,
                f"The update to {target} did not finish ({stage}); see the Updates page.",
                target=target,
                slot=slot,
                pause=True,
            )
        if self._overdue(running):
            return self._finish(
                OUTCOME_FAILED,
                f"The update to {target} did not finish within {int(RUN_DEADLINE.total_seconds() // 3600)} hours.",
                target=target,
                slot=slot,
                pause=True,
            )
        return None

    def _adopt(self, running, transition):
        """A start whose answer was never recorded: the Guided Upgrade it began, or none after a while."""

        target = running.get("target")
        if (
            transition.get("mode") == GUIDED_UPGRADE_MODE
            and transition.get("system_tag") == target
            and transition.get("operation_id")
            and transition.get("operation_id") != running.get("previous_operation_id")
            and not _began_before(transition, running)
        ):
            adopted = dict(running, operation_id=transition["operation_id"])
            self._set_running(adopted)
            return self._follow(adopted)
        age = self._age(running)
        if age is not None and age < START_GRACE:
            return None
        return self._finish(
            OUTCOME_SKIPPED,
            f"The start of {target} was interrupted before the update began.",
            target=target,
            slot=running.get("slot"),
        )

    def _completed(self, running):
        target = running.get("target")
        if running.get("include_influxdb"):
            return self._start_influx(running)
        return self._finish(OUTCOME_COMPLETED, f"Updated to {target}.", target=target, slot=running.get("slot"))

    def _read_influx_plan(self):
        try:
            plan = self._influx_plan() if self._influx_plan is not None else None
        except Exception:
            plan = None
        return plan if isinstance(plan, dict) else None

    def _start_influx(self, running):
        target = running.get("target")
        slot = running.get("slot")
        plan = self._read_influx_plan() if self._influx_start is not None else None
        state = plan.get("state") if plan else None
        if state in INFLUX_NOTHING_TO_DO:
            return self._finish(
                OUTCOME_COMPLETED, f"Updated to {target}; InfluxDB needs no upgrade.", target=target, slot=slot
            )
        if state != "available" or not plan.get("target_image"):
            reason = (plan or {}).get("message") or (f"its state is {state}" if state else "its state could not be read")
            return self._finish(
                OUTCOME_COMPLETED,
                f"Updated to {target}; InfluxDB was not upgraded: {reason}",
                target=target,
                slot=slot,
            )
        image = plan["target_image"]
        status, answer = self._influx_start(image)
        job_id = answer.get("job_id") if isinstance(answer, dict) else None
        if status == 202 and job_id:
            self._set_running(
                dict(running, phase=PHASE_INFLUXDB, job_id=job_id, influx_image=image, started_at=_iso(self._now()))
            )
            self._log(f"auto update: InfluxDB upgrade to {image} started")
            return "started"
        return self._finish(
            OUTCOME_FAILED,
            f"Updated to {target}, but the InfluxDB upgrade could not be started: {_message(answer) or 'refused'}",
            target=target,
            slot=slot,
            pause=True,
        )

    def _influx_outcome(self, running):
        status = self._influx_job_status(running.get("job_id"))
        if status is not None:
            return status
        last = (self._read_influx_plan() or {}).get("last") or {}
        if last.get("to_image") != running.get("influx_image"):
            return None
        return {"upgraded": "succeeded", "running": "running"}.get(last.get("state"), "failed")

    def _follow_influx(self, running):
        target = running.get("target")
        slot = running.get("slot")
        status = self._influx_outcome(running)
        if status == "running":
            if self._overdue(running):
                return self._finish(
                    OUTCOME_FAILED,
                    f"Updated to {target}; the InfluxDB upgrade did not finish in time.",
                    target=target,
                    slot=slot,
                    pause=True,
                )
            return None
        if status == "succeeded":
            return self._finish(
                OUTCOME_COMPLETED,
                f"Updated to {target} and InfluxDB to {running.get('influx_image')}.",
                target=target,
                slot=slot,
            )
        return self._finish(
            OUTCOME_FAILED,
            f"Updated to {target}, but the InfluxDB upgrade did not finish; see the Updates page.",
            target=target,
            slot=slot,
            pause=True,
        )


def _began_before(transition, running):
    """True when the transition was created before the run started, so it is not the run's."""

    try:
        created = datetime.fromisoformat(str(transition.get("created_at")))
        started = datetime.fromisoformat(str(running.get("started_at")))
    except ValueError:
        return False
    if created.tzinfo is None or started.tzinfo is None:
        return False
    return created < started


def _accepted(verdict):
    return (
        isinstance(verdict, dict)
        and bool(verdict.get("valid"))
        and verdict.get("upgrade_allowed") is not False
        and isinstance(verdict.get("selection_fingerprint"), str)
        and bool(verdict.get("selection_fingerprint"))
    )


def _reason(payload):
    if not isinstance(payload, dict):
        return "no_answer"
    return payload.get("reason") or payload.get("error") or payload.get("status") or "refused"


def _message(payload):
    if not isinstance(payload, dict):
        return None
    message = payload.get("message")
    if isinstance(message, str) and message:
        return message
    return None


def _operation_of(answer):
    if not isinstance(answer, dict):
        return None
    transition = answer.get("transition") if isinstance(answer.get("transition"), dict) else {}
    return answer.get("operation_id") or transition.get("operation_id")


def run_forever(service, stop, interval=TICK_SECONDS):
    """Tick until ``stop`` (a ``threading.Event``) is set."""

    while not stop.wait(interval):
        service.tick()


__all__ = [
    "AutoUpdateService",
    "AutoUpdateSettings",
    "AutoUpdateStateStore",
    "CHANNELS",
    "DEFAULTS",
    "FREQUENCIES",
    "STABLE_RELEASES",
    "WEEKDAYS",
    "choose_target",
    "due_slot",
    "next_run",
    "run_forever",
    "valid_clock",
]

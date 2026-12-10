# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a cold battery and the EMS did, kept for a support bundle.

A device is watched while a pack is at or below ``COLD_C`` or the device
reports a battery too cold, heating or in error, until no flag is set and
every pack is back at ``WARM_C``. Packs that name no temperature end a watch
a flag alone started, but not one a cold pack started or held: a pack that
falls silent in the cold is part of what is looked for. Meanwhile one
JSON line is written per entry:

- ``cold`` and ``warm`` when the watch starts and ends, with the whole report;
- ``change`` when a slow value changes (state of charge, pack temperatures in
  whole degrees, the flags, the modes, the input limit), with the whole report
  when a flag or a mode changed;
- ``still`` after ``STILL_SECONDS`` without a change, so the power around it
  is seen to move;
- ``write`` for every write the EMS sends the device over the local API, with
  its outcome.

Each entry carries the slow values (``values``) and the power and limits of
the moment (``flow``). The file is at most ``MAX_BYTES``, with one older file
(``older_path``) beside it. Nothing here raises into the control loop or a
write to the hardware: a file that cannot be written, or a report that cannot
be read, is named once.

The recorder runs while the diagnostics setting ``frost_recorder`` is on, as
it is by default, and writes where ``frost_recorder_location`` says
(``placement``), RAM by default: ``disk`` in ``diagnostics/`` beside the
runtime state, ``ram`` in a directory of its own under ``RAM_ROOT``, ``path``
in ``storage.frost_trace_dir``. A
trace found anywhere else, such as beside the runtime state where releases
before this one kept it, is moved there (``gather``), switched on or off;
only while the recorder writes to RAM does a trace found on disk go to
``diagnostics/`` instead (``Placement.kept``), never where a reboot loses it.

Import-side-effect-free.
"""

import errno
import hashlib
import json
import logging
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from ems.logging_utils import log_event

COLD_C = 2.0
WARM_C = 4.0
STILL_SECONDS = 600.0
MAX_BYTES = 2_000_000
TRACE_FILENAME = "frost-trace.jsonl"
DISK = "disk"
RAM = "ram"
OWN_PATH = "path"
LOCATIONS = (RAM, DISK, OWN_PATH)
DEFAULT_LOCATION = RAM
DISK_DIR_NAME = "diagnostics"
RAM_ROOT = "/dev/shm"

SLOW = (
    "soc",
    "min_soc",
    "max_soc",
    "soc_limit",
    "smart_mode",
    "ac_mode",
    "ac_status",
    "pack_state",
    "fault_level",
    "heat_state",
    "low_temp",
    "error_flag",
    "derate",
    "input_limit_w",
)
FLAGS = ("smart_mode", "ac_mode", "ac_status", "pack_state", "fault_level", "heat_state", "low_temp", "error_flag", "derate")
FLOW = (
    "solar",
    "output",
    "pack_in",
    "pack_out",
    "grid_input",
    "output_limit",
    "charge_max_limit_w",
    "charge_avail_w",
    "discharge_avail_w",
    "temp",
)


def older_path(path):
    """The one older file a full trace moves to: ``frost-trace.1.jsonl`` beside ``frost-trace.jsonl``."""

    path = Path(path)
    return path.with_name(f"{path.stem}.1{path.suffix}")


@dataclass(frozen=True)
class Placement:
    """Whether the recorder runs, the trace it writes, every other place a trace may lie, and whether its directory is private (RAM).

    ``kept`` is where a trace found on disk goes while the recorder writes to
    RAM (``disk``), so no record a reboot would keep moves where a reboot loses
    it; ``None`` otherwise.
    """

    enabled: bool
    path: Path
    others: tuple = ()
    private: bool = False
    kept: Path | None = None

    def traces(self):
        """Every trace the support bundle carries: the one written now and, while that is in RAM, the one kept on disk."""

        return (self.path,) if self.kept is None else (self.kept, self.path)


def ram_dir(runtime_state_path):
    """The recorder's own directory under ``RAM_ROOT``, one per installation (its runtime state's directory)."""

    installation = os.path.dirname(os.path.abspath(os.fspath(runtime_state_path)))
    key = hashlib.sha256(installation.encode("utf-8")).hexdigest()[:12]
    return Path(RAM_ROOT) / f"ems-solarflow-{key}"


def location(value):
    """``value`` where it names a place in ``LOCATIONS``, else ``DEFAULT_LOCATION``."""

    return value if value in LOCATIONS else DEFAULT_LOCATION


def chosen_location(named, earlier=None):
    """The place ``storage.frost_trace_location`` names (``named``, any other value ``DEFAULT_LOCATION``).

    Where it names none, the one ``earlier`` names: builds of main before
    this one kept the choice as ``diagnostics.frost_recorder_location`` in the
    runtime state, and an installation that set it keeps it until the storage
    setting names one.
    """

    if named is not None:
        return location(named)
    return earlier if earlier in LOCATIONS else DEFAULT_LOCATION


def placement(settings, runtime_state_path, own_dir=None):
    """Where the trace lives under the diagnostics ``settings``: on ``frost_recorder`` only if it is ``True``, else off.

    ``settings`` are read already (ems.config.diagnostics_operating_values).
    ``frost_recorder_location`` picks the place, any other value
    ``DEFAULT_LOCATION``; ``path`` without an ``own_dir``
    (``storage.frost_trace_dir``) reads as ``disk``, the place that survives a
    reboot as the own path would.
    """

    settings = settings if isinstance(settings, dict) else {}
    beside = Path(os.path.abspath(os.fspath(runtime_state_path)))
    places = {
        DISK: beside.parent / DISK_DIR_NAME / TRACE_FILENAME,
        RAM: ram_dir(beside) / TRACE_FILENAME,
        OWN_PATH: Path(os.fspath(own_dir)) / TRACE_FILENAME if own_dir else None,
    }
    where = location(settings.get("frost_recorder_location"))
    if places[where] is None:
        where = DISK
    path = places[where]
    others = []
    for other in (beside.with_name(TRACE_FILENAME), *places.values()):
        if other is not None and other != path and other not in others:
            others.append(other)
    kept = places[DISK] if where == RAM else None
    return Placement(settings.get("frost_recorder") is True, path, tuple(others), where == RAM, kept)


def _ram(path):
    directory = Path(path).parent
    return directory.parent == Path(RAM_ROOT) and directory.name.startswith("ems-solarflow-")


def _private_dir(directory, create):
    """``directory`` as only this user may use it: made 0700 where ``create`` and missing, else refused."""

    try:
        if create:
            os.mkdir(directory, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise OSError(errno.EPERM, "not a private directory", os.fspath(directory))


def readable(path):
    """Whether a trace at ``path`` may be read: anywhere but the recorder's RAM directory, that one only while private."""

    if not _ram(path):
        return True
    try:
        _private_dir(Path(path).parent, create=False)
    except OSError:
        return False
    return True


def _at(line):
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    at = entry.get("at") if isinstance(entry, dict) else None
    return at if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def entries(path, limit=2 * MAX_BYTES):
    """The readable entries of the trace at ``path``, oldest first: none where it is missing.

    A regular file only, followed through no link, and of a longer one its
    last ``limit`` bytes, where the newest entries are; a byte that is no
    UTF-8 is replaced and a line that is no entry left out. Anything else, such
    as a pipe that would never end, is an ``OSError``.
    """

    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file", os.fspath(path))
        if info.st_size > limit:
            stream.seek(info.st_size - limit)
        text = stream.read(limit).decode("utf-8", errors="replace")
    return [line for line in text.splitlines() if _at(line) is not None]


def _same_place(source, path):
    try:
        return os.path.samefile(Path(source).parent, Path(path).parent)
    except OSError:
        return False


def _replace(target, lines):
    staged = target.with_name(f".{target.name}.tmp")
    staged.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    os.replace(staged, target)


def gather(path, sources, *, max_bytes=MAX_BYTES):
    """Move every trace found at ``sources`` into the one at ``path``; the files that could not be read.

    The entries of all of them, oldest first and each once, fill the trace and
    its older file up to ``max_bytes`` each; the oldest go where they do not
    fit. A source that is this trace under another name (a link, a mount,
    another spelling) is left alone, as is one in a RAM directory another user
    could reach; one that cannot be read stays where it is and is returned. The
    others are removed only once the trace holding their entries is written.
    The older file is written before the trace and removed only after it, so a
    write that fails half-way leaves every entry in a file or a source.
    """

    path = Path(path)
    candidates = [
        candidate
        for source in sources
        if readable(source) and not _same_place(source, path)
        for candidate in (older_path(source), Path(source))
        if candidate.is_file()
    ]
    if not candidates:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    limit = 2 * max_bytes
    lines = entries(older_path(path), limit) + entries(path, limit)
    found, unread = [], []
    for candidate in candidates:
        try:
            lines += entries(candidate, limit)
        except OSError:
            unread.append(candidate)
            continue
        found.append(candidate)
    if not found:
        return unread
    lines = [line for line in dict.fromkeys(lines) if len(line) < max_bytes]
    lines.sort(key=_at)
    kept = {"current": [], "older": []}
    for part in ("current", "older"):
        size = 0
        while lines and size + len(lines[-1]) + 1 <= max_bytes:
            size += len(lines[-1]) + 1
            kept[part].insert(0, lines.pop())
    if kept["older"]:
        _replace(older_path(path), kept["older"])
    _replace(path, kept["current"])
    if not kept["older"]:
        older_path(path).unlink(missing_ok=True)
    for candidate in found:
        candidate.unlink(missing_ok=True)
    return unread


def _whole(value):
    return None if value is None else round(float(value))


def _pack_temperatures(state):
    return [pack.temp_c for pack in getattr(state, "battery_packs", ()) or () if pack.temp_c is not None]


def _flagged(state):
    return any(getattr(state, name, None) for name in ("heat_state", "low_temp", "error_flag"))


def _slow(state):
    values = {name: getattr(state, name, None) for name in SLOW}
    values["soc"] = _whole(values["soc"])
    values["packs"] = [
        {"pack": pack.pack, "temp_c": _whole(pack.temp_c), "soc": _whole(pack.soc)}
        for pack in getattr(state, "battery_packs", ()) or ()
    ]
    return values


def _flow(state):
    return {name: getattr(state, name, None) for name in FLOW}


class FrostRecorder:
    """Records a device's cold spells and the EMS's writes meanwhile (module docstring)."""

    def __init__(self, place, *, clock=time.time, max_bytes=MAX_BYTES):
        self._place = place if callable(place) else (lambda: place)
        self._placed = None
        self._clock = clock
        self._max_bytes = max_bytes
        self._watched = {}
        self._failing = False
        self._unmoved = False
        self._broken = False

    def observe(self, name, state, report=None):
        """Take one fresh report of device ``name``: ``state`` as parsed, ``report`` as read."""

        self._guarded(self._observe, name, state, report)

    def wrote(self, name, properties, ok):
        """Take one write the EMS sent device ``name``, kept while the device is watched."""

        self._guarded(self._wrote, name, properties, ok)

    def _settle(self):
        placed = self._place()
        if placed != self._placed:
            previous, self._placed = self._placed, placed
            if not placed.enabled:
                self._watched.clear()
            log_event(logging.INFO, "frost_recorder", enabled=placed.enabled, path=str(placed.path))
            if previous is None or placed.path != previous.path:
                self._gather(placed)
        return placed.enabled

    def _gather(self, placed):
        target = placed.kept or placed.path
        try:
            unread = gather(target, placed.others, max_bytes=self._max_bytes)
        except OSError as exc:
            unread, error = [target], type(exc).__name__
        else:
            error = "unreadable"
        if not unread:
            self._unmoved = False
            return
        if not self._unmoved:
            log_event(logging.WARNING, "frost_trace_unmoved", path=str(unread[0]), error=error)
        self._unmoved = True

    def _guarded(self, step, *args):
        try:
            step(*args)
        except Exception as exc:
            if not self._broken:
                log_event(logging.WARNING, "frost_trace_failed", error=type(exc).__name__)
            self._broken = True

    def _observe(self, name, state, report):
        if not self._settle() or state is None:
            return
        temperatures = _pack_temperatures(state)
        watched = self._watched.get(name)
        cold_pack = any(value <= COLD_C for value in temperatures)
        now = self._clock()
        values = _slow(state)
        if watched is None:
            if cold_pack or _flagged(state):
                self._entry(name, "cold", now, state, values, report, cold_pack)
            return
        held_cold = watched["cold"] or cold_pack
        packs_warm = all(value >= WARM_C for value in temperatures) if temperatures else not held_cold
        if packs_warm and not _flagged(state):
            del self._watched[name]
            self._write({"at": now, "device": name, "event": "warm", "values": values, "flow": _flow(state), "report": report})
            return
        if values != watched["values"]:
            flagged = any(values[flag] != watched["values"][flag] for flag in FLAGS)
            self._entry(name, "change", now, state, values, report if flagged else None, held_cold)
        elif now - watched["at"] >= STILL_SECONDS:
            self._entry(name, "still", now, state, values, None, held_cold)
        else:
            watched["cold"] = held_cold

    def _wrote(self, name, properties, ok):
        if not self._settle() or name not in self._watched:
            return
        self._write({"at": self._clock(), "device": name, "event": "write", "properties": dict(properties), "ok": bool(ok)})

    def _entry(self, name, event, now, state, values, report, cold):
        self._watched[name] = {"at": now, "values": values, "cold": cold}
        entry = {"at": now, "device": name, "event": event, "values": values, "flow": _flow(state)}
        if report is not None:
            entry["report"] = report
        self._write(entry)

    def _write(self, entry):
        line = json.dumps(entry, separators=(",", ":"), sort_keys=True, default=str) + "\n"
        path = self._placed.path
        try:
            if self._placed.private:
                _private_dir(path.parent, create=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size + len(line) > self._max_bytes:
                os.replace(path, older_path(path))
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
            self._failing = False
        except OSError as exc:
            if not self._failing:
                log_event(logging.WARNING, "frost_trace_unwritten", path=str(path), error=type(exc).__name__)
            self._failing = True


def attach(recorder, devices):
    """Hand every write the EMS sends each of ``devices`` to ``recorder``."""

    for dev in devices:
        dev.write_observer = lambda properties, ok, name=dev.name: recorder.wrote(name, properties, ok)


def build(place, devices, *, enabled):
    """A recorder at ``place`` (``FrostRecorder``), attached to ``devices``; ``None`` where ``enabled`` is false (simulation, replay)."""

    if not enabled:
        return None
    recorder = FrostRecorder(place)
    attach(recorder, devices)
    return recorder

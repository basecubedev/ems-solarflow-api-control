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
the moment (``flow``). The file stays beside the runtime state, at most
``MAX_BYTES``, with one older file (``older_path``) beside it. Nothing here
raises into the control loop or a write to the hardware: a file that cannot
be written, or a report that cannot be read, is named once.

Import-side-effect-free.
"""

import json
import logging
import os
import time
from pathlib import Path

from ems.logging_utils import log_event

COLD_C = 2.0
WARM_C = 4.0
STILL_SECONDS = 600.0
MAX_BYTES = 2_000_000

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

    def __init__(self, path, *, clock=time.time, max_bytes=MAX_BYTES):
        self.path = Path(path)
        self._clock = clock
        self._max_bytes = max_bytes
        self._watched = {}
        self._failing = False
        self._broken = False

    def observe(self, name, state, report=None):
        """Take one fresh report of device ``name``: ``state`` as parsed, ``report`` as read."""

        self._guarded(self._observe, name, state, report)

    def wrote(self, name, properties, ok):
        """Take one write the EMS sent device ``name``, kept while the device is watched."""

        self._guarded(self._wrote, name, properties, ok)

    def _guarded(self, step, *args):
        try:
            step(*args)
        except Exception as exc:
            if not self._broken:
                log_event(logging.WARNING, "frost_trace_failed", error=type(exc).__name__)
            self._broken = True

    def _observe(self, name, state, report):
        if state is None:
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
        if name not in self._watched:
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
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_file() and self.path.stat().st_size + len(line) > self._max_bytes:
                os.replace(self.path, older_path(self.path))
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line)
            self._failing = False
        except OSError as exc:
            if not self._failing:
                log_event(logging.WARNING, "frost_trace_unwritten", path=str(self.path), error=type(exc).__name__)
            self._failing = True


def attach(recorder, devices):
    """Hand every write the EMS sends each of ``devices`` to ``recorder``."""

    for dev in devices:
        dev.write_observer = lambda properties, ok, name=dev.name: recorder.wrote(name, properties, ok)


def build(path, devices, *, enabled):
    """A recorder writing to ``path``, attached to ``devices``; ``None`` where ``enabled`` is false (simulation, replay)."""

    if not enabled:
        return None
    recorder = FrostRecorder(path)
    attach(recorder, devices)
    return recorder

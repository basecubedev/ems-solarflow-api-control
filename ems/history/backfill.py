# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recomputes the downsampled buckets from the raw data, once after their Flux changed.

A downsampling task aggregates only the window that just ended. When a task's
Flux changes -- an EMS update that carries more fields, such as the battery's
condition or the AC charging -- the coarser buckets hold the new fields from
then on, while the raw bucket held them all along, and a chart that reads a
coarser bucket shows them missing for the time before. The backfill closes that
gap once: it runs each downsampling step's own Flux over the time the raw
bucket still covers (the forecast's half-hour step, which is new, over the
time its 5-minute source covers), one piece at a time with a pause in between,
the first step first, so a later step reads what the earlier one just wrote.

The EMS's schema keeper runs it after each sync round. A step is recomputed
when the Flux it was last recomputed with is not the Flux the config asks for
now -- an installation that has never been recomputed counts as changed --,
when the keeper's sync had to create or bring up to date one of its tasks (a
task edited by hand, an InfluxDB restored from a backup), or when the step it
reads from was recomputed after it; not while one of its tasks is switched
off, nor the steps that read from it. The record in the data directory names,
for the InfluxDB it last recomputed, the Flux each step was recomputed with
and how far a running one has come, so a restart goes on where it stopped.
Running the same aggregation over a window again writes the same points, so a
piece run twice changes nothing.

Import-side-effect-free.
"""

import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone

from ems.config import FORECAST_BOUNDS, influx_duration_seconds
from ems.file_io import atomic_write_bytes
from ems.history import schema
from ems.history.confirmed_retention import target_of
from ems.logging_utils import log_event
from ems.paths import resolve_data_dir

BACKFILL_FILENAME = "influx-backfill.json"
FORMAT_VERSION = 1
MAX_SPAN_SECONDS = 92 * 86400
HALF_HOUR_MAX_SPAN_SECONDS = FORECAST_BOUNDS["history_days"][1] * 86400
PIECE_WINDOWS = 60
PIECE_MIN_SECONDS = 3600
PAUSE_SECONDS = 1.0
QUERY_TIMEOUT_SECONDS = 120
TASK_RANGE = "range(start: -task.every)"
DISCARD = "  |> filter(fn: (r) => false)"


def backfill_path(data_dir=None):
    """The record in the EMS data directory, or in ``data_dir`` when given."""
    return resolve_data_dir(data_dir) / BACKFILL_FILENAME


def fingerprint(tasks):
    """What a step's tasks compute, as a short digest of their Flux."""

    text = "\n\n".join(f"{name}\n{flux}" for name, flux in tasks)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _stamp(seconds):
    return datetime.fromtimestamp(int(seconds), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def piece_flux(flux, start, stop):
    """A task's Flux run once over ``[start, stop)``: without its task option, nothing read back.

    Each pipeline's output after ``to()`` is dropped, so the answer carries
    no rows; what counts is what ``to()`` wrote. A query, unlike a task, names
    each of its results, so every pipeline yields under its own name.
    """

    if TASK_RANGE not in flux:
        raise ValueError("the task's Flux reads no task range")
    lines = []
    pipelines = 0
    for line in flux.splitlines():
        if line.startswith("option task"):
            continue
        lines.append(line.replace(TASK_RANGE, f"range(start: {_stamp(start)}, stop: {_stamp(stop)})"))
        if line.strip().startswith("|> to("):
            pipelines += 1
            lines.append(DISCARD)
            lines.append(f'  |> yield(name: "piece{pipelines}")')
    return "\n".join(lines) + "\n"


def load(path):
    """The record, or an empty one when it is missing, unreadable or of another format.

    A part that does not have the record's shape -- a list for ``done``, a
    running step without its progress -- is left out, so the step it named
    is recomputed rather than the record failing every round.
    """

    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(record, dict) or record.get("version") != FORMAT_VERSION:
        return {}
    done = record.get("done")
    record["done"] = {step: print_ for step, print_ in done.items() if isinstance(print_, str)} if isinstance(done, dict) else {}
    running = record.get("running")
    if running is not None and not _running_valid(running):
        record.pop("running")
    return record


def _running_valid(running):
    if not isinstance(running, dict):
        return False
    if not all(isinstance(running.get(key), str) for key in ("step", "fingerprint")):
        return False
    numbers = [running.get(key) for key in ("start", "next", "stop")]
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in numbers):
        return False
    if not all(math.isfinite(value) for value in numbers):
        return False
    start, following, stop = numbers
    return start <= following <= stop


def _save(path, record):
    atomic_write_bytes(path, (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8"))


def _origin(influx_config, entry):
    """The bucket a step is recomputed back through.

    The operator's chain goes back as far as the raw bucket keeps, the only one
    that held every field all along. The forecast's half-hour step is new and
    reads the 5-minute bucket, which holds its fields for a year, so it goes
    back as far as that one keeps.
    """

    if entry == schema.half_hour_step(influx_config):
        return entry["source"]
    return "raw"


def _span(influx_config, entry):
    """How far back a step is recomputed: as far as its origin and the step itself keep.

    A step of the chain goes back ``MAX_SPAN_SECONDS`` at most; the half-hour
    step as far as the 5-minute bucket keeps, a year by default, and never
    further than the longest history the forecast learns from.
    """

    origin = _origin(influx_config, entry)
    spans = [MAX_SPAN_SECONDS if origin == "raw" else HALF_HOUR_MAX_SPAN_SECONDS]
    for key in (origin, entry["target"]):
        retention = schema.retention_seconds_for_bucket(influx_config, key)
        if retention:
            spans.append(retention)
    return min(spans)


def _window(entry):
    window = influx_duration_seconds(entry.get("window"))
    if window <= 0:
        raise ValueError(f"downsampling step {entry.get('target')!r} has no window")
    return window


def _earliest(influx_config, entry, now):
    """The first window of a step that the buckets still keep whole: no piece writes past a retention."""

    window = _window(entry)
    return math.ceil((now - _span(influx_config, entry)) / window) * window


def _piece(entry):
    """A piece's length: at least an hour and 60 windows, and always whole windows."""

    window = _window(entry)
    return window * max(PIECE_WINDOWS, math.ceil(PIECE_MIN_SECONDS / window))


def _plan(client, influx_config, entry, now):
    """Where a step's recomputation starts and stops; None when the raw bucket holds nothing to recompute.

    Both ends lie on the step's windows, so no piece splits a window.
    """

    window = _window(entry)
    span = _span(influx_config, entry)
    origin = schema.bucket_name(influx_config["bucket_prefix"], _origin(influx_config, entry))
    oldest = client.oldest_point_time(origin, span, timeout=QUERY_TIMEOUT_SECONDS)
    if oldest is None:
        return None
    start = max(math.ceil(oldest / window) * window, _earliest(influx_config, entry, now))
    stop = math.ceil(now / window) * window
    if stop <= start:
        return None
    return {"start": start, "stop": stop, "next": start}


def _stopped(stop, pause):
    """Pause between two pieces; whether ``stop`` asks the run to end."""

    if stop is None:
        if pause > 0:
            time.sleep(pause)
        return False
    return stop.wait(pause) if pause > 0 else stop.is_set()


def run(client, influx_config, path, *, kept=(), changed=(), stop=None, now=time.time, pause=PAUSE_SECONDS):
    """Recompute every step that needs it; returns the targets recomputed.

    ``kept`` names the tasks the sync left switched off, ``changed`` those it
    created or brought up to date. ``stop`` (an Event) ends the run between
    two pieces; the progress made is kept. A failed query raises, and the next
    run starts again from the piece that failed.
    """

    target = target_of(influx_config)
    record = load(path)
    if record.get("target") != target:
        record = {"version": FORMAT_VERSION, "target": target, "done": {}}
    done = record.setdefault("done", {})
    steps = schema.planned_steps(influx_config)
    touched = [entry["target"] for entry, tasks in steps if entry["target"] in done and any(name in changed for name, _flux in tasks)]
    for step in touched:
        done.pop(step)
    if touched:
        _save(path, record)
    blocked = set()
    recomputed = []
    for entry, tasks in steps:
        step = entry["target"]
        wanted = fingerprint(tasks)
        if entry.get("source") in blocked or any(name in kept for name, _flux in tasks):
            blocked.add(step)
            continue
        if done.get(step) == wanted:
            continue
        running = record.get("running")
        if not (isinstance(running, dict) and running.get("step") == step and running.get("fingerprint") == wanted):
            plan = _plan(client, influx_config, entry, now())
            if plan is None:
                done[step] = wanted
                record.pop("running", None)
                _save(path, record)
                continue
            running = {"step": step, "fingerprint": wanted, **plan}
            record["running"] = running
            _save(path, record)
            log_event(logging.INFO, "influx_backfill_started", step=step, start=_stamp(running["start"]), stop=_stamp(running["stop"]))
        running["stop"] = min(running["stop"], math.ceil(now() / _window(entry)) * _window(entry))
        running["next"] = min(max(running["next"], _earliest(influx_config, entry, now())), running["stop"])
        piece = _piece(entry)
        while running["next"] < running["stop"]:
            begin = running["next"]
            end = min(begin + piece, running["stop"])
            for _name, flux in tasks:
                client.run_flux(piece_flux(flux, begin, end), timeout=QUERY_TIMEOUT_SECONDS)
            running["next"] = end
            _save(path, record)
            if _stopped(stop, pause):
                return recomputed
        done[step] = wanted
        record.pop("running", None)
        for later, _tasks in steps:
            if later.get("source") == step:
                done.pop(later["target"], None)
        _save(path, record)
        recomputed.append(step)
        log_event(logging.INFO, "influx_backfill_finished", step=step, start=_stamp(running["start"]), stop=_stamp(running["stop"]))
    return recomputed

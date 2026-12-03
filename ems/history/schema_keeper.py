# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps the analytics schema in place from inside the running EMS.

The setup paths reconcile the InfluxDB schema once, and a fresh appliance
install does not reach that step at all: InfluxDB and the EMS start together,
InfluxDB's own setup creates only the raw bucket, and the downsampled buckets
and their tasks are never made. A sync that runs too early, or is killed, leaves
the same gap, and nothing ever asked again.

The keeper runs the safe ``schema.sync``: shortly after the EMS starts, again on
a widening ladder until InfluxDB accepts it, and then at a long interval, so a
bucket or task that goes missing later comes back. Safe means it creates what is
missing, brings the Flux of the EMS's own tasks up to date after an update, and
deletes nothing -- an appliance whose raw bucket has kept months of telemetry
forever keeps it until an operator syncs on purpose. A schema already in place
costs a handful of lookups and no writes.

One retention it does apply over older data: one the operator set in the
Admin and confirmed there, which the Admin records for it
(:mod:`ems.history.confirmed_retention`). The keeper applies exactly that
retention once the EMS runs the settings it belongs to and removes the entry;
as the EMS starts, :func:`drop_replaced_confirmations` removes the entries the
settings it read no longer ask for.

After each round it recomputes the downsampled buckets a changed Flux left
without their older readings (:mod:`ems.history.backfill`), when it was given
the record to keep that in.

Every schema write on the host takes the schema lock (``schema_sync_lock``), so
the keeper and an ``emsctl influx sync`` -- the operator's, or the Admin's
one-off -- never create the same task side by side. The keeper does not wait for
it: a held lock means a sync is already running, and it asks again shortly.

It is off when ``influxdb.auto_sync`` is false, works on its own thread, and
never raises into the control loop.
"""

import logging
import threading

from ems.file_io import FileLockTimeout
from ems.history import backfill, confirmed_retention, schema
from ems.logging_utils import log_event

FIRST_ATTEMPT_SECONDS = 20.0
RECHECK_SECONDS = 30 * 60.0
RETRY_SECONDS = (30.0, 60.0, 120.0, 300.0, 600.0)
# A board InfluxDB takes about half a minute to answer after a cold start, so
# the first refusals are expected and said at info level.
QUIET_FAILURES = 3
# Every failure up to here is logged; after it only every LOG_EVERY-th, which at
# the top of the ladder is one line an hour.
LOGGED_FAILURES = 5
LOG_EVERY = 6

SCHEMA_LOCK_FILENAME = "influx-schema.lock"

UNAUTHORIZED_HINT = (
    "InfluxDB does not accept the token, so the EMS cannot complete the "
    "analytics schema. It changes when InfluxDB's data is reset or restored; "
    "check influxdb.token or the secret file against the running InfluxDB."
)
FORBIDDEN_HINT = (
    "The InfluxDB token may not create buckets or tasks, so the EMS cannot "
    "complete the analytics schema. Use a token with write access to the "
    "organisation, or set influxdb.auto_sync to false and manage the schema "
    "by hand."
)
TASK_KEPT_HINT = (
    "A downsampling task is switched off. The EMS leaves a task switched off "
    "as it is; to switch it back on, run: python3 emsctl.py influx sync"
)
RETENTION_KEPT_HINT = (
    "The bucket keeps data longer than influxdb.retention says. Shortening it "
    "would delete the older data, so the EMS leaves it as it is. A retention "
    "shortened and confirmed in the Admin console is applied by itself; to "
    "apply this one, run: python3 emsctl.py influx sync"
)


def schema_lock_path():
    from ems.paths import resolve_data_dir

    return resolve_data_dir() / SCHEMA_LOCK_FILENAME


def schema_sync_lock(timeout):
    """The host-wide lock every schema write takes; FileLockTimeout once ``timeout`` passes."""

    from ems.file_io import exclusive_file_lock

    return exclusive_file_lock(str(schema_lock_path()), timeout=timeout)


def _refusal_status(exc):
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if status in (401, 403) else None


def _changes(report):
    """The actions of a sync report that changed something, as log fields."""

    fields = {}
    for section, action, key in (
        ("buckets", "created", "created_buckets"),
        ("buckets", "updated", "updated_buckets"),
        ("tasks", "created", "created_tasks"),
        ("tasks", "updated", "updated_tasks"),
    ):
        names = [entry["name"] for entry in report.get(section, []) if entry.get("action") == action]
        if names:
            fields[key] = ",".join(names)
    return fields


class InfluxSchemaKeeper:
    """Reconciles the analytics schema now, until it works, and then now and then."""

    def __init__(
        self,
        influx_config,
        *,
        client_factory=None,
        lock=schema_sync_lock,
        first_attempt_s=FIRST_ATTEMPT_SECONDS,
        confirmed_path=None,
        backfill_path=None,
        backfill_pause=backfill.PAUSE_SECONDS,
        forecast_wanted=None,
    ):
        self.config = influx_config
        self._forecast_wanted = forecast_wanted
        self._wake = threading.Event()
        self._reconciled = False
        self.confirmed_path = confirmed_path
        self.backfill_path = backfill_path
        self._backfill_pause = backfill_pause
        self._client_factory = client_factory
        self._lock = lock
        self._first_attempt_s = first_attempt_s
        self._stop = threading.Event()
        self._thread = None
        self._failures = 0
        self._refused = None
        self._kept_buckets = set()
        self._kept_tasks = set()
        self._unchecked_buckets = set()
        self._unsettled = set()
        self._refused_buckets = set()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="influx-schema-keeper", daemon=True)
        self._thread.start()

    def stop(self, timeout=2.0):
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            if not thread.is_alive():
                self._thread = None

    def wake(self):
        """Reconcile now rather than at the next round, as when the forecast was just switched on.

        Before the first round it does nothing: that round, ``first_attempt_s``
        after the start, reads the switch anyway, and InfluxDB starting beside
        the EMS is given that time.
        """

        if self._reconciled:
            self._wake.set()

    def _run(self):
        delay = self._first_attempt_s
        while True:
            self._wake.wait(delay)
            self._wake.clear()
            if self._stop.is_set():
                return
            delay = self.reconcile()

    def _planned(self):
        """The config this round syncs: with the forecast's parts only while ``forecast_wanted`` says it is on."""

        if self._forecast_wanted is None:
            return self.config
        try:
            wanted = bool(self._forecast_wanted())
        except Exception as exc:
            log_event(logging.WARNING, "influx_schema_forecast_state_unread", error=exc)
            wanted = False
        return schema.with_forecast_schema(self.config, wanted)

    def _build_client(self):
        if self._client_factory is not None:
            return self._client_factory()
        from ems.history.influx_client import HistoryInfluxClient
        from ems.influx_setup import (
            INFLUX_SYNC_REQUEST_TIMEOUT_SECONDS,
            runtime_influx_token,
            runtime_influx_url,
        )

        url = runtime_influx_url(self.config)
        token = runtime_influx_token(self.config)
        if not url or not token:
            return None
        return HistoryInfluxClient(
            url, self.config["org"], token, timeout=INFLUX_SYNC_REQUEST_TIMEOUT_SECONDS
        )

    def reconcile(self):
        """One round. Returns the seconds until the next one; never raises."""

        self._reconciled = True
        try:
            client = self._build_client()
            if client is None:
                return self._failed("no_token", "no InfluxDB URL or token yet")
            entries = self._confirmations()
            planned = self._planned()
            with self._lock(0):
                report = schema.sync(
                    client,
                    planned,
                    safe=True,
                    known_kept=frozenset(self._kept_buckets),
                    confirmed={name: entry.retention_seconds for name, entry in entries.items()},
                )
        except FileLockTimeout:
            return RETRY_SECONDS[0]
        except Exception as exc:
            status = _refusal_status(exc)
            if status is not None:
                return self._not_permitted(status)
            return self._failed(type(exc).__name__, str(exc))

        changes = _changes(report)
        if changes:
            log_event(logging.INFO, "influx_schema_synced", **changes)
        try:
            self._settle_confirmed(report, entries)
        except Exception as exc:
            log_event(logging.WARNING, "influx_schema_confirmed_retention_unsettled", error=exc)
        self._report_kept(report)
        self._failures = 0
        self._refused = None
        self._backfill(client, report, planned)
        return RECHECK_SECONDS

    def _backfill(self, client, report, planned):
        """Recompute the downsampled buckets a changed Flux left without their older readings; never raises."""

        if self.backfill_path is None:
            return
        kept = {task.get("name") for task in report.get("tasks", []) if task.get("action") == "kept"}
        changed = {task.get("name") for task in report.get("tasks", []) if task.get("action") in ("created", "updated")}
        try:
            backfill.run(
                client,
                planned,
                self.backfill_path,
                kept=kept,
                changed=changed,
                stop=self._stop,
                pause=self._backfill_pause,
            )
        except Exception as exc:
            log_event(logging.WARNING, "influx_backfill_failed", error=exc)

    def _confirmations(self):
        if self.confirmed_path is None:
            return {}
        return confirmed_retention.for_settings(
            confirmed_retention.confirmations(self.confirmed_path), self.config
        )

    def _settle_confirmed(self, report, entries):
        """Say what a confirmation applied, and remove the entries the buckets now carry."""

        done = {}
        for bucket in report.get("buckets", []):
            name = bucket.get("name")
            entry = entries.get(name)
            if entry is None or bucket.get("action") == "kept":
                continue
            done[name] = entry
            self._kept_buckets.discard(name)
            self._refused_buckets.discard(name)
            if bucket.get("confirmed") or name not in self._unsettled:
                log_event(
                    logging.INFO,
                    "influx_schema_confirmed_retention_applied",
                    bucket=name,
                    retention_seconds=entry.retention_seconds,
                    updated_now=bool(bucket.get("confirmed")),
                )
        if not done:
            return
        try:
            confirmed_retention.discard(self.confirmed_path, done)
        except Exception as exc:
            if set(done) - self._unsettled:
                log_event(
                    logging.WARNING,
                    "influx_schema_confirmed_retention_unsettled",
                    buckets=",".join(sorted(done)),
                    error=exc,
                )
            self._unsettled.update(done)
            return
        self._unsettled.difference_update(done)

    def _report_kept(self, report):
        """Say once per bucket and task what the safe sync leaves as it is."""

        for bucket in report.get("buckets", []):
            name = bucket.get("name")
            if bucket.get("action") != "kept":
                continue
            if bucket.get("reason") == "refused":
                if name not in self._refused_buckets:
                    self._refused_buckets.add(name)
                    log_event(
                        logging.WARNING,
                        "influx_schema_confirmed_retention_refused",
                        bucket=name,
                        retention_seconds=bucket.get("retention_seconds"),
                        error=bucket.get("error"),
                    )
                continue
            if name in self._kept_buckets:
                continue
            if bucket.get("reason") != "older_data":
                if name not in self._unchecked_buckets:
                    self._unchecked_buckets.add(name)
                    log_event(
                        logging.INFO,
                        "influx_schema_retention_unchecked",
                        bucket=name,
                        hint="Could not check the bucket for older data; asked again next round.",
                    )
                continue
            self._kept_buckets.add(name)
            log_event(
                logging.WARNING,
                "influx_schema_retention_kept",
                bucket=name,
                retention_seconds=bucket.get("live_retention_seconds"),
                configured_seconds=bucket.get("retention_seconds"),
                hint=RETENTION_KEPT_HINT,
            )
        tasks = [
            task.get("name")
            for task in report.get("tasks", [])
            if task.get("action") == "kept" and task.get("name") not in self._kept_tasks
        ]
        if tasks:
            self._kept_tasks.update(tasks)
            log_event(logging.WARNING, "influx_schema_task_kept", tasks=",".join(tasks), hint=TASK_KEPT_HINT)

    def _retry_delay(self):
        return RETRY_SECONDS[min(self._failures, len(RETRY_SECONDS)) - 1]

    def _failed(self, error, detail):
        self._failures += 1
        delay = self._retry_delay()
        if self._failures <= LOGGED_FAILURES or self._failures % LOG_EVERY == 0:
            log_event(
                logging.INFO if self._failures <= QUIET_FAILURES else logging.WARNING,
                "influx_schema_sync_failed",
                error=error,
                detail=detail,
                attempt=self._failures,
                retry_in_s=int(delay),
            )
        return delay

    def _not_permitted(self, status):
        if self._refused != status:
            self._refused = status
            log_event(
                logging.WARNING,
                "influx_schema_sync_not_permitted",
                status=status,
                hint=UNAUTHORIZED_HINT if status == 401 else FORBIDDEN_HINT,
            )
        self._failures = len(RETRY_SECONDS)
        return RETRY_SECONDS[-1]


def drop_replaced_confirmations(influx_config, settings_read_at, path=None):
    """Remove the confirmed retentions the settings the EMS started with do not ask for.

    Called once as the EMS starts on real hardware, whether or not analytics is
    on: an entry confirmed before ``settings_read_at`` for other settings would
    otherwise wait for them, and apply when they come back without anyone
    confirming it again. Never raises.
    """

    try:
        dropped = confirmed_retention.drop_replaced(
            path or confirmed_retention.confirmed_path(), influx_config, settings_read_at
        )
    except Exception as exc:
        log_event(logging.WARNING, "influx_schema_confirmed_retention_unsettled", error=exc)
        return
    for name, entry in sorted(dropped.items()):
        log_event(
            logging.INFO,
            "influx_schema_confirmed_retention_dropped",
            bucket=name,
            retention_seconds=entry.retention_seconds,
        )


def start_schema_keeper(influx_config, forecast_wanted=None):
    """Start a keeper when the config allows one. Returns it, or None; never raises.

    ``forecast_wanted`` answers, each round, whether the forecast is on; its
    buckets and task are made only then (``schema.with_forecast_schema``).
    """

    if not schema.unattended_sync_wanted(influx_config):
        return None
    try:
        keeper = InfluxSchemaKeeper(
            influx_config,
            confirmed_path=confirmed_retention.confirmed_path(),
            backfill_path=backfill.backfill_path(),
            forecast_wanted=forecast_wanted,
        )
        keeper.start()
    except Exception as exc:
        log_event(logging.WARNING, "influx_schema_keeper_start_failed", error=exc)
        return None
    return keeper

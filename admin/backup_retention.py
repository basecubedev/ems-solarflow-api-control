# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep the newest backups of each kind: automatic ones by count, full ones all by count.

The Cleanup feature (:mod:`admin.cleanup`) names how many backups of each kind
stay. Two rules decide which are counted.

*A backup made by hand stays.* Of the config, database and InfluxDB backups
only automatic ones are counted: an archive whose name says ``auto`` (made
before an update, or when the EMS brought the settings file up to date) or
``rollback`` (made before a restore), and one the Admin console recorded as
its own in ``backup-origins.json`` (before an update, before an InfluxDB
upgrade). The running EMS makes an update's backup with its own ``emsctl``;
one from before ``backup create --purpose`` names it ``manual`` like one made
on the Backups page, so the Admin records every update's backup when it sees
it made; an update's backup from before this record existed stays as made by
hand. A full backup, a set of archives the Backups page makes and
nothing else does, is counted whoever made it: the sets are the largest and
are only ever made by hand.

*Never a way back.* An archive the caller names as protected (the backup an
InfluxDB upgrade's way back restores) stays, and so does a set holding one.
Counting is newest first, so the backup an update or a restore just made is
always among those kept while the number is at least 1; 0 keeps every backup
of its kind.

Import-side-effect-free.
"""

import json
from pathlib import Path

from admin.cleanup import BACKUP_KINDS
from ems import backup as backup_mod
from ems.file_io import atomic_write_bytes

ORIGINS_FILE = "backup-origins.json"
AUTOMATIC_PURPOSES = frozenset({"auto", "rollback"})
ORIGIN_UPDATE = "update"
ORIGIN_INFLUXDB_UPGRADE = "influxdb_upgrade"


class BackupOrigins:
    """The archives the Admin console made on its own, by name, in its data directory."""

    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        """``{name: origin}``; ``{}`` when there is no record or it cannot be read."""

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return {}
        archives = data.get("archives") if isinstance(data, dict) else None
        if not isinstance(archives, dict):
            return {}
        return {str(name): str(origin) for name, origin in archives.items() if isinstance(name, str)}

    def record(self, name, origin):
        """Note ``name`` as made by the Admin for ``origin``; a name that is no archive name is ignored."""

        name = Path(str(name or "")).name
        if backup_mod.parse_backup_archive_name(name) is None:
            return
        archives = self.read()
        archives[name] = origin
        self._write(archives)

    def forget(self, names):
        gone = set(names)
        archives = self.read()
        kept = {name: origin for name, origin in archives.items() if name not in gone}
        if kept != archives:
            self._write(kept)

    def _write(self, archives):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"archives": archives}, indent=2, sort_keys=True) + "\n"
        atomic_write_bytes(str(self.path), payload.encode("utf-8"))


def _newest_first(items):
    return sorted(items, key=lambda item: item[0], reverse=True)


def plan_backup_removals(names, sets, *, keep, origins=None, protected=()):
    """``(archive names, set ids)`` that may be removed, oldest last kept.

    ``names`` are the archive names in the backup directory, ``sets`` the full
    backups (``{"id", "created_at", "archives": [{"name"}]}``), ``keep`` the
    number per kind of :data:`admin.cleanup.BACKUP_KINDS`.
    """

    origins = origins or {}
    protected = {str(name) for name in protected if name}
    in_sets = set()
    full = []
    for record in sets or ():
        members = {entry.get("name") for entry in record.get("archives") or () if isinstance(entry, dict) and entry.get("name")}
        in_sets |= members
        full.append((str(record.get("created_at") or ""), str(record.get("id") or ""), members))
    removable_sets = []
    budget = keep.get("full", 0)
    if budget:
        for _created, set_id, members in _newest_first(full)[budget:]:
            if set_id and not members & protected:
                removable_sets.append(set_id)
    by_kind = {kind: [] for kind in BACKUP_KINDS if kind != "full"}
    for name in names or ():
        if name in in_sets or name in protected:
            continue
        parsed = backup_mod.parse_backup_archive_name(name)
        if parsed is None or parsed["backup_type"] not in by_kind:
            continue
        if parsed["backup_purpose"] not in AUTOMATIC_PURPOSES and name not in origins:
            continue
        by_kind[parsed["backup_type"]].append((parsed["timestamp"], name))
    removable = []
    for kind, entries in by_kind.items():
        budget = keep.get(kind, 0)
        if budget:
            removable.extend(name for _timestamp, name in _newest_first(entries)[budget:])
    return sorted(removable), removable_sets


class BackupRetentionService:
    """Remove the backups beyond the Cleanup feature's numbers. Never raises; reports what it did.

    Fail-closed: when what must stay cannot be named, nothing is removed, and
    while a restore or an InfluxDB job holds ``lock`` (a callable naming the
    lock they take), nothing either: such a job may be reading an archive the
    count would remove, so the run holds the lock while it removes.
    """

    def __init__(self, *, store, settings, origins, protected=None, on_event=None, lock=None):
        self._store = store
        self._settings = settings
        self._origins = origins
        self._protected = protected
        self._on_event = on_event
        self._lock = lock

    def run(self):
        result = {"removed": [], "removed_sets": [], "skipped": None}
        try:
            settings = self._settings()
            if not settings.enabled:
                result["skipped"] = "cleanup_off"
                return self._emit(result)
            lock = self._lock() if callable(self._lock) else None
            protected = set(self._protected()) if callable(self._protected) else set()
        except Exception as exc:  # noqa: BLE001 - what must stay is unknown, so nothing goes
            result["skipped"] = f"protection_unreadable: {exc}"
            return self._emit(result)
        if lock is not None and not lock.acquire(blocking=False):
            result["skipped"] = "backup_job_running"
            return self._emit(result)
        try:
            return self._remove(result, settings, protected)
        finally:
            if lock is not None:
                lock.release()

    def _remove(self, result, settings, protected):
        try:
            store = self._store()
            names = store.archive_names()
            sets = store.list_sets()
        except Exception as exc:  # noqa: BLE001 - a listing that fails removes nothing
            result["skipped"] = f"listing_failed: {exc}"
            return self._emit(result)
        archives, set_ids = plan_backup_removals(
            names, sets, keep=settings.backups, origins=self._origins.read(), protected=protected
        )
        for set_id in set_ids:
            try:
                removed = store.delete_set(set_id, "metadata_and_archives")
            except Exception:  # noqa: BLE001 - housekeeping never fails what it follows
                continue
            result["removed_sets"].append(set_id)
            result["removed"].extend(removed.get("removed_archives") or [])
        for name in archives:
            try:
                store.delete_archive_named(name)
            except Exception:  # noqa: BLE001 - housekeeping never fails what it follows
                continue
            result["removed"].append(name)
        try:
            self._origins.forget(result["removed"])
        except Exception:  # noqa: BLE001 - a stale origin names nothing that is still there
            pass
        return self._emit(result)

    def _emit(self, result):
        if callable(self._on_event):
            try:
                self._on_event(result)
            except Exception:  # noqa: BLE001 - reporting never fails the cleanup
                pass
        return result

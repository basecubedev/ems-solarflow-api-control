# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Cleanup feature's backup numbers: the newest automatic backups of each kind stay, and the newest full ones.

A backup made by hand on the Backups page stays, except a full backup; the
backup an InfluxDB way back restores always stays.
"""

import pytest

from admin.backup_retention import (
    ORIGIN_UPDATE,
    BackupOrigins,
    BackupRetentionService,
    plan_backup_removals,
)
from admin.cleanup import CleanupSettings

pytestmark = [
    pytest.mark.admin,
    pytest.mark.backup_restore,
    pytest.mark.unit,
]

KEEP = {"full": 1, "config": 2, "databases": 1, "influxdb": 1}


def _name(kind, purpose, day):
    return f"ems-{kind}-{purpose}-2026-12-{day:02d}-120000.tar.gz"


def _set(set_id, day, *names):
    return {"id": set_id, "created_at": f"2026-12-{day:02d}T12:00:00Z", "archives": [{"name": name} for name in names]}


def test_the_newest_automatic_backups_of_each_kind_stay_and_those_made_by_hand_are_not_counted():
    names = [
        _name("config", "auto", 1), _name("config", "rollback", 2), _name("config", "auto", 3),
        _name("config", "manual", 4), _name("databases", "rollback", 5), _name("databases", "rollback", 6),
        _name("influxdb", "manual", 7),
    ]

    archives, sets = plan_backup_removals(names, [], keep=KEEP)

    assert (archives, sets) == ([_name("config", "auto", 1), _name("databases", "rollback", 5)], [])


def test_an_update_backup_the_admin_recorded_counts_as_automatic_and_an_unrecorded_one_stays():
    recorded, older = _name("config", "manual", 3), _name("config", "manual", 1)
    names = [older, _name("config", "auto", 2), recorded, _name("config", "auto", 4)]

    archives, _sets = plan_backup_removals(names, [], keep=KEEP, origins={recorded: ORIGIN_UPDATE})

    assert archives == [_name("config", "auto", 2)]


def test_full_backups_are_counted_whoever_made_them_and_their_archives_are_not_counted_again():
    old = _set("old", 1, _name("config", "manual", 1), _name("databases", "manual", 1))
    new = _set("new", 9, _name("config", "manual", 9), _name("databases", "manual", 9))
    names = [_name("config", "manual", 1), _name("databases", "manual", 1), _name("config", "manual", 9), _name("databases", "manual", 9), _name("config", "auto", 5)]

    archives, sets = plan_backup_removals(names, [old, new], keep={**KEEP, "config": 1})

    assert (archives, sets) == ([], ["old"])


def test_the_backup_a_way_back_restores_stays_and_so_does_a_full_backup_that_holds_it():
    way_back = _name("influxdb", "manual", 1)
    names = [way_back, _name("influxdb", "auto", 2), _name("influxdb", "rollback", 3)]
    old = _set("old", 1, _name("config", "manual", 1), way_back)

    archives, sets = plan_backup_removals(names, [old, _set("new", 9)], keep=KEEP, origins={way_back: "influxdb_upgrade"}, protected={way_back})

    assert (archives, sets) == ([_name("influxdb", "auto", 2)], [])


def test_zero_keeps_every_backup_of_its_kind_and_a_name_no_backup_has_is_left_alone():
    names = [_name("config", "auto", day) for day in range(1, 6)] + ["ems-unknown-auto-2026-12-01-120000.tar.gz", "notes.txt"]

    assert plan_backup_removals(names, [_set("a", 1), _set("b", 2)], keep={kind: 0 for kind in KEEP}) == ([], [])


class _Store:
    def __init__(self, names, sets=()):
        self.names = list(names)
        self.sets = list(sets)
        self.deleted = []

    def archive_names(self):
        return list(self.names)

    def list_sets(self):
        return list(self.sets)

    def delete_archive_named(self, name):
        self.deleted.append(name)
        self.names.remove(name)

    def delete_set(self, set_id, mode):
        record = next(item for item in self.sets if item["id"] == set_id)
        removed = [entry["name"] for entry in record["archives"]]
        self.deleted.append((set_id, mode))
        return {"removed_archives": removed}


def _retention(store, origins, settings=None, protected=lambda: set()):
    return BackupRetentionService(store=lambda: store, settings=lambda: settings or CleanupSettings(backups=dict(KEEP)), origins=origins, protected=protected)


def test_the_service_removes_what_the_plan_names_and_forgets_their_origins(tmp_path):
    origins = BackupOrigins(tmp_path / "backup-origins.json")
    recorded = _name("config", "manual", 1)
    origins.record(recorded, ORIGIN_UPDATE)
    store = _Store([recorded, _name("config", "auto", 2), _name("config", "auto", 3)], [_set("old", 1, "x"), _set("new", 2, "y")])

    result = _retention(store, origins).run()

    assert store.deleted == [("old", "metadata_and_archives"), recorded]
    assert result["removed"] == ["x", recorded] and result["removed_sets"] == ["old"]
    assert origins.read() == {}


def test_nothing_is_removed_with_the_feature_off_or_when_what_must_stay_cannot_be_named(tmp_path):
    origins = BackupOrigins(tmp_path / "backup-origins.json")
    store = _Store([_name("config", "auto", day) for day in range(1, 6)])

    def unreadable():
        raise ValueError("influxdb-upgrade.json cannot be read")

    assert _retention(store, origins, settings=CleanupSettings(enabled=False)).run()["skipped"] == "cleanup_off"
    assert "cannot be read" in _retention(store, origins, protected=unreadable).run()["skipped"]
    assert store.deleted == []


def test_the_origins_record_only_archive_names_and_survive_an_unreadable_file(tmp_path):
    origins = BackupOrigins(tmp_path / "backup-origins.json")
    origins.record("/app/data/backups/" + _name("config", "manual", 1), ORIGIN_UPDATE)
    origins.record("notes.txt", ORIGIN_UPDATE)

    assert origins.read() == {_name("config", "manual", 1): ORIGIN_UPDATE}
    (tmp_path / "backup-origins.json").write_text("{not json", encoding="utf-8")
    assert origins.read() == {}


def test_a_backup_made_on_the_backups_page_runs_the_cleanup_and_a_failed_one_does_not(monkeypatch):
    from admin import backup_restore
    from admin.backup_restore import BackupRestoreService

    ran = []
    service = BackupRestoreService(after_backup=lambda: ran.append("cleanup"))
    monkeypatch.setattr(service, "_env", lambda: type("Env", (), {"display_backup_dir": lambda self: "data/backups"})())
    monkeypatch.setattr(service, "_create_single", lambda env, steps, scope, password: {"ok": True})
    service.create_backup({"scope": "config"})

    def failing(env, steps, scope, password):
        raise backup_restore.BackupRestoreError("disk full")

    monkeypatch.setattr(service, "_create_single", failing)
    assert service.create_backup({"scope": "config"})["ok"] is False
    assert ran == ["cleanup"]


def test_an_update_backup_is_noted_as_made_by_the_update(tmp_path):
    from tests.test_admin_guided_upgrade import ALL_OPTIONS, TAG, _control_migration_config, _executor_for

    executor = _executor_for(tmp_path, _control_migration_config())
    made = []
    executor.on_backup = made.append
    _rejection, run_context = executor.preflight(TAG, ALL_OPTIONS, confirm=True)

    failure, _preparation = executor.prepare_alignment(run_context)

    assert failure is None
    assert len(made) == 1 and made[0].endswith(".tar.gz")


def test_no_backup_is_removed_while_a_restore_or_an_influxdb_job_runs(tmp_path):
    import threading

    held = threading.Lock()
    removed = []
    store = type("Store", (), {
        "archive_names": lambda self: [f"ems-config-auto-2026-12-{day:02d}-120000.tar.gz" for day in range(1, 20)],
        "list_sets": lambda self: [],
        "delete_archive_named": lambda self, name: removed.append(name),
    })()
    service = BackupRetentionService(
        store=lambda: store, settings=lambda: CleanupSettings(), origins=BackupOrigins(tmp_path / "o.json"), lock=lambda: held,
    )
    held.acquire()

    assert service.run()["skipped"] == "backup_job_running"
    assert removed == []
    held.release()
    service.run()
    assert len(removed) == 9 and not held.locked()

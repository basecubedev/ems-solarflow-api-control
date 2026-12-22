# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Cleanup feature: its settings, and the image cleanup they set.

Discussion #514: a small disk filled with old images until an update's backup
failed. The cleanup keeps a number of EMS and Admin builds and, separately, of
InfluxDB images, never the running one or a way back.
"""

import pytest

from admin.admin_update import ADMIN_IMAGE_REPO, EMS_IMAGE_REPO
from admin.cleanup import DEFAULT_BACKUPS, CleanupSettings
from admin.image_retention import ImageRetentionService, plan_removals
from tests.test_admin_image_retention import _FakeDocker, _series

pytestmark = [
    pytest.mark.admin,
    pytest.mark.maintenance,
    pytest.mark.unit,
]


def _influx(tag, created, image_id=None):
    return {"repository": "influxdb", "digest": image_id or f"sha256:influx{tag}", "created": created, "tag": tag}


def test_a_config_without_the_section_cleans_up_as_the_defaults_say():
    settings = CleanupSettings.from_config({})
    assert (settings.enabled, settings.keep_builds, settings.keep_influxdb_images, settings.min_free_space_gb) == (True, 5, 2, 1)
    assert settings.backups == DEFAULT_BACKUPS == {"full": 5, "config": 10, "databases": 5, "influxdb": 3}
    assert settings.min_free_bytes == 1_000_000_000


def test_a_value_out_of_range_or_of_another_type_falls_back_to_its_default_and_zero_is_kept():
    settings = CleanupSettings.from_config({"cleanup": {
        "enabled": False, "keep_builds": 0, "keep_influxdb_images": 21, "min_free_space_gb": "2",
        "backups": {"full": 0, "config": True, "databases": 101, "influxdb": 7},
    }})
    assert (settings.enabled, settings.keep_builds, settings.keep_influxdb_images, settings.min_free_space_gb) == (False, 0, 2, 1)
    assert settings.backups == {"full": 0, "config": 10, "databases": 5, "influxdb": 7}
    assert CleanupSettings.from_config({"cleanup": {"min_free_space_gb": 2.5}}).min_free_bytes == 2_500_000_000


def test_each_repository_keeps_its_own_number_and_zero_keeps_all():
    images = [*_series(ADMIN_IMAGE_REPO, 6), *_series(EMS_IMAGE_REPO, 6)]

    removals = plan_removals(images, keep={ADMIN_IMAGE_REPO: 2, EMS_IMAGE_REPO: 0})

    assert removals == [image["digest"] for image in _series(ADMIN_IMAGE_REPO, 4)]


def test_only_influxdb_images_tagged_with_a_2x_version_are_candidates_and_a_tag_protects():
    images = [
        _influx("2.7.10", "2026-01-01"), _influx("2.7.11", "2026-02-01"), _influx("2.8.0", "2026-03-01"),
        _influx("latest", "2025-01-01"), _influx("1.8.10", "2025-01-02"), _influx("<none>", "2025-01-03"),
        _influx("2.7-alpine", "2025-01-04"),
    ]

    assert plan_removals(images, keep={"influxdb": 2}) == ["sha256:influx2.7.10"]
    assert plan_removals(images, protected_digests={"influxdb:2.7.10"}, keep={"influxdb": 2}) == ["sha256:influx2.7.11"]


def _service(docker, settings, influxdb_protected=lambda: {"influxdb:2.8.0"}):
    return ImageRetentionService(docker=docker, settings=lambda: settings, influxdb_protected=influxdb_protected)


def test_the_settings_say_how_many_builds_and_influxdb_images_stay():
    docker = _FakeDocker({
        ADMIN_IMAGE_REPO: _series(ADMIN_IMAGE_REPO, 4),
        "influxdb": [_influx("2.7.10", "2026-01-01"), _influx("2.7.11", "2026-02-01"), _influx("2.8.0", "2026-03-01")],
    })

    result = _service(docker, CleanupSettings(keep_builds=2, keep_influxdb_images=1)).run()

    assert docker.listed == [ADMIN_IMAGE_REPO, EMS_IMAGE_REPO, "influxdb"]
    assert set(result["removed"]) == {*[image["digest"] for image in _series(ADMIN_IMAGE_REPO, 2)], "sha256:influx2.7.10", "sha256:influx2.7.11"}


def test_with_the_feature_off_nothing_is_listed_or_removed():
    docker = _FakeDocker({ADMIN_IMAGE_REPO: _series(ADMIN_IMAGE_REPO, 20)})

    result = _service(docker, CleanupSettings(enabled=False)).run()

    assert (docker.listed, docker.removed, result["skipped"]) == ([], [], "cleanup_off")


def test_influxdb_is_left_alone_when_its_images_to_keep_cannot_be_named_but_the_builds_are_cleaned():
    def unreadable():
        raise ValueError("influxdb-upgrade.json cannot be read")

    docker = _FakeDocker({ADMIN_IMAGE_REPO: _series(ADMIN_IMAGE_REPO, 7), "influxdb": [_influx("2.7.10", "2026-01-01"), _influx("2.8.0", "2026-03-01")]})

    result = _service(docker, CleanupSettings(keep_influxdb_images=1), influxdb_protected=unreadable).run()

    assert "influxdb" not in docker.listed
    assert "cannot be read" in result["influxdb_skipped"]
    assert len(result["removed"]) == 2


def test_zero_influxdb_images_keeps_every_one_and_never_lists_them():
    docker = _FakeDocker({"influxdb": [_influx("2.7.10", "2026-01-01"), _influx("2.8.0", "2026-03-01")]})

    _service(docker, CleanupSettings(keep_influxdb_images=0)).run()

    assert "influxdb" not in docker.listed


def test_the_admin_keeps_the_influxdb_image_the_compose_file_runs_and_those_an_upgrade_names(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from admin import server

    compose = tmp_path / "docker-compose.yml"
    compose.write_text("services:\n  influxdb:\n    image: influxdb:2.8.0\n", encoding="utf-8")
    monkeypatch.setattr(server, "detect_install_context", lambda: SimpleNamespace(compose_exists=True, compose_path=compose))
    monkeypatch.setattr(server, "influx_target_image", lambda: "influxdb:2.8.1")

    assert server._influxdb_images_to_keep(tmp_path) == {"influxdb:2.8.0", "influxdb:2.8.1"}

    record = {"version": 1, "state": "upgraded", "from_image": "influxdb:2.7.11", "to_image": "influxdb:2.8.0", "buckets": [], "tasks": [], "backup": "ems-influxdb-manual-x.tar.gz", "kept": []}
    (tmp_path / "influxdb-upgrade.json").write_text(json.dumps(record), encoding="utf-8")
    assert server._influxdb_images_to_keep(tmp_path) == {"influxdb:2.7.11", "influxdb:2.8.0", "influxdb:2.8.1"}

    compose.write_text("services:\n  ems:\n    image: ghcr.io/basecubedev/ems:latest\n", encoding="utf-8")
    with pytest.raises(ValueError, match="names no InfluxDB image"):
        server._influxdb_images_to_keep(tmp_path)


def _guard(settings, free, cleanups=()):
    from admin.cleanup import SpaceGuard

    return SpaceGuard(settings=lambda: settings, free_bytes=free, cleanups=cleanups)


def test_the_guard_cleans_up_first_and_lets_an_update_go_on_with_enough_space():
    ran = []
    guard = _guard(CleanupSettings(), lambda: 3_000_000_000, cleanups=(lambda: ran.append("images"),))

    assert guard.check() is None
    assert ran == ["images"]


def test_too_little_space_after_the_cleanup_says_how_much_is_free_and_needed():
    free = iter([400_000_000])
    guard = _guard(CleanupSettings(min_free_space_gb=1.5), lambda: next(free))

    assert guard.check() == (
        "Only 0.4 GB are free on the device and an update needs 1.5 GB (Cleanup: Free space an update needs). "
        "Remove old backups on the Backups page or free space otherwise, then try again."
    )


def test_a_failing_cleanup_an_unreadable_disk_a_zero_minimum_or_the_feature_off_let_an_update_go_on():
    def broken():
        raise OSError("docker gone")

    def unreadable():
        raise OSError("no such directory")

    ran = []
    assert _guard(CleanupSettings(), lambda: 10, cleanups=(broken,)).check() is not None
    assert _guard(CleanupSettings(), unreadable).check() is None
    assert _guard(CleanupSettings(min_free_space_gb=0), lambda: 10).check() is None
    assert _guard(CleanupSettings(enabled=False), lambda: 10, cleanups=(lambda: ran.append(1),)).check() is None
    assert ran == []


def test_an_update_too_big_for_the_disk_is_refused_before_anything_is_downloaded(tmp_path):
    from admin.system_alignment import SystemAlignmentError
    from tests.test_admin_system_alignment import _service

    service, *_ = _service(tmp_path)
    resolved = []
    service._resolver.resolve = lambda tag: resolved.append(tag)
    service._space_check = lambda: "Only 0.4 GB are free"

    with pytest.raises(SystemAlignmentError) as refused:
        service.validate_upgrade_target(requested_tag="v0.8.0")

    assert (refused.value.code, refused.value.message, resolved) == ("not_enough_space", "Only 0.4 GB are free", [])


def test_the_preflight_stops_before_the_backup_when_the_space_is_gone(tmp_path):
    from tests.test_admin_guided_upgrade import ALL_OPTIONS, TAG, _control_migration_config, _executor_for

    executor = _executor_for(tmp_path, _control_migration_config())
    executor.space_check = lambda: "Only 0.4 GB are free"
    rejection, run_context = executor.preflight(TAG, ALL_OPTIONS, confirm=True)
    assert rejection is None

    failure, preparation = executor.prepare_alignment(run_context)

    assert preparation is None
    steps = {step["id"]: step for step in failure["steps"]}
    assert (steps["preflight"]["status"], steps["preflight"]["detail"]) == ("error", "Only 0.4 GB are free")
    assert "backup" not in steps


class _Retention:
    def __init__(self):
        self.calls = []

    def run(self, *, also_protected=()):
        self.calls.append(set(also_protected))


def test_the_previous_build_stays_through_the_cleanup_before_an_update_and_without_its_record_nothing_goes(tmp_path):
    from admin.image_retention import PreviousBuildStore, ProtectionUnreadable
    from tests.test_admin_system_alignment import _service

    retention = _Retention()
    service, *_ = _service(tmp_path, image_retention=retention)
    store = PreviousBuildStore(tmp_path / "state" / "previous-known-good.json")

    service.clean_up_images()
    service._previous_build = store
    service.clean_up_images()
    assert retention.calls == []

    store.write({"sha256:previous-admin", "sha256:previous-ems"})
    service.clean_up_images()
    assert retention.calls == [{"sha256:previous-admin", "sha256:previous-ems"}]

    store.path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ProtectionUnreadable):
        store.read()
    service.clean_up_images()
    assert len(retention.calls) == 1


def test_recording_a_known_good_build_keeps_the_one_before_it_for_the_next_cleanup(tmp_path):
    from types import SimpleNamespace

    from admin.image_retention import PreviousBuildStore
    from tests.test_admin_system_alignment import _build, _service

    retention = _Retention()
    service, _transitions, known_good, _launched = _service(tmp_path, image_retention=retention)
    service._previous_build = PreviousBuildStore(tmp_path / "state" / "previous-known-good.json")
    record = SimpleNamespace(compatibility_mode="modern_paired", resource_strategy="embedded")
    first = _build()
    service._record_known_good(first, record)
    assert service._previous_build.read() == set()

    second = _build(tag="v0.8.1", admin_digest="sha256:admin-081")
    service._record_known_good(second, record)

    kept = service._previous_build.read()
    assert first.admin_digest in kept
    assert retention.calls[-1] == kept


def test_the_way_back_changes_only_with_the_known_good_build_and_a_stale_one_is_dropped(tmp_path):
    from admin.image_retention import PreviousBuildStore
    from tests.test_admin_system_alignment import _build, _service

    service, *_ = _service(tmp_path, image_retention=_Retention())
    store = PreviousBuildStore(tmp_path / "state" / "previous-known-good.json")
    service._previous_build = store
    first, second = _build(), _build(tag="v0.8.1", admin_digest="sha256:admin-081")
    modes = {"compatibility_mode": "modern_paired", "resource_strategy": "embedded"}
    service._write_known_good(first, **modes)
    service._write_known_good(second, **modes)
    way_back = store.read()

    service._write_known_good(second, **modes)
    assert store.read() == way_back

    service._outgoing_known_good_digests = lambda: None
    service._write_known_good(first, **modes)
    assert store.read() is None

    service._outgoing_known_good_digests = lambda: {"sha256:old"}

    def unwritable(_digests):
        raise OSError("No space left on device")

    store.write({"sha256:stale"})
    store.write = unwritable
    service._write_known_good(second, **modes)
    assert not store.path.exists()

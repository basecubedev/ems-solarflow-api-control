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

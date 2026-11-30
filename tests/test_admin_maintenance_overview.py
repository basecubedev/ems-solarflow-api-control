# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only Maintenance overview tests (no hardware/network/Docker required)."""

import json

import pytest

from admin.container_names import DEFAULT_EMS_CONTAINER, DEFAULT_INFLUX_CONTAINER
from admin.maintenance import (
    PARTIAL_INSTALL_WARNING,
    run_maintenance_overview,
)

pytestmark = [
    pytest.mark.admin,
    pytest.mark.maintenance,
    pytest.mark.integration,
    pytest.mark.simulation,
]


COMPOSE_TEXT = """
services:
  ems:
    image: ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1
    container_name: ems-solarflow-api-control
  influxdb:
    image: influxdb:2.7
    container_name: ems-influxdb
"""


class FakeDocker:
    """Records every Docker call so tests can assert no mutation happens."""

    def __init__(self, ready=True, containers=None, raise_on_probe=False):
        self._ready = ready
        self._containers = containers or {}
        self._raise_on_probe = raise_on_probe
        self.calls = []

    def probe(self):
        self.calls.append(("probe",))
        if self._raise_on_probe:
            raise RuntimeError("docker exploded")
        if not self._ready:
            return {
                "state": "socket_missing",
                "code": "docker_socket_not_mounted",
                "message": "The Docker socket is not mounted.",
                "server_version": None,
            }
        return {
            "state": "ready",
            "code": None,
            "message": "Docker is available.",
            "server_version": "24.0.7",
        }

    def inspect_container(self, name):
        self.calls.append(("inspect_container", name))
        return self._containers.get(name)


def _standard_install(base_dir):
    (base_dir / "config").mkdir()
    (base_dir / "config" / "config.json").write_text(
        json.dumps({"dashboard": {"port": 8080}}), encoding="utf-8"
    )
    (base_dir / "data").mkdir()
    (base_dir / "docker-compose.yml").write_text(COMPOSE_TEXT, encoding="utf-8")


def test_the_overview_says_whether_the_running_ems_runs_the_saved_config(tmp_path):
    from admin.install_context import detect_install_context
    from admin.test_support import write_started_ems_snapshot

    _standard_install(tmp_path)
    assert run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())["paths"]["config"]["in_effect"] is None

    write_started_ems_snapshot(detect_install_context(base_dir=str(tmp_path)))
    assert run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())["paths"]["config"]["in_effect"] is True

    (tmp_path / "config" / "config.json").write_text(json.dumps({"dashboard": {"port": 8081}}), encoding="utf-8")
    assert run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())["paths"]["config"]["in_effect"] is False


def test_standard_install_reports_all_paths_present(tmp_path):
    _standard_install(tmp_path)
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["install_state"]["state"] == "standard_install"
    assert overview["install_state"]["label"] == "Standard installation"
    assert overview["paths"]["config"]["exists"] is True
    assert overview["paths"]["data"]["exists"] is True
    assert overview["paths"]["compose"]["exists"] is True
    assert overview["warnings"] == []


def test_settings_in_the_old_place_offer_the_move_with_both_paths(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"dashboard": {"port": 8080}}), encoding="utf-8")
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    install = overview["install_state"]
    assert install["state"] == "legacy_root_config"
    assert install["legacy_migration_available"] is True
    assert install["paths"] == {
        "legacy_config": str(tmp_path / "config.json"),
        "standard_config": str(tmp_path / "config" / "config.json"),
    }


def test_a_standard_install_offers_no_move(tmp_path):
    _standard_install(tmp_path)
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["install_state"]["legacy_migration_available"] is False


def test_missing_config_is_not_a_standard_install(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "docker-compose.yml").write_text(COMPOSE_TEXT, encoding="utf-8")
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["paths"]["config"]["exists"] is False
    assert overview["install_state"]["state"] == "compose_only"
    assert PARTIAL_INSTALL_WARNING in overview["warnings"]


def test_missing_data_directory_is_reported(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(COMPOSE_TEXT, encoding="utf-8")
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["paths"]["data"]["exists"] is False


def test_missing_compose_file_is_reported_as_partial(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data").mkdir()
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["paths"]["compose"]["exists"] is False
    assert overview["install_state"]["state"] == "standard_config_only"
    assert PARTIAL_INSTALL_WARNING in overview["warnings"]


def test_docker_unavailable_still_returns_paths_and_state(tmp_path):
    _standard_install(tmp_path)
    overview = run_maintenance_overview(
        base_dir=str(tmp_path), docker=FakeDocker(ready=False)
    )

    assert overview["docker"]["available"] is False
    assert overview["docker"]["error"]
    assert overview["paths"]["config"]["exists"] is True
    assert overview["install_state"]["state"] == "standard_install"
    # Containers degrade to unknown, never an error.
    assert overview["containers"]["ems"]["status"] == "unknown"
    assert overview["containers"]["influxdb"]["status"] == "unknown"


def test_docker_probe_exception_degrades_gracefully(tmp_path):
    _standard_install(tmp_path)
    overview = run_maintenance_overview(
        base_dir=str(tmp_path), docker=FakeDocker(raise_on_probe=True)
    )

    assert overview["docker"]["available"] is False
    assert overview["containers"]["ems"]["status"] == "unknown"


def test_running_ems_container_is_reported(tmp_path):
    _standard_install(tmp_path)
    docker = FakeDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1",
                "status": "running",
            },
            "ems-influxdb": {
                "container_name": "ems-influxdb",
                "image": "influxdb:2.7",
                "status": "running",
            },
        }
    )
    overview = run_maintenance_overview(
        base_dir=str(tmp_path),
        docker=docker,
        admin_image="ghcr.io/basecubedev/ems-solarflow-admin:v0.9.0",
    )

    ems = overview["containers"]["ems"]
    assert ems["found"] is True
    assert ems["running"] is True
    assert ems["name"] == "ems-solarflow-api-control"
    assert ems["image"] == "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1"
    assert ems["tag"] == "v0.6.1"
    assert overview["containers"]["influxdb"]["running"] is True
    assert overview["containers"]["influxdb"]["tag"] == "2.7"
    assert overview["components"] == {
        "admin": {
            "image": "ghcr.io/basecubedev/ems-solarflow-admin:v0.9.0",
            "tag": "v0.9.0",
        },
        "ems": {
            "image": "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1",
            "tag": "v0.6.1",
        },
    }


class _RunningAdminDocker(FakeDocker):
    """An Admin container whose image labels name a release its environment does not."""

    IMAGE_ID = "sha256:" + "a" * 64

    def __init__(self, admin_status="running", labels=None):
        super().__init__(
            containers={
                "ems-solarflow-admin": {
                    "container_name": "ems-solarflow-admin",
                    "image": "aaaaaaaaaaaa",
                    "status": admin_status,
                },
            }
        )
        self._labels = labels if labels is not None else {
            "de.basecubedev.ems.release_tag": "v0.8.10",
            "org.opencontainers.image.version": "v0.8.10",
        }

    def inspect_container_image_id(self, name):
        return self.IMAGE_ID if name == "ems-solarflow-admin" else None

    def inspect_image(self, ref):
        if ref == self.IMAGE_ID:
            return {"image_ref": ref, "digest": "sha256:" + "d" * 64, "labels": self._labels}
        return None


def test_the_admin_version_is_read_from_the_running_admin_container(tmp_path, monkeypatch):
    """Field report 2026-10-03: one Admin, two versions named for it.

    The Appliance Manager reads the release from the running Admin container's
    image labels. The overview took it from the Admin's environment, which
    names the build the container was created from.
    """

    monkeypatch.delenv("EMS_ADMIN_CONTAINER_NAME", raising=False)
    _standard_install(tmp_path)

    overview = run_maintenance_overview(
        base_dir=str(tmp_path),
        docker=_RunningAdminDocker(),
        admin_image="ghcr.io/basecubedev/ems-solarflow-admin:v0.8.8",
    )

    assert overview["components"]["admin"]["tag"] == "v0.8.10"


def test_a_running_admin_without_labels_is_unknown_not_its_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("EMS_ADMIN_CONTAINER_NAME", raising=False)
    _standard_install(tmp_path)

    overview = run_maintenance_overview(
        base_dir=str(tmp_path),
        docker=_RunningAdminDocker(labels={}),
        admin_image="ghcr.io/basecubedev/ems-solarflow-admin:v0.8.8",
    )

    assert overview["components"]["admin"]["tag"] is None


def test_without_an_admin_container_the_environment_still_names_the_admin(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("EMS_ADMIN_CONTAINER_NAME", raising=False)
    _standard_install(tmp_path)

    overview = run_maintenance_overview(
        base_dir=str(tmp_path),
        docker=_RunningAdminDocker(admin_status="exited"),
        admin_image="ghcr.io/basecubedev/ems-solarflow-admin:v0.8.8",
    )

    assert overview["components"]["admin"]["tag"] == "v0.8.8"


def test_digest_pinned_running_ems_reports_readable_version_from_labels(tmp_path):
    # After a digest-pinned Guided Upgrade the running EMS image ref carries no
    # tag; the overview recovers a readable release from the image's OCI labels
    # rather than showing a bare digest.
    _standard_install(tmp_path)
    digest_ref = "ghcr.io/basecubedev/ems-solarflow-api-control@sha256:" + "a" * 64

    class LabelDocker(FakeDocker):
        def inspect_image(self, ref):
            self.calls.append(("inspect_image", ref))
            if ref == digest_ref:
                return {
                    "image_ref": ref,
                    "digest": "sha256:" + "a" * 64,
                    "labels": {
                        "de.basecubedev.ems.release_tag": "v0.8.0",
                        "org.opencontainers.image.version": "v0.8.0",
                    },
                }
            return None

    docker = LabelDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": digest_ref,
                "status": "running",
            },
        }
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    ems = overview["containers"]["ems"]
    assert ems["image"] == digest_ref
    # The digest is never shown as the version; the readable release tag is.
    assert ems["tag"] == "v0.8.0"
    assert overview["components"]["ems"]["tag"] == "v0.8.0"


def test_overview_and_release_manager_agree_on_installed_release(tmp_path):
    # Maintenance Overview and the release catalogue must report the SAME
    # installed release for a digest-pinned running EMS container.
    from admin.releases import ReleaseManager

    digest = "sha256:" + "a" * 64
    digest_ref = "ghcr.io/basecubedev/ems-solarflow-api-control@" + digest
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text(
        json.dumps({"dashboard": {"port": 8080}}), encoding="utf-8"
    )
    (tmp_path / "data").mkdir()
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  ems:\n"
        f"    image: {digest_ref}\n"
        "    container_name: ems-solarflow-api-control\n",
        encoding="utf-8",
    )
    labels = {
        "de.basecubedev.ems.release_tag": "v0.8.0",
        "org.opencontainers.image.version": "v0.8.0",
        "de.basecubedev.ems.build_id": "v0.8.0-f7265fc",
        "org.opencontainers.image.revision": "f" * 40,
    }

    class LabelDocker(FakeDocker):
        def inspect_image(self, ref):
            if ref == digest_ref:
                return {"image_ref": ref, "digest": digest, "labels": labels}
            return None

    docker = LabelDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": digest_ref,
                "status": "running",
            },
        }
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)
    manager = ReleaseManager(
        data_dir=tmp_path / "admin-data", project_dir=tmp_path, docker=docker
    )

    assert overview["components"]["ems"]["tag"] == "v0.8.0"
    assert manager.detect_active_release() == "v0.8.0"


def test_image_tag_parsing_ignores_registry_port():
    from admin.maintenance import _image_tag

    assert _image_tag("ghcr.io/org/ems:v0.6.1") == "v0.6.1"
    assert _image_tag("influxdb:2.7") == "2.7"
    assert _image_tag("localhost:5000/ems") is None
    assert _image_tag("ems@sha256:abc") is None
    assert _image_tag(None) is None


def test_stopped_ems_container_is_reported(tmp_path):
    _standard_install(tmp_path)
    docker = FakeDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1",
                "status": "exited",
            }
        }
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    ems = overview["containers"]["ems"]
    assert ems["found"] is True
    assert ems["running"] is False
    assert ems["status"] == "exited"
    # InfluxDB was not inspected as present -> missing, not an error.
    assert overview["containers"]["influxdb"]["found"] is False
    assert overview["containers"]["influxdb"]["status"] == "missing"


def test_overview_never_issues_mutating_docker_commands(tmp_path):
    _standard_install(tmp_path)
    docker = FakeDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": "influxdb:2.7",
                "status": "running",
            }
        }
    )
    run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    call_names = {call[0] for call in docker.calls}
    assert call_names <= {"probe", "inspect_container"}
    for mutating in ("pull", "remove_container", "stop_container", "up"):
        assert mutating not in call_names


def test_dashboard_url_uses_configured_port_and_scheme(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text(
        json.dumps({"dashboard": {"port": 9443, "ssl_enabled": True}}),
        encoding="utf-8",
    )
    (tmp_path / "data").mkdir()
    (tmp_path / "docker-compose.yml").write_text(COMPOSE_TEXT, encoding="utf-8")
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["links"]["dashboard_url"] == "https://localhost:9443"


def test_dashboard_url_none_when_config_missing(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(COMPOSE_TEXT, encoding="utf-8")
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["links"]["dashboard_url"] is None


def test_missing_compose_falls_back_to_default_container_names(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data").mkdir()
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["containers"]["ems"]["name"] == DEFAULT_EMS_CONTAINER
    assert overview["containers"]["influxdb"]["name"] == DEFAULT_INFLUX_CONTAINER


def test_running_but_unidentified_ems_reports_unknown_release_with_warning(tmp_path):
    from admin.maintenance import EMS_RUNNING_IDENTITY_UNKNOWN_WARNING

    _standard_install(tmp_path)
    digest_ref = "ghcr.io/basecubedev/ems-solarflow-api-control@sha256:" + "a" * 64
    docker = FakeDocker(
        containers={
            "ems-solarflow-api-control": {
                "container_name": "ems-solarflow-api-control",
                "image": digest_ref,
                "status": "running",
            }
        }
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    ems = overview["containers"]["ems"]
    assert ems["running"] is True
    assert ems["tag"] is None
    assert overview["components"]["ems"]["tag"] is None
    assert EMS_RUNNING_IDENTITY_UNKNOWN_WARNING in overview["warnings"]


def test_configured_container_name_is_honored_in_overview(tmp_path, monkeypatch):
    monkeypatch.setenv("EMS_CONTAINER_NAME", "custom-ems")
    _standard_install(tmp_path)
    docker = FakeDocker(
        containers={
            "custom-ems": {
                "container_name": "custom-ems",
                "image": "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1",
                "status": "running",
            }
        }
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    ems = overview["containers"]["ems"]
    assert ems["found"] is True
    assert ems["running"] is True
    assert ems["name"] == "custom-ems"
    assert ems["tag"] == "v0.6.1"


# --- the two observations the "is my config live" verdict rests on ---------


class StartedAtDocker(FakeDocker):
    def __init__(self, started_at, raise_on_started_at=False, **kwargs):
        super().__init__(**kwargs)
        self._started_at = started_at
        self._raise_on_started_at = raise_on_started_at

    def inspect_container_started_at(self, name):
        self.calls.append(("inspect_container_started_at", name))
        if self._raise_on_started_at:
            raise RuntimeError("docker exploded")
        return self._started_at


def _ems_container(status="running"):
    return {
        DEFAULT_EMS_CONTAINER: {
            "container_name": DEFAULT_EMS_CONTAINER,
            "image": "ghcr.io/basecubedev/ems-solarflow-api-control:v0.6.1",
            "status": status,
        }
    }


def test_the_overview_reports_when_the_settings_file_was_last_written(tmp_path):
    _standard_install(tmp_path)
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    written = overview["paths"]["config"]["modified_at"]
    assert written and written.endswith("+00:00")


def test_a_missing_settings_file_has_no_write_time(tmp_path):
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=FakeDocker())

    assert overview["paths"]["config"]["exists"] is False
    assert overview["paths"]["config"]["modified_at"] is None


def test_a_running_container_reports_when_it_started(tmp_path):
    _standard_install(tmp_path)
    docker = StartedAtDocker(
        "2026-09-09T10:00:00.123456789Z", containers=_ems_container()
    )
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["started_at"] == "2026-09-09T10:00:00.123456789Z"


def test_a_snapshot_of_the_run_before_the_running_container_names_no_file_in_effect(tmp_path):
    from admin.install_context import detect_install_context
    from admin.test_support import write_started_ems_snapshot

    _standard_install(tmp_path)
    write_started_ems_snapshot(detect_install_context(base_dir=str(tmp_path)))
    (tmp_path / "config" / "config.json").write_text(json.dumps({"dashboard": {"port": 8081}}), encoding="utf-8")

    restarted = StartedAtDocker("2999-01-01T00:00:00.123456789Z", containers=_ems_container())
    running_since = StartedAtDocker("2000-01-01T00:00:00Z", containers=_ems_container())

    assert run_maintenance_overview(base_dir=str(tmp_path), docker=restarted)["paths"]["config"]["in_effect"] is None
    assert run_maintenance_overview(base_dir=str(tmp_path), docker=running_since)["paths"]["config"]["in_effect"] is False


def test_a_stopped_container_is_not_asked_when_it_started(tmp_path):
    _standard_install(tmp_path)
    docker = StartedAtDocker("2026-09-09T10:00:00Z", containers=_ems_container("exited"))
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["started_at"] is None
    assert ("inspect_container_started_at", DEFAULT_EMS_CONTAINER) not in docker.calls


@pytest.mark.parametrize(
    "docker_kwargs", [{"started_at": None}, {"started_at": "x", "raise_on_started_at": True}]
)
def test_an_unreadable_start_time_stays_unknown_instead_of_breaking(
    tmp_path, docker_kwargs
):
    _standard_install(tmp_path)
    docker = StartedAtDocker(containers=_ems_container(), **docker_kwargs)
    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["started_at"] is None
    assert overview["containers"]["ems"]["running"] is True


def test_a_docker_without_the_start_time_seam_still_answers(tmp_path):
    """Older fakes and any Docker wrapper without the method must not break."""

    _standard_install(tmp_path)
    overview = run_maintenance_overview(
        base_dir=str(tmp_path), docker=FakeDocker(containers=_ems_container())
    )

    assert overview["containers"]["ems"]["started_at"] is None


# --- a digest-pinned container keeps its version -------------------------
#
# Measured on Docker 26.1.5: for a container created from a digest-pinned
# reference, `docker ps --format '{{json .}}'` reports `.Image` as the bare
# repository -- the digest is gone -- while `docker container inspect` keeps the
# full reference. Guided Upgrade pins by digest, so this is the ordinary shape
# of an upgraded install, not an edge case.

EMS_REPO = "ghcr.io/basecubedev/ems-solarflow-api-control"
PINNED_DIGEST = "sha256:" + "5" * 64
PINNED_REF = f"{EMS_REPO}@{PINNED_DIGEST}"
PINNED_IMAGE_ID = "sha256:" + "1" * 64

PINNED_LABELS = {
    "de.basecubedev.ems.release_tag": "v0.8.9",
    "org.opencontainers.image.version": "v0.8.9",
    "de.basecubedev.ems.build_id": "v0.8.9-2d382788b3d4-1",
    "org.opencontainers.image.revision": "2" * 40,
}
# A different image that happens to be present locally under the same
# repository. Resolving the bare repository lands here.
ROLLING_LABELS = {
    "de.basecubedev.ems.release_tag": "latest",
    "org.opencontainers.image.version": "latest",
    "de.basecubedev.ems.build_id": "latest-2d382788b3d4-1",
}


class PinnedDocker(FakeDocker):
    """Docker as it really answers for a digest-pinned EMS container."""

    def __init__(self, *, image_id=PINNED_IMAGE_ID, config_image=PINNED_REF, **kw):
        super().__init__(
            containers={
                DEFAULT_EMS_CONTAINER: {
                    "container_name": DEFAULT_EMS_CONTAINER,
                    # docker ps drops the digest and leaves the bare repository
                    "image": EMS_REPO,
                    "status": "running",
                },
            },
            **kw,
        )
        self._image_id = image_id
        self._config_image = config_image

    def inspect_container_image_id(self, name):
        self.calls.append(("inspect_container_image_id", name))
        return self._image_id

    def inspect_container_image_ref(self, name):
        self.calls.append(("inspect_container_image_ref", name))
        return self._config_image

    def inspect_image(self, ref):
        self.calls.append(("inspect_image", ref))
        if ref in (PINNED_IMAGE_ID, PINNED_REF):
            return {"image_ref": ref, "digest": PINNED_DIGEST, "labels": PINNED_LABELS}
        if ref == EMS_REPO:
            # What Docker does with a bare repository: it resolves :latest.
            return {"image_ref": ref, "digest": None, "labels": ROLLING_LABELS}
        return None


def _pinned_install(tmp_path):
    _standard_install(tmp_path)
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  ems:\n"
        f"    image: {PINNED_REF}\n"
        f"    container_name: {DEFAULT_EMS_CONTAINER}\n"
        "  influxdb:\n    image: influxdb:2.7\n"
        f"    container_name: {DEFAULT_INFLUX_CONTAINER}\n",
        encoding="utf-8",
    )


def test_a_digest_pinned_container_reports_the_version_it_runs(tmp_path):
    _pinned_install(tmp_path)
    docker = PinnedDocker()

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["tag"] == "v0.8.9"
    assert overview["components"]["ems"]["tag"] == "v0.8.9"


def test_a_digest_pinned_container_is_never_read_as_the_rolling_tag(tmp_path):
    """The failure this guards is silent and reports foreign content as current."""

    _pinned_install(tmp_path)

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=PinnedDocker())

    assert overview["containers"]["ems"]["tag"] != "latest"


def test_the_reported_image_keeps_the_digest_docker_ps_dropped(tmp_path):
    _pinned_install(tmp_path)

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=PinnedDocker())

    assert overview["containers"]["ems"]["image"] == PINNED_REF


def test_a_bare_repository_is_never_looked_up(tmp_path):
    """Without an id there is nothing that names one image, so nothing is claimed.

    Reporting the local ``:latest`` here would be worse than reporting nothing:
    it is a different build, and it reads as the one that is running.
    """

    _pinned_install(tmp_path)
    docker = PinnedDocker(image_id=None, config_image=None)

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["tag"] is None
    assert ("inspect_image", EMS_REPO) not in docker.calls


class TaggedDocker(PinnedDocker):
    """Every probe present and recording, but the container names a tag.

    The point of the test below is that the extra probes are NOT called, so the
    double has to be able to record them -- a fake that simply lacks the methods
    proves nothing, because ``getattr`` then returns ``None`` either way.
    """

    def __init__(self, **kw):
        super().__init__(**kw)
        self._containers[DEFAULT_EMS_CONTAINER]["image"] = f"{EMS_REPO}:v0.6.1"


def test_a_tagged_container_still_reports_its_tag_without_an_inspect(tmp_path):
    """The ordinary case must not gain a Docker call it never needed."""

    _standard_install(tmp_path)
    docker = TaggedDocker()

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)

    assert overview["containers"]["ems"]["tag"] == "v0.6.1"
    probed = [call[0] for call in docker.calls]
    assert "inspect_image" not in probed
    assert "inspect_container_image_ref" not in probed
    assert "inspect_container_image_id" not in probed


def test_the_immutable_id_is_asked_before_the_reference(tmp_path):
    """A reference can be re-pointed between the two reads; an id cannot.

    Both name the right image today, so only the order of preference decides
    which one is trusted when they disagree.
    """

    _pinned_install(tmp_path)

    class DisagreeingDocker(PinnedDocker):
        def inspect_image(self, ref):
            self.calls.append(("inspect_image", ref))
            if ref == PINNED_IMAGE_ID:
                return {"image_ref": ref, "digest": PINNED_DIGEST,
                        "labels": PINNED_LABELS}
            if ref == PINNED_REF:
                return {"image_ref": ref, "digest": PINNED_DIGEST,
                        "labels": ROLLING_LABELS}
            return None

    overview = run_maintenance_overview(
        base_dir=str(tmp_path), docker=DisagreeingDocker()
    )

    assert overview["containers"]["ems"]["tag"] == "v0.8.9"


def test_overview_and_release_manager_agree_for_the_real_docker_ps_shape(tmp_path):
    """The existing agreement test feeds a shape docker ps never produces.

    It hands the fake a full ``repo@sha256:`` reference as the container image;
    the real client reports a bare repository there, which is exactly the input
    that used to diverge.
    """

    from admin.releases import ReleaseManager

    _pinned_install(tmp_path)
    docker = PinnedDocker()

    overview = run_maintenance_overview(base_dir=str(tmp_path), docker=docker)
    manager = ReleaseManager(
        data_dir=tmp_path / "admin-data", project_dir=tmp_path, docker=docker
    )

    assert overview["components"]["ems"]["tag"] == manager.detect_active_release()

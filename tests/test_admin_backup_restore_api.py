# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP tests for the admin backup/restore API endpoints."""

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from admin.backup_restore import BackupRestoreService
from admin.install_context import detect_install_context
from admin.server import create_server
from tests.admin_auth_helpers import auth_headers, authenticate
from tests.test_admin_backup_restore import (
    _FakeEmsTool,
    _build_install,
    _make_config_archive,
    _make_influxdb_archive,
)

pytestmark = [
    pytest.mark.admin,
    pytest.mark.backup_restore,
    pytest.mark.integration,
    pytest.mark.simulation,
]


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


@pytest.fixture()
def install(tmp_path):
    return _build_install(tmp_path)


@pytest.fixture()
def server(install):
    service = BackupRestoreService(
        context_provider=lambda: detect_install_context(base_dir=str(install))
    )
    srv = create_server("127.0.0.1", 0, backup_service=service)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    authenticate(base)
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture()
def backup_server(install):
    """A running server plus a handle to its backup service (for plan injection)."""

    service = BackupRestoreService(
        context_provider=lambda: detect_install_context(base_dir=str(install))
    )
    srv = create_server("127.0.0.1", 0, backup_service=service)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    authenticate(base)
    try:
        yield base, service
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture()
def influx_server(install):
    """A running server whose backup service uses a fake EMS CLI runner."""

    fake = _FakeEmsTool(dry_run_rc=0, restore_rc=0)
    service = BackupRestoreService(
        context_provider=lambda: detect_install_context(base_dir=str(install)),
        ems_tool=fake,
    )
    srv = create_server("127.0.0.1", 0, backup_service=service)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    authenticate(base)
    try:
        yield base, fake
    finally:
        srv.shutdown()
        srv.server_close()


def _request(url, method="GET", body=None):
    data = None
    headers = dict(auth_headers(url, method))
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def _poll_job(base, job_id, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, data = _request(
            base + "/api/admin/maintenance/backups/jobs/" + job_id
        )
        assert status == 200
        if data["status"] != "running":
            return data
        time.sleep(0.05)
    raise AssertionError("job did not finish in time")


def _first_backup_id(base):
    status, data = _request(base + "/api/admin/maintenance/backups")
    assert status == 200
    return data["backups"][0]["id"]


def test_backups_list_endpoint_returns_summary(server, install):
    _make_config_archive(install)
    status, data = _request(server + "/api/admin/maintenance/backups")
    assert status == 200
    assert data["ok"] is True
    assert set(data["summary"]) >= {"total", "encrypted", "invalid", "latest_created_at"}
    assert data["summary"]["total"] == 1


def test_create_backup_endpoint_starts_job(server, install):
    status, data = _request(
        server + "/api/admin/maintenance/backups/create",
        method="POST",
        body={"scope": "config"},
    )
    assert status == 202
    assert data["ok"] is True
    assert data["job_id"]
    result = _poll_job(server, data["job_id"])
    assert result["result"]["ok"] is True


def test_backup_job_endpoint_reports_steps_and_result(server, install):
    _, data = _request(
        server + "/api/admin/maintenance/backups/create",
        method="POST",
        body={"scope": "config"},
    )
    job = _poll_job(server, data["job_id"])
    assert job["status"] == "succeeded"
    assert any(step["key"] == "create_config" for step in job["steps"])
    assert job["result"]["archives"][0]["verified"] is True


def test_inspect_endpoint_rejects_unknown_fields(server, install):
    _make_config_archive(install)
    backup_id = _first_backup_id(server)
    status, data = _request(
        server + "/api/admin/maintenance/backups/inspect",
        method="POST",
        body={"id": backup_id, "bogus": 1},
    )
    assert status == 400
    assert "error" in data


def test_restore_preview_endpoint_returns_plan_id(server, install):
    _make_config_archive(install)
    (install / "config" / "config.json").write_text('{"changed": true}')
    backup_id = _first_backup_id(server)
    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "config", "conflict_policy": "replace"},
    )
    assert status == 200
    assert data["ok"] is True
    assert data["plan_id"]
    # Preview writes nothing.
    assert (install / "config" / "config.json").read_text() == '{"changed": true}'


def test_restore_preview_endpoint_defaults_to_replace(server, install):
    _make_config_archive(install)
    (install / "config" / "config.json").write_text('{"changed": true}')
    backup_id = _first_backup_id(server)
    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "config"},
    )
    assert status == 200
    assert data["ok"] is True
    assert data["conflict_policy"] == "replace"
    assert data["blocked"] is False
    assert data["summary"]["would_replace"] >= 1


def test_restore_execute_endpoint_requires_confirm_and_plan(server, install):
    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": "anything"},
    )
    assert status == 400

    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": "missing", "confirm": True},
    )
    assert status == 409
    assert "error" in data


def test_delete_endpoint_requires_confirm(server, install):
    _make_config_archive(install)
    backup_id = _first_backup_id(server)
    status, data = _request(
        server + "/api/admin/maintenance/backups/delete",
        method="POST",
        body={"id": backup_id},
    )
    assert status == 400
    assert "error" in data
    # The archive is still present.
    status, listing = _request(server + "/api/admin/maintenance/backups")
    assert listing["summary"]["total"] == 1


def test_delete_endpoint_rejects_unknown_id(server, install):
    _make_config_archive(install)
    status, data = _request(
        server + "/api/admin/maintenance/backups/delete",
        method="POST",
        body={"id": "does-not-exist", "confirm": True},
    )
    assert status == 400
    assert isinstance(data, dict)
    assert data.get("ok") is False
    assert "error" in data
    assert "Traceback" not in json.dumps(data)
    # The real archive is untouched by the rejected delete.
    status, listing = _request(server + "/api/admin/maintenance/backups")
    assert listing["summary"]["total"] == 1


def test_many_backups_are_deleted_behind_one_confirmation_and_a_full_backup_with_its_archives(backup_server, install):
    base, service = backup_server
    _make_config_archive(install)
    _make_config_archive(install)
    status, listing = _request(base + "/api/admin/maintenance/backups")
    ids = [backup["id"] for backup in listing["backups"]]
    assert len(ids) == 2

    status, data = _request(base + "/api/admin/maintenance/backups/delete-many", method="POST", body={"ids": ids})
    assert (status, listing["summary"]["total"]) == (400, 2)

    status, data = _request(base + "/api/admin/maintenance/backups/delete-many", method="POST", body={"ids": [*ids, "does-not-exist"], "confirm": True})

    assert status == 200
    assert (data["ok"], sorted(data["deleted"]), [item["id"] for item in data["failed"]]) == (False, sorted(ids), ["does-not-exist"])
    status, listing = _request(base + "/api/admin/maintenance/backups")
    assert listing["summary"]["total"] == 0


def test_a_long_selection_fits_one_request_up_to_the_most_ids_it_takes(backup_server, install):
    """The live system held 193 backups; 4 KiB took about 60 ids, and a longer selection deleted nothing."""

    from admin.backup_restore import MAX_DELETE_IDS

    base, _service = backup_server
    _make_config_archive(install)
    status, listing = _request(base + "/api/admin/maintenance/backups")
    real = listing["backups"][0]["id"]
    ids = [real] + [f"{index:064x}" for index in range(1, MAX_DELETE_IDS)]

    status, data = _request(base + "/api/admin/maintenance/backups/delete-many", method="POST", body={"ids": ids, "confirm": True})

    assert status == 200, data
    assert data["deleted"] == [real]
    assert len(data["failed"]) == MAX_DELETE_IDS - 1
    status, data = _request(base + "/api/admin/maintenance/backups/delete-many", method="POST", body={"ids": ids + ["0" * 64], "confirm": True})
    assert status == 400


def test_many_backups_are_not_deleted_while_a_restore_or_an_influxdb_job_runs(backup_server, install):
    base, service = backup_server
    _make_config_archive(install)
    status, listing = _request(base + "/api/admin/maintenance/backups")
    service.restore_lock.acquire()
    try:
        status, data = _request(base + "/api/admin/maintenance/backups/delete-many", method="POST", body={"ids": [listing["backups"][0]["id"]], "confirm": True})
    finally:
        service.restore_lock.release()

    assert (status, data["error"]) == (409, "backup_job_running")
    status, listing = _request(base + "/api/admin/maintenance/backups")
    assert listing["summary"]["total"] == 1


def test_delete_endpoint_removes_archive_and_refreshed_list_is_empty(server, install):
    _make_config_archive(install)
    backup_id = _first_backup_id(server)
    status, data = _request(
        server + "/api/admin/maintenance/backups/delete",
        method="POST",
        body={"id": backup_id, "confirm": True},
    )
    assert status == 200
    assert data["ok"] is True
    assert data["mode"] == "archive"
    assert data["deleted"]
    # A fresh listing no longer shows the deleted archive.
    status, listing = _request(server + "/api/admin/maintenance/backups")
    assert status == 200
    assert listing["summary"]["total"] == 0
    assert listing["backups"] == []


def test_api_errors_are_json_not_tracebacks(server, install):
    _make_config_archive(install)
    status, data = _request(
        server + "/api/admin/maintenance/backups/inspect",
        method="POST",
        body={"id": "unknown-id"},
    )
    assert status == 400
    assert isinstance(data, dict)
    assert "error" in data
    assert "Traceback" not in json.dumps(data)


def test_restore_preview_endpoint_creates_influxdb_plan(influx_server, install):
    base, fake = influx_server
    _make_influxdb_archive(install)
    backup_id = _first_backup_id(base)
    status, data = _request(
        base + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "influxdb"},
    )
    assert status == 200
    assert data["ok"] is True
    assert data["blocked"] is False
    assert data["plan_id"]
    assert any("--dry-run" in c["args"] for c in fake.calls)


def test_restore_execute_endpoint_runs_influxdb_via_cli(influx_server, install):
    base, fake = influx_server
    _make_influxdb_archive(install)
    backup_id = _first_backup_id(base)
    status, preview = _request(
        base + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "influxdb", "rollback": True},
    )
    assert status == 200
    assert preview["plan_id"]

    status, data = _request(
        base + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": preview["plan_id"], "confirm": True},
    )
    assert status == 202
    job = _poll_job(base, data["job_id"])
    assert job["result"]["ok"] is True

    execute_calls = [c for c in fake.calls if "--dry-run" not in c["args"]]
    assert execute_calls
    args = execute_calls[-1]["args"]
    assert "--on-conflict" in args
    assert args[args.index("--on-conflict") + 1] == "replace"
    assert "--rollback" in args


def test_restore_preview_endpoint_rejects_raw_command_args(server, install):
    _make_influxdb_archive(install)
    backup_id = _first_backup_id(server)
    # No frontend field can smuggle raw argv into the EMS CLI runner.
    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "influxdb", "args": ["rm", "-rf", "/"]},
    )
    assert status == 400
    assert "error" in data
    assert "plan_id" not in data


def test_restore_execute_endpoint_rejects_raw_command_args(server, install):
    status, data = _request(
        server + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": "anything", "confirm": True, "command": "influx restore"},
    )
    assert status == 400
    assert "error" in data
    assert "job_id" not in data


def test_a_restore_plan_runs_once(influx_server, install):
    """A double click or a second tab started two restores of one plan."""

    base, fake = influx_server
    _make_influxdb_archive(install)
    backup_id = _first_backup_id(base)
    status, preview = _request(
        base + "/api/admin/maintenance/backups/restore/preview",
        method="POST",
        body={"id": backup_id, "scope": "influxdb", "rollback": True},
    )
    assert status == 200

    first_status, first = _request(
        base + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": preview["plan_id"], "confirm": True},
    )
    assert first_status == 202
    _poll_job(base, first["job_id"])

    again_status, again = _request(
        base + "/api/admin/maintenance/backups/restore/execute",
        method="POST",
        body={"plan_id": preview["plan_id"], "confirm": True},
    )
    assert again_status == 409
    assert "preview again" in again["message"]
    executions = [c for c in fake.calls if "--dry-run" not in c["args"]]
    assert len([c for c in executions if "--on-conflict" in c["args"]]) == 1


def test_a_second_restore_is_refused_while_one_runs(install):
    """Interleaving: restore A holds the restore lock; plan B is executed."""

    fake = _FakeEmsTool(dry_run_rc=0, restore_rc=0)
    service = BackupRestoreService(
        context_provider=lambda: detect_install_context(base_dir=str(install)),
        ems_tool=fake,
    )
    srv = create_server("127.0.0.1", 0, backup_service=service)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    authenticate(base)
    try:
        _make_influxdb_archive(install)
        backup_id = _first_backup_id(base)
        status, preview = _request(
            base + "/api/admin/maintenance/backups/restore/preview",
            method="POST",
            body={"id": backup_id, "scope": "influxdb"},
        )
        assert status == 200
        assert service.restore_lock.acquire(blocking=False)
        try:
            status, data = _request(
                base + "/api/admin/maintenance/backups/restore/execute",
                method="POST",
                body={"plan_id": preview["plan_id"], "confirm": True},
            )
        finally:
            service.restore_lock.release()
        assert status == 409
        assert data["error"] == "restore_in_progress"
        assert service.plans.get(preview["plan_id"]) is not None
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_page_sends_no_more_ids_in_one_request_than_the_server_takes():
    import re
    from pathlib import Path

    from admin.backup_restore import MAX_DELETE_IDS
    from admin.server import MAX_DELETE_MANY_BODY_BYTES

    source = (Path(__file__).resolve().parents[1] / "frontend/admin-modern/src/lib/backups.js").read_text(encoding="utf-8")
    batch = int(re.search(r"export const DELETE_BATCH = (\d+);", source).group(1))

    assert 0 < batch <= MAX_DELETE_IDS
    assert MAX_DELETE_IDS * (64 + 4) + 64 < MAX_DELETE_MANY_BODY_BYTES

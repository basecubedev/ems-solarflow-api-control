# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The automatic update's routes, and its start through the Updates page's own handlers."""

import threading

import pytest

from admin.releases import ReleaseManager
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from admin.__main__ import start_auto_update
from admin.auto_update import run_forever
from admin.backup_restore import BackupJob, BackupJobRegistry
from admin.server import _auto_update_execute, _auto_update_validate, _auto_update_zone, _influx_job_status, create_server
from ems.time_zone import HOST_ZONE_FILENAME
from tests.admin_auth_helpers import authenticate, raw_request
from tests.admin_auth_helpers import request as _request
from tests.helpers.system_alignment import SetupReadySystemAlignment

pytestmark = [pytest.mark.contract, pytest.mark.admin, pytest.mark.maintenance]

STATUS = "/api/admin/maintenance/auto-update"
RESUME = "/api/admin/maintenance/auto-update/resume"


@pytest.fixture
def served(isolated_install_root, tmp_path):
    manager = ReleaseManager(data_dir=tmp_path / "admin-data", project_dir=tmp_path)
    srv = create_server(
        "127.0.0.1", 0, system_alignment=SetupReadySystemAlignment(), release_manager=manager
    )
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        yield srv, base
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_state_needs_a_signed_in_session(served):
    _srv, base = served
    authenticate(base)

    status, _headers, _payload = raw_request(f"{base}{STATUS}")

    assert status == 401


def test_the_state_is_off_without_a_section_in_the_config(served):
    _srv, base = served
    authenticate(base)

    status, _headers, payload = _request(f"{base}{STATUS}")

    assert status == 200
    assert payload["settings"]["enabled"] is False
    assert payload["next_run"] is None and payload["paused"] is None


def test_an_unreadable_record_is_an_answer_rather_than_a_traceback(served, monkeypatch):
    srv, base = served

    def broken():
        raise OSError("state directory unreadable")

    monkeypatch.setattr(srv.auto_update, "status", broken)
    authenticate(base)

    status, _headers, payload = _request(f"{base}{STATUS}")

    assert status == 500 and payload["error"] == "auto_update_unreadable"


def test_the_record_lies_in_the_admins_state_directory(served, tmp_path):
    srv, _base = served

    assert srv.auto_update.store.path == tmp_path / "admin-data" / "state" / "auto-update.json"


def test_resume_needs_a_confirmation(served):
    _srv, base = served
    authenticate(base)

    status, _headers, _payload = _request(f"{base}{RESUME}", method="POST", body={})

    assert status == 400


def test_resume_without_a_pause_is_refused(served):
    _srv, base = served
    authenticate(base)

    status, _headers, payload = _request(f"{base}{RESUME}", method="POST", body={"confirm": True})

    assert status == 409 and payload["status"] == "not_paused"


def test_resume_ends_a_pause(served):
    srv, base = served
    srv.auto_update.store.update(lambda data: data.update(paused={"at": "2026-12-22T02:40:00+01:00", "message": "x", "target": "v0.11.5"}))
    authenticate(base)

    status, _headers, payload = _request(f"{base}{RESUME}", method="POST", body={"confirm": True})

    assert status == 200 and payload["paused"] is None
    assert srv.auto_update.store.read()["paused"] is None


def test_an_unfinished_setup_refuses_the_verification_as_on_the_update_page(served):
    srv, _base = served

    status, payload = _auto_update_validate(srv.runtime, "v0.11.5")

    assert (status, payload["error"]) == (409, "setup_abandon_required")


def test_an_unfinished_setup_refuses_the_start_as_on_the_update_page(served):
    srv, _base = served

    status, payload = _auto_update_execute(
        srv.runtime,
        {"confirm": True, "target_release": "v0.11.5", "options": {}, "migration_revision": None, "selection_fingerprint": "fp"},
    )

    assert (status, payload["error"]) == (409, "setup_abandon_required")
    assert srv.runtime.container_write_gate.entered == 0


def test_the_start_needs_the_verification_the_update_page_needs(served, monkeypatch):
    srv, _base = served
    monkeypatch.setattr(type(srv.runtime.workflow_lifecycle), "inspect", lambda self: {"owner": None, "transition": None, "setup": None})

    status, payload = _auto_update_execute(
        srv.runtime, {"confirm": True, "target_release": "v0.11.5", "options": {}, "migration_revision": None}
    )

    assert (status, payload["reason"]) == (409, "system_build_verification_required")


def test_the_start_waits_for_a_running_influxdb_job(served, monkeypatch):
    srv, _base = served
    monkeypatch.setattr(srv.runtime.influx_upgrade, "active", object(), raising=False)

    status, payload = _auto_update_execute(
        srv.runtime,
        {"confirm": True, "target_release": "v0.11.5", "options": {}, "migration_revision": None, "selection_fingerprint": "fp"},
    )

    assert (status, payload["error"]) == (409, "influx_upgrade_running")
    assert srv.runtime.container_write_gate.entered == 0


def test_the_influxdb_job_is_followed_by_the_status_its_registry_reports():
    registry = BackupJobRegistry()
    finished = threading.Event()

    def runner(handle):
        handle.finish({"ok": True})
        finished.set()

    registry.submit(BackupJob("influx-1", [{"key": "upgrade", "label": "Upgrade"}]), runner)
    assert finished.wait(5)

    assert _influx_job_status(registry, "influx-1") == "succeeded"
    assert _influx_job_status(registry, "unknown") is None
    assert _influx_job_status(None, "influx-1") is None


def zoned_runtime(tmp_path, config):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    context = SimpleNamespace(config_path=config_path, data_dir=data_dir)
    return SimpleNamespace(config_apply=SimpleNamespace(install_context_provider=lambda: context)), data_dir


def test_the_schedule_keeps_the_zone_the_setting_names(tmp_path):
    runtime, data_dir = zoned_runtime(tmp_path, {"system": {"timezone": "America/New_York"}})
    (data_dir / HOST_ZONE_FILENAME).write_text("Europe/Berlin\n", encoding="utf-8")

    assert _auto_update_zone(runtime) == ZoneInfo("America/New_York")


def test_the_schedule_keeps_the_hosts_zone_without_a_setting(tmp_path):
    runtime, data_dir = zoned_runtime(tmp_path, {})
    (data_dir / HOST_ZONE_FILENAME).write_text("Europe/Berlin\n", encoding="utf-8")

    assert _auto_update_zone(runtime) == ZoneInfo("Europe/Berlin")


def test_the_schedule_keeps_the_process_zone_without_either(tmp_path):
    runtime, _data_dir = zoned_runtime(tmp_path, {})

    assert _auto_update_zone(runtime) is None


class Thread:
    started = []

    def __init__(self, *, target, args, daemon):
        self.target, self.args, self.daemon = target, args, daemon

    def start(self):
        Thread.started.append(self)


def test_the_admin_starts_the_ticker_of_its_automatic_update():
    Thread.started = []
    service = object()
    stop = threading.Event()

    ticker = start_auto_update(SimpleNamespace(auto_update=service), stop, test_mode=False, thread=Thread)

    assert Thread.started == [ticker]
    assert (ticker.target, ticker.args, ticker.daemon) == (run_forever, (service, stop), True)


def test_the_browser_test_runtime_starts_no_ticker():
    Thread.started = []

    assert start_auto_update(SimpleNamespace(auto_update=object()), threading.Event(), test_mode=True, thread=Thread) is None
    assert Thread.started == []


def test_the_admin_passes_its_test_mode_to_the_ticker():
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[1] / "admin" / "__main__.py").read_text(encoding="utf-8"))
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    calls = [node for node in ast.walk(main) if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "start_auto_update"]

    assert len(calls) == 1
    mode = next(keyword.value for keyword in calls[0].keywords if keyword.arg == "test_mode")
    assert ast.unparse(mode) == "_env_bool('EMS_ADMIN_TEST_MODE')"

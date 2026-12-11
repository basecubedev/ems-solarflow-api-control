# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin docs preview behind every Admin Console documentation screenshot.

``scripts/serve_admin_docs_preview.py`` answers the Modern console's API calls
with demo payloads, picked per page by the ``?scenario=`` of that page's own
address, and answers the settings, their check, the telemetry view and the
guided setup's search and plan through the shipped Admin builders. These tests
hold the parts a capture silently depends on.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import serve_admin_docs_preview  # noqa: E402
from serve_admin_docs_preview import SCENARIOS, build_scenarios, demo_config, start_server  # noqa: E402

pytestmark = [
    pytest.mark.integration,
    pytest.mark.admin,
]


@pytest.fixture
def preview():
    server = start_server("127.0.0.1", 0)
    host, port = server.server_address
    yield server, f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def _request(base, path, *, scenario=None, body=None):
    page = f"{base}/?scenario={scenario}" if scenario else f"{base}/"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        base + path,
        data=data,
        headers={"Referer": page, "Content-Type": "application/json"},
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 200
        return json.loads(response.read())


def test_the_demo_installation_never_writes_or_reads_a_real_config(tmp_path, monkeypatch):
    real = tmp_path / "real-config.json"
    real.write_text('{"real": true}\n', encoding="utf-8")
    monkeypatch.setenv("EMS_CONFIG_FILE", str(real))
    monkeypatch.setenv("EMS_INSTALL_DIR", str(tmp_path))
    installation = serve_admin_docs_preview.DemoInstallation()
    try:
        assert real.read_text(encoding="utf-8") == '{"real": true}\n'
        written = os.path.join(installation.root, "config", "config.json")
        assert os.path.isfile(written)
        assert "EMS_CONFIG_FILE" not in os.environ
        assert installation.config()["config_path"] == serve_admin_docs_preview.DISPLAY_CONFIG_PATH
    finally:
        installation.remove()
    assert not os.path.exists(installation.root)


def test_every_named_scenario_is_built():
    assert set(build_scenarios()) == set(SCENARIOS)


def test_the_capture_script_names_only_served_scenarios():
    with open(os.path.join(SCRIPTS_DIR, "capture_admin_docs.mjs"), encoding="utf-8") as handle:
        used = set(re.findall(r'scenario: "([a-z-]+)"', handle.read()))
    assert used and used <= set(SCENARIOS)


def test_a_page_scenario_changes_only_its_own_answers(preview):
    _, base = preview
    assert _request(base, "/api/admin/auth/status")["authenticated"] is True
    assert _request(base, "/api/admin/auth/status", scenario="signed-out")["authenticated"] is False
    assert _request(base, "/api/admin/maintenance/overview", scenario="fresh")["install_state"]["state"] == "none"
    assert _request(base, "/api/admin/maintenance/overview", scenario="signed-out")["install_state"]["state"] == "standard_install"


def test_a_host_with_nothing_installed_has_no_ems_to_answer_and_an_installed_one_has(preview):
    _, base = preview
    for scenario in ("fresh", "setup"):
        request = urllib.request.Request(base + "/api/ui-config", headers={"Referer": f"{base}/?scenario={scenario}"})
        try:
            urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as refused:
            assert refused.code == 503
            assert json.loads(refused.read())["error"] == "ems_not_configured"
        else:
            raise AssertionError(f"the {scenario} host's EMS answered")
    assert _request(base, "/api/ui-config")["ok"] is True


def test_an_unknown_scenario_is_the_installed_system(preview):
    _, base = preview
    overview = _request(base, "/api/admin/maintenance/overview", scenario="no-such-scenario")
    assert overview["install_state"]["state"] == "standard_install"


def test_the_session_heartbeat_keeps_the_scenarios_sign_in(preview):
    """Every click sends a heartbeat whose answer the console adopts as its sign-in state."""

    _, base = preview
    assert _request(base, "/api/admin/auth/refresh", body={})["authenticated"] is True
    assert _request(base, "/api/admin/auth/refresh", scenario="first-start", body={})["requires_initial_password"] is True


def test_the_settings_come_from_the_shipped_builder_over_the_demo_config(preview):
    _, base = preview
    config = _request(base, "/api/admin/maintenance/config")
    assert config["status"] == "ok"
    assert config["config_path"] == "/opt/ems/config/config.json"
    names = [device["name"] for device in config["draft"]["devices"]]
    assert names == [device["name"] for device in demo_config()["devices"]]
    assert config["summary"]["control"]["placeholder_fields"] == []
    assert config["catalog"], "the shipped settings catalog is served"


def test_an_unchanged_draft_checks_clean_and_a_change_is_named(preview):
    _, base = preview
    draft = _request(base, "/api/admin/maintenance/config")["draft"]
    assert _request(base, "/api/admin/maintenance/config/preview", body={"draft": draft})["changed"] is False
    draft["features"]["winter.winter_min_soc"] = 30
    checked = _request(base, "/api/admin/maintenance/config/preview", body={"draft": draft})
    assert checked["validation"]["ok"] is True
    assert [row["path"] for row in checked["diff"]["changes"]] == ["winter.winter_min_soc"]


def test_settings_and_search_agree_on_which_device_is_which(preview):
    _, base = preview
    configured = {
        device["sn"]: device["physical_device_id"]
        for device in _request(base, "/api/admin/maintenance/config")["draft"]["devices"]
        if device.get("kind") != "external_mqtt"
    }
    found = {
        device["serial_number"]: device["physical_device_id"]
        for device in _request(base, "/api/discovery/devices")["devices"]
    }
    for serial, identity in configured.items():
        assert found[serial] == identity


def test_the_guided_setup_search_and_plan_put_the_demo_inverters_in_the_draft(preview):
    _, base = preview
    run = _request(base, "/api/setup/discovery/run", scenario="setup", body={"refresh": True})
    roles = sorted(device.get("role") or device.get("role_suggestion") or "" for device in run["devices"])
    assert roles.count("inverter") == 2
    plan = _request(base, "/api/setup/device-plan", scenario="setup", body={"state": {}})
    assert plan["plan_id"]


def test_the_demo_installation_is_removed_when_the_preview_closes():
    server = start_server("127.0.0.1", 0)
    root = server.installation.root
    assert os.path.isdir(root)
    server.shutdown()
    server.server_close()
    assert not os.path.exists(root)


def test_the_demo_config_names_no_template_placeholder():
    text = json.dumps(demo_config())
    assert "YOUR_SN" not in text
    assert "DEMO-" in text
    assert serve_admin_docs_preview.DEMO_IDENTITY_KEY.startswith(b"ems-admin-docs-preview")


class _FakeEms:
    """The dashboard preview as the docs preview sees it: records each request and answers, the live stream in two parts."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        seen = self.seen = []
        release = self.release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers.items()), "body": self.rfile.read(length) if length else b""})
                if self.path.startswith("/api/events"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(b"data: 1\n\n")
                    self.wfile.flush()
                    release.wait(10)
                    self.wfile.write(b"data: 2\n\n")
                    return
                body = json.dumps({"answered": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


def test_the_app_reads_the_ems_from_the_dashboard_preview_and_answers_its_sign_in_itself():
    """What the dashboard's images in the one app depend on: the EMS's paths, the stream as it comes, the sign-in kept."""

    ems = _FakeEms()
    server = start_server("127.0.0.1", 0, ems_preview=ems.url)
    base = "http://{}:{}".format(*server.server_address)
    try:
        assert _request(base, "/api/live?since=1") == {"answered": "/api/live?since=1"}
        assert _request(base, "/api/auth/status")["authenticated"] is True
        assert [seen["path"] for seen in ems.seen] == ["/api/live?since=1"]

        request = urllib.request.Request(base + "/api/schedule/r1", data=b"{}", method="DELETE",
                                         headers={"Content-Type": "application/json", "X-CSRF-Token": "console-token", "Cookie": "ems-preview-scenario=write-mode"})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.loads(response.read()) == {"answered": "/api/schedule/r1"}
        headers = ems.seen[-1]["headers"]
        assert headers["X-CSRF-Token"] == "preview-csrf-token" and headers["Cookie"] == "ems-preview-scenario=write-mode"

        with urllib.request.urlopen(base + "/api/events", timeout=10) as stream:
            assert stream.readline() == b"data: 1\n"
            ems.release.set()

        with urllib.request.urlopen(base + "/uPlot.min.css", timeout=10) as response:
            assert response.status == 200 and response.headers["Content-Type"].startswith("text/css")
    finally:
        ems.close()
        server.shutdown()
        server.server_close()


def test_an_unreachable_dashboard_preview_is_answered_as_the_console_answers_an_unreachable_ems():
    """A capture whose dashboard preview is missing sees the app's own refusal, never a dropped connection."""

    import http.client
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    server = start_server("127.0.0.1", 0, ems_preview=f"http://127.0.0.1:{closed_port}")
    host, port = server.server_address
    try:
        connection = http.client.HTTPConnection(host, port, timeout=10)
        connection.request("GET", "/api/live")
        response = connection.getresponse()
        assert (response.status, json.loads(response.read())["error"]) == (502, "ems_unreachable")
        connection.close()

        connection = http.client.HTTPConnection(host, port, timeout=10)
        connection.putrequest("POST", "/api/runtime/system")
        connection.putheader("Content-Length", "many")
        connection.endheaders()
        response = connection.getresponse()
        assert (response.status, json.loads(response.read())["error"]) == (400, "bad_request")
        connection.close()
    finally:
        server.shutdown()
        server.server_close()

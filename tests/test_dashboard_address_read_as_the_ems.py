# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin console and diagnose read the dashboard's port and TLS switch as the EMS serves them.

One reading (``ems.config.dashboard_endpoint``): the EMS starts its dashboard
with it, the Admin links to it, diagnose probes it.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from admin.maintenance import _dashboard_url
from ems import config as cfg
from ems import diagnostics

pytestmark = [pytest.mark.unit, pytest.mark.config, pytest.mark.admin]

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "dashboard, url",
    [
        ({}, "http://localhost:8080"),
        ({"port": 9090, "ssl_enabled": True}, "https://localhost:9090"),
        ({"port": "9091", "ssl_enabled": "true"}, "https://localhost:9091"),
        ({"ssl_enabled": "false"}, "http://localhost:8080"),
    ],
)
def test_the_admin_links_to_the_dashboard_the_ems_serves(tmp_path, dashboard, url):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"dashboard": dashboard}), encoding="utf-8")

    assert _dashboard_url(SimpleNamespace(config_exists=True, config_path=config_path)) == url
    assert cfg.dashboard_local_url({"dashboard": dashboard}) == url


def test_the_ems_starts_its_dashboard_with_the_same_reading():
    entry = (ROOT / "ems-solarflow-api-control.py").read_text(encoding="utf-8")

    assert "cfg.dashboard_endpoint(cfg.DASHBOARD_CONFIG)" in entry


def test_diagnose_probes_the_dashboard_the_ems_serves(monkeypatch):
    probed = []

    def urlopen(request, timeout):
        probed.append(request.full_url)
        raise OSError("refused")

    monkeypatch.setattr(diagnostics, "urlopen", urlopen)
    checks = []

    diagnostics.diagnose_dashboard_deep(checks, {"dashboard": {"enabled": "true", "host": "127.0.0.1", "ssl_enabled": "false"}})
    diagnostics.diagnose_dashboard_deep(checks, {"dashboard": {"enabled": "false", "host": "127.0.0.1"}})
    diagnostics.diagnose_dashboard_deep(checks, {"dashboard": {"enabled": True, "host": "127.0.0.1", "port": "9090"}})

    assert probed == ["http://127.0.0.1:8080/", "http://127.0.0.1:9090/"]

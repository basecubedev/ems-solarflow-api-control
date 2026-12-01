# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists that must agree, walked: each pair here once drifted or could without a test noticing.

agent-rules §2: two registries that must agree are held together by a test.
"""

import re
from pathlib import Path

import pytest

from ems import config as cfg
from ems.config_catalog import _SECTIONS, grid_meter_types
from ems.config_init import _LEGACY_GRID_METER_TYPES, GRID_METER_CHOICES

pytestmark = [pytest.mark.contract, pytest.mark.config]

ROOT = Path(__file__).resolve().parents[1]


def _source(path):
    return (ROOT / path).read_text(encoding="utf-8")


def _js_list(path, name):
    body = re.search(rf"{name} = (?:Object\.freeze\()?\[(.*?)\]", _source(path), re.S).group(1)
    return re.findall(r'"([a-z_]+)"', body)


def test_every_grid_meter_has_a_model_transport_and_an_emsctl_choice():
    types = set(grid_meter_types())

    offered = {choice for choice, _label in GRID_METER_CHOICES}

    assert set(cfg.GRID_METER_MODEL_TRANSPORTS) == types
    assert offered | set(_LEGACY_GRID_METER_TYPES) == types
    assert offered.isdisjoint(_LEGACY_GRID_METER_TYPES)


def test_every_control_transport_s_gate_is_forced_off_wherever_gates_are():
    gates = {gate for _transport, gate in cfg._CONTROL_GATE_TRANSPORT.values()}
    protected = cfg.apply_template_placeholder_safety(
        {"system": {gate: True for gate in gates}, "devices": [{"name": "WR1", "ip": None, "sn": "YOUR_SN"}]}
    )

    assert set(cfg.RELEASE_WRITE_GATE_DEFAULTS) == gates
    assert all(protected["system"][gate] is False for gate in gates)
    assert all(cfg.SIMULATION_SYSTEM_OVERRIDES.get(gate) is False for gate in gates)
    assert all(cfg.CONTROL_FLAG_BLOCKING_SIDE.get(gate) is False for gate in gates)
    assert set(re.findall(r'"(allow_[a-z_]+)": ALLOW_', _source("ems/config.py"))) == gates
    paths = re.findall(r'\["(system\.allow_[a-z_]+)"', _source("frontend/admin-modern/src/lib/setupDraft.js").split("WRITE_GATES", 1)[1].split("]);", 1)[0])
    assert set(paths) == {f"system.{gate}" for gate in gates}


def test_the_dashboard_names_every_full_charge_assist_status_the_ems_reports():
    reported = set(re.findall(r'status = "([a-z_]+)"|"status": "([a-z_]+)"', _source("ems/state_store.py")))
    reported = {first or second for first, second in reported}

    assert reported <= set(_js_list("frontend/dashboard-modern/src/lib/devices.js", "ASSIST_STATUSES"))


def test_the_schedule_s_winter_months_preset_is_the_ems_s_default():
    preset = re.search(r"WINTER_MONTHS = Object\.freeze\(\[([0-9, ]+)\]\)", _source("frontend/dashboard-modern/src/lib/schedule.js")).group(1)

    assert [int(month) for month in preset.split(",")] == cfg.WINTER_DEFAULTS["months"]


def test_the_setup_s_download_password_length_is_the_server_s():
    from admin.server import CONFIG_DOWNLOAD_MIN_PASSWORD

    length = re.search(r"DOWNLOAD_MIN_PASSWORD = (\d+);", _source("frontend/admin-modern/src/lib/setupDraft.js")).group(1)

    assert int(length) == CONFIG_DOWNLOAD_MIN_PASSWORD


def _backup_file_kinds():
    """Every kind ems/backup.py records a file under: the middle of each ``(path, kind, required)`` and each ``"kind":``."""

    import ast

    tree = ast.parse(_source("ems/backup.py"))
    names = {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)
    }
    kinds = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple) and len(node.elts) == 3:
            middle, last = node.elts[1], node.elts[2]
            if isinstance(last, ast.Constant) and isinstance(last.value, bool):
                if isinstance(middle, ast.Constant) and isinstance(middle.value, str):
                    kinds.add(middle.value)
                elif isinstance(middle, ast.Name) and isinstance(names.get(middle.id), str):
                    kinds.add(names[middle.id])
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "kind" and isinstance(value, ast.Constant):
                    kinds.add(value.value)
    return kinds | {"influxdb"}


def test_the_maintenance_page_names_every_kind_of_file_a_backup_holds():
    kinds = _backup_file_kinds()
    named = set(_js_list("frontend/dashboard-modern/src/pages/Maintenance.svelte", "FILE_KINDS"))

    assert {"config", "runtime_state", "schedules", "credential_store", "discovery_connections", "dashboard_cert"} <= kinds
    assert kinds <= named


def test_every_catalogue_secret_is_redacted_in_a_support_bundle():
    from ems.config_catalog import is_secret_catalog_field
    from ems.diagnostics import diagnose_redact_value

    secrets = [
        field["path"]
        for section in _SECTIONS
        for field in section.get("fields", [])
        if is_secret_catalog_field(field)
    ]
    assert secrets
    for path in secrets:
        key = path.rsplit(".", 1)[-1]
        assert diagnose_redact_value({key: "a-secret-value"}) == {key: "***REDACTED***"} or "a-secret-value" not in str(
            diagnose_redact_value({key: "a-secret-value"})
        ), path


def test_ci_runs_every_pytest_group_of_the_pull_request_script():
    from tests.test_test_classification import PR_GROUPS

    workflow = _source(".github/workflows/simulated-regression-tests.yml")
    matrix = workflow.split("      matrix:\n        group:\n", 1)[1].split("        python-version:", 1)[0]

    assert set(re.findall(r"- ([a-z-]+)", matrix)) == set(PR_GROUPS) - {"docker"}

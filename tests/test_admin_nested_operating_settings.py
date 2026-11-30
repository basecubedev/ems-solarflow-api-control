# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin console reads and writes an operating setting nested as in ``config.json``.

``system.output_control.median_window`` lives in the runtime state under
``system`` / ``output_control``, like the control tuning around it
(docs/developer/settings-operation-store.md).
"""

import json

import pytest

from admin.config_runtime_overlap import compute_overlap_provenance
from admin.install_context import detect_install_context
from admin.operation_settings import OPERATING_BASE_KEY, operation_changes
from admin.runtime_convergence import _classify, write_targets

pytestmark = [pytest.mark.unit, pytest.mark.admin, pytest.mark.maintenance, pytest.mark.config]

PATH = "system.output_control.median_window"


def _install(tmp_path, runtime=None):
    config = {"system": {"max_total_power": 800, "output_control": {"median_window": 2}}, "devices": []}
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.json").write_text(json.dumps(config), encoding="utf-8")
    if runtime is not None:
        (tmp_path / "data").mkdir(exist_ok=True)
        (tmp_path / "data" / "runtime-state.json").write_text(json.dumps(runtime), encoding="utf-8")
    return detect_install_context(base_dir=str(tmp_path)), config


def test_a_nested_setting_is_a_runtime_section_s_key():
    assert _classify(PATH, {}) == ("section", "system.output_control", "median_window")


def test_the_provenance_shows_the_nested_value_the_runtime_state_holds():
    shown = compute_overlap_provenance(
        {"system": {"output_control": {"median_window": 2}}},
        {"system": {"output_control": {"median_window": 5}}},
    )

    assert shown[PATH]["config_value"] == 2
    assert shown[PATH]["effective_value"] == 5


def test_a_save_writes_a_changed_nested_setting_into_its_place(tmp_path):
    context, config = _install(tmp_path, {"system": {"enabled": True, "output_control": {"median_window": 2}}, "devices": {}})

    changes, targets, issues = operation_changes(
        context,
        config,
        {"features": {PATH: 4}, OPERATING_BASE_KEY: {PATH: 2}},
    )

    assert issues == []
    assert changes == [{"path": PATH, "before": 2, "after": 4, "applies_live": True}]
    assert targets == [(PATH, "section", "system.output_control", "median_window", 4)]

    result = write_targets(context, config, targets)

    assert result["applied"] == [PATH]
    saved = json.loads((tmp_path / "data" / "runtime-state.json").read_text(encoding="utf-8"))
    assert saved["system"]["output_control"]["median_window"] == 4
    assert saved["system"]["enabled"] is True


def test_a_save_refuses_a_nested_value_outside_the_writer_s_range(tmp_path):
    context, config = _install(tmp_path, {"system": {"output_control": {"median_window": 2}}, "devices": {}})

    _changes, targets, issues = operation_changes(
        context,
        config,
        {"features": {PATH: 0}, OPERATING_BASE_KEY: {PATH: 2}},
    )

    assert targets == []
    assert [issue["code"] for issue in issues] == ["operating_value_invalid"]

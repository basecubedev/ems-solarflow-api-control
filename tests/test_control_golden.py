# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The control loop sends every device the same requests, and decides and reports the same, as when its golden files were recorded.

Each built-in scenario of ``tests/golden/control_harness.py`` runs the EMS as
the entry script builds it, over simulated Zendure firmware, a measuring grid
meter and a fake clock, in a process of its own. Its golden file in
``tests/golden/control/`` holds every request the EMS sent a device, in
full, and a digest per 20 cycles of everything else the run recorded: the log,
the control snapshot, the dashboard and InfluxDB data and the history
decisions. A change to the control loop that is meant to change nothing must
leave all of it as it is; ``tests/test_control_equivalence.py`` says where a
run departs from another version of the code.

A change meant to alter control behaviour records the files again
(``python -B tests/golden/control_harness.py --record``) and says why in its
commit.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))

import control_harness  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.power_control, pytest.mark.simulation]

SCENARIOS = [candidate["name"] for candidate in control_harness.builtin_scenarios()]


def _golden(name):
    with open(os.path.join(control_harness.GOLDEN_DIR, f"{name}.json"), encoding="utf-8") as handle:
        return json.load(handle)


def test_every_built_in_scenario_has_a_golden_file_and_every_golden_file_a_scenario():
    recorded = sorted(name[:-5] for name in os.listdir(control_harness.GOLDEN_DIR) if name.endswith(".json"))

    assert recorded == sorted(SCENARIOS)


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_scenario_sends_decides_and_reports_what_its_golden_file_holds(name, tmp_path):
    golden = _golden(name)
    summary = control_harness.golden_summary(control_harness.run_in_process(["--scenario", name], str(tmp_path)))

    assert summary["cycles"] == golden["cycles"]
    for index, (sent, expected) in enumerate(zip(summary["writes"], golden["writes"])):
        assert sent == expected, f"request {index} (cycle {expected[0]}) differs"
    assert len(summary["writes"]) == len(golden["writes"])
    for (block, digest), (expected_block, expected_digest) in zip(summary["blocks"], golden["blocks"]):
        assert (block, digest) == (expected_block, expected_digest), f"cycles of block {expected_block} differ"
    assert summary["digest"] == golden["digest"]


def test_two_runs_of_a_scenario_are_the_same_to_the_byte(tmp_path):
    first = control_harness.run_in_process(["--scenario", "two_devices_pv_first"], str(tmp_path / "a"))
    second = control_harness.run_in_process(["--scenario", "two_devices_pv_first"], str(tmp_path / "b"))

    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)

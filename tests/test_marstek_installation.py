# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A Marstek Venus is regulated beside a Zendure device over the Marstek Local API, and its gate keeps it untouched while shut.

The harness of ``tests/golden/control_harness.py`` runs the real
:class:`ems.marstek.MarstekVenus` against a simulated Local API
(``MarstekApi``): the loop gives it signed watts as ``Passive`` targets with a
countdown, at most every ten seconds, charges it from a surplus, sends nothing
while it does not answer, releases its charge on a stop, and with
``allow_marstek_control_writes`` shut sends it no mode at all.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))

import control_harness  # noqa: E402
from ems import marstek  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.power_control, pytest.mark.simulation]


@pytest.fixture(scope="module")
def traces(tmp_path_factory):
    names = ("marstek_beside_zendure", "marstek_charges_from_surplus", "marstek_gate_shut", "marstek_switched_off_mid_charge")
    return {name: control_harness.run_in_process(["--scenario", name], str(tmp_path_factory.mktemp(name)))["trace"] for name in names}


def _modes(trace, first=-10, last=10**9):
    return [
        (record["c"], write[2]["config"].get("passive_cfg") or write[2]["config"]["mode"])
        for record in trace
        if (isinstance(record["c"], int) and first <= record["c"] < last) or (record["c"] == "shutdown" and last >= 10**9)
        for write in record.get("w", [])
        if write[1] == "/marstek/ES.SetMode"
    ]


def test_the_marstek_battery_feeds_beside_the_zendure_device_through_paced_passive_targets(traces):
    trace = traces["marstek_beside_zendure"]
    modes = [(cycle, cfg) for cycle, cfg in _modes(trace) if isinstance(cycle, int)]

    passive = [(cycle, cfg) for cycle, cfg in modes if isinstance(cfg, dict)]
    assert len(passive) > 30 and all(cfg["power"] > 0 and cfg["cd_time"] == marstek.COUNTDOWN_SECONDS for _cycle, cfg in passive)
    modes = passive
    assert min(later - earlier for (earlier, _a), (later, _b) in zip(modes, modes[1:])) * 5 >= marstek.MIN_WRITE_GAP_SECONDS
    assert any(write[0].startswith("192.168.77.") for record in trace for write in record.get("w", []))


def test_nothing_reaches_a_marstek_battery_that_does_not_answer(traces):
    trace = traces["marstek_beside_zendure"]

    assert _modes(trace, 121, 200) == []
    failures = [entry for record in trace for entry in record.get("logs", []) if entry[2].startswith("event=marstek_setpoint_failed")]
    assert len(failures) <= 1


def test_the_marstek_battery_charges_from_a_surplus_and_its_charge_is_released_on_the_stop(traces):
    trace = traces["marstek_charges_from_surplus"]
    modes = _modes(trace)

    assert sum(1 for _cycle, cfg in modes if isinstance(cfg, dict) and cfg["power"] < 0) > 100
    assert trace[-2]["soc"][0] > trace[1]["soc"][0] + 5
    assert modes[-2:] == [("shutdown", {"power": 0, "cd_time": marstek.COUNTDOWN_SECONDS}), ("shutdown", "Auto")]


def test_with_its_gate_shut_a_marstek_battery_is_sent_no_mode_and_takes_no_share_of_the_target(traces):
    trace = traces["marstek_gate_shut"]
    cycles = [record for record in trace if isinstance(record["c"], int) and record["c"] >= 0]

    assert _modes(trace) == []
    assert all("M1" not in record["status"]["devices"] for record in cycles)
    assert max(record["status"]["devices"]["SF1"]["allocated_target_w"] for record in cycles[20:]) >= 750


def test_switching_control_off_hands_the_battery_back_to_auto_and_on_again_resumes_its_targets(traces):
    trace = traces["marstek_beside_zendure"]

    assert _modes(trace, 250, 300) == [(250, "Auto")] or [mode for _cycle, mode in _modes(trace, 250, 300)] == ["Auto"]
    assert any(isinstance(mode, dict) for _cycle, mode in _modes(trace, 300, 360))


def test_a_battery_switched_off_mid_charge_gets_one_auto_and_no_passive_target_after_it(traces):
    trace = traces["marstek_switched_off_mid_charge"]
    before = [mode for _cycle, mode in _modes(trace, 0, 120)]
    after = [mode for _cycle, mode in _modes(trace, 120)]

    assert sum(1 for mode in before if isinstance(mode, dict) and mode["power"] < 0) > 10
    assert after == ["Auto"]

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An Anker SOLIX battery is regulated beside a Zendure device over Modbus TCP, and its gate keeps it untouched while shut.

The harness of ``tests/golden/control_harness.py`` runs the real
:class:`ems.anker.AnkerSolix` against a simulated register map
(``AnkerLink``): the loop sets third-party control once and gives the battery
signed setpoints, charges it from a surplus, sends nothing while it does not
answer, hands it back with setpoint 0 and the mode it was found in when
control is switched off and on a stop, and with ``allow_anker_control_writes``
shut writes nothing at all.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))

import control_harness  # noqa: E402
from ems import anker  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.power_control, pytest.mark.simulation]


@pytest.fixture(scope="module")
def traces(tmp_path_factory):
    names = ("anker_beside_zendure", "anker_charges_from_surplus", "anker_gate_shut", "anker_switched_off_mid_charge")
    return {name: control_harness.run_in_process(["--scenario", name], str(tmp_path_factory.mktemp(name)))["trace"] for name in names}


def _writes(trace, first=-10, last=10**9):
    return [
        (record["c"], write[1].rsplit("/", 1)[1], write[2].get("mode", write[2].get("power")))
        for record in trace
        if (isinstance(record["c"], int) and first <= record["c"] < last) or (record["c"] == "shutdown" and last >= 10**9)
        for write in record.get("w", [])
        if write[1].startswith("/anker/")
    ]


def _setpoints(writes):
    return [value for _cycle, register, value in writes if register == "10071"]


def test_the_anker_battery_feeds_beside_the_zendure_device_under_third_party_control_set_once(traces):
    trace = traces["anker_beside_zendure"]
    writes = _writes(trace, 0, 120)

    assert writes[0] == (0, "10064", anker.THIRD_PARTY_CONTROL)
    assert [value for _cycle, register, value in writes if register == "10064"] == [anker.THIRD_PARTY_CONTROL]
    assert len(_setpoints(writes)) > 30 and all(value > 0 for value in _setpoints(writes))
    assert any(write[0].startswith("192.168.77.") for record in trace for write in record.get("w", []))


def test_nothing_reaches_an_anker_battery_that_does_not_answer(traces):
    trace = traces["anker_beside_zendure"]

    assert _writes(trace, 121, 200) == []
    failures = [entry for record in trace for entry in record.get("logs", []) if entry[2].startswith("event=anker_setpoint_failed")]
    assert len(failures) <= 1


def test_switching_control_off_hands_the_battery_back_and_on_again_takes_control_once_more(traces):
    trace = traces["anker_beside_zendure"]

    assert [(register, value) for _cycle, register, value in _writes(trace, 250, 300)] == [("10071", 0), ("10064", 0)]
    later = _writes(trace, 300, 360)
    assert later[:2] == [(later[0][0], "10064", anker.THIRD_PARTY_CONTROL), (later[0][0], "10071", later[1][2])]
    assert later[1][2] > 0


def test_the_anker_battery_charges_from_a_surplus_and_is_handed_back_on_the_stop(traces):
    trace = traces["anker_charges_from_surplus"]
    writes = _writes(trace)

    assert sum(1 for value in _setpoints(writes) if value < 0) > 100
    assert trace[-2]["soc"][0] > trace[1]["soc"][0] + 5
    assert [(register, value) for _cycle, register, value in writes if _cycle == "shutdown"][-2:] == [("10071", 0), ("10064", 0)]


def test_with_its_gate_shut_an_anker_battery_is_written_nothing_and_takes_no_share_of_the_target(traces):
    trace = traces["anker_gate_shut"]
    cycles = [record for record in trace if isinstance(record["c"], int) and record["c"] >= 0]

    assert _writes(trace) == []
    assert all("A1" not in record["status"]["devices"] for record in cycles)
    assert max(record["status"]["devices"]["SF1"]["allocated_target_w"] for record in cycles[20:]) >= 750


def test_a_battery_switched_off_mid_charge_is_handed_back_once_and_sent_no_setpoint_after_it(traces):
    trace = traces["anker_switched_off_mid_charge"]
    before = _setpoints(_writes(trace, 0, 120))
    after = [(register, value) for _cycle, register, value in _writes(trace, 120)]

    assert sum(1 for value in before if value < 0) > 10
    assert after == [("10071", 0), ("10064", 0)]

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A battery of another maker is regulated beside a Zendure device through the device contract alone.

The harness of ``tests/golden/control_harness.py`` runs its vendor scenarios:
a :class:`control_harness.VendorClient` names its own family, answers its
capabilities and charge profile itself and takes signed watts, and has none
of what the Zendure state care writes. The control loop shares one target
between it and a Zendure device, lets it charge from a surplus, writes nothing
to it while it is offline or control is switched off, ends its charge on a
stop, and none of the Zendure care -- AC role, Max-SoC, minSoc, bypass,
device settings, full-charge assist -- reaches it.
"""

import os
import statistics
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))

import control_harness  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.power_control, pytest.mark.simulation]

ZENDURE_CARE_EVENTS = (
    "event=write_soc_limits", "event=write_ac_mode_intent", "event=runtime_ac_charge_power_changed",
    "event=write_runtime_device_state", "event=grid_reverse", "event=surplus_export_", "event=device_setting",
    "event=full_charge_assist", "event=winter_min_soc", "event=ac_mode_firmware_control_observed",
)


@pytest.fixture(scope="module")
def traces(tmp_path_factory):
    runs = {}
    for name in ("vendor_beside_zendure", "vendor_charges_from_surplus"):
        runs[name] = control_harness.run_in_process(["--scenario", name], str(tmp_path_factory.mktemp(name)))["trace"]
    return runs


def _setpoints(trace, first=0, last=10**9):
    return [
        (record["c"], write[2]["w"])
        for record in trace
        if isinstance(record["c"], int) and first <= record["c"] < last
        for write in record.get("w", [])
        if write[1] == "/vendor/setpoint"
    ]


def _zendure_limits(trace, first, last):
    return [
        write[2]["properties"]["outputLimit"]
        for record in trace
        if isinstance(record["c"], int) and first <= record["c"] < last
        for write in record.get("w", [])
        if write[0].startswith("192.168.77.") and "outputLimit" in write[2].get("properties", {})
    ]


def test_the_vendor_battery_and_the_zendure_device_share_the_discharge(traces):
    trace = traces["vendor_beside_zendure"]

    vendor = [watts for _cycle, watts in _setpoints(trace, 0, 80)]
    assert vendor and min(vendor) > 0
    assert _zendure_limits(trace, 0, 80)
    assert all(record.get("ok") is not False for record in trace if isinstance(record["c"], int))


def test_nothing_is_sent_to_the_vendor_battery_while_it_is_offline_or_control_is_off(traces):
    trace = traces["vendor_beside_zendure"]

    assert _setpoints(trace, 81, 130) == []
    assert _setpoints(trace, 181, 220) == []
    assert _zendure_limits(trace, 81, 130)
    assert _setpoints(trace, 130, 300)


def test_the_vendor_battery_is_held_by_what_it_says_it_can_do(traces):
    trace = traces["vendor_beside_zendure"]
    soc = {record["c"]: record["soc"][1] for record in trace if isinstance(record["c"], int) and record["c"] >= 0}

    discharging = soc[230] - soc[249]
    held = soc[256] - soc[279]
    assert discharging > 0.2
    assert held < discharging / 10
    assert _setpoints(trace, 256, 280)


def test_a_vendor_battery_whose_telemetry_says_acmode_1_is_still_regulated_and_not_switched(traces):
    trace = traces["vendor_beside_zendure"]

    allocated = [
        record["status"]["devices"]["V1"]["allocated_target_w"]
        for record in trace if isinstance(record["c"], int) and 152 <= record["c"] < 176
    ]
    assert len(allocated) == 24 and min(allocated) > 0


def test_the_vendor_battery_charges_from_a_surplus_and_its_charge_ends_on_the_stop(traces):
    trace = traces["vendor_charges_from_surplus"]

    charges = [watts for _cycle, watts in _setpoints(trace) if watts < 0]
    assert len(charges) > 100
    first_soc, last_soc = trace[1]["soc"][0], trace[-2]["soc"][0]
    assert last_soc > first_soc + 10
    shutdown = [write for write in trace[-1]["w"] if write[1] == "/vendor/setpoint"]
    assert shutdown == [["192.168.78.10", "/vendor/setpoint", {"w": 0}]]
    assert statistics.mean(charges) < -200


@pytest.mark.parametrize("name", ["vendor_beside_zendure", "vendor_charges_from_surplus"])
def test_no_zendure_care_reaches_the_vendor_battery(traces, name):
    trace = traces[name]

    sent = [write for record in trace for write in record.get("w", []) if write[0].startswith("192.168.78.")]
    assert sent and {write[1] for write in sent} == {"/vendor/setpoint"}
    care = [
        entry[2] for record in trace for entry in record.get("logs", [])
        if "device=V1" in entry[2] and entry[2].startswith(ZENDURE_CARE_EVENTS)
    ]
    assert care == []

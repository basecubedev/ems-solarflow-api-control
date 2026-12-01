# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Overview shows at once whether AC charging and AC discharging are switched on (#429).

The snapshot names the devices each switch lets charge or supply the house, as
the controller's own permission checks answer: the AC charging feature switch,
each device's switch and its model for a charge, each device's switch for a
discharge. A device with control switched off is not counted.
"""

import pytest

from dashboard.telemetry import build_dashboard_snapshot
from ems.clients import zero_device_state
from ems.controller import EMSController
from tests.test_write_gates import RuntimeStateStub, ShellyStub, chargeable_device, device

pytestmark = [pytest.mark.unit, pytest.mark.power_control]


class RuntimeState(RuntimeStateStub):
    def __init__(self, *, ac_charging, devices):
        super().__init__(devices=devices)
        self.data = {"ac_charge_control": {"enabled": ac_charging}, "devices": devices}


def _snapshot(devices, *, ac_charging=True, runtime_devices=None):
    controller = EMSController(devices=devices, shelly=ShellyStub(0), sleep_enabled=False)
    controller.runtime_state = RuntimeState(ac_charging=ac_charging, devices=runtime_devices or {})
    states = [zero_device_state() for _ in devices]
    return build_dashboard_snapshot(
        controller,
        0,
        states,
        [0] * len(devices),
        [0] * len(devices),
        0,
        0,
        enabled=True,
        max_total_power=1600,
        min_output_limit=35,
    )["ac_switches"]


def test_every_switch_on_names_every_device():
    switches = _snapshot([chargeable_device("WR1"), chargeable_device("WR2")])

    assert switches == {
        "devices": ["WR1", "WR2"],
        "charge": {"enabled": True, "devices": ["WR1", "WR2"]},
        "discharge": {"devices": ["WR1", "WR2"]},
    }


def test_the_feature_switch_off_lets_no_device_charge():
    switches = _snapshot([chargeable_device("WR1")], ac_charging=False)

    assert switches["charge"] == {"enabled": False, "devices": []}
    assert switches["discharge"] == {"devices": ["WR1"]}


def test_a_device_switch_off_leaves_that_device_out():
    switches = _snapshot(
        [chargeable_device("WR1"), chargeable_device("WR2")],
        runtime_devices={"WR1": {"ac_charge_enabled": False}, "WR2": {"ac_discharge_enabled": False}},
    )

    assert switches["charge"]["devices"] == ["WR2"]
    assert switches["discharge"]["devices"] == ["WR1"]


def test_a_model_without_an_ac_charge_path_never_charges():
    plain = device("WR2")
    plain.hardware_profile = None

    switches = _snapshot([chargeable_device("WR1"), plain])

    assert switches["charge"]["devices"] == ["WR1"]
    assert switches["discharge"]["devices"] == ["WR1", "WR2"]


@pytest.mark.parametrize("enabled", [False, "off"])
def test_a_device_with_control_off_is_not_counted(enabled):
    switches = _snapshot(
        [chargeable_device("WR1"), chargeable_device("WR2")],
        runtime_devices={"WR2": {"enabled": enabled}},
    )

    assert switches == {
        "devices": ["WR1"],
        "charge": {"enabled": True, "devices": ["WR1"]},
        "discharge": {"devices": ["WR1"]},
    }

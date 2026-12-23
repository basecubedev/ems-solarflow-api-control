# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every Zendure client has what the device contract names, and the control loop asks the device what it can do."""

import ast
import inspect
import os
import sys
from types import SimpleNamespace

import pytest

from ems import device_contract
from ems.clients import ZendureClient
from ems.models import DeviceCapabilities
from ems.simulation import SimulatedZendureClient
from ems.zendure.capabilities import detect_capabilities
from ems.zendure_mqtt.device_client import ZendureMqttDeviceClient
from tests.helpers.controller import make_state

pytestmark = [pytest.mark.unit, pytest.mark.power_control]


def _members(cls):
    """What ``cls`` defines on the class and what its ``__init__`` assigns to ``self``."""

    names = {name for klass in cls.__mro__ for name in vars(klass)}
    tree = ast.parse(inspect.getsource(cls))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self" and isinstance(node.ctx, ast.Store):
            names.add(node.attr)
    return names


@pytest.mark.parametrize("cls", [ZendureClient, ZendureMqttDeviceClient], ids=lambda cls: cls.__name__)
def test_a_zendure_client_has_every_member_of_the_device_contract(cls):
    members = _members(cls)

    assert [name for name in device_contract.CONTRACT_ATTRIBUTES if name not in members] == []
    assert [name for name in device_contract.CONTRACT_METHODS if not callable(getattr(cls, name, None))] == []
    assert cls.family == device_contract.FAMILY_ZENDURE


def test_the_protocol_names_every_member_the_two_lists_hold():
    declared = set(device_contract.ControlledDevice.__annotations__) | {
        name for name, value in vars(device_contract.ControlledDevice).items() if callable(value) and not name.startswith("_")
    }

    assert set(device_contract.CONTRACT_METHODS) <= declared
    assert {"name", "family", "control_gate", "max_power"} <= declared


def test_a_device_that_names_no_family_is_a_zendure_device_and_one_that_names_another_is_not():
    assert device_contract.device_family(SimpleNamespace()) == "zendure"
    assert device_contract.is_zendure(SimpleNamespace(family=None))
    assert not device_contract.is_zendure(SimpleNamespace(family="marstek"))
    assert device_contract.is_zendure(SimulatedZendureClient("WR1"))


def test_the_capabilities_come_from_the_device_and_a_zendure_report_is_read_as_zendure_firmware_sets_it():
    state = make_state(soc=80, soc_limit=0)
    refused = DeviceCapabilities(can_charge=False, can_discharge=False, can_export=False, can_ac_charge=False, reason="vendor")
    vendor = SimpleNamespace(capabilities=lambda _state: refused)

    assert device_contract.capabilities_of(vendor, state) is refused
    assert device_contract.capabilities_of(SimpleNamespace(), state) == detect_capabilities(state)
    assert device_contract.capabilities_of(SimulatedZendureClient("WR1"), state) == detect_capabilities(state)


def test_a_device_of_another_family_has_the_contract_and_answers_what_the_catalogue_answers_for_zendure():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))
    import control_harness

    cls = control_harness.VendorClient
    members = _members(cls)
    assert [name for name in device_contract.CONTRACT_ATTRIBUTES if name not in members] == []
    assert [name for name in device_contract.CONTRACT_METHODS + device_contract.OTHER_FAMILY_METHODS if not callable(getattr(cls, name, None))] == []
    assert cls.family != device_contract.FAMILY_ZENDURE


def test_a_device_of_another_family_that_answers_no_capabilities_is_refused_not_read_as_zendure():
    with pytest.raises(TypeError, match="marstek device M1 answers no capabilities"):
        device_contract.capabilities_of(SimpleNamespace(family="marstek", name="M1"), make_state())

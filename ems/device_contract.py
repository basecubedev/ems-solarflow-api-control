# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the control loop asks of a device it controls, whatever its maker.

The controller regulates every device through the same members: it reads a
device's telemetry (``fetch``) and what the device can do this cycle
(``capabilities``), allocates the total target over the devices by their
limits and weights, and hands each one signed watts (``dispatch_output_limit``:
positive feeds the house, negative charges the battery), behind the write gate
its transport names (``control_gate``). The bookkeeping of a charge the EMS
commanded (``charge_commanded`` and the exits) lets the loop end a charge it
started, however the device carries it out.

A device may also answer ``note_commandable(bool)``: each cycle the loop says
whether it may command the device at all (control and the device switched
on, its role, its write gate), so a device that keeps a target alive by
itself -- a Marstek renewing a countdown -- stops, and hands itself back.

``family`` names the maker. Everything a maker's firmware needs beyond the
contract -- for Zendure the AC role, the full-charge assist, ``minSoc`` and
``socSet``, the bypass and the device settings -- runs only for a device of
that family; a device that names no family is a Zendure device, as every
client and test double before this contract was. Import-side-effect-free.
"""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ems.power_direction import OPERATION_CHARGE

FAMILY_ZENDURE = "zendure"

CONTRACT_ATTRIBUTES = (
    "name",
    "family",
    "control_gate",
    "supports_state_reconciliation",
    "max_power",
    "pv_kwp",
    "battery_kwh",
    "pv_priority_factor",
    "min_soc",
    "max_soc",
    "ac_charge_enabled",
    "ac_discharge_enabled",
    "max_charge_power_w",
    "hardware_profile",
    "observed_product",
    "read_health",
    "write_health",
    "charge_commanded",
    "charge_exit_due",
    "charge_exit_exhausted",
    "found_exit_due",
    "found_exit_exhausted",
    "found_exit_attempts",
    "found_charge_left",
)

CONTRACT_METHODS = (
    "fetch",
    "capabilities",
    "dispatch_output_limit",
    "write_output_limit",
    "release_charge_record",
    "resolved_hardware_profile",
)

OTHER_FAMILY_METHODS = ("charge_profile",)
"""What a device of another family answers itself, where a Zendure device's answer comes from the hardware catalogue."""


@runtime_checkable
class ControlledDevice(Protocol):
    """A device the control loop regulates; see the module docstring for what each member means."""

    name: str
    family: str
    control_gate: str
    supports_state_reconciliation: bool
    max_power: float
    pv_kwp: float
    battery_kwh: float
    pv_priority_factor: float
    min_soc: float
    max_soc: float
    ac_charge_enabled: bool
    ac_discharge_enabled: bool
    max_charge_power_w: float

    def fetch(self):
        """This cycle's telemetry as a :class:`ems.models.DeviceState`, or ``None`` when the device did not answer."""

    def capabilities(self, state):
        """What the device can do this cycle, as :class:`ems.models.DeviceCapabilities`, read from ``state``."""

    def dispatch_output_limit(self, value, charge_exit=None):
        """Send signed watts; return the dispatch result (:mod:`ems.mqtt_control.dispatch`)."""

    def write_output_limit(self, value):
        """Send a feed-in limit in watts; return whether the device took it."""

    def release_charge_record(self):
        """Forget a charge the EMS commanded, once the device left it."""

    def resolved_hardware_profile(self):
        """The model the device is, as far as it is known, or ``None``."""

    def charge_profile(self):
        """A device of another family: whether it has an AC charge path and its rated power (:class:`DeviceChargeProfile`)."""


@dataclass(frozen=True)
class DeviceChargeProfile:
    """What a device of another maker says of its AC charge (``charge_profile()``): whether it has one, and its rated power.

    A Zendure device answers from the hardware catalogue
    (:mod:`ems.mqtt_control.zendure_profiles`) instead.
    """

    supports_charge: bool
    rated_charge_power_w: int = 0
    device_settings: tuple = ()

    def supports_operation(self, operation):
        return self.supports_charge if operation == OPERATION_CHARGE else True


def device_family(device):
    """The maker ``device`` names, :data:`FAMILY_ZENDURE` when it names none (or no word)."""

    family = getattr(device, "family", None)
    return family if isinstance(family, str) and family else FAMILY_ZENDURE


def is_zendure(device):
    """Whether ``device`` is a Zendure device, which the Zendure state care looks after."""

    return device_family(device) == FAMILY_ZENDURE


def capabilities_of(device, state):
    """``device.capabilities(state)``; a Zendure device without the method (a test double) is read as Zendure firmware sets its report.

    A device of another family has to answer itself: reading its state as
    Zendure firmware would be a guess about a battery the EMS knows nothing of.
    """

    answer = getattr(device, "capabilities", None)
    if callable(answer):
        return answer(state)
    if not is_zendure(device):
        raise TypeError(f"{device_family(device)} device {getattr(device, 'name', '?')} answers no capabilities")
    from ems.zendure.capabilities import detect_capabilities

    return detect_capabilities(state)

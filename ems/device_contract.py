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

``family`` names the maker. Everything a maker's firmware needs beyond the
contract -- for Zendure the AC role, the full-charge assist, ``minSoc`` and
``socSet``, the bypass and the device settings -- runs only for a device of
that family; a device that names no family is a Zendure device, as every
client and test double before this contract was. Import-side-effect-free.
"""

from typing import Protocol, runtime_checkable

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


def device_family(device):
    """The maker ``device`` names, :data:`FAMILY_ZENDURE` when it names none."""

    return getattr(device, "family", None) or FAMILY_ZENDURE


def is_zendure(device):
    """Whether ``device`` is a Zendure device, which the Zendure state care looks after."""

    return device_family(device) == FAMILY_ZENDURE


def capabilities_of(device, state):
    """``device.capabilities(state)``; a device without the method is read as a Zendure device."""

    answer = getattr(device, "capabilities", None)
    if callable(answer):
        return answer(state)
    from ems.zendure.capabilities import detect_capabilities

    return detect_capabilities(state)

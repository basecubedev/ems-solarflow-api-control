# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Charge allocation: one primitive, a second weight function.

The discharge side already weights by usable energy above the floor and splits
the total with weighted_limited_allocation. Charging weights by the energy still
missing below the ceiling and splits it with the same primitive, so a change to
the allocation rules reaches both directions.
"""

from types import SimpleNamespace

import pytest

from ems.ac_charge_control import (
    MIN_DEVICE_CHARGE_W,
    allocate_charge_targets,
    charge_headroom_weight,
    resolve_max_charge_power_w,
)
from ems.clients import parse_device
from ems.models import DeviceCapabilities

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
    pytest.mark.simulation,
]


def _state(soc, max_soc=100, pack_num=2, pack_in=0, charge_max_limit_w=1000):
    return SimpleNamespace(
        soc=soc,
        max_soc=max_soc,
        pack_num=pack_num,
        pack_in=pack_in,
        charge_max_limit_w=charge_max_limit_w,
    )


def _device(max_power=800, max_charge_power_w=0, battery_kwh=2.0):
    return SimpleNamespace(
        max_power=max_power,
        max_charge_power_w=max_charge_power_w,
        battery_kwh=battery_kwh,
    )


def _allocate(total, states, devices, capabilities, chargeable, **kwargs):
    """Allocate against the ceilings the controller would resolve."""

    ceilings = [
        resolve_max_charge_power_w(device, state)
        for device, state in zip(devices, states)
    ]
    return allocate_charge_targets(
        total, states, devices, capabilities, chargeable, ceilings, **kwargs
    )


def _capability(can_charge=True):
    return DeviceCapabilities(
        can_charge=can_charge,
        can_discharge=True,
        can_export=True,
        can_ac_charge=can_charge,
        reason="test",
    )


def test_weight_is_the_mirror_of_the_discharge_weight():
    # 40 percentage points of headroom on a 2 kWh battery.
    assert charge_headroom_weight(_state(60), _device(), _capability()) == pytest.approx(0.8)
    # A full device absorbs nothing.
    assert charge_headroom_weight(_state(100), _device(), _capability()) == 0
    # A firmware charge inhibit removes it regardless of headroom.
    assert charge_headroom_weight(_state(20), _device(), _capability(False)) == 0
    # An unknown ceiling is not an invitation to guess one.
    assert charge_headroom_weight(_state(20, max_soc=0), _device(), _capability()) == 0


def test_a_device_without_a_battery_is_never_allocated_a_charge():
    """The mirrored formula is not mirrored in its safety.

    On the discharge side a device with no pack reads as "below the floor" and
    is skipped by accident. On the charge side the same arithmetic reads as
    "completely empty" and would hand it the whole charge — telling hardware
    with nowhere to put the energy to draw from the grid. Battery presence is
    taken from telemetry, the same way the full-charge assist takes it.
    """

    no_pack = _state(soc=0, pack_num=0)

    assert charge_headroom_weight(no_pack, _device(), _capability()) == 0
    assert _allocate(
        600, [no_pack], [_device()], [_capability()], [True]
    ) == [0]


def test_the_emptier_battery_takes_the_larger_share():
    states = [_state(20), _state(80)]
    devices = [_device(), _device()]
    capabilities = [_capability(), _capability()]

    targets = _allocate(800, states, devices, capabilities, [True, True])

    assert sum(targets) == -800
    # 80 vs 20 points of headroom: four times the share.
    assert targets == [-640, -160]


def test_a_device_that_may_not_charge_is_skipped_entirely():
    states = [_state(20), _state(20)]
    devices = [_device(), _device()]
    capabilities = [_capability(), _capability()]

    targets = _allocate(600, states, devices, capabilities, [True, False])

    assert targets == [-600, 0]


def test_a_per_device_limit_caps_its_share_and_the_rest_moves_on():
    states = [_state(20), _state(20)]
    devices = [_device(max_charge_power_w=200), _device()]
    capabilities = [_capability(), _capability()]

    targets = _allocate(800, states, devices, capabilities, [True, True])

    assert targets[0] == -200
    assert targets[1] == -600


def test_nothing_is_allocated_when_no_device_can_take_it():
    states = [_state(100)]
    devices = [_device()]

    targets = _allocate(500, states, devices, [_capability()], [True])

    assert targets == [0]


def test_the_charge_limit_comes_from_the_device_not_from_its_output_rating():
    """Feeding out and drawing in are different paths with different ratings.

    A SolarFlow 800 Pro 2 reports an 800 W output limit and a 1000 W charge
    ceiling, and the reason they are not interchangeable is physical: an
    inverter's output adds to the house current on a circuit whose breaker sits
    upstream of the injection point, while a charge is drawn through that
    breaker and protected by it.
    """

    device = _device(max_power=800)
    reports_1000 = _state(soc=50, charge_max_limit_w=1000)

    assert resolve_max_charge_power_w(device, reports_1000) == 1000
    # The output rating is never borrowed as a charge rating.
    assert resolve_max_charge_power_w(device, _state(soc=50, charge_max_limit_w=None)) == 0


def test_an_operator_may_go_below_the_device_ceiling_but_not_above_it():
    reports_1000 = _state(soc=50, charge_max_limit_w=1000)

    assert resolve_max_charge_power_w(_device(max_charge_power_w=400), reports_1000) == 400
    # Above the ceiling the device decides: it is the one that has to accept it.
    assert resolve_max_charge_power_w(_device(max_charge_power_w=3000), reports_1000) == 1000
    # Without a reported ceiling an explicit setting still stands on its own.
    assert resolve_max_charge_power_w(
        _device(max_charge_power_w=600), _state(soc=50, charge_max_limit_w=None)
    ) == 600
    # A device that reports 0 has refused; the setting does not overrule it.
    assert resolve_max_charge_power_w(
        _device(max_charge_power_w=600), _state(soc=50, charge_max_limit_w=0)
    ) == 0


def test_a_device_with_no_reported_ceiling_and_no_rating_charges_nothing():
    """Without a report, a rating or a setting there is no figure to charge at.

    The controller passes the model's rating; a model without one, or a caller
    that passes none, leaves nothing to guess from.
    """

    assert resolve_max_charge_power_w(_device(max_power=800), None) == 0
    assert resolve_max_charge_power_w(_device(max_power="?"), _state(soc=50, charge_max_limit_w="?")) == 0


def test_the_export_switch_changes_no_charge_headroom_and_no_charge_ceiling():
    """gridReverse is ems.zendure.surplus_export's to read and to set, not the charge allocation's.

    A device with export allowed and a full battery stops curtailing: its PV
    leaves whatever the EMS allocates. ``ems.zendure.surplus_export`` models that role
    (tests/test_surplus_export_control.py); what a device may take in by AC
    stays the same either way.
    """

    telemetry = {"electricLevel": 50, "socSet": 1000, "packNum": 2, "chargeMaxLimit": 1000}
    on = parse_device({"properties": dict(telemetry, gridReverse=1)})
    off = parse_device({"properties": dict(telemetry, gridReverse=2)})

    assert (on.grid_reverse, off.grid_reverse) == (1, 2)
    assert charge_headroom_weight(on, _device(), _capability()) == charge_headroom_weight(
        off, _device(), _capability()
    )
    assert resolve_max_charge_power_w(_device(), on) == resolve_max_charge_power_w(_device(), off)


def test_the_charge_catalogue_matches_the_owner_device_list():
    """The registry is the owner's AC-charging catalogue, one row per model,
    with the charge power Zendure itself states for it.

    Pinned as data rather than prose: a model silently flipping here changes
    whether the EMS will ever push power into it, and a rating changing changes
    how much it may draw through the house wiring.
    """

    from ems.mqtt_control.zendure_profiles import _HARDWARE_PROFILES

    charging = {p.display_label: p.rated_charge_power_w for p in _HARDWARE_PROFILES if p.supports_charge}

    assert charging == {
        "SolarFlow 800": 800,
        "SolarFlow 800 Plus": 1000,
        "SolarFlow 800 Pro": 1000,
        "SolarFlow 800 Pro 2": 1000,
        "SolarFlow 1600 AC+": 1600,
        "SolarFlow 2400 AC": 2400,
        "SolarFlow 2400 AC+": 2400,
        "SolarFlow 2400 Pro": 2400,
        "SolarFlow 3000 Mix AC+": 3000,
        "SolarFlow 4000 Mix AC+": 4000,
        "Hyper 2000": 1200,
    }


def _table_rows(path, heading):
    """The data rows of the first table under ``heading``, as lists of trimmed cells."""

    from pathlib import Path

    lines = (Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8").splitlines()
    start = lines.index(heading)
    rows, inside = [], False
    for line in lines[start + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if inside and not set("".join(cells)) <= set("-: "):
                rows.append(cells)
            inside = True
        elif inside:
            break
    return rows


def test_the_charging_docs_name_exactly_the_models_the_profiles_let_charge():
    """docs/ac-charging.md and the AC column of docs/user/supported-setups.md are
    kept by hand beside the profiles; a model that charges in one and not in the
    other tells an operator the wrong thing about what the EMS will do."""

    from ems.mqtt_control.zendure_profiles import _HARDWARE_PROFILES, resolve_hardware_profile

    charging = {p.display_label for p in _HARDWARE_PROFILES if p.supports_charge}
    told = {cells[1] for cells in _table_rows("docs/ac-charging.md", "## Which models charge") if cells[0] == "yes"}
    assert told == charging

    for model, _status, ac, _notes in _table_rows("docs/user/supported-setups.md", "## Supported Zendure Devices (Local API / ZenSDK)"):
        profile = resolve_hardware_profile(model)
        assert profile is not None, model
        assert (ac != "No AC charge path") == profile.supports_charge, model


def test_the_charging_docs_give_each_model_its_rated_charge_power():
    """The watts beside each charging model in both tables are the rating that
    caps what the EMS lets that model draw; a figure kept by hand that drifts
    from the profile tells an operator a limit the EMS does not apply."""

    from ems.mqtt_control.zendure_profiles import _HARDWARE_PROFILES, resolve_hardware_profile

    rated = {p.display_label: f"{p.rated_charge_power_w} W" for p in _HARDWARE_PROFILES if p.supports_charge}
    told = {cells[1]: cells[2] for cells in _table_rows("docs/ac-charging.md", "## Which models charge") if cells[0] == "yes"}
    assert told == rated

    for model, _status, ac, _notes in _table_rows("docs/user/supported-setups.md", "## Supported Zendure Devices (Local API / ZenSDK)"):
        profile = resolve_hardware_profile(model)
        if profile.supports_charge:
            assert f"({profile.rated_charge_power_w} W)" in ac, model


def test_the_mqtt_doc_sends_a_charge_to_exactly_the_models_with_a_charge_path():
    """The examples in the MQTT power-control reference are a claim about what a
    negative target does; they went stale once already, still rejecting a charge
    for every ZenSDK model after the regulator charged them over MQTT."""

    import re

    from ems.mqtt_control.zendure_profiles import HARDWARE_PROFILES

    examples = {}
    for cells in _table_rows("docs/technical/zendure-mqtt-power-control.md", "## Operation and target validation"):
        named = re.fullmatch(r"`([a-z0-9_]+)` −500", cells[0])
        if named:
            examples[named.group(1)] = cells[1]

    assert examples, "the MQTT doc lists no profile examples under its validation table"
    for name, result in examples.items():
        profile = HARDWARE_PROFILES[name]
        assert ("charge command" in result) == profile.supports_charge, name
        assert ("`charge_target_unsupported`" in result) == (not profile.supports_charge), name
    assert {profile.supports_charge for profile in map(HARDWARE_PROFILES.get, examples)} == {True, False}


def test_every_charging_model_names_what_the_permission_rests_on():
    """A catalogue claim must never be indistinguishable from an observation."""

    from ems.mqtt_control.zendure_profiles import (
        CHARGE_EVIDENCE_MEASURED,
        CHARGE_EVIDENCE_NONE,
        CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        _HARDWARE_PROFILES,
    )

    for profile in _HARDWARE_PROFILES:
        expected = {CHARGE_EVIDENCE_MEASURED, CHARGE_EVIDENCE_VENDOR_CATALOGUE}
        if profile.supports_charge:
            assert profile.charge_evidence in expected, profile.display_label
        else:
            assert profile.charge_evidence == CHARGE_EVIDENCE_NONE, profile.display_label

    measured = {
        p.display_label
        for p in _HARDWARE_PROFILES
        if p.charge_evidence == CHARGE_EVIDENCE_MEASURED
    }
    # Only the maintainer's own hardware was put on a probe.
    assert measured == {"SolarFlow 800 Pro 2"}


def test_a_model_the_ems_cannot_command_is_never_given_a_charge_permission():
    """The ACE 1500 does AC charge, and the EMS has no way to tell it to.

    A capability without an actuator is not a permission; the flag gates a
    command, so it follows the write path and not the datasheet.
    """

    from ems.mqtt_control.zendure_profiles import _HARDWARE_PROFILES

    for profile in _HARDWARE_PROFILES:
        if not profile.writable:
            assert not profile.supports_charge, profile.display_label


def test_the_mix_models_resolve_under_both_word_orders():
    """The product is written "4000 Mix AC+" and "Mix 4000 AC+" in the wild.

    A name that does not resolve leaves the device telemetry-only, so it is
    never controlled at all -- charge flag or no charge flag.
    """

    from ems.mqtt_control.zendure_profiles import resolve_hardware_profile

    for name, expected in (
        ("SolarFlow 4000 Mix AC+", "solarflow_4000_ac_plus"),
        ("SolarFlow Mix 4000 AC+", "solarflow_4000_ac_plus"),
        # The name this profile was created under, kept so existing configs
        # still resolve even though only the Mix variant exists.
        ("SolarFlow 4000 AC+", "solarflow_4000_ac_plus"),
        ("SolarFlow 3000 Mix AC+", "solarflow_3000_ac_plus"),
        ("SolarFlow Mix 3000 AC+", "solarflow_3000_ac_plus"),
    ):
        profile = resolve_hardware_profile(name)
        assert profile is not None, name
        assert profile.canonical_name == expected, name


def test_a_share_too_small_to_be_worth_a_direction_change_is_concentrated():
    """The band's lower edge bounds the total, and the total is then split.

    The design folded `min_charge_power_w` away on the argument that the edge
    already is the smallest commanded charge. That holds for one device: six
    devices sharing 105 W take 17 W each, six AC direction changes buying
    nothing, and a draw that small may not register in gridInputPower at all --
    which would raise ac_charge_not_delivered about a charge working as well as
    it ever could.
    """

    states = [_state(soc=50)] * 6
    devices = [_device()] * 6
    capabilities = [_capability()] * 6

    targets = _allocate(105, states, devices, capabilities, [True] * 6)

    taking = [value for value in targets if value != 0]
    assert len(taking) == 2, targets
    assert all(abs(value) >= MIN_DEVICE_CHARGE_W for value in taking), targets
    assert sum(targets) == pytest.approx(-105, abs=2)


def test_a_nearly_full_device_is_left_out_rather_than_trickled():
    """1 W of charge is a relay operation that buys a milliwatt-hour."""

    states = [_state(soc=99), _state(soc=50), _state(soc=50)]
    devices = [_device()] * 3

    targets = _allocate(
        105, states, devices, [_capability()] * 3, [True] * 3
    )

    assert targets[0] == 0
    assert all(abs(value) >= MIN_DEVICE_CHARGE_W for value in targets[1:])


def test_a_large_charge_still_spreads_across_the_fleet():
    """The minimum is a floor on a share, never a reason to concentrate."""

    states = [_state(soc=50)] * 6
    targets = _allocate(
        900, states, [_device()] * 6, [_capability()] * 6, [True] * 6
    )

    assert all(value < 0 for value in targets), targets
    assert max(targets) - min(targets) == 0, targets
    assert sum(targets) == pytest.approx(-900, abs=6)


def test_the_last_device_keeps_a_share_below_the_minimum():
    """Refusing it would leave the surplus unabsorbed while the direction still
    says charge, which is exactly the windup the floor exists to prevent."""

    states = [_state(soc=50)] * 3
    targets = _allocate(
        30, states, [_device()] * 3, [_capability()] * 3, [True] * 3
    )

    taking = [value for value in targets if value != 0]
    assert len(taking) == 1
    assert taking[0] == -30


def test_a_battery_only_device_needs_no_pv_to_take_part():
    """The device class the feature exists for: a SolarFlow 2400 AC has no PV.

    Nothing classifies devices as "has PV" or not, and nothing needs to. The
    PV-first stage keys on *measured* PV, so a device without any contributes a
    weight of zero and is served by the battery stage instead; the charge weight
    never looks at PV at all. A `pv_kwp` left at the default on a PV-less device
    is therefore harmless -- it only ever multiplies a measured PV share, and
    that share is zero.
    """

    from ems.target_control import pv_first_weight

    battery_only = _device()
    battery_only.pv_kwp = 1.0

    # No measured PV: no PV-first share, whatever pv_kwp says.
    assert pv_first_weight(0, battery_only) == 0
    assert pv_first_weight(-5, battery_only) == 0

    # The charge side weights room in the battery, not panels.
    assert charge_headroom_weight(_state(soc=50), battery_only, _capability()) > 0


def test_no_pv_right_now_is_not_evidence_of_a_device_without_pv():
    """Every device reports zero PV at night.

    Deriving "this device has no panels" from an instantaneous zero would
    reclassify the whole fleet every evening. The reason nothing needs that
    classification is that both kinds of device are already served correctly by
    the same rule: no measured PV, no PV-first share.
    """

    from ems.target_control import pv_first_weight

    with_panels = _device()
    with_panels.pv_kwp = 4.0
    with_panels.pv_priority_factor = 1.0
    without_panels = _device()
    without_panels.pv_kwp = 1.0
    without_panels.pv_priority_factor = 1.0

    # At night the two are indistinguishable, and treated identically.
    assert pv_first_weight(0, with_panels) == pv_first_weight(0, without_panels) == 0

    # In daylight the measured share is what separates them, not a label.
    assert pv_first_weight(500, with_panels) > pv_first_weight(500, without_panels)


def test_the_smallest_charge_and_the_hold_charge_are_the_ones_given():
    states = [_state(soc=10), _state(soc=90)]
    devices = [_device(), _device()]
    capabilities = [_capability(), _capability()]
    share = -_allocate(400, states, devices, capabilities, [True, True], charging_now=[True, True])[1]
    assert MIN_DEVICE_CHARGE_W / 2 <= share < MIN_DEVICE_CHARGE_W

    lower_entry = _allocate(400, states, devices, capabilities, [True, True], min_share_w=share - 1)
    higher_hold = _allocate(
        400, states, devices, capabilities, [True, True], charging_now=[True, True], hold_w=share + 1
    )

    assert lower_entry[1] == -share, lower_entry
    assert higher_hold[1] == 0, higher_hold
    assert sum(lower_entry) == sum(higher_hold) == -400


def test_a_device_already_charging_keeps_its_place_until_half_the_minimum():
    """Leaving and rejoining on every wobble of the total is two relay moves."""

    states = [_state(soc=10), _state(soc=90)]
    devices = [_device(), _device()]
    capabilities = [_capability(), _capability()]

    fresh = _allocate(400, states, devices, capabilities, [True, True])
    held = _allocate(
        400, states, devices, capabilities, [True, True], charging_now=[True, True]
    )

    assert fresh[1] == 0, fresh
    assert MIN_DEVICE_CHARGE_W / 2 <= -held[1] < MIN_DEVICE_CHARGE_W, held
    assert sum(held) == sum(fresh) == -400

    tiny = _allocate(
        150, states, devices, capabilities, [True, True], charging_now=[True, True]
    )
    assert tiny[1] == 0, tiny

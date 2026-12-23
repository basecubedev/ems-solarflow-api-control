# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A charge ends once ``exit_confirm_cycles`` readings since it began showed no surplus left.

Discussion #460 and issue #458: a fridge compressor's inrush, one reading,
ended every charge and moved the relay twice. The shipped count is two of the
confirmation window's readings; until it is reached the direction is held and
every charging device keeps a charge, since 0 W is ``acMode`` 2. An import of
``exit_import_w`` (1000 W) or more ends a charge at once, and so does every
reason the charge is no longer possible.
"""

from unittest.mock import patch

import pytest

from ems.ac_charge_control import (
    MIN_DEVICE_CHARGE_W,
    REASON_EXIT_CONFIRMING,
    REASON_LEFT_BELOW_STOP,
    REASON_LEFT_LARGE_IMPORT,
    REASON_NOT_POSSIBLE,
    ChargeDirectionSettings,
    allocate_charge_targets,
    ChargeDirectionState,
    decide_charge_direction,
)
from ems import config as cfg
from ems.config import AC_CHARGE_CONTROL_DEFAULTS, OUTPUT_CONTROL_DEFAULTS
from ems.mqtt_control.dispatch import published
from tests.test_ac_charge_regulator import Harness, charging_device, following_device, surplus_state
from tests.helpers.controller import patch_controller_name

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
    pytest.mark.simulation,
]

SHIPPED = ChargeDirectionSettings(
    start_w=AC_CHARGE_CONTROL_DEFAULTS["charge_start_w"],
    stop_w=AC_CHARGE_CONTROL_DEFAULTS["charge_start_w"] - AC_CHARGE_CONTROL_DEFAULTS["charge_hysteresis_w"],
    entry_confirm_cycles=AC_CHARGE_CONTROL_DEFAULTS["entry_confirm_cycles"],
    entry_window_cycles=AC_CHARGE_CONTROL_DEFAULTS["entry_window_cycles"],
    max_entries_per_hour=AC_CHARGE_CONTROL_DEFAULTS["max_charge_entries_per_hour"],
    exit_confirm_cycles=AC_CHARGE_CONTROL_DEFAULTS["exit_confirm_cycles"],
    exit_import_w=AC_CHARGE_CONTROL_DEFAULTS["exit_import_w"],
)
CHARGING = ChargeDirectionState(charging=True, entries=(0.0,))


def _judge(state, *, desired_total_w, filtered_load_w=0, possible=True, observe=True, settings=SHIPPED):
    return decide_charge_direction(
        state,
        charging_possible=possible,
        commanded_total_w=-600,
        desired_total_w=desired_total_w,
        filtered_load_w=filtered_load_w,
        now=10.0,
        settings=settings,
        observe=observe,
    )


def test_the_shipped_band_starts_at_150_w_and_ends_at_35_w_after_two_readings():
    assert (SHIPPED.start_w, SHIPPED.stop_w) == (150, 35)
    assert (SHIPPED.exit_confirm_cycles, SHIPPED.exit_import_w) == (2, 1000)


def test_one_reading_without_surplus_holds_the_charge_and_a_second_ends_it():
    held = _judge(CHARGING, desired_total_w=200, filtered_load_w=800)

    assert (held.charging, held.reason) == (True, REASON_EXIT_CONFIRMING)

    ended = _judge(held.state, desired_total_w=200, filtered_load_w=800)

    assert (ended.charging, ended.reason) == (False, REASON_LEFT_BELOW_STOP)


def test_a_charge_with_more_than_35_w_left_runs_on():
    decision = _judge(CHARGING, desired_total_w=-40)

    assert (decision.charging, decision.state.exit_window) == (True, (False,))


def test_an_inrush_between_surplus_readings_never_ends_the_charge():
    state = CHARGING
    for desired in (-600, 300, -600, -600, -600, -600, -600, -600, 300, -600):
        decision = _judge(state, desired_total_w=desired, filtered_load_w=desired + 600)
        assert decision.charging, desired
        state = decision.state


def test_two_readings_without_surplus_within_the_window_end_the_charge():
    state = CHARGING
    for desired in (300, -600, -600, -600, -600, -600):
        state = _judge(state, desired_total_w=desired).state

    assert _judge(state, desired_total_w=300).charging is False


def test_an_import_of_1000_w_ends_the_charge_at_once_even_on_a_held_reading():
    for observe in (True, False):
        decision = _judge(CHARGING, desired_total_w=900, filtered_load_w=1000, observe=observe)
        assert (decision.charging, decision.reason) == (False, REASON_LEFT_LARGE_IMPORT)


def test_without_an_import_bound_a_large_import_waits_for_the_count():
    settings = ChargeDirectionSettings(exit_import_w=0)

    held = _judge(CHARGING, desired_total_w=3000, filtered_load_w=3600, settings=settings)

    assert (held.charging, held.reason) == (True, REASON_EXIT_CONFIRMING)


def test_a_held_reading_is_not_counted_but_holds_the_direction():
    held = _judge(CHARGING, desired_total_w=200, filtered_load_w=200, observe=False)
    again = _judge(held.state, desired_total_w=200, filtered_load_w=200, observe=False)

    assert (again.charging, again.reason, again.state.exit_window) == (True, REASON_EXIT_CONFIRMING, ())


def test_the_count_starts_with_the_charge():
    after_entry = ChargeDirectionState(charging=False, entry_window=(True,) * 7)
    entered = decide_charge_direction(
        after_entry,
        charging_possible=True,
        commanded_total_w=0,
        desired_total_w=0,
        filtered_load_w=-600,
        now=10.0,
        settings=SHIPPED,
    )

    assert (entered.charging, entered.state.exit_window) == (True, ())
    assert _judge(entered.state, desired_total_w=200).charging is True


def test_one_exit_cycle_ends_a_charge_on_any_reading_without_surplus():
    settings = ChargeDirectionSettings(exit_confirm_cycles=1)

    for observe in (True, False):
        assert _judge(CHARGING, desired_total_w=0, settings=settings, observe=observe).charging is False


def test_a_charge_no_longer_possible_ends_at_once_whatever_the_count():
    decision = _judge(CHARGING, desired_total_w=-600, possible=False)

    assert (decision.charging, decision.reason) == (False, REASON_NOT_POSSIBLE)


class HouseMeter:
    """A meter that reads the house beside the surplus and the charge the device draws."""

    def __init__(self, surplus):
        self.surplus = surplus
        self.house = 0
        self.charge = 0
        self.targets = []

    def get_power(self):
        return self.surplus + self.house + self.charge


def _closed_loop(surplus=-900, seconds_per_cycle=None):
    item = surplus_state()
    item.ac_mode = 2
    item.ac_status = 1
    item.output_limit = 0
    item.input_limit_w = 0
    item.grid_input = 0
    dev, hardware = following_device(item)
    harness = Harness([dev], load=surplus, seconds_per_cycle=seconds_per_cycle)
    meter = HouseMeter(surplus)
    harness.controller.shelly = meter

    def respond(dev, value, **kwargs):
        meter.targets.append(int(value))
        meter.charge = -int(value) if int(value) < 0 else 0
        hardware(dev, value, **kwargs)

    harness.controller.set_output_limit = respond
    harness.feature = {**AC_CHARGE_CONTROL_DEFAULTS, "enabled": True}
    harness.run(cycles=20, states=[item])
    assert harness.controller.charge_direction.charging is True
    return harness, item, meter


def _cycle(harness, item, meter, house):
    meter.house = house
    harness.run(cycles=1, states=[item])
    return harness.controller.charge_direction.charging, item.ac_mode


def test_the_loop_keeps_the_device_in_charge_mode_through_a_short_load_spike():
    harness, item, meter = _closed_loop()

    spike = _cycle(harness, item, meter, 950)
    after = [_cycle(harness, item, meter, 0) for _ in range(6)]

    assert spike == (True, 1)
    assert after == [(True, 1)] * 6
    assert harness.controller.charge_direction.exit_window.count(True) == 1


def test_a_small_charge_stays_in_charge_mode_where_the_spike_asks_for_a_discharge():
    harness, item, meter = _closed_loop(surplus=-250)
    before = len(meter.targets)

    spike = _cycle(harness, item, meter, 400)
    held = meter.targets[before:]

    assert spike == (True, 1)
    assert held and all(target <= -(MIN_DEVICE_CHARGE_W // 2) for target in held), held
    assert harness.controller.commanded_total_w <= 0


def test_a_reading_the_dead_time_holds_back_during_the_count_keeps_the_device_charging():
    harness, item, meter = _closed_loop(surplus=-600, seconds_per_cycle=5.0)
    respond = harness.controller.set_output_limit
    del harness.controller.set_output_limit

    def dispatch(dev, value, charge_exit=None):
        respond(dev, value)
        return published(value)

    slow_device = {**OUTPUT_CONTROL_DEFAULTS, "write_dead_time_seconds": 6.0}
    with patch_controller_name("dispatch_device_write", side_effect=dispatch), patch.object(
        cfg, "DRY_RUN", False
    ), patch.object(cfg, "SIMULATION_MODE", False), patch.object(
        cfg, "ALLOW_HARDWARE_WRITES", True
    ), patch.object(cfg, "OUTPUT_CONTROL_CONFIG", slow_device):
        spike = _cycle(harness, item, meter, 800)
        before = len(meter.targets)
        held = _cycle(harness, item, meter, 0)
        held_back = harness.controller.grid_reading_in_dead_time

    assert spike == (True, 1)
    assert held_back is True
    assert held == (True, 1)
    assert all(target <= -(MIN_DEVICE_CHARGE_W // 2) for target in meter.targets[before:]), meter.targets[before:]


def test_the_loop_ends_a_charge_after_two_readings_without_surplus():
    harness, item, meter = _closed_loop()

    first = _cycle(harness, item, meter, 950)
    second = _cycle(harness, item, meter, 950)

    assert first[0] is True
    assert second[0] is False


def test_the_loop_ends_a_charge_at_once_on_a_large_import():
    harness, item, meter = _closed_loop()

    assert _cycle(harness, item, meter, 2000)[0] is False


def test_every_device_charging_keeps_a_charge_while_the_exit_is_confirmed():
    harness = Harness([charging_device("WR1"), charging_device("WR2")], load=-900)
    harness.feature = {**AC_CHARGE_CONTROL_DEFAULTS, "enabled": True}
    controller = harness.controller
    controller.commanded_device_targets = {"WR1": -40, "WR2": -60}

    held = controller.charge_targets_held([0, -60], [True, True])

    assert held == [-(MIN_DEVICE_CHARGE_W // 2), -60]
    assert controller.charge_targets_held([0, 0], [True, False]) == [-(MIN_DEVICE_CHARGE_W // 2), 0]


@pytest.mark.parametrize("hold, minimum, held_w", [(40, 50, 40), (80, 50, 50), (5, 50, 5)])
def test_the_hold_charge_is_the_setting_never_above_the_smallest_charge(hold, minimum, held_w):
    harness = Harness([charging_device("WR1")], load=-900)
    controller = harness.controller
    controller.commanded_device_targets = {"WR1": -300}
    settings = {**AC_CHARGE_CONTROL_DEFAULTS, "enabled": True, "hold_charge_w": hold, "min_device_charge_w": minimum}

    with patch.object(cfg, "AC_CHARGE_CONTROL_CONFIG", settings):
        assert controller.charge_targets_held([0], [True]) == [-held_w]


@pytest.mark.parametrize("minimum, charging", [(50, 2), (400, 1)])
def test_the_loop_concentrates_a_small_charge_on_one_device_below_the_smallest_charge(minimum, charging):
    harness = Harness([charging_device("WR1"), charging_device("WR2")], load=-500)
    harness.feature = {**AC_CHARGE_CONTROL_DEFAULTS, "enabled": True, "min_device_charge_w": minimum, "hold_charge_w": 20}
    meter = HouseMeter(-500)
    last = {}

    def respond(dev, value, **kwargs):
        last[dev.name] = int(value)
        meter.charge = sum(-target for target in last.values() if target < 0)

    harness.controller.shelly = meter
    harness.controller.set_output_limit = respond
    with patch("ems.controller.allocate_charge_targets", wraps=allocate_charge_targets) as allocate:
        harness.run(cycles=30)

    assert allocate.call_args.kwargs["min_share_w"] == minimum
    assert allocate.call_args.kwargs["hold_w"] == 20
    assert harness.controller.charge_direction.charging is True
    assert sum(1 for target in last.values() if target < 0) == charging, last
    assert sum(-target for target in last.values() if target < 0) == pytest.approx(500, abs=60), last


def test_a_hold_charge_of_0_w_built_directly_is_still_1_w_since_0_w_is_acmode_2():
    assert ChargeDirectionSettings(hold_charge_w=0).held_charge_w == 1
    assert ChargeDirectionSettings(hold_charge_w=-5, min_device_charge_w=0).held_charge_w == 1


def test_a_device_the_regulator_already_sent_out_of_the_charge_is_not_held_back_into_it():
    harness = Harness([charging_device("WR1"), charging_device("WR2")], load=-900)
    controller = harness.controller
    controller.commanded_device_targets = {"WR1": 0, "WR2": -45}
    controller.charge_commanded_by_ems = lambda dev: True

    assert controller.charge_targets_held([0, -45], [True, True]) == [0, -45]

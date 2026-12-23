# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A reading taken before a device changed direction is not regulated on.

A device switched into or out of an AC charge takes seconds before the power
flows: a SolarFlow 800 Pro 2 drew a commanded charge within 4.5 s. A pushed
meter's reading that arrived in that time still shows the surplus the charge
is meant to absorb, and added to the charge already commanded it doubled the
charge into import as large as the surplus (#457). These tests run the real
control loop on one clock over a device that delivers a change of direction
seconds after it was sent, behind a meter that pushes its readings.
"""

from dataclasses import replace
from unittest.mock import patch

import pytest

from ems import config as cfg
from ems.config import AC_CHARGE_CONTROL_DEFAULTS, OUTPUT_CONTROL_DEFAULTS
from ems.controller import EMSController
from ems.grid_reading import GridReading
from ems.health import CommHealth
from ems.mqtt_control.dispatch import published
from ems.power_direction import drawing_a_charge
from ems.write_dead_time import MAX_HELD_IN_A_ROW, WriteDeadTime
from tests.test_ac_charge_regulator import IMMEDIATE_EXIT, charging_device
from tests.test_write_gates import RuntimeStateStub, state
from tests.helpers.controller import patch_controller_name

pytestmark = [
    pytest.mark.unit,
    pytest.mark.power_control,
    pytest.mark.simulation,
]

WRITE_DELAY_S = 0.5


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class SwitchingDevice:
    """Delivers a target ``follow_s`` after it was sent, a change of direction ``switch_s`` after.

    Negative targets are a charge. A target in the direction a switch is still
    on its way to is delivered once the switch is done.
    """

    def __init__(self, clock, follow_s, switch_s):
        self.clock = clock
        self.follow_s = follow_s
        self.switch_s = switch_s
        self.sent = []

    def send(self, value):
        self.sent.append((self.clock(), value))

    def limit(self):
        return self.sent[-1][1] if self.sent else 0

    def delivered_at(self, moment):
        delivered = 0
        previous = 0
        switched_at = float("-inf")
        for sent_at, value in self.sent:
            if (value < 0) != (previous < 0):
                switched_at = sent_at + self.switch_s
                ready = switched_at
            else:
                ready = max(sent_at + self.follow_s, switched_at)
            if ready <= moment:
                delivered = value
            previous = value
        return delivered


class PushedMeter:
    """Keeps the last reading pushed to it, dated when it arrived: one each second."""

    def __init__(self, loop):
        self.loop = loop
        self.health = CommHealth("pushed", kind="read")
        self.reading = GridReading(0.0, 0, received_at=None)

    def deliver(self, since, until):
        interval = self.loop.interval
        offsets = [0.7 + second for second in range(int(interval))]
        cycle = int(since // interval) if since >= 0 else 0
        while cycle * interval <= until:
            for offset in offsets:
                moment = cycle * interval + offset
                if since < moment <= until:
                    value = round(self.loop.grid_at(moment), 1)
                    self.reading = GridReading(
                        value, self.reading.sequence + 1, received_at=moment
                    )
            cycle += 1

    def get_power(self):
        return self.reading.power_w

    def get_reading(self):
        self.health.record_success(latency_ms=1.0)
        return self.reading


class ChargeLoop:
    """One chargeable device behind a pushed meter, on one clock.

    ``house`` maps a moment to the grid power without the device: negative is
    a surplus some other generator exports. A cycle starts every ``interval``
    seconds. ``reports_flow`` false is a device whose telemetry never measures
    its AC input; ``telemetry_lag_s`` how far its reported output and AC
    input trail its power; ``charge_ceiling`` maps a moment to the most it
    reports it can charge.
    """

    def __init__(
        self,
        house,
        *,
        switch_s=4.5,
        follow_s=0.5,
        interval=5.0,
        reports_flow=True,
        telemetry_lag_s=0.0,
        min_output_limit=0,
        charge_ceiling=None,
        output_control=None,
        exit_count=False,
    ):
        self.clock = Clock()
        self.exit_count = exit_count
        self.min_output_limit = min_output_limit
        self.charge_ceiling = charge_ceiling or (lambda _moment: 1000)
        self.interval = interval
        self.reports_flow = reports_flow
        self.telemetry_lag_s = telemetry_lag_s
        self.house = house
        self.device = SwitchingDevice(self.clock, follow_s, switch_s)
        self.dev = charging_device("WR1")
        self.meter = PushedMeter(self)
        self.output_control = {**OUTPUT_CONTROL_DEFAULTS, **(output_control or {})}
        self.controller = EMSController(
            devices=[self.dev],
            shelly=self.meter,
            sleep_enabled=False,
            runtime_state=RuntimeStateStub(),
        )
        self.cycle_start = 0.0
        self.targets = []
        self.held = []
        self.grid = []

    def grid_at(self, moment):
        return self.house(moment) - self.device.delivered_at(moment)

    def dispatch(self, dev, value, charge_exit=None):
        """Sends ``value``; the device's charge record is open while a charge is on the wire.

        Simpler than the transport's, which stays open after an exit until a
        report shows the device out of the charge.
        """

        self.clock.now = self.cycle_start + WRITE_DELAY_S
        self.device.send(value)
        dev.charge_commanded = value < 0
        return published(value)

    def states(self, _devices):
        moment = self.clock()
        delivered = self.device.delivered_at(moment)
        measured_charge = self.device.delivered_at(moment - self.telemetry_lag_s)
        sent = self.device.limit()
        report = state(
            soc=50,
            solar=0,
            output=max(measured_charge, 0),
            output_limit=max(sent, 0),
            ac_mode=1 if sent < 0 else 2,
            ac_status=2 if delivered < 0 else 1,
            input_limit_w=-sent if sent < 0 else 0,
            pack_num=2,
            charge_max_limit_w=self.charge_ceiling(moment),
        )
        measured = (
            -measured_charge if measured_charge < 0 and self.reports_flow else 0
        )
        return [replace(report, grid_input=measured)]

    def run(self, seconds):
        feature = {**AC_CHARGE_CONTROL_DEFAULTS, **({} if self.exit_count else IMMEDIATE_EXIT), "enabled": True}
        with patch("time.monotonic", self.clock), patch_controller_name("dispatch_device_write", side_effect=self.dispatch
        ), patch("ems.controller.fetch_all_devices", side_effect=self.states), patch(
            "ems.controller.cfg.SYSTEM_ENABLED", True
        ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 800), patch(
            "ems.controller.cfg.MAX_DEVICE_POWER", 800
        ), patch("ems.controller.cfg.MIN_OUTPUT_LIMIT", self.min_output_limit), patch(
            "ems.controller.cfg.DEADBAND", 2
        ), patch("ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0), patch.object(
            cfg, "DRY_RUN", False
        ), patch.object(cfg, "SIMULATION_MODE", False), patch.object(
            cfg, "ALLOW_HARDWARE_WRITES", True
        ), patch.object(
            cfg, "OUTPUT_CONTROL_CONFIG", self.output_control
        ), patch.object(cfg, "AC_CHARGE_CONTROL_CONFIG", feature):
            for _ in range(int(seconds / self.interval)):
                previous = self.cycle_start
                self.cycle_start = len(self.targets) * self.interval
                self.meter.deliver(previous if self.targets else -1.0, self.cycle_start)
                self.clock.now = self.cycle_start
                self.controller.run_once()
                self.targets.append(self.device.limit())
                self.held.append(self.controller.grid_reading_in_dead_time)
        self.grid = [
            round(self.grid_at(tenth / 10), 1) for tenth in range(int(seconds * 10))
        ]
        return self


    def held_after_switch(self):
        """How many cycles in a row held their reading after the first switch into a charge."""

        first = next(index for index, target in enumerate(self.targets) if target < 0)
        count = 0
        for held in self.held[first + 1:]:
            if not held:
                break
            count += 1
        return count


def surplus(watts):
    return lambda _moment: -watts


def step(before, after, at):
    return lambda moment: before if moment < at else after


@pytest.mark.parametrize("surplus_w", [230, 345])
def test_a_charge_started_behind_a_pushed_meter_draws_no_import_the_size_of_the_surplus(surplus_w):
    """The charge settles on the surplus without doubling it into import first.

    The first reading after the switch still showed the export: the loop added
    it to the charge it had just commanded and sent twice the surplus, which
    the device drew from the grid until the next reading.
    """

    loop = ChargeLoop(surplus(surplus_w)).run(120)

    assert min(loop.targets) < 0, loop.targets
    assert max(loop.grid) < 0.25 * surplus_w, (loop.targets, max(loop.grid))
    assert abs(loop.targets[-1] + surplus_w) <= 40, loop.targets


def test_leaving_a_charge_on_a_load_step_exports_nothing_while_the_device_switches():
    """The way out of a charge is held the same way.

    A load step ends the charge on the reading that shows it. A device that
    takes seconds to leave still drew the charge in the next reading, and the
    loop added that to the discharge it had just sent: 800 W into a 300 W
    house, 500 W of export.
    """

    loop = ChargeLoop(step(-230, 300, 80.0)).run(140)
    after_step = loop.grid[800:]

    assert -230 in loop.targets
    assert loop.targets[-1] == 300, loop.targets
    assert min(after_step) > -50, (loop.targets, min(after_step))


@pytest.mark.parametrize("surplus_w", [230, 345])
def test_a_charge_started_on_a_device_seen_drawing_it_holds_a_single_reading(surplus_w):
    """A quick device is regulated on as soon as a reading can show its charge.

    The reading that came before telemetry showed the charge is held, the next
    one is used, long before the dead time ends.
    """

    loop = ChargeLoop(surplus(surplus_w), switch_s=1.0, interval=2.0).run(120)

    assert loop.held_after_switch() == 1, (loop.targets, loop.held)
    assert max(loop.grid) < 0.25 * surplus_w, (loop.targets, max(loop.grid))


def test_a_device_that_never_reports_its_charge_is_held_no_longer_than_the_dead_time(caplog):
    """The dead time bounds the hold, and the switch is logged as not seen."""

    caplog.set_level("INFO")
    loop = ChargeLoop(
        surplus(230),
        switch_s=1.0,
        interval=2.0,
        reports_flow=False,
        output_control={"direction_change_dead_time_seconds": 5},
    ).run(120)

    assert loop.held_after_switch() == 2, (loop.targets, loop.held)
    assert abs(loop.targets[-1] + 230) <= 40, loop.targets
    settled = [line for line in caplog.text.splitlines() if "direction_change_settled" in line]
    assert settled and "flow_seen=False" in settled[0], settled


def test_a_switch_seen_drawing_its_charge_is_logged_with_the_fetch_that_saw_it(caplog):
    """The time is the first telemetry fetch that showed the charge, at the loop's resolution."""

    caplog.set_level("INFO")
    ChargeLoop(surplus(230)).run(60)

    settled = [line for line in caplog.text.splitlines() if "direction_change_settled" in line]
    assert len(settled) == 1, settled
    assert "direction=charge" in settled[0]
    assert "flow_seen=True" in settled[0]
    assert "seen_after_s=4.5" in settled[0]


def test_a_direction_change_dead_time_of_zero_holds_no_reading():
    loop = ChargeLoop(
        surplus(230), output_control={"direction_change_dead_time_seconds": 0}
    ).run(60)

    assert min(loop.targets) < 0
    assert not any(loop.held), loop.held


def reading(received_at):
    return GridReading(0.0, 1, received_at=received_at)


def switched_into_a_charge(at=10.0):
    dead_time = WriteDeadTime()
    dead_time.note_published("WR1", 0, at - 5.0)
    dead_time.note_published("WR1", -230, at)
    return dead_time


def test_a_target_across_zero_switches_and_one_within_a_direction_does_not():
    dead_time = switched_into_a_charge()

    assert dead_time.holds(reading(11.0), 0.0, 5.0)
    dead_time.note_flow("WR1", True, 12.0)
    assert not dead_time.holds(reading(13.0), 0.0, 5.0)
    dead_time.note_published("WR1", -460, 14.0)
    assert not dead_time.holds(reading(15.0), 0.0, 5.0)
    dead_time.note_published("WR1", 0, 16.0)
    assert dead_time.holds(reading(17.0), 0.0, 5.0)


def test_a_first_target_that_charges_is_a_switch_and_one_that_does_not_is_none():
    charging = WriteDeadTime()
    charging.note_published("WR1", -230, 10.0)
    feeding = WriteDeadTime()
    feeding.note_published("WR1", 300, 10.0)

    assert charging.holds(reading(11.0), 0.0, 5.0)
    assert not feeding.holds(reading(11.0), 0.0, 5.0)


def test_a_reading_from_before_the_switch_is_not_held():
    dead_time = switched_into_a_charge(at=10.0)

    assert not dead_time.holds(reading(9.9), 0.0, 5.0)
    assert dead_time.holds(reading(10.1), 0.0, 5.0)


def test_only_a_report_after_the_switch_in_its_direction_is_seen():
    dead_time = switched_into_a_charge(at=10.0)
    dead_time.note_flow("WR1", True, 9.0)
    dead_time.note_flow("WR1", False, 11.0)

    assert dead_time.holds(reading(12.0), 0.0, 5.0)
    dead_time.note_flow("WR1", True, 12.5)
    assert dead_time.holds(reading(12.4), 0.0, 5.0)
    assert not dead_time.holds(reading(12.6), 0.0, 5.0)
    [settled] = dead_time.take_settled()
    assert settled.into_charge and settled.seen_after_s == pytest.approx(2.5)
    assert dead_time.take_settled() == []


def test_leaving_a_charge_is_seen_once_no_charge_is_drawn():
    dead_time = switched_into_a_charge(at=10.0)
    dead_time.note_flow("WR1", True, 12.0)
    dead_time.holds(reading(13.0), 0.0, 5.0)
    dead_time.take_settled()
    dead_time.note_published("WR1", 300, 20.0)
    dead_time.note_flow("WR1", True, 21.0)

    assert dead_time.holds(reading(22.0), 0.0, 5.0)
    dead_time.note_flow("WR1", False, 22.5)
    assert not dead_time.holds(reading(23.0), 0.0, 5.0)
    [settled] = dead_time.take_settled()
    assert not settled.into_charge and settled.seen_after_s == pytest.approx(2.5)


def test_a_switch_never_seen_settles_after_the_dead_time_unseen():
    dead_time = switched_into_a_charge(at=10.0)

    assert dead_time.holds(reading(14.9), 0.0, 5.0)
    assert not dead_time.holds(reading(15.0), 0.0, 5.0)
    [settled] = dead_time.take_settled()
    assert settled.flowing_at is None and settled.seen_after_s is None


def test_a_switch_holds_every_reading_until_it_is_seen_however_many_come():
    """No count of readings ends the hold of a switch, unlike a write's."""

    dead_time = switched_into_a_charge(at=10.0)

    held = [dead_time.holds(reading(10.0 + n), 0.0, 10.0) for n in range(1, 10)]

    assert len(held) > MAX_HELD_IN_A_ROW
    assert held == [True] * 9
    assert not dead_time.holds(reading(20.0), 0.0, 10.0)


def test_a_write_dead_time_still_lets_the_fourth_reading_through():
    dead_time = WriteDeadTime()
    dead_time.note_published("WR1", 100, 10.0)
    dead_time.close_cycle(5)

    held = [dead_time.holds(reading(10.0 + 0.1 * n), 5.0, 10.0) for n in range(1, 6)]

    assert held == [True] * MAX_HELD_IN_A_ROW + [False] + [True]


def test_a_forgotten_device_and_a_dead_time_of_zero_follow_no_switch():
    forgotten = switched_into_a_charge(at=10.0)
    forgotten.forget("WR1")
    off = switched_into_a_charge(at=10.0)

    assert not forgotten.holds(reading(11.0), 0.0, 5.0)
    assert not off.holds(reading(11.0), 0.0, 0.0)
    assert not off.holds(reading(11.0), 0.0, 5.0)
    assert off.take_settled() == []


def test_the_dead_time_that_held_a_reading_is_the_longer_of_the_two():
    dead_time = switched_into_a_charge(at=10.0)
    dead_time.close_cycle(5)

    assert dead_time.holds(reading(11.0), 2.0, 5.0)
    assert dead_time.held_for_s == 5.0


@pytest.mark.parametrize("house_w, exit_w", [(400, 170), (2000, 800)])
def test_a_deficit_while_a_switch_into_a_charge_is_held_ends_the_charge_and_feeds_the_house(
    house_w, exit_w
):
    """With an exit on one reading, holding the reading delays neither the exit nor the power the house needs.

    The charge went out at 30.5 s and the house turns to drawing at 33 s,
    before the device has started. The reading at 35 s is held, ends the
    charge in that same cycle and sizes the discharge on the house it shows,
    less the charge the device draws by then: 400 W less 230 W, or the
    device's 800 W. Sized on the held total instead, the exit sent 0 W, and
    its own switch held the next reading as well.
    """

    loop = ChargeLoop(step(-230, house_w, 33.0)).run(60)

    assert loop.targets[6] == -230, loop.targets
    assert loop.held[7] is True, loop.held
    assert loop.targets[7] == exit_w, loop.targets
    assert min(loop.grid[350:]) > -50, (loop.targets, min(loop.grid[350:]))


def test_at_the_shipped_exit_count_a_held_reading_of_1000_w_import_ends_the_charge_at_once():
    """The held reading at 35 s shows 2230 W import; the filter never took it in, the reading itself ends the charge."""

    loop = ChargeLoop(step(-230, 2000, 33.0), exit_count=True).run(60)

    assert loop.targets[6] == -230, loop.targets
    assert loop.held[7] is True, loop.held
    assert loop.targets[7] == 800, loop.targets


def test_at_the_shipped_exit_count_a_smaller_deficit_on_a_held_reading_keeps_the_charge_mode_until_counted():
    loop = ChargeLoop(step(-230, 400, 33.0), exit_count=True).run(60)

    assert loop.held[7] is True, loop.held
    assert loop.targets[7] < 0, loop.targets
    assert loop.targets[9] > 0, loop.targets


@pytest.mark.parametrize(
    "grid_input, drawing",
    [(0, False), (1, True), (230, True), (-5, False), (None, False), (True, False), ("230", False)],
)
def test_any_measured_ac_input_is_a_charge_drawing_and_nothing_else_is(grid_input, drawing):
    assert drawing_a_charge(replace(state(), grid_input=grid_input)) is drawing


def test_only_a_reading_held_for_a_charge_start_alone_is_marked_as_one():
    into = switched_into_a_charge(at=10.0)
    assert into.holds(reading(11.0), 0.0, 5.0)
    assert into.held_for_a_charge_start is True

    written = switched_into_a_charge(at=10.0)
    written.close_cycle(5)
    assert written.holds(reading(11.0), 2.0, 5.0)
    assert written.held_for_a_charge_start is False

    out = WriteDeadTime()
    out.note_published("WR1", -230, 5.0)
    out.note_published("WR1", 300, 10.0)
    assert out.holds(reading(11.0), 0.0, 5.0)
    assert out.held_for_a_charge_start is False
    assert not out.holds(reading(20.0), 0.0, 5.0)
    assert out.held_for_a_charge_start is False


@pytest.mark.parametrize("switch_s", [3.6, 4.0])
def test_an_exit_sized_on_a_charge_start_counts_the_charge_sent_when_the_report_lags(switch_s):
    """A report that trails the current cannot make the exit export.

    The device started drawing before the reading and after the moment its
    lagging report describes: the reading showed the charge, the report did
    not, and sized on the report the exit fed the house 230 W too many and
    its own switch held that for two more readings.
    """

    loop = ChargeLoop(step(-230, 400, 33.0), switch_s=switch_s, telemetry_lag_s=1.0).run(60)

    assert loop.held[7] is True, loop.held
    assert 0 < loop.targets[7] <= 400, loop.targets
    assert min(loop.grid[350:]) > -50, (loop.targets, min(loop.grid[350:]))


def test_a_device_that_never_reports_its_charge_is_held_until_the_default_time_is_up():
    """Ten seconds behind a two-second loop: five readings, not three."""

    loop = ChargeLoop(surplus(230), switch_s=1.0, interval=2.0, reports_flow=False).run(120)

    assert loop.held_after_switch() == 5, (loop.targets, loop.held)


def test_a_reading_held_by_a_switch_out_of_a_charge_as_well_is_no_charge_start():
    dead_time = WriteDeadTime()
    dead_time.note_published("WR1", 0, 5.0)
    dead_time.note_published("WR2", -300, 6.0)
    dead_time.note_published("WR1", -230, 10.0)
    dead_time.note_published("WR2", 0, 10.0)

    assert dead_time.holds(reading(11.0), 0.0, 5.0)
    assert dead_time.charge_starts_held == frozenset()

    starts = WriteDeadTime()
    starts.note_published("WR1", -230, 10.0)
    starts.note_published("WR2", -100, 10.0)
    assert starts.holds(reading(11.0), 0.0, 5.0)
    assert starts.charge_starts_held == frozenset({"WR1", "WR2"})
    assert starts.charge_sent_w("WR1") == 230
    assert starts.charge_sent_w("WR3") == 0


def test_the_charge_a_device_may_draw_is_the_deepest_sent_since_its_switch_until_it_is_seen():
    dead_time = switched_into_a_charge(at=10.0)
    dead_time.note_published("WR1", -400, 11.0)
    dead_time.note_published("WR1", -150, 12.0)

    assert dead_time.charge_sent_w("WR1") == 400
    dead_time.note_flow("WR1", True, 12.5)
    dead_time.holds(reading(13.0), 0.0, 10.0)
    assert dead_time.charge_sent_w("WR1") == 150


@pytest.mark.parametrize("min_output_limit", [35, 100])
def test_an_exit_sized_on_a_charge_start_counts_no_standby_output_of_that_device(min_output_limit):
    """A lagging report of the standby output cannot make the exit export either.

    The device fed its standby floor before the charge. Its report, a second
    behind, still showed that output when the reading already showed the
    charge instead: counted as house load, it sent the exit that much too
    much, and the exit's own switch held it for two more readings.
    """

    loop = ChargeLoop(
        step(-230, 400, 33.0),
        switch_s=3.6,
        telemetry_lag_s=1.0,
        min_output_limit=min_output_limit,
    ).run(60)

    charge_index = next(index for index, target in enumerate(loop.targets) if target < 0)
    exit_index = charge_index + 1
    assert loop.held[exit_index] is True, (loop.targets, loop.held)
    assert loop.targets[exit_index] > 0, loop.targets
    assert min(loop.grid[350:]) > -10, (loop.targets, min(loop.grid[350:]))


@pytest.mark.parametrize("configured, used", [(30, 10.0), (10, 10.0), (4, 4.0), (-5, 0.0)])
def test_the_direction_change_dead_time_is_held_between_none_and_ten_seconds(configured, used):
    controller = EMSController(devices=[], shelly=None, sleep_enabled=False, runtime_state=RuntimeStateStub())
    output_control = {**OUTPUT_CONTROL_DEFAULTS, "direction_change_dead_time_seconds": configured}

    with patch.object(cfg, "OUTPUT_CONTROL_CONFIG", output_control):
        assert controller.direction_change_dead_time_s() == used


def test_the_direction_change_dead_time_defaults_to_ten_seconds():
    assert OUTPUT_CONTROL_DEFAULTS["direction_change_dead_time_seconds"] == 10.0


def test_an_exit_sized_on_a_charge_start_counts_the_deepest_charge_sent_since_the_switch():
    """A charge cut while its start is unseen still counts at its deepest.

    The charge went out at 300 W, deepened to 400 W and was cut to 150 W when
    the device reported a lower ceiling, all before its lagging report showed
    it. The reading showed the 400 W it drew; counted at the last 150 W, the
    exit fed a 100 W house 350 W.
    """

    entry = ChargeLoop(surplus(400), switch_s=4.0, follow_s=2.0, interval=2.0).run(60)
    charge_index = next(index for index, target in enumerate(entry.targets) if target < 0)
    switched_at = charge_index * 2.0 + WRITE_DELAY_S

    loop = ChargeLoop(
        step(-400, 100, switched_at),
        switch_s=4.0,
        follow_s=2.0,
        interval=2.0,
        telemetry_lag_s=2.0,
        charge_ceiling=lambda moment: 150 if moment >= switched_at + 2.0 else 800,
    ).run(switched_at + 40)

    assert loop.targets[charge_index:charge_index + 3] == [-300, -400, -150], loop.targets
    exit_index = next(
        index for index in range(charge_index, len(loop.targets)) if loop.targets[index] >= 0
    )
    assert loop.held[exit_index] is True, (loop.targets, loop.held)
    assert min(loop.grid[int(switched_at * 10):]) > -10, (loop.targets, min(loop.grid))

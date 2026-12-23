# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Battery care: a battery close to its minSoc discharges gently.

The SolarFlow 800 Pro 2 lifts its discharge floor (``socLimit 2``) one point
above minSoc. The EMS saw a dischargeable device and gave it 600-800 W at once;
1 % of the pack is about 29 Wh, so it was back on the floor within 25 s, and
re-entering the floor made the firmware draw about 1.2 kW from the grid for a
few seconds. A few watts of PV, or the SoC estimate relaxing at rest, lifted it
to minSoc + 1 again and the loop repeated every 10-13 minutes (server EMS,
2026-10-05 and 2026-10-23).

The point dropped after a few watt-hours, not the 29 Wh it holds: the cell
voltage sags under a high current near the floor and the SoC estimate follows
it. So the battery share grows with the square of the distance from minSoc
(owner 2026-11-12, "Akkuschonung"). Since the live test (owner 2026-11-13) a
battery by default rests one point above minSoc and passes only its PV, may
give 50 W on the next point (the minimum discharge, the foot of the curve), and
full power from 3 points outside winter mode and from 4 points in it; the PV-only
point now carries the PV margin described below. The cycle
tests run on a longer curve, no PV-only point and full power at 5 and 10
points, which holds a device across more points. Owner 2026-11-14: the device
keeps its PV, and close to minSoc its battery adds a margin above it, 20 % of
the PV and at least 35 W but never more than the PV, so the pack does not flip
between charging and discharging with every change of the sun and a battery just
above its floor never gives full power; without PV that margin is nothing.
"""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from ems.config import (
    BATTERY_CARE_DEFAULTS,
    BATTERY_CARE_MAX_PERCENT,
    BATTERY_CARE_MAX_POINTS,
    BATTERY_CARE_MAX_WATTS,
    normalize_battery_care_config,
)
from ems.controller import EMSController
from ems.models import DeviceState
from ems.target_control import (
    MinSocRamp,
    apply_battery_topup_after_pv_first,
    calculate_targets,
    min_soc_ramp_cap_w,
    min_soc_ramp_share,
)
from ems.zendure.capabilities import detect_capabilities

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.simulation,
    pytest.mark.unit,
]

RAMP = MinSocRamp(pv_only_points=0, full_points=5, min_discharge_w=50)
LONG_RAMP_CARE = {
    **BATTERY_CARE_DEFAULTS,
    "summer_full_points": 5,
    "winter_full_points": 10,
    "pv_only_points": 0,
}


def device(name="WR1", max_power=800):
    return SimpleNamespace(
        name=name,
        max_power=max_power,
        pv_kwp=1.0,
        pv_priority_factor=1.0,
        battery_kwh=1.0,
        min_soc=15,
        max_soc=100,
        smart_mode=1,
        grid_off_mode=None,
    )


def state(soc, solar=0, min_soc=15, max_soc=100, **overrides):
    values = dict(
        soc=soc,
        min_soc=min_soc,
        max_soc=max_soc,
        solar=solar,
        output=0,
        pack_in=0,
        pack_out=0,
        temp=20,
        voltage=48,
        rssi=0,
        remain_minutes=0,
        solar1=0,
        solar2=0,
        solar3=0,
        solar4=0,
        output_limit=0,
        soc_limit=0,
        pack_state=2,
        fault_level=0,
        smart_mode=1,
        grid_off_mode=0,
        ac_mode=2,
        ac_status=1,
        dc_status=1,
        grid_state=1,
        pack_num=1,
    )
    values.update(overrides)
    return DeviceState(**values)


def caps_for(states, devices, ramp=RAMP):
    return [min_soc_ramp_cap_w(s, d, ramp) for s, d in zip(states, devices)]


def targets_for(states, devices, requested_total, ramp=RAMP, explain=False):
    return calculate_targets(
        0,
        states,
        sum(d.max_power for d in devices),
        device_configs=devices,
        capabilities=[detect_capabilities(s) for s in states],
        requested_total=requested_total,
        explain=explain,
        discharge_caps=caps_for(states, devices, ramp),
    )


@pytest.mark.parametrize(
    "points, share",
    [(-3, 0.0), (0, 0.0), (1, 0.0), (2, 0.0625), (3, 0.25), (4, 0.5625), (5, 1.0), (40, 1.0)],
)
def test_the_share_grows_with_the_square_of_the_distance_from_the_first_point(points, share):
    assert min_soc_ramp_share(points, RAMP) == pytest.approx(share)


def test_the_winter_curve_runs_from_the_minimum_discharge_to_full_power_at_ten_points():
    winter = MinSocRamp(pv_only_points=0, full_points=10, min_discharge_w=50)
    watts = [min_soc_ramp_cap_w(state(15 + points), device(), winter) for points in (1, 2, 3, 4, 5, 7, 10)]
    assert watts == [50, 59, 87, 133, 198, 383, None]


def test_the_first_point_gives_exactly_the_minimum_discharge_and_never_more_than_the_device():
    assert min_soc_ramp_cap_w(state(16), device(), RAMP) == 50
    assert min_soc_ramp_cap_w(state(16, solar=100), device(), MinSocRamp(0, 5, 0)) == 100
    assert min_soc_ramp_cap_w(state(16), device(), MinSocRamp(0, 5, 900)) is None
    assert min_soc_ramp_cap_w(state(15), device(), RAMP) == 0


def test_full_points_zero_switches_the_ramp_off():
    off = MinSocRamp(pv_only_points=0, full_points=0)
    assert min_soc_ramp_share(0, off) == 1.0
    assert min_soc_ramp_cap_w(state(16), device(), off) is None


def test_full_points_at_or_below_pv_only_is_a_step():
    step = MinSocRamp(pv_only_points=3, full_points=2)
    assert [min_soc_ramp_share(points, step) for points in (2, 3, 4)] == [0.0, 0.0, 1.0]


def test_a_narrow_window_reaches_full_power_by_its_middle():
    assert min_soc_ramp_share(2, RAMP, window=6) == pytest.approx(0.25)
    assert min_soc_ramp_share(3, RAMP, window=6) == 1.0
    assert min_soc_ramp_share(2, RAMP, window=60) == pytest.approx(0.0625)


def test_a_window_too_narrow_for_the_ramp_still_holds_the_first_point_to_its_minimum():
    assert min_soc_ramp_share(1, RAMP, window=2) == 0.0
    assert min_soc_ramp_share(2, RAMP, window=2) == 1.0
    assert min_soc_ramp_cap_w(state(41, min_soc=40, max_soc=42), device(), RAMP) == 50


def test_pv_only_points_hold_the_battery_before_the_curve_starts():
    held = MinSocRamp(pv_only_points=1, full_points=5, min_discharge_w=50)
    assert [min_soc_ramp_cap_w(state(15 + points), device(), held) for points in (1, 2, 3, 5)] == [
        0,
        50,
        133,
        None,
    ]


def test_the_cap_passes_pv_through_and_adds_the_battery_share():
    assert min_soc_ramp_cap_w(state(16, solar=100), device(), RAMP) == 150
    assert min_soc_ramp_cap_w(state(18, solar=0), device(), RAMP) == 238
    assert min_soc_ramp_cap_w(state(19, solar=600), device(), RAMP) is None
    assert min_soc_ramp_cap_w(state(20, solar=0), device(), RAMP) is None


MARGIN_RAMP = MinSocRamp(pv_only_points=1, full_points=3, min_discharge_w=50, pv_margin_percent=20, pv_margin_min_w=35)


@pytest.mark.parametrize(
    ("solar", "cap"),
    [(0, 0), (3, 6), (20, 40), (100, 135), (175, 210), (300, 360), (700, None)],
)
def test_one_point_above_min_soc_the_battery_adds_a_margin_above_its_pv(solar, cap):
    """20 % of the PV, at least 35 W, never more than the PV: nothing at night, a
    few watts of PV noise release no more than themselves, and never full power."""

    assert min_soc_ramp_cap_w(state(16, solar=solar), device(), MARGIN_RAMP) == cap


def test_the_margin_is_the_least_the_curve_above_it_gives():
    assert min_soc_ramp_cap_w(state(17, solar=100), device(), MARGIN_RAMP) == 150
    assert min_soc_ramp_cap_w(state(17, solar=300), device(), MARGIN_RAMP) == 360
    assert min_soc_ramp_cap_w(state(17), device(), MARGIN_RAMP) == 50


def test_no_margin_passes_the_pv_through_exactly():
    exact = MinSocRamp(pv_only_points=1, full_points=3, min_discharge_w=50)
    assert min_soc_ramp_cap_w(state(16, solar=100), device(), exact) == 100
    assert min_soc_ramp_cap_w(state(16), device(), exact) == 0


def test_the_margin_settings_stay_within_what_the_runtime_accepts():
    care = normalize_battery_care_config({"pv_margin_percent": 150, "pv_margin_min_w": 9000})
    assert care["pv_margin_percent"] == BATTERY_CARE_MAX_PERCENT
    assert care["pv_margin_min_w"] == BATTERY_CARE_MAX_WATTS
    shipped = normalize_battery_care_config({})
    assert (shipped["pv_margin_percent"], shipped["pv_margin_min_w"]) == (20, 35)


def test_a_raised_min_soc_above_the_battery_means_pv_only():
    assert min_soc_ramp_cap_w(state(30, solar=50, min_soc=33), device(), RAMP) == 50
    assert min_soc_ramp_cap_w(state(30, solar=50, min_soc=33), device(), MARGIN_RAMP) == 50


def test_a_battery_on_its_floor_gets_no_margin_above_its_pv():
    """The redistribution may lift a device to its cap; on the floor that must not
    ask a battery for more than its PV."""

    assert min_soc_ramp_cap_w(state(15, solar=100), device(), MARGIN_RAMP) == 100
    assert min_soc_ramp_cap_w(state(14, solar=100), device(), MARGIN_RAMP) == 100
    targets, _current, _new = targets_for(
        [state(15, solar=100), state(80)], [device("Floor"), device("Full", max_power=300)], 1000,
        ramp=MARGIN_RAMP,
    )
    assert targets[0] <= 100


@pytest.mark.parametrize("overrides", [{"pack_num": 0}, {"max_soc": 0}])
def test_a_device_without_a_battery_is_never_held(overrides):
    assert min_soc_ramp_cap_w(state(16, **overrides), device(), RAMP) is None


def test_one_point_above_min_soc_the_house_load_does_not_drain_the_battery():
    """The incident: SoC minSoc + 1, floor lifted, the house asks 800 W."""

    targets, _current, _new = targets_for([state(16, solar=40)], [device()], 800)
    assert targets == [90]


def test_what_a_held_device_cannot_deliver_goes_to_the_others_by_weight():
    devices = [device("Low"), device("High"), device("Mid")]
    states = [state(16), state(80), state(40)]
    targets, _current, _new = targets_for(states, devices, 1200, ramp=MinSocRamp(0, 5, 20))
    assert targets[0] == 20
    assert targets[1] > targets[2] > 0
    assert sum(targets) == 1200


def test_what_no_device_can_deliver_comes_from_the_grid():
    devices = [device("Low"), device("High")]
    targets, _current, _new = targets_for([state(17), state(80)], devices, 1600)
    assert targets == [97, 800]


def test_redistribution_never_lifts_a_held_device_above_its_cap():
    devices = [device("Low"), device("Small", max_power=300)]
    targets, _current, _new = targets_for([state(16, solar=100), state(80)], devices, 1000)
    assert targets[0] <= 150
    assert targets[1] == 300


def test_the_pv_first_top_up_stops_at_the_cap():
    devices = [device("Low"), device("High")]
    states = [state(17), state(80)]
    targets, used = apply_battery_topup_after_pv_first(
        [0, 0],
        states,
        devices,
        [detect_capabilities(s) for s in states],
        1200,
        caps=caps_for(states, devices),
    )
    assert used is True
    assert targets[0] <= 97
    assert targets[1] <= 800


def test_without_caps_the_allocation_is_unchanged():
    devices = [device("A"), device("B")]
    states = [state(16, solar=120), state(55, solar=300)]
    capabilities = [detect_capabilities(s) for s in states]
    for requested in (0, 150, 420, 900, 1500):
        plain = calculate_targets(
            0, states, 1600, device_configs=devices, capabilities=capabilities,
            requested_total=requested,
        )
        uncapped = calculate_targets(
            0, states, 1600, device_configs=devices, capabilities=capabilities,
            requested_total=requested, discharge_caps=[None, None],
        )
        assert plain == uncapped


def test_the_explanation_names_the_ramp():
    targets, _current, _new, explanation = targets_for(
        [state(16, solar=40), state(80)], [device("Low"), device("High")], 900, explain=True
    )
    assert explanation.devices["Low"].limiting_reason == "battery_care"
    limit = next(item for item in explanation.limits if item.name == "battery_care")
    assert limit.active is True
    assert limit.value == "[90, null]"


class RuntimeStateStub:
    def __init__(self, system=None, winter=None, devices=None, care=None):
        self.system = system or {}
        self.devices = devices or {}
        self.data = {
            "system": self.system,
            "winter": winter or {"enabled": False},
            "battery_care": {**LONG_RAMP_CARE, **(care or {})},
        }

    def load_if_changed(self):
        return None

    def get_system(self, key, default=None):
        return self.system.get(key, default)

    def get_device(self, device_name, key, default=None):
        return self.devices.get(device_name, {}).get(key, default)


class ShellyStub:
    def __init__(self, power=0):
        self.power = power

    def get_power(self):
        return self.power


def controller(system=None, devices=None, load=0, winter=None, runtime_devices=None, care=None):
    return EMSController(
        devices=devices or [device()],
        shelly=ShellyStub(load),
        sleep_enabled=False,
        runtime_state=RuntimeStateStub(system, winter, runtime_devices, care),
    )


def test_the_controller_reads_battery_care_from_the_runtime_state():
    states = [state(16, solar=100)]
    assert controller().min_soc_ramp_caps(states) == [150]
    assert controller(care={"min_discharge_w": 20}).min_soc_ramp_caps(states) == [135]
    assert controller(care={"pv_margin_percent": 0, "pv_margin_min_w": 0, "min_discharge_w": 0}).min_soc_ramp_caps(
        states
    ) == [100]
    sunny = [state(16, solar=300)]
    assert controller(care={"pv_only_points": 1, "pv_margin_percent": 30, "pv_margin_min_w": 10}).min_soc_ramp_caps(
        sunny
    ) == [390]
    assert controller(care={"pv_only_points": 1, "pv_margin_percent": 10, "pv_margin_min_w": 30}).min_soc_ramp_caps(
        sunny
    ) == [330]
    assert controller(care={"enabled": False}).min_soc_ramp_caps(states) == [None]
    assert controller(care={"summer_full_points": 0}).min_soc_ramp_caps(states) == [None]
    wider = controller(care={"pv_only_points": 2, "summer_full_points": 10})
    assert wider.min_soc_ramp_caps([state(21)]) == [188]


def test_the_standby_floor_never_lifts_a_device_above_its_cap():
    ems = controller(devices=[device("A"), device("B"), device("C")])
    ems.device_commandable = Mock(return_value=True)
    ems.device_charge_floor_w = Mock(return_value=0)
    ems.device_may_discharge = Mock(return_value=True)
    assert ems.effective_control_targets([0, 0, 0], True, 35, [0, 20, None]) == [0, 20, 35]
    assert ems.effective_control_targets([0, 0, 0], True, 35) == [35, 35, 35]


def test_a_charging_device_is_not_held_by_the_ramp():
    ems = controller()
    ems.device_commandable = Mock(return_value=True)
    ems.device_charge_floor_w = Mock(return_value=-600)
    ems.device_may_discharge = Mock(return_value=True)
    assert ems.effective_control_targets([-600], True, 35, [0]) == [-600]


def test_a_charge_the_ems_commanded_ends_on_the_full_floor():
    """A zero against telemetry that does not show the charge yet is never written."""

    ems = controller(devices=[device("Charging"), device("Idle")])
    ems.charge_commanded_by_ems = lambda dev: dev.name == "Charging"
    assert ems.standby_floor_caps([0, 0], [state(16), state(16)]) == [None, 0]


def test_one_point_above_min_soc_the_loop_writes_only_the_minimum_discharge():
    """The whole cycle. Without battery care this loop writes 785 W, then 800 W."""

    ems = controller(load=800)
    ems.set_output_limit = Mock()
    with patch(
        "ems.controller.fetch_all_devices",
        return_value=[state(16, solar=0, output=35, output_limit=35)],
    ), patch("ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0), patch(
        "ems.controller.cfg.MAX_TOTAL_POWER", 800
    ), patch(
        "ems.controller.cfg.MIN_OUTPUT_LIMIT", 35
    ):
        for _cycle in range(6):
            ems.run_once()
    written = [call.args[1] for call in ems.set_output_limit.call_args_list]
    assert written and max(written) <= 50


def test_winter_mode_takes_the_winter_full_point():
    from datetime import datetime

    states = [state(17, solar=100)]
    winter = controller(winter={"enabled": True})
    assert winter.min_soc_ramp_caps(states, now=datetime(2027, 1, 15)) == [159]
    assert winter.min_soc_ramp_caps(states, now=datetime(2026, 7, 15)) == [197]
    off = controller(winter={"enabled": False})
    assert off.min_soc_ramp_caps(states, now=datetime(2027, 1, 15)) == [197]
    no_winter_ramp = controller(winter={"enabled": True}, care={"winter_full_points": 0})
    assert no_winter_ramp.min_soc_ramp_caps(states, now=datetime(2027, 1, 15)) == [None]


def test_the_defaults_rest_one_point_above_min_soc_and_reach_full_power_at_three_or_four():
    from datetime import datetime

    shipped = controller(winter={"enabled": True}, care=BATTERY_CARE_DEFAULTS)
    summer, winter = datetime(2026, 7, 15), datetime(2027, 1, 15)
    assert shipped.min_soc_ramp_caps([state(16, solar=100)], now=summer) == [135]
    assert [shipped.min_soc_ramp_caps([state(soc)], now=summer) for soc in (16, 17, 18)] == [[0], [50], [None]]
    assert [shipped.min_soc_ramp_caps([state(soc)], now=winter) for soc in (16, 17, 18, 19)] == [
        [0],
        [50],
        [238],
        [None],
    ]


LOOP_S = 5


def caps_at(ems, states, seconds):
    with patch("ems.controller.time.monotonic", return_value=seconds):
        ems.observe_swing_lock(states)
        return ems.min_soc_ramp_caps(states)


def feed(ems, states, start, end):
    """The ceilings at ``end`` after a reading every loop interval from ``start``."""

    caps = None
    for seconds in [*range(start, end, LOOP_S), end]:
        caps = caps_at(ems, states, seconds)
    return caps


def ac_battery(name="AC"):
    return SimpleNamespace(**vars(device(name)), hardware_profile="solarflow_2400_ac")


def test_a_battery_without_pv_rests_after_its_floor_until_it_has_been_charged():
    """Owner 2026-11-14: a battery without PV of its own that has reached its floor
    gives power again only after real charge; a point the SoC estimate gained at rest
    is normal swinging and releases nothing."""

    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    assert feed(ems, [state(15)], 0, 60) == [0]
    assert feed(ems, [state(17)], 65, 3600) == [0]
    assert feed(ems, [state(17, pack_out=720)], 3605, 3745) == [0]
    assert caps_at(ems, [state(17, pack_out=720)], 3750) == [50]
    assert caps_at(ems, [state(17)], 3755) == [50]


def test_without_a_floor_since_the_start_the_swing_lock_holds_nothing():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    assert feed(ems, [state(17)], 0, 60) == [50]


def test_a_battery_with_pv_of_its_own_is_not_swing_locked():
    ems = controller(care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    assert caps_at(ems, [state(17)], 65) == [50]


def test_an_offline_battery_on_its_cached_charge_reading_is_not_released():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    ems.device_online["AC"] = False
    assert feed(ems, [state(17, pack_out=600)], 65, 3600) == [0]
    ems.device_online["AC"] = True
    assert caps_at(ems, [state(17)], 3605) == [0]


def test_a_gap_in_the_readings_counts_no_charge():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    assert caps_at(ems, [state(17, pack_out=600)], 65) == [0]
    assert caps_at(ems, [state(17, pack_out=600)], 3665) == [0]
    assert caps_at(ems, [state(17)], 3670) == [0]


def test_the_swing_lock_also_holds_a_point_the_curve_would_give_in_full():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    assert caps_at(ems, [state(19)], 65) == [0]


def test_the_lock_is_followed_while_battery_care_is_off():
    ems = controller(devices=[ac_battery()], care={**BATTERY_CARE_DEFAULTS, "enabled": False})
    feed(ems, [state(15)], 0, 60)
    assert caps_at(ems, [state(17)], 65) == [None]
    ems.runtime_state.data["battery_care"]["enabled"] = True
    assert caps_at(ems, [state(17)], 70) == [0]
    ems.runtime_state.data["battery_care"]["enabled"] = False
    assert feed(ems, [state(17, pack_out=720)], 75, 220) == [None]
    ems.runtime_state.data["battery_care"]["enabled"] = True
    assert caps_at(ems, [state(17)], 225) == [50]


def test_a_reading_without_a_battery_keeps_the_lock():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    caps_at(ems, [state(18, pack_num=0)], 65)
    assert caps_at(ems, [state(18)], 70) == [0]


def test_a_lowered_min_soc_releases_the_lock():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(40, min_soc=40)], 0, 60)
    assert caps_at(ems, [state(41, min_soc=40)], 65) == [0]
    assert caps_at(ems, [state(40, min_soc=10)], 70) == [None]


def test_a_lowered_min_soc_releases_the_lock_while_the_floor_flag_lingers():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(40, min_soc=40, soc_limit=2)], 0, 60)
    assert caps_at(ems, [state(40, min_soc=10, soc_limit=2)], 65) == [None]


def test_charge_taken_while_the_battery_still_reads_its_floor_counts():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(15)], 0, 60)
    assert feed(ems, [state(15, pack_out=720)], 65, 210) == [0]
    assert caps_at(ems, [state(17)], 215) == [50]


def test_a_long_loop_interval_does_not_read_as_a_gap():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS, system={"loop_interval": 180})
    caps_at(ems, [state(15)], 0)
    assert caps_at(ems, [state(17, pack_out=720)], 180) == [50]


def test_the_floor_flag_far_above_min_soc_arms_nothing():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    caps_at(ems, [state(20, soc_limit=2)], 0)
    assert caps_at(ems, [state(17)], 5) == [50]


def test_a_lowered_min_soc_that_still_finds_the_battery_on_its_floor_starts_the_count_again():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    feed(ems, [state(40, min_soc=40)], 0, 60)
    feed(ems, [state(40, min_soc=40, pack_out=720)], 65, 160)
    caps_at(ems, [state(39, min_soc=39)], 165)
    feed(ems, [state(39, min_soc=39, pack_out=720)], 170, 215)
    assert caps_at(ems, [state(41, min_soc=39)], 220) == [0]


def test_the_reading_that_arms_the_lock_credits_no_charge():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    caps_at(ems, [state(17)], 0)
    caps_at(ems, [state(15, pack_out=720)], 100)
    feed(ems, [state(15, pack_out=720)], 105, 150)
    assert caps_at(ems, [state(17)], 155) == [0]


def test_a_raised_min_soc_arms_the_lock():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    caps_at(ems, [state(30, min_soc=33)], 0)
    assert caps_at(ems, [state(35, min_soc=33)], 5) == [0]


def test_the_firmware_floor_flag_arms_the_lock():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    caps_at(ems, [state(16, soc_limit=2)], 0)
    assert caps_at(ems, [state(17)], 5) == [0]


def test_a_reading_without_a_trustworthy_soc_arms_nothing():
    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    caps_at(ems, [state(0, min_soc=0)], 0)
    unreported = state(15)
    unreported.min_soc_reported = False
    caps_at(ems, [unreported], 5)
    assert caps_at(ems, [state(17)], 10) == [50]


def test_the_night_idle_still_arms_the_swing_lock():
    """The night idle ends the cycle before the ceilings are computed; the lock is
    followed before it, or a floor reached while the plant parks goes unseen."""

    ems = controller(devices=[ac_battery()], care=BATTERY_CARE_DEFAULTS)
    ems.set_output_limit = Mock()
    with patch("ems.controller.fetch_all_devices", return_value=[state(15)]), patch(
        "ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0
    ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 800), patch("ems.controller.cfg.MIN_OUTPUT_LIMIT", 35):
        ems.run_once()
    assert ems.night_min_soc_idle_active
    assert ems.battery_care_swing_lock.locked("AC")


def test_a_soc_of_zero_without_a_confirmed_pack_is_not_held():
    assert min_soc_ramp_cap_w(state(0, solar=100, pack_num=None), device(), RAMP) is None
    assert min_soc_ramp_cap_w(state(0, solar=100, min_soc=0), device(), RAMP) == 100


def test_the_explanation_names_the_ramp_only_where_it_holds():
    _targets, _current, _new, explanation = targets_for(
        [state(16, solar=40), state(80)], [device("Low"), device("High")], 0, explain=True
    )
    assert "battery_care" not in {item.name for item in explanation.limits}
    assert explanation.devices["Low"].limiting_reason != "battery_care"


def test_a_falling_ceiling_applies_in_the_same_cycle_not_at_the_ramp_pace():
    """The per-device ramp is off by default; switched on, it still never holds a device above its ceiling."""

    ems = controller()
    with patch.dict("ems.controller.cfg.OUTPUT_CONTROL_CONFIG", {"device_ramp_enabled": True}):
        ems.commanded_device_targets["WR1"] = 800
        assert ems.apply_device_ramp([0], 0, [0]) == [0]
        assert ems.commanded_device_targets["WR1"] == 0
        ems.commanded_device_targets["WR1"] = 800
        assert ems.apply_device_ramp([0], 0) == [600]


@pytest.mark.parametrize("device_ramp_enabled", [False, True])
def test_a_device_s_target_stays_within_its_limits_with_the_device_ramp_on_or_off(device_ramp_enabled):
    """The allocation already keeps them; the device stage holds them again whether it ramps or not."""

    ems = controller()
    with patch.dict("ems.controller.cfg.OUTPUT_CONTROL_CONFIG", {"device_ramp_enabled": device_ramp_enabled}):
        ems.commanded_device_targets["WR1"] = 0
        assert ems.apply_device_ramp([800], 0, [0]) == [0]
        ems.commanded_device_targets["WR1"] = 800
        assert ems.apply_device_ramp([5000], 0) == [800]
        ems.commanded_device_targets["WR1"] = 0
        assert ems.apply_device_ramp([-500], 0) == [0]


def test_a_battery_on_its_floor_keeps_the_full_standby_floor():
    ems = controller(devices=[device("Floor"), device("Above")])
    ems.charge_commanded_by_ems = lambda dev: False
    assert ems.standby_floor_caps([0, 0], [state(15), state(16)]) == [None, 0]


def test_the_integrator_is_held_to_what_the_held_devices_can_deliver():
    """A wound-up total would land on the device the moment its ceiling rises."""

    ems = controller(load=400)
    ems.set_output_limit = Mock()
    held = [state(17, solar=50, output=245, output_limit=245)]
    with patch("ems.controller.fetch_all_devices", return_value=held), patch(
        "ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0
    ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 800), patch(
        "ems.controller.cfg.MIN_OUTPUT_LIMIT", 35
    ):
        for _cycle in range(10):
            ems.run_once()
    assert ems.commanded_total_w <= 245


def _ceiling(states, caps, max_power=1600, capabilities=None):
    ems = controller(devices=[device(f"D{i}") for i in range(len(states))])
    capabilities = capabilities or [detect_capabilities(s) for s in states]
    return ems.discharge_ceiling_w(max_power, caps, states, capabilities)


def test_the_ceiling_counts_what_each_device_can_deliver_this_cycle():
    from ems.models import DeviceCapabilities

    held, full = state(16), state(80)
    assert _ceiling([held, full], [0, None]) == 800
    assert _ceiling([held, full], [0, None], max_power=600) == 600
    assert _ceiling([held, full], [None, None]) == 1600
    assert _ceiling([held, state(0, solar=0, pack_num=0)], [0, None]) == 0
    assert _ceiling([held, state(0, solar=120, pack_num=0)], [0, None]) == 120
    floored = state(15, solar=60, soc_limit=2)
    assert _ceiling([held, floored], [0, 54]) == 60
    assert _ceiling([floored, full], [54, None]) == 1600
    assert _ceiling([state(16, output=245, output_limit=245), full], [0, None]) == 1045
    blocked = DeviceCapabilities(False, False, False, False, "ac_discharge_disabled")
    capabilities = [detect_capabilities(held), blocked]
    assert _ceiling([held, full], [0, None], capabilities=capabilities) == 0


def test_a_held_device_beside_one_that_cannot_deliver_does_not_wind_up():
    """Without the second device's real capacity the total climbed to 864 W at night."""

    ems = controller(devices=[device("Held"), device("NoBattery")], load=150)
    ems.set_output_limit = Mock()
    night = [state(16), state(0, solar=0, pack_num=0)]
    with patch("ems.controller.fetch_all_devices", return_value=night), patch(
        "ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0
    ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 1600), patch(
        "ems.controller.cfg.MIN_OUTPUT_LIMIT", 35
    ):
        for _cycle in range(10):
            ems.run_once()
    assert ems.commanded_total_w <= 70


def test_a_battery_on_its_floor_is_not_named_as_held_by_the_ramp():
    _targets, _current, _new, explanation = targets_for(
        [state(15, soc_limit=2), state(80)], [device("Floor"), device("High")], 500, explain=True
    )
    assert explanation.devices["Floor"].limiting_reason != "battery_care"
    assert "battery_care" not in {item.name for item in explanation.limits}


def overview_rule(ems, states, later=None):
    """The Overview's battery care rule after ``ems`` ran three cycles.

    Three, because the first cycle's split hands a battery one point above its
    minSoc less than its ceiling, so battery care holds it only from the second.
    The first cycle reads ``states``, the other two ``later`` if it is given.
    """

    from dashboard.telemetry import build_dashboard_snapshot

    ems.set_output_limit = Mock()
    reads = [states, later or states, later or states]
    with patch("ems.controller.fetch_all_devices", side_effect=reads), patch(
        "ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0
    ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 1600), patch(
        "ems.controller.cfg.MIN_OUTPUT_LIMIT", 35
    ):
        for _cycle in range(3):
            ems.run_once()
    count = len(states)
    snapshot = build_dashboard_snapshot(
        ems, 900, states, [0] * count, [0] * count, 0, 0,
        enabled=True, max_total_power=1600, min_output_limit=35,
    )
    return snapshot["rules"]["battery_care_active"]


def test_the_overview_names_the_batteries_battery_care_holds_back():
    ems = controller(load=900, devices=[device("Low"), device("High")])
    states = [state(16, output=35, output_limit=35), state(80, output=35, output_limit=35)]
    assert overview_rule(ems, states) == {"active": True, "reason": "Low"}


def test_the_overview_rule_is_off_while_battery_care_holds_no_battery():
    from dashboard.telemetry import RULE_REASONS

    states = [state(16, output=35, output_limit=35), state(80, output=35, output_limit=35)]
    inactive = {"active": False, "reason": RULE_REASONS["battery_care_active"]}
    switched_off = controller(load=900, devices=[device("Low"), device("High")], care={"enabled": False})
    assert overview_rule(switched_off, states) == inactive
    far_from_floor = [state(60, output=35, output_limit=35), state(80, output=35, output_limit=35)]
    assert overview_rule(controller(load=900, devices=[device("Mid"), device("High")]), far_from_floor) == inactive


def test_the_overview_does_not_name_a_battery_the_ems_does_not_command():
    """Its share stays in the split, but nothing is written to it, so nothing holds it back."""

    from dashboard.telemetry import RULE_REASONS

    inactive = {"active": False, "reason": RULE_REASONS["battery_care_active"]}
    states = [state(16, output=35, output_limit=35), state(80, output=35, output_limit=35)]
    control_off = controller(system={"enabled": False}, load=900, devices=[device("Low"), device("High")])
    assert overview_rule(control_off, states) == inactive
    switched_off = controller(
        load=900, devices=[device("Low"), device("High")], runtime_devices={"Low": {"enabled": False}}
    )
    assert overview_rule(switched_off, states) == inactive
    offline = controller(load=900, devices=[device("Low"), device("High")])
    assert overview_rule(offline, states, later=[None, states[1]]) == inactive


def test_the_admin_reads_a_hand_edited_distance_as_the_ems_does():
    from admin.config_runtime_overlap import compute_overlap_provenance

    config = {"battery_care": {"winter_full_points": 80}}
    provenance = compute_overlap_provenance(config, {"battery_care": {"winter_full_points": 50}})
    assert provenance["battery_care.winter_full_points"]["source"] == "config"
    assert compute_overlap_provenance(config, {})["battery_care.winter_full_points"]["config_value"] == 50


def test_the_admin_reads_a_hand_edited_minimum_discharge_as_the_ems_does():
    from admin.config_runtime_overlap import compute_overlap_provenance

    for written, read in ((9000, BATTERY_CARE_MAX_WATTS), (-20, 0), ("x", 50), (80, 80)):
        config = {"battery_care": {"min_discharge_w": written}}
        assert compute_overlap_provenance(config, {})["battery_care.min_discharge_w"]["config_value"] == read
        assert normalize_battery_care_config(config["battery_care"])["min_discharge_w"] == read


def test_the_admin_reads_a_hand_edited_pv_margin_as_the_ems_does():
    from admin.config_runtime_overlap import compute_overlap_provenance

    cases = {
        "pv_margin_percent": ((150, BATTERY_CARE_MAX_PERCENT), (-5, 0), ("x", 20), (25, 25)),
        "pv_margin_min_w": ((9000, BATTERY_CARE_MAX_WATTS), (-20, 0), ("x", 35), (40, 40)),
    }
    for key, pairs in cases.items():
        for written, read in pairs:
            config = {"battery_care": {key: written}}
            assert compute_overlap_provenance(config, {})[f"battery_care.{key}"]["config_value"] == read
            assert normalize_battery_care_config(config["battery_care"])[key] == read


def test_a_runtime_writer_takes_the_pv_margin_within_its_bounds():
    from ems.runtime_commands import RuntimeWriteError, SECTION_COMMAND_TABLES, validate_section_values

    assert SECTION_COMMAND_TABLES["battery_care"]["pv-margin"].key == "pv_margin_percent"
    assert SECTION_COMMAND_TABLES["battery_care"]["pv-margin-min"].key == "pv_margin_min_w"
    assert validate_section_values("battery_care", {"pv_margin_percent": "25"}) == {"pv_margin_percent": 25}
    assert validate_section_values("battery_care", {"pv_margin_min_w": "40"}) == {"pv_margin_min_w": 40}
    with pytest.raises(RuntimeWriteError):
        validate_section_values("battery_care", {"pv_margin_percent": BATTERY_CARE_MAX_PERCENT + 1})
    with pytest.raises(RuntimeWriteError):
        validate_section_values("battery_care", {"pv_margin_min_w": BATTERY_CARE_MAX_WATTS + 1})


def test_a_runtime_writer_takes_the_minimum_discharge_in_watts_within_its_bounds():
    from ems.runtime_commands import RuntimeWriteError, SECTION_COMMAND_TABLES, validate_section_values

    assert SECTION_COMMAND_TABLES["battery_care"]["min-discharge"].key == "min_discharge_w"
    assert validate_section_values("battery_care", {"min_discharge_w": "60"}) == {"min_discharge_w": 60}
    with pytest.raises(RuntimeWriteError):
        validate_section_values("battery_care", {"min_discharge_w": BATTERY_CARE_MAX_WATTS + 1})


def test_the_editors_offer_the_runtime_bounds():
    """The dashboard takes each battery care range from the writer's field specs."""

    from pathlib import Path

    from ems.runtime_commands import effective_limits

    root = Path(__file__).resolve().parents[1]
    modern = (root / "frontend/dashboard-modern/src/widgets/RuntimeEditor.svelte").read_text(encoding="utf-8")
    specs = {
        name: {key: spec[key] for key in ("type", "min", "max") if key in spec}
        for name, spec in effective_limits()["fields"]["sections"]["battery_care"].items()
    }

    for name in ("summer_full_points", "winter_full_points", "pv_only_points", "min_discharge_w", "pv_margin_percent", "pv_margin_min_w"):
        assert f'...accepted("battery_care", "{name}")' in modern
    for name in ("summer_full_points", "winter_full_points", "pv_only_points"):
        assert specs[name] == {"type": "int", "min": 0, "max": BATTERY_CARE_MAX_POINTS}
    assert specs["min_discharge_w"] == {"type": "int", "min": 0, "max": BATTERY_CARE_MAX_WATTS}
    assert specs["pv_margin_percent"] == {"type": "int", "min": 0, "max": BATTERY_CARE_MAX_PERCENT}
    assert specs["pv_margin_min_w"] == {"type": "int", "min": 0, "max": BATTERY_CARE_MAX_WATTS}


def test_a_device_the_allocation_keeps_counts_as_the_allocation_counts_it():
    """Offline or switched off, a device keeps its share of the split, which only it delivers."""

    from ems.models import DeviceCapabilities

    ems = controller(devices=[device("Held"), device("Off"), device("Ok")])
    states = [state(16), state(80, output=300, output_limit=300), state(80)]
    capabilities = [detect_capabilities(s) for s in states]
    assert ems.discharge_ceiling_w(2400, [0, None, None], states, capabilities) == 1600
    capabilities[1] = DeviceCapabilities(True, False, False, False, "runtime_role_ac_input")
    assert ems.discharge_ceiling_w(2400, [0, None, None], states, capabilities) == 800
    no_battery = [state(16), state(0, solar=0, pack_num=0), state(80)]
    capabilities = [detect_capabilities(s) for s in no_battery]
    assert ems.discharge_ceiling_w(2400, [0, None, None], no_battery, capabilities) == 800


class LoopMeter:
    """The grid meter of a closed loop: the house less what the devices deliver."""

    def __init__(self, house, delivering):
        self.house = house
        self.delivering = dict(delivering)
        self.written = {}

    def get_power(self):
        return self.house - sum({**self.delivering, **self.written}.values())

    def write(self, dev, target, *args, **kwargs):
        self.written[dev.name] = max(0, target)
        return True


def test_a_switched_off_device_beside_a_held_one_does_not_cost_import():
    """The healthy device must cover what the house needs; a pinned total left 250 W on the grid."""

    meter = LoopMeter(1100, {"Off": 300})
    ems = EMSController(
        devices=[device("Held"), device("Off"), device("Ok")],
        shelly=meter,
        sleep_enabled=False,
        runtime_state=RuntimeStateStub(devices={"Off": {"enabled": False}}),
    )
    ems.set_output_limit = Mock(side_effect=meter.write)
    plant = [state(16), state(80, output=300, output_limit=300), state(80)]
    with patch("ems.controller.fetch_all_devices", return_value=plant), patch(
        "ems.controller.cfg.SOC_RECONCILE_INTERVAL", 0
    ), patch("ems.controller.cfg.MAX_TOTAL_POWER", 2400), patch(
        "ems.controller.cfg.MIN_OUTPUT_LIMIT", 35
    ):
        for _cycle in range(25):
            ems.run_once()
    assert meter.written["Held"] <= 50
    assert meter.written["Ok"] >= 750
    assert abs(meter.get_power()) <= 60

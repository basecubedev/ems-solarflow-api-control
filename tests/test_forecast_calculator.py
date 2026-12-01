# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""One more battery, replayed over the past year half-hour by half-hour.

The extra battery starts empty and lives through the half-hours in order,
so a season that fills it and one that never does come out as they were;
it is offered what nobody took, never what a charge limit held back, and a
pack shares its device's limits with the battery already there.
"""

import calendar
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from ems.forecast import calculator, unused

pytestmark = pytest.mark.unit

BERLIN = ZoneInfo("Europe/Berlin")
DAY = 86400
HALF = 1800


def _utc(*parts):
    return calendar.timegm((*parts, 0, 0)[:6])


def _day_of(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(BERLIN).strftime("%Y-%m-%d")


def _month_of(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(BERLIN).strftime("%Y-%m")


def _day(start, export_wh=0.0, unused_full_wh=0.0, unused_limit_wh=0.0, night_import_wh=0.0, output_wh=0.0, charge_wh=0.0):
    """One day: a noon half-hour with the surplus, an evening half-hour that imports."""

    return [
        unused.HalfHour(start=start + 12 * 3600, export_wh=export_wh, unused_full_wh=unused_full_wh, unused_limit_wh=unused_limit_wh, charge_wh=charge_wh),
        unused.HalfHour(start=start + 21 * 3600, import_wh=night_import_wh, output_wh=output_wh),
    ]


def _scenario(kind="device", **values):
    base = {"capacity_kwh": 1.0, "efficiency": 0.81, "running_loss_w": 0.0, "standby_w": 0.0, "charge_w": 4000.0, "discharge_w": 4000.0}
    return calculator.Scenario(kind=kind, **{**base, **values})


def test_the_extra_battery_fills_at_noon_and_gives_at_night_with_half_its_losses_each_way():
    steps = calculator.prepare(_day(_utc(2026, 6, 1, 0, 0), export_wh=500.0, night_import_wh=800.0), _day_of, _month_of)

    result = calculator.replay(steps, _scenario())

    assert result.charged_wh == pytest.approx(500.0)
    assert result.delivered_wh == pytest.approx(500.0 * 0.81)
    assert result.from_export_wh == pytest.approx(500.0)


def test_a_full_battery_takes_its_capacity_over_the_way_in_and_gives_it_over_the_way_out():
    steps = calculator.prepare(_day(_utc(2026, 6, 1, 0, 0), export_wh=5000.0, night_import_wh=5000.0), _day_of, _month_of)

    result = calculator.replay(steps, _scenario(capacity_kwh=1.0, efficiency=0.81))

    assert result.charged_wh == pytest.approx(1000.0 / 0.9)
    assert result.delivered_wh == pytest.approx(1000.0 * 0.9)


def test_what_the_devices_charged_from_the_grid_is_no_import_the_battery_could_cover():
    start = _utc(2026, 6, 1, 0, 0)
    half_hours = _day(start, export_wh=1000.0)
    half_hours.append(unused.HalfHour(start=start + 22 * 3600, import_wh=700.0, ac_charge_wh=600.0))

    result = calculator.replay(calculator.prepare(half_hours, _day_of, _month_of), _scenario(efficiency=1.0))

    assert result.delivered_wh == pytest.approx(100.0)


def test_held_back_pv_is_free_and_a_charge_limit_s_loss_is_never_offered():
    start = _utc(2026, 6, 1, 0, 0)
    steps = calculator.prepare(_day(start, unused_full_wh=200.0, unused_limit_wh=900.0, night_import_wh=800.0), _day_of, _month_of)

    result = calculator.replay(steps, _scenario())

    assert result.charged_wh == pytest.approx(200.0)
    assert result.from_export_wh == 0.0


def test_a_pack_charges_and_gives_only_within_what_its_device_has_left():
    start = _utc(2026, 6, 1, 0, 0)
    steps = calculator.prepare(_day(start, export_wh=900.0, charge_wh=300.0, night_import_wh=900.0, output_wh=200.0), _day_of, _month_of)

    result = calculator.replay(steps, _scenario(kind="pack", capacity_kwh=5.0, efficiency=1.0, charge_w=1000.0, discharge_w=800.0, share=0.5))

    assert result.charged_wh == pytest.approx(1000.0 * 0.5 - 300.0 * 0.5)
    assert result.delivered_wh == pytest.approx(800.0 * 0.5 - 200.0 * 0.5)


def test_a_pack_is_offered_only_its_device_s_share_of_what_nobody_took():
    start = _utc(2026, 6, 1, 0, 0)
    steps = calculator.prepare(_day(start, export_wh=100.0, unused_full_wh=200.0, night_import_wh=900.0), _day_of, _month_of)

    result = calculator.replay(steps, _scenario(kind="pack", capacity_kwh=5.0, efficiency=1.0, share=0.5))

    assert result.charged_wh == pytest.approx(150.0)
    assert result.from_export_wh == pytest.approx(50.0)


def test_the_running_loss_counts_for_a_second_device_always_and_for_a_pack_only_while_its_device_rests():
    start = _utc(2026, 6, 1, 0, 0)
    resting = calculator.prepare(_day(start, export_wh=500.0, night_import_wh=100.0), _day_of, _month_of)
    running = calculator.prepare(_day(start, export_wh=500.0, night_import_wh=100.0, output_wh=50.0), _day_of, _month_of)

    device = calculator.replay(running, _scenario(efficiency=1.0, running_loss_w=20.0))
    pack_running = calculator.replay(running, _scenario(kind="pack", efficiency=1.0, running_loss_w=20.0))
    pack_resting = calculator.replay(resting, _scenario(kind="pack", efficiency=1.0, running_loss_w=20.0))

    assert device.running_wh == pytest.approx(10.0)
    assert pack_running.running_wh == 0.0
    assert pack_resting.running_wh == pytest.approx(10.0)


def test_a_summer_that_fills_it_and_a_winter_that_never_does_come_out_as_they_were():
    half_hours = []
    for day in range(365):
        start = _utc(2025, 1, 1, 0, 0) + day * DAY
        summer = 0.5 + 0.5 * math.cos((day - 172) / 365 * 2 * math.pi)
        half_hours += _day(start, export_wh=3000.0 * max(0.0, summer - 0.5), night_import_wh=1200.0)
        half_hours += [unused.HalfHour(start=start + index * HALF) for index in range(48) if index not in (24, 42)]
    steps = calculator.prepare(half_hours, _day_of, _month_of)

    answer = calculator.calculate(steps, _scenario(capacity_kwh=1.0), calculator.Prices(price_per_kwh=0.3, battery_price=600.0, lifetime_years=10))

    months = {row["month"]: row for row in answer["months"]}
    assert months["2025-06"]["full_share"] == 1.0
    assert months["2025-12"]["delivered_kwh"] == 0.0 and months["2025-12"]["full_share"] == 0.0
    assert not answer["year"]["scaled"]
    assert answer["year"]["full_cycles"] == pytest.approx(answer["year"]["delivered_kwh"] / 1.0, abs=0.1)
    nets = [row["net_kwh"] for row in answer["curve"]]
    assert nets == sorted(nets)
    assert answer["knee_kwh"] == calculator.knee(answer["curve"])


def test_the_year_scales_a_shorter_history_and_prices_the_stored_kwh():
    steps = calculator.prepare(_day(_utc(2026, 6, 1, 0, 0), export_wh=1000.0, night_import_wh=2000.0), _day_of, _month_of)
    result = calculator.replay(steps, _scenario(efficiency=1.0, standby_w=2.0))

    year = calculator.yearly(result, calculator.Prices(price_per_kwh=0.3, feed_in_per_kwh=0.1, battery_price=730.0, lifetime_years=2), 1.0)

    assert year["scaled"]
    assert year["delivered_kwh"] == pytest.approx(1.0 * 365 * 24)
    assert year["standby_kwh"] == pytest.approx(2.0 * 0.5 / 1000 * 365 * 24 * 2, abs=0.05)
    assert year["savings"] == pytest.approx(year["net_kwh"] * 0.3 - year["from_export_kwh"] * 0.1, abs=0.05)
    assert year["cost_per_kwh"] == pytest.approx(730.0 / (year["delivered_kwh"] * 2), abs=1e-3)


@pytest.mark.parametrize(
    ("delivered", "expected"),
    [([100.0, 190.0, 260.0, 290.0, 300.0], 1.5), ([100.0, 120.0], 0.5), ([0.0, 0.0], None), ([100.0, 200.0, 300.0], 1.5)],
)
def test_the_knee_is_the_largest_size_up_to_which_every_step_delivered_half_of_the_first(delivered, expected):
    rows = [{"capacity_kwh": 0.5 * (index + 1), "net_kwh": value - 35.0, "delivered_kwh": value} for index, value in enumerate(delivered)]

    assert calculator.knee(rows) == expected


def test_a_standby_that_is_the_same_at_every_size_does_not_move_the_knee():
    """0.5 kWh delivers 182.5 kWh a year, the next half kWh 73 more: less than half, the knee is 0.5 kWh.

    Counted after 10 W of standby (87.6 kWh) the first step would seem to earn
    only 94.9 kWh, and 73 kWh more than half of that.
    """

    half_hours = []
    for day in range(365):
        start = _utc(2025, 1, 1, 0, 0) + day * DAY
        half_hours += _day(start, export_wh=700.0, night_import_wh=700.0)
        half_hours += [unused.HalfHour(start=start + index * HALF) for index in range(48) if index not in (24, 42)]
    steps = calculator.prepare(half_hours, _day_of, _month_of)

    quiet = calculator.curve(steps, _scenario(efficiency=1.0, standby_w=0.0), calculator.Prices())
    standing = calculator.curve(steps, _scenario(efficiency=1.0, standby_w=10.0), calculator.Prices())

    assert [row["delivered_kwh"] for row in standing[0][:2]] == [182.5, 255.5]
    assert quiet[1] == standing[1] == 0.5


def test_a_request_is_clamped_and_a_pack_takes_its_device_s_limits():
    scenario = calculator.scenario_from("pack", {"capacity_kwh": 999.0, "efficiency": 0.2, "standby_w": float("nan")}, (1200.0, 800.0), share=0.5)
    unknown = calculator.scenario_from("bogus", {}, (1200.0, 800.0))

    assert scenario.capacity_kwh == calculator.BOUNDS["capacity_kwh"][1]
    assert scenario.efficiency == calculator.BOUNDS["efficiency"][0]
    assert scenario.standby_w == calculator.DEFAULTS["pack"]["standby_w"]
    assert (scenario.charge_w, scenario.discharge_w, scenario.share) == (1200.0, 800.0, 0.5)
    assert unknown.kind == "pack"

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Load, battery and the day's answers: what the forecast says about the house and its batteries.

The household's profile follows the local clock and the day type; the
batteries are run through the EMS's rules (PV first, a surplus up to the
charge limit and the maximum, a deficit from the batteries down to their
minimum, the rest from the grid); the answers per day (full at, how likely,
the level, the windows) come from many runs with the errors drawn per day,
from a seeded generator so the same inputs give the same answer.
"""

import calendar
import math
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from ems.config import FORECAST_DEFAULTS, normalize_forecast_config
from ems.forecast import assemble, battery, load_model, pv_model, scenarios, sun, worker
from ems.forecast.weather import Sample

pytestmark = pytest.mark.unit

BERLIN = ZoneInfo("Europe/Berlin")
LAT, LON = 52.5, 13.4
HOUR = 3600
STEP = 900


def _utc(*parts):
    return calendar.timegm((*parts, 0, 0)[:6])


def test_the_profile_follows_the_local_clock_and_the_day_type():
    now = _utc(2026, 6, 15, 0, 0)
    samples = []
    for day in range(1, 29):
        for slot in range(48):
            start = now - day * 86400 + slot * 1800
            local = load_model._local(start + 900, BERLIN)
            watts = 300.0
            if local.hour == 19:
                watts = 1500.0 if load_model.day_type(local) == load_model.WEEKDAY else 700.0
            samples.append((start, watts))

    model = load_model.fit(samples, zone=BERLIN, now=now)

    monday_evening = _utc(2026, 6, 15, 17, 0)
    sunday_evening = _utc(2026, 6, 14, 17, 0)
    assert model.power(monday_evening) == pytest.approx(1500.0)
    assert model.power(sunday_evening) == pytest.approx(700.0)
    assert model.power(_utc(2026, 6, 15, 2, 0)) == pytest.approx(300.0)
    assert model.baseload_w == pytest.approx(300.0)


def test_the_temperature_counts_only_where_the_house_clearly_follows_it():
    now = _utc(2026, 1, 31, 0, 0)
    samples = []
    temperatures = {}
    for day in range(1, 41):
        start_of_day = now - day * 86400
        temperature = -5.0 + (day % 10)
        temperatures[load_model._local(start_of_day + 43200, BERLIN).date()] = temperature
        for slot in range(48):
            samples.append((start_of_day + slot * 1800, 500.0 - 30.0 * temperature))

    heated = load_model.fit(samples, zone=BERLIN, now=now, daily_temperatures=temperatures)
    unheated = load_model.fit([(start, 400.0) for start, _watts in samples], zone=BERLIN, now=now, daily_temperatures=temperatures)

    assert heated.follows_temperature
    assert heated.power(now + 43200, temperature=-5.0) > heated.power(now + 43200, temperature=5.0)
    assert not unheated.follows_temperature
    assert unheated.power(now + 43200, temperature=-5.0) == unheated.power(now + 43200, temperature=5.0)


def test_without_any_history_there_is_no_load_forecast():
    model = load_model.fit([], zone=BERLIN, now=_utc(2026, 6, 1, 0, 0))

    assert model.power(_utc(2026, 6, 1, 12, 0)) is None


def _battery(name="a", soc=50.0, capacity=2.0, **kwargs):
    return battery.Battery(name=name, soc=soc, capacity_kwh=capacity, **kwargs)


def test_a_surplus_fills_the_battery_up_to_its_maximum_and_the_rest_is_surplus():
    starts = [i * HOUR for i in range(4)]

    run = battery.project([_battery(soc=50.0, capacity=1.0, max_soc=90.0, efficiency=1.0)], {"a": [800.0] * 4}, [300.0] * 4, starts, HOUR)

    assert run.devices["a"].soc[0] == pytest.approx(90.0)
    assert run.devices["a"].full_at == HOUR
    assert run.surplus_wh[0] == pytest.approx(100.0)
    assert run.surplus_wh[1] == pytest.approx(500.0)
    assert run.import_wh == [0.0] * 4


def test_the_charge_limit_caps_what_a_battery_takes_per_step():
    run = battery.project([_battery(soc=10.0, capacity=5.0, charge_limit_w=400.0, efficiency=1.0)], {"a": [1000.0]}, [0.0], [0], HOUR)

    assert run.devices["a"].charge_wh[0] == pytest.approx(400.0)
    assert run.surplus_wh[0] == pytest.approx(600.0)


def test_a_deficit_comes_from_the_battery_down_to_its_minimum_then_from_the_grid():
    starts = [i * HOUR for i in range(3)]

    run = battery.project([_battery(soc=30.0, capacity=1.0, min_soc=20.0, efficiency=1.0)], {"a": [0.0] * 3}, [60.0] * 3, starts, HOUR)

    assert [round(value, 1) for value in run.devices["a"].soc] == [24.0, 20.0, 20.0]
    assert run.import_wh == pytest.approx([0.0, 20.0, 60.0])
    assert run.devices["a"].min_at == 2 * HOUR


def test_losses_make_a_round_trip_cost_energy():
    run = battery.project([_battery(soc=50.0, capacity=1.0, efficiency=0.9)], {"a": [100.0, 0.0]}, [0.0, 90.0], [0, HOUR], HOUR)

    assert run.devices["a"].soc[0] == pytest.approx(59.0)
    assert run.devices["a"].soc[1] == pytest.approx(49.0)


def test_a_deficit_is_drawn_in_proportion_to_what_each_battery_holds_above_its_minimum():
    batteries = [_battery("a", soc=60.0, capacity=1.0, min_soc=10.0, efficiency=1.0), _battery("b", soc=35.0, capacity=1.0, min_soc=10.0, efficiency=1.0)]

    run = battery.project(batteries, {}, [300.0], [0], HOUR)

    assert run.devices["a"].discharge_wh[0] == pytest.approx(200.0)
    assert run.devices["b"].discharge_wh[0] == pytest.approx(100.0)


def test_the_error_spread_is_learned_per_sky_class_once_there_are_enough_days():
    days = [(sun.SKY_CLEAR, 10.0, 10.5)] * 12 + [(sun.SKY_OVERCAST, 2.0, 1.0)] * 3

    errors = scenarios.ErrorModel.from_history(days, load_spread=0.2)

    assert errors.pv[sun.SKY_CLEAR] == pytest.approx(0.05)
    assert errors.pv[sun.SKY_OVERCAST] == scenarios.DEFAULT_PV_SPREAD[sun.SKY_OVERCAST]
    assert errors.load == 0.2


def test_the_morning_forecasts_learn_their_own_spread_and_a_class_with_too_few_mornings_takes_the_evening_s():
    evening = [(sun.SKY_MIXED, 10.0, 14.0)] * 12 + [(sun.SKY_OVERCAST, 2.0, 2.5)] * 12
    morning = [(sun.SKY_MIXED, 10.0, 10.5)] * 12 + [(sun.SKY_OVERCAST, 2.0, 1.0)] * 3

    errors = scenarios.ErrorModel.from_history(evening, intraday=morning)

    assert errors.pv_spread(sun.SKY_MIXED) == pytest.approx(0.4)
    assert errors.pv_spread(sun.SKY_MIXED, intraday=True) == pytest.approx(0.05)
    assert errors.pv_spread(sun.SKY_OVERCAST, intraday=True) == pytest.approx(0.25)
    assert errors.pv_spread(sun.SKY_CLEAR, intraday=True) == scenarios.DEFAULT_PV_SPREAD[sun.SKY_CLEAR]
    assert (errors.learned_days, errors.learned_intraday_days) == (24, 15)


def test_a_day_forecast_that_morning_draws_its_pv_error_from_the_morning_spread():
    errors = scenarios.ErrorModel(pv={sky: 0.4 for sky in scenarios.DEFAULT_PV_SPREAD}, pv_intraday={sun.SKY_CLEAR: 0.03})
    today, tomorrow = date(2026, 6, 15), date(2026, 6, 16)

    ensemble = scenarios.run(
        [], {}, [0.0, 0.0], [0, HOUR], HOUR, [today, tomorrow], {today: sun.SKY_CLEAR, tomorrow: sun.SKY_CLEAR}, set(), errors,
        seed=1, intraday_days={today},
    )

    def spread(day):
        return math.sqrt(sum((factors[day] - 1.0) ** 2 for factors in ensemble.pv_factors) / len(ensemble.pv_factors))

    assert spread(today) < 0.06
    assert spread(tomorrow) > 0.3


def test_the_quantile_interpolates_and_ignores_missing_values():
    assert scenarios.quantile([1, None, 3, 2], 0.5) == 2
    assert scenarios.quantile([0, 10], 0.1) == pytest.approx(1.0)
    assert scenarios.quantile([None], 0.5) is None


# -- the assembled forecast ---------------------------------------------------


def _clear_weather(start, end, sky=1.0):
    quarter = []
    for t in range(start, end, STEP):
        position = sun.solar_position(t + STEP / 2, LAT, LON)
        quarter.append(Sample(start=t, seconds=STEP, ghi=sun.clear_sky_ghi(position.elevation) * sky))
    hourly = [Sample(start=t, seconds=HOUR, temperature=15.0, cloud_cover=10.0) for t in range(start - start % HOUR, end, HOUR)]
    return quarter, hourly


def _inputs(now, *, sky=1.0, soc=40.0, load=400.0, runs=40):
    pv = pv_model.PvModel(latitude=LAT, longitude=LON, kwp={"a": 2.0})
    profile = {(day_type, slot): load for day_type in load_model.DAY_TYPES for slot in range(48)}
    load_fit = load_model.LoadModel(zone=BERLIN, profile=profile, fallback_w=load)
    quarter, hourly = _clear_weather(now - now % HOUR, now + 8 * 86400, sky)
    return assemble.Inputs(
        now=now,
        zone=BERLIN,
        latitude=LAT,
        longitude=LON,
        pv_model=pv,
        load_model=load_fit,
        quarter_weather=[sample for sample in quarter if sample.start < now + 2 * 86400],
        hourly_weather=hourly,
        batteries=[_battery("a", soc=soc, capacity=2.0, min_soc=10.0, charge_limit_w=1000.0)],
        settings=normalize_forecast_config({}),
        runs=runs,
    )


def test_a_sunny_june_day_fills_the_battery_before_noon_and_counts_as_excellent():
    now = _utc(2026, 6, 15, 4, 0)

    snapshot = assemble.build(_inputs(now))
    today = snapshot["days"][0]

    assert snapshot["schema_version"] == assemble.SCHEMA_VERSION
    assert today["date"] == "2026-06-15"
    assert today["battery_full_probability"] >= 0.9
    assert now < today["battery_full_at"]["p50"] < _utc(2026, 6, 15, 10, 0)
    assert today["level"] == assemble.LEVEL_EXCELLENT
    assert today["export_window"] is not None
    assert today["export_window"]["start"] >= today["battery_full_at"]["p10"]
    assert today["pv_kwh"]["p10"] <= today["pv_kwh"]["p50"] <= today["pv_kwh"]["p90"]
    assert today["quality_percent"] == 100
    assert today["sky"] == sun.SKY_CLEAR


def test_the_morning_forecast_starts_half_an_hour_before_sunrise_by_the_season_and_at_six_without_one():
    def local(day, zone, latitude, longitude):
        return datetime.fromtimestamp(scenarios.morning_forecast_at(day, zone, latitude, longitude), tz=zone)

    assert local(date(2026, 6, 15), BERLIN, LAT, LON).strftime("%Y-%m-%d %H:%M") == "2026-06-15 04:12"
    assert local(date(2026, 12, 15), BERLIN, LAT, LON).strftime("%Y-%m-%d %H:%M") == "2026-12-15 07:40"
    assert local(date(2026, 6, 15), ZoneInfo("Europe/Helsinki"), 66.5, 25.7).strftime("%H:%M") == "06:00"
    assert local(date(2026, 12, 20), ZoneInfo("Europe/Oslo"), 69.6, 18.9).strftime("%H:%M") == "06:00"
    auckland = local(date(2026, 1, 15), ZoneInfo("Pacific/Auckland"), -36.85, 174.76)
    assert auckland.date() == date(2026, 1, 15) and 5 <= auckland.hour < 6


def test_from_half_an_hour_before_sunrise_today_takes_the_morning_spread_and_tomorrow_the_evening_s():
    errors = scenarios.ErrorModel(
        pv={sky: 0.4 for sky in scenarios.DEFAULT_PV_SPREAD}, pv_intraday={sky: 0.03 for sky in scenarios.DEFAULT_PV_SPREAD}
    )

    def widths(now):
        days = assemble.build(replace(_inputs(now, runs=100), errors=errors))["days"]
        return [(day["pv_kwh"]["p90"] - day["pv_kwh"]["p10"]) / day["pv_kwh"]["p50"] for day in days[:2]]

    morning = scenarios.morning_forecast_at(date(2026, 6, 15), BERLIN, LAT, LON)
    at_morning, before = widths(morning), widths(morning - 300)

    assert at_morning[0] < 0.15
    assert at_morning[1] > 0.5
    assert before[0] > 0.5


def test_a_dark_december_day_leaves_the_battery_empty_and_counts_as_poor():
    now = _utc(2026, 12, 15, 6, 0)

    snapshot = assemble.build(_inputs(now, sky=0.15, soc=20.0, load=500.0))
    today = snapshot["days"][0]

    assert today["battery_full_probability"] < 0.2
    assert today["battery_full_at"] is None
    assert today["level"] == assemble.LEVEL_POOR
    assert today["import_kwh"]["p50"] > 5.0
    assert today["sky"] == sun.SKY_OVERCAST


def test_today_counts_the_grid_energy_measured_so_far_and_leaves_grid_charging_out_of_self_sufficiency():
    now = _utc(2026, 12, 15, 17, 0)
    measured = {"pv_kwh": 1.0, "load_kwh": 21.0, "import_kwh": 20.0, "house_import_kwh": 17.0, "export_kwh": 0.5}
    rest = assemble.build(_inputs(now, sky=0.15, soc=10.0, load=1000.0, runs=10))["days"][0]
    inputs = _inputs(now, sky=0.15, soc=10.0, load=1000.0, runs=10)
    inputs.today_actual = measured

    today = assemble.build(inputs)["days"][0]

    assert today["import_kwh"]["p50"] == pytest.approx(rest["import_kwh"]["p50"] + 20.0, abs=0.02)
    assert today["surplus_kwh"]["p50"] == pytest.approx(rest["surplus_kwh"]["p50"] + 0.5, abs=0.02)
    assert (today["import_kwh_so_far"], today["surplus_kwh_so_far"]) == (20.0, 0.5)
    assert today["self_sufficiency_percent"] == round((1 - (today["import_kwh"]["p50"] - 3.0) / today["load_kwh"]["p50"]) * 100)
    assert today["self_sufficiency_percent"] < 20
    assert assemble.build(inputs)["days"][1]["import_kwh_so_far"] is None


def test_the_forecast_spans_seven_local_days_and_only_the_first_two_are_fine():
    now = _utc(2026, 6, 15, 4, 0)

    snapshot = assemble.build(_inputs(now, runs=10))

    assert [day["date"] for day in snapshot["days"]] == [date(2026, 6, 15 + offset).isoformat() for offset in range(7)]
    assert [day["coarse"] for day in snapshot["days"]] == [False, False, True, True, True, True, True]
    assert len(snapshot["curve"]["times"]) == 48 * 4
    assert snapshot["curve"]["times"][0] == now - now % STEP


def test_the_same_inputs_give_the_same_forecast():
    now = _utc(2026, 6, 15, 4, 0)

    assert assemble.build(_inputs(now, runs=20)) == assemble.build(_inputs(now, runs=20))


def test_the_surplus_window_covers_the_hours_the_pv_beats_the_load_by_the_threshold():
    now = _utc(2026, 6, 15, 2, 0)

    today = assemble.build(_inputs(now, runs=10))["days"][0]
    window = today["surplus_window"]

    assert window is not None
    middle = (window["start"] + window["end"]) / 2
    noon = sun.sun_times(_utc(2026, 6, 15, 0, 0), LAT, LON).noon
    assert abs(middle - noon) < 2 * HOUR


def test_each_device_gets_its_own_day_values():
    now = _utc(2026, 6, 15, 4, 0)

    snapshot = assemble.build(_inputs(now, runs=10))

    device_day = snapshot["devices"]["a"][0]
    assert device_day["pv_kwh"] > 0
    assert device_day["battery_full_probability"] >= 0.9
    assert snapshot["curve"]["devices"]["a"]["soc"][0] is not None


def test_the_levels_follow_the_settings():
    settings = normalize_forecast_config({"level_full_probability": 0.8, "level_unlikely_probability": 0.3, "level_surplus_kwh": 5})

    assert assemble._level(0.25, [], settings) == assemble.LEVEL_POOR
    assert assemble._level(0.5, [], settings) == assemble.LEVEL_FAIR
    assert assemble._level(0.85, [4.0, 4.9, 9.0], settings) == assemble.LEVEL_GOOD
    assert assemble._level(0.85, [5.0, 5.0, 1.0], settings) == assemble.LEVEL_EXCELLENT
    assert assemble._level(None, [], FORECAST_DEFAULTS) is None


def test_a_full_chance_below_half_counts_as_excellent_when_the_settings_say_so():
    """The surplus of the runs that got full counts whatever the threshold; no fixed half in between."""

    settings = normalize_forecast_config({"level_full_probability": 0.3, "level_unlikely_probability": 0.1, "level_surplus_kwh": 2})

    assert assemble._level(0.4, [3.0, 3.0], settings) == assemble.LEVEL_EXCELLENT


def test_the_curve_marks_each_daylight_step_by_the_share_of_devices_whose_own_learned_bin_made_it():
    now = _utc(2026, 6, 15, 4, 0)
    inputs = _inputs(now, runs=10)

    unlearned = assemble.build(inputs)["curve"]
    inputs.pv_model.bins[("a", pv_model.TOTAL)] = {
        (az, el, sky): pv_model.BinStat(k=1.5, n=pv_model.MIN_SAMPLES, spread=0.0)
        for az in range(0, 360, sun.AZIMUTH_BIN_DEG)
        for el in range(0, 90, sun.ELEVATION_BIN_DEG)
        for sky in sun.SKY_CLASSES
    }
    learned = assemble.build(inputs)["curve"]

    marks = list(zip(unlearned["times"], unlearned["pv_learned"], learned["pv_learned"]))
    daylight = [(before, after) for at, before, after in marks if sun.solar_position(at + assemble.STEP_SECONDS / 2, LAT, LON).elevation >= pv_model.MIN_ELEVATION_DEG]
    night = [(before, after) for at, before, after in marks if sun.solar_position(at + assemble.STEP_SECONDS / 2, LAT, LON).elevation < 0]
    assert len(unlearned["pv_learned"]) == len(unlearned["times"])
    assert daylight and all(pair == (0.0, 1.0) for pair in daylight)
    assert night and all(pair == (None, None) for pair in night)
    dark = assemble.build(_inputs(now, sky=0.0, runs=10))["curve"]["pv_learned"]
    assert all(mark is None for mark in dark)


def test_a_fully_learned_day_s_curve_scores_a_learned_share_of_one_although_its_dawn_makes_pv_unmarked():
    now = _utc(2026, 6, 15, 0, 30)
    inputs = _inputs(now, runs=10)
    inputs.pv_model.bins[("a", pv_model.TOTAL)] = {
        (az, el, sky): pv_model.BinStat(k=1.5, n=pv_model.MIN_SAMPLES, spread=0.0)
        for az in range(0, 360, sun.AZIMUTH_BIN_DEG)
        for el in range(0, 90, sun.ELEVATION_BIN_DEG)
        for sky in sun.SKY_CLASSES
    }
    curve = assemble.build(inputs)["curve"]
    day = {
        at: {"pv_w": curve["pv_w"]["p50"][index], "pv_learned": curve["pv_learned"][index]}
        for index, at in enumerate(curve["times"])
        if now - now % 86400 <= at < now - now % 86400 + 86400
    }

    assert any(values["pv_w"] and values["pv_learned"] is None for values in day.values())
    assert worker.learned_share(day, LAT, LON) == 1.0


def test_the_forecast_takes_each_hours_air_temperature_through_the_learned_band():
    now = _utc(2026, 6, 15, 4, 0)
    plain = assemble.build(_inputs(now, runs=10))["curve"]["pv_w"]["p50"]
    inputs = _inputs(now, runs=10)
    inputs.pv_model.temperature[("a", pv_model.TOTAL)] = {15: pv_model.BandStat(factor=0.5, n=pv_model.TEMPERATURE_MIN_SAMPLES)}

    halved = assemble.build(inputs)["curve"]["pv_w"]["p50"]

    pairs = [(before, after) for before, after in zip(plain, halved) if before and before > 50]
    assert pairs and all(after == pytest.approx(before * 0.5, rel=0.02) for before, after in pairs)


def test_the_curves_split_each_quarter_hour_into_where_the_energy_goes():
    now = _utc(2026, 6, 15, 4, 0)

    curve = assemble.build(_inputs(now, runs=10))["curve"]
    flows = curve["flows_w"]

    assert set(flows) == set(assemble.FLOW_KEYS)
    for index in range(len(curve["times"])):
        pv = sum(device["pv_w"][index] or 0 for device in curve["devices"].values() if device["pv_w"])
        used = flows["home_from_pv"][index] + flows["battery_charge"][index] + flows["surplus"][index]
        assert used == pytest.approx(pv, abs=2.0)
        if flows["import"][index] > 0:
            assert flows["battery_charge"][index] == 0


def test_a_battery_full_today_can_be_full_again_tomorrow():
    """The first full of the whole horizon is today's; tomorrow is asked again, day by day."""

    now = _utc(2026, 6, 15, 4, 0)

    days = assemble.build(_inputs(now, runs=20))["days"]

    assert days[0]["battery_full_probability"] >= 0.9
    assert days[1]["battery_full_probability"] >= 0.9
    assert days[1]["start"] < days[1]["battery_full_at"]["p50"] < days[1]["end"]


def test_each_day_reports_its_own_evening_minimum_and_not_tonights_for_tomorrow():
    """The night after a day belongs to that day; tomorrow answers tomorrow night, not tonight."""

    now = _utc(2026, 6, 15, 4, 0)
    inputs = _inputs(now, soc=40.0, load=400.0, runs=10)

    days = assemble.build(inputs)["days"]

    today, tomorrow = days[0]["min_soc_reached_at"], days[1]["min_soc_reached_at"]
    assert today is not None and tomorrow is not None
    assert days[1]["start"] < today["p50"] < days[1]["start"] + 6 * HOUR
    assert days[2]["start"] < tomorrow["p50"] < days[2]["start"] + 6 * HOUR


def test_a_battery_already_at_its_minimum_all_day_reports_no_new_minimum():
    now = _utc(2026, 12, 15, 6, 0)

    today = assemble.build(_inputs(now, sky=0.05, soc=10.0, load=600.0, runs=10))["days"][0]

    assert today["min_soc_reached_at"] is None


def test_a_battery_already_at_its_minimum_after_sunrise_has_not_just_reached_it():
    """The day's first step is no transition: the battery stood at its minimum before it."""

    now = _utc(2026, 12, 15, 12, 0)

    today = assemble.build(_inputs(now, sky=0.05, soc=10.0, load=600.0, runs=10))["days"][0]

    assert today["min_soc_reached_at"] is None


def test_a_battery_just_above_its_minimum_reaches_it_in_the_first_step():
    now = _utc(2026, 12, 15, 12, 0)

    today = assemble.build(_inputs(now, sky=0.05, soc=10.6, load=600.0, runs=10))["days"][0]

    assert today["min_soc_reached_at"]["p50"] == now + STEP


def test_a_deficit_a_capped_battery_cannot_cover_goes_to_the_battery_with_room_before_the_grid():
    batteries = [
        _battery("a", soc=90.0, capacity=2.0, min_soc=10.0, discharge_limit_w=100.0, efficiency=1.0),
        _battery("b", soc=30.0, capacity=2.0, min_soc=10.0, discharge_limit_w=800.0, efficiency=1.0),
    ]

    run = battery.project(batteries, {}, [500.0], [0], HOUR)

    assert run.devices["a"].discharge_wh[0] == pytest.approx(100.0)
    assert run.devices["b"].discharge_wh[0] == pytest.approx(400.0)
    assert run.import_wh[0] == pytest.approx(0.0)


def test_the_snapshot_names_the_weather_models_its_steps_came_from_in_time_order():
    now = _utc(2026, 6, 15, 4, 0)
    inputs = _inputs(now)
    reach = now + 86400
    quarter = [replace(sample, model="meteofrance_arome_france" if sample.start < reach else "best_match") for sample in inputs.quarter_weather]
    hourly = [replace(sample, ghi=400.0, model="best_match") for sample in inputs.hourly_weather]

    snapshot = assemble.build(replace(inputs, quarter_weather=quarter, hourly_weather=hourly))
    runs = snapshot["status"]["weather_models"]

    assert [(run["model"], run["name"], run["km"]) for run in runs] == [
        ("meteofrance_arome_france", "Météo-France AROME", 2.5),
        ("best_match", "Open-Meteo best match", None),
    ]
    assert runs[0]["start"] == now
    assert runs[0]["end"] == runs[1]["start"] == reach
    assert runs[1]["end"] == snapshot["days"][-1]["end"]


def test_quarter_hours_only_best_match_gave_are_rough_like_the_days_after():
    """Without a regional model for the place, today and tomorrow are no finer than the week."""

    now = _utc(2026, 6, 15, 4, 0)
    inputs = _inputs(now)
    quarter = [replace(sample, model="best_match") for sample in inputs.quarter_weather]

    snapshot = assemble.build(replace(inputs, quarter_weather=quarter))

    assert [day["coarse"] for day in snapshot["days"][:3]] == [True, True, True]


def test_a_model_s_steps_on_both_sides_of_a_gap_are_two_runs():
    steps = [{"model": "dwd_icon_d2"}, {"model": "dwd_icon_d2"}, {"model": ""}, {"model": "dwd_icon_d2"}]
    starts = [0, 900, 1800, 2700]

    runs = assemble._weather_models(starts, steps)

    assert [(run["start"], run["end"]) for run in runs] == [(0, 1800), (2700, 3600)]
    assert [(run["start"], run["end"]) for run in assemble._weather_models([0, 900, 2700], steps[:2] + steps[3:])] == [(0, 1800), (2700, 3600)]

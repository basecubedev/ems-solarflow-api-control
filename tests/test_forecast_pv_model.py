# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The PV model learns orientation and shading from half-hours, never from a stated angle.

Synthetic installations stand in for real ones: an east-facing device that
makes more per W/m² in the morning than in the afternoon, a west-facing one
the other way round. What the model must get right is what the history
shows, and nothing a half-hour could not show: a full battery that was not
allowed to export, a battery at its charge limit, a snowed-in day.
"""

import calendar
import math

import pytest

from ems.forecast import pv_model, sun
from ems.forecast.pv_model import DeviceSlot

pytestmark = pytest.mark.unit

LAT, LON = 51.0, 10.0
START = calendar.timegm((2026, 4, 1, 0, 0, 0))
DAY = 86400
SLOT = 1800


def _ghi(start, sky=1.0):
    position = sun.solar_position(start + SLOT / 2, LAT, LON)
    return sun.clear_sky_ghi(position.elevation) * sky


def _facing(start):
    return sun.solar_position(start + SLOT / 2, LAT, LON).azimuth


def east(start):
    return 1.4 if _facing(start) < 150 else (0.4 if _facing(start) > 210 else 1.0)


def west(start):
    return 0.4 if _facing(start) < 150 else (1.4 if _facing(start) > 210 else 1.0)


def _history(days, shape, *, first_day=0, sky=1.0, kwp_factor=0.8, extra=None, device="east"):
    slots, irradiance = [], {}
    for day in range(first_day, first_day + days):
        for index in range(48):
            start = START + day * DAY + index * SLOT
            ghi = _ghi(start, sky)
            if ghi < 1:
                continue
            irradiance[start] = ghi
            watts = kwp_factor * shape(start) * ghi
            fields = {"soc": 50.0, "max_soc": 100.0, "available": 1.0, "pack_out": watts * 0.5}
            if extra:
                fields.update(extra(start, watts) or {})
            slots.append(DeviceSlot(start=start, device=device, solar={pv_model.TOTAL: fields.pop("watts", watts)}, **fields))
    return slots, irradiance


def _fit(slots, irradiance, now=None, **kwargs):
    return pv_model.fit(slots, irradiance, latitude=LAT, longitude=LON, now=now or START + 40 * DAY, **kwargs)


def test_an_east_facing_device_makes_more_per_irradiance_in_the_morning():
    model = _fit(*_history(30, east))

    morning = model.lookup("east", pv_model.TOTAL, 110.0, 35.0, sun.SKY_CLEAR)
    afternoon = model.lookup("east", pv_model.TOTAL, 250.0, 35.0, sun.SKY_CLEAR)

    assert morning[1] in (pv_model.SOURCE_BIN, pv_model.SOURCE_NEIGHBOURS)
    assert morning[0] == pytest.approx(0.8 * 1.4, rel=0.02)
    assert afternoon[0] == pytest.approx(0.8 * 0.4, rel=0.02)


def test_a_west_facing_device_learns_the_mirror_image():
    model = _fit(*_history(30, west, device="west"))

    assert model.lookup("west", pv_model.TOTAL, 110.0, 35.0, sun.SKY_CLEAR)[0] < model.lookup("west", pv_model.TOTAL, 250.0, 35.0, sun.SKY_CLEAR)[0]


def test_the_forecast_of_a_learned_half_hour_is_what_the_device_delivered():
    slots, irradiance = _history(30, east)
    model = _fit(slots, irradiance)
    start = START + 31 * DAY + 16 * SLOT

    watts, source = model.power("east", pv_model.TOTAL, start, SLOT, _ghi(start))

    assert source in (pv_model.SOURCE_BIN, pv_model.SOURCE_NEIGHBOURS)
    assert watts == pytest.approx(0.8 * east(start) * _ghi(start), rel=0.05)


def test_a_full_battery_that_could_not_export_is_not_learned_as_shade():
    def full_afternoons(start, watts):
        if _facing(start) > 200:
            return {"soc": 100.0, "watts": watts * 0.1, "grid_reverse": 2.0}
        return None

    model = _fit(*_history(30, east, extra=full_afternoons))

    assert model.lookup("east", pv_model.TOTAL, 250.0, 35.0, sun.SKY_CLEAR)[0] is None or model.lookup("east", pv_model.TOTAL, 250.0, 35.0, sun.SKY_CLEAR)[1] in (pv_model.SOURCE_SKY, pv_model.SOURCE_KWP)


def test_a_full_battery_that_exported_its_pv_is_learned():
    def exporting(start, watts):
        return {"soc": 100.0, "grid_reverse": 1.0}

    model = _fit(*_history(30, east, extra=exporting))

    assert model.lookup("east", pv_model.TOTAL, 110.0, 35.0, sun.SKY_CLEAR)[0] == pytest.approx(1.12, rel=0.02)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"available": 0.0}, "unavailable"),
        ({"soc": 99.5, "max_soc": 100.0}, "battery_full"),
        ({"soc": 89.5, "max_soc": 90.0}, "battery_full"),
        ({"soc_limit": 1.0, "soc": 60.0}, "battery_full"),
        ({"soc": 100.0, "surplus_export": 1.0}, None),
        ({"soc": 50.0, "pack_out": 990.0}, "charge_limit"),
        ({"soc": 50.0, "pack_out": 500.0}, None),
    ],
)
def test_a_half_hour_is_learnable_only_when_it_shows_what_the_pv_could_give(fields, reason):
    slot = DeviceSlot(start=0, device="d", solar={pv_model.TOTAL: 300.0}, **fields)

    assert pv_model.learnable(slot, charge_ceiling=1000.0) == reason


def test_a_snowed_in_sunny_day_is_left_out_and_reported():
    snow_day = 20

    def snowed(start, watts):
        if (start - START) // DAY == snow_day:
            return {"watts": watts * 0.02}
        return None

    model = _fit(*_history(30, east, extra=snowed))

    day = START + snow_day * DAY
    assert day in model.excluded_days["east"]
    assert model.excluded_days["east"][day] < 0.1
    assert model.lookup("east", pv_model.TOTAL, 110.0, 35.0, sun.SKY_CLEAR)[0] == pytest.approx(1.12, rel=0.02)


def test_newer_half_hours_outweigh_older_ones():
    old, irradiance = _history(20, east, first_day=0)
    dirty, more = _history(20, east, first_day=365, kwp_factor=0.4)
    irradiance.update(more)

    model = _fit(old + dirty, irradiance, now=START + 386 * DAY)

    assert model.lookup("east", pv_model.TOTAL, 110.0, 35.0, sun.SKY_CLEAR)[0] == pytest.approx(0.4 * 1.4, rel=0.03)


def test_without_history_a_device_falls_back_to_its_peak_power():
    model = _fit([], {}, kwp={"new": 0.8})

    k, source = model.lookup("new", pv_model.TOTAL, 180.0, 30.0, sun.SKY_CLEAR)

    assert source == pv_model.SOURCE_KWP
    assert k == pytest.approx(0.8 * pv_model.FALLBACK_PERFORMANCE_RATIO)
    assert model.lookup("unknown", pv_model.TOTAL, 180.0, 30.0, sun.SKY_CLEAR) == (None, None)


def test_a_sun_position_never_seen_falls_back_to_the_sky_class():
    model = _fit(*_history(10, east))

    k, source = model.lookup("east", pv_model.TOTAL, 0.0, 75.0, sun.SKY_CLEAR)

    assert source == pv_model.SOURCE_SKY
    assert k > 0


def test_the_forecast_never_exceeds_the_most_an_input_ever_delivered():
    slots, irradiance = _history(30, east)
    model = _fit(slots, irradiance)
    peak = model.max_power[("east", pv_model.TOTAL)]
    start = START + 31 * DAY + 16 * SLOT

    watts, _source = model.power("east", pv_model.TOTAL, start, SLOT, 5000.0)

    assert watts == pytest.approx(peak)


def test_the_sun_down_makes_nothing():
    model = _fit(*_history(10, east))
    night = START + 31 * DAY

    assert model.power("east", pv_model.TOTAL, night, SLOT, 0.0) == (0.0, None)


def test_each_pv_input_is_learned_on_its_own():
    slots, irradiance = _history(20, east)
    split = [
        DeviceSlot(
            start=slot.start,
            device=slot.device,
            solar={pv_model.TOTAL: slot.solar[pv_model.TOTAL], "solar1": slot.solar[pv_model.TOTAL] * 0.75, "solar2": slot.solar[pv_model.TOTAL] * 0.25},
            soc=slot.soc,
            max_soc=slot.max_soc,
            available=slot.available,
        )
        for slot in slots
    ]

    model = _fit(split, irradiance)

    assert model.inputs["east"] == ["solar1", "solar2", "total"]
    first = model.lookup("east", "solar1", 110.0, 35.0, sun.SKY_CLEAR)[0]
    second = model.lookup("east", "solar2", 110.0, 35.0, sun.SKY_CLEAR)[0]
    assert first == pytest.approx(3 * second, rel=0.02)


def test_coverage_counts_only_positions_the_input_s_own_bin_answers_not_its_neighbours():
    model = pv_model.PvModel(latitude=LAT, longitude=LON)
    model.bins[("east", pv_model.TOTAL)] = {(180, 40, sun.SKY_CLEAR): pv_model.BinStat(k=0.8, n=3, spread=0.0)}

    assert model.lookup("east", pv_model.TOTAL, 192.0, 42.0, sun.SKY_CLEAR)[1] == pv_model.SOURCE_NEIGHBOURS
    assert model.coverage("east", pv_model.TOTAL, [(185.0, 42.0, sun.SKY_CLEAR), (192.0, 42.0, sun.SKY_CLEAR)]) == 0.5


def test_the_model_keeps_each_month_s_share_of_daylight_half_hours_it_could_learn_under_each_sky():
    june = calendar.timegm((2026, 6, 15, 0, 0, 0))
    noon = june + 11 * 3600
    clear = _ghi(noon)
    irradiance = {
        noon: clear,
        noon + SLOT: clear * 0.5,
        noon + 2 * SLOT: clear * 0.1,
        noon + 3 * SLOT: 10.0,
        june: 0.0,
    }

    shares = pv_model.sky_shares(irradiance, LAT, LON)

    assert set(shares) == {6}
    assert shares[6] == {sun.SKY_CLEAR: 0.25, sun.SKY_MIXED: 0.25, sun.SKY_OVERCAST: 0.25}
    assert _fit(*_history(3, east)).sky_shares[4][sun.SKY_CLEAR] > 0.9


def _warm_history(days=60, heat=lambda celsius: 1.0 if celsius < 25 else 1.0 - 0.012 * (celsius - 25)):
    slots, irradiance, temperatures = [], {}, {}
    for day in range(days):
        for index in range(48):
            start = START + day * DAY + index * SLOT
            ghi = _ghi(start)
            if ghi < 25:
                continue
            celsius = 12 + 10 * math.sin((index - 12) / 48 * 2 * math.pi) + (12 if day % 7 == 3 else 0) + day % 5
            irradiance[start] = ghi
            temperatures[start] = celsius
            watts = 0.9 * ghi * heat(celsius)
            slots.append(DeviceSlot(start=start, device="east", solar={pv_model.TOTAL: watts}, soc=50.0, max_soc=100.0, available=1.0, pack_out=watts * 0.5))
    return slots, irradiance, temperatures


def test_the_model_learns_what_heat_takes_from_the_plant_in_five_degree_bands():
    slots, irradiance, temperatures = _warm_history()

    model = _fit(slots, irradiance, now=START + 61 * DAY, temperatures=temperatures)
    bands = model.temperature[("east", pv_model.TOTAL)]

    assert all(bands[band].factor == pytest.approx(1.0, abs=0.01) for band in (10, 15, 20))
    assert bands[30].factor == pytest.approx(0.91, abs=0.03)
    assert bands[35].factor == pytest.approx(0.85, abs=0.03)
    assert all(stat.n >= pv_model.TEMPERATURE_MIN_SAMPLES for stat in bands.values())


def test_a_hot_half_hour_is_forecast_lower_and_an_unknown_temperature_as_an_ordinary_one():
    slots, irradiance, temperatures = _warm_history()
    model = _fit(slots, irradiance, now=START + 61 * DAY, temperatures=temperatures)
    noon = START + 61 * DAY + 11 * 3600
    ghi = _ghi(noon) * 0.8

    ordinary, _ = model.power("east", pv_model.TOTAL, noon, SLOT, ghi, 18.0)
    hot, _ = model.power("east", pv_model.TOTAL, noon, SLOT, ghi, 33.0)
    unknown, _ = model.power("east", pv_model.TOTAL, noon, SLOT, ghi)

    assert hot == pytest.approx(ordinary * model.temperature_factor("east", pv_model.TOTAL, 33.0) / model.temperature_factor("east", pv_model.TOTAL, 18.0), rel=1e-6)
    assert hot < ordinary
    assert unknown == pytest.approx(ordinary, rel=0.02)


def test_without_temperatures_the_model_learns_no_bands_and_forecasts_as_before():
    slots, irradiance, _temperatures = _warm_history(days=20)

    model = _fit(slots, irradiance, now=START + 21 * DAY)

    assert model.temperature == {}
    assert model.temperature_factor("east", pv_model.TOTAL, 35.0) == 1.0


def test_a_band_with_too_few_half_hours_does_not_count_and_the_outermost_bands_take_all_beyond():
    model = pv_model.PvModel(latitude=LAT, longitude=LON)
    model.temperature[("east", pv_model.TOTAL)] = {30: pv_model.BandStat(factor=0.8, n=pv_model.TEMPERATURE_MIN_SAMPLES - 1), 40: pv_model.BandStat(factor=0.7, n=40)}

    assert model.temperature_factor("east", pv_model.TOTAL, 31.0) == 1.0
    assert model.temperature_factor("east", pv_model.TOTAL, 47.0) == 0.7
    assert pv_model.temperature_band(-23.0) == pv_model.TEMPERATURE_BANDS[0]
    assert pv_model.temperature_band(24.9) == 20
    assert pv_model.temperature_band(None) is None


def test_a_sun_position_seen_mostly_on_hot_days_still_learns_what_it_gives_on_an_ordinary_one():
    slots, irradiance, temperatures = [], {}, {}
    for day in range(45):
        for index in range(48):
            start = START + day * DAY + index * SLOT
            ghi = _ghi(start)
            if ghi < 25:
                continue
            celsius = (30.0 if day % 3 else 15.0) if index >= 26 else 15.0
            irradiance[start] = ghi
            temperatures[start] = celsius
            watts = 0.9 * ghi * (0.85 if celsius >= 25 else 1.0)
            slots.append(DeviceSlot(start=start, device="east", solar={pv_model.TOTAL: watts}, soc=50.0, max_soc=100.0, available=1.0, pack_out=watts * 0.5))

    model = _fit(slots, irradiance, now=START + 46 * DAY, temperatures=temperatures)
    late = START + 46 * DAY + 30 * SLOT
    ghi = _ghi(late) * 0.9

    ordinary, _ = model.power("east", pv_model.TOTAL, late, SLOT, ghi, 15.0)
    hot, _ = model.power("east", pv_model.TOTAL, late, SLOT, ghi, 31.0)

    assert ordinary == pytest.approx(0.9 * ghi, rel=0.02)
    assert hot == pytest.approx(0.9 * 0.85 * ghi, rel=0.02)


def test_a_band_no_sun_position_shares_with_the_others_stays_unlearned():
    def rows(cell, band, ratio, count):
        return [("east", pv_model.TOTAL, cell, 30, sun.SKY_CLEAR, ratio, 1.0, 0, 100.0, 100.0, band) for _ in range(count)]

    factors = pv_model._temperature_factors(rows(100, 15, 0.9, 30) + rows(100, 30, 0.8, 14) + rows(200, 40, 0.5, 14))[("east", pv_model.TOTAL)]

    assert factors[15].factor == 1.0
    assert factors[30].factor == pytest.approx(0.8 / 0.9, abs=1e-3)
    assert 40 not in factors


def test_a_hot_sunny_day_that_gave_little_is_judged_against_what_its_temperature_lets_the_plant_give():
    slots, irradiance, temperatures = _warm_history()
    dull = START + 24 * DAY
    assert any(dull <= at < dull + DAY and celsius >= 30 for at, celsius in temperatures.items())
    kept = []
    for slot in slots:
        if dull <= slot.start < dull + DAY:
            watts = slot.solar[pv_model.TOTAL] * 0.27
            slot = DeviceSlot(start=slot.start, device=slot.device, solar={pv_model.TOTAL: watts}, soc=50.0, max_soc=100.0, available=1.0, pack_out=watts * 0.5)
        kept.append(slot)

    with_temperature = _fit(kept, irradiance, now=START + 61 * DAY, temperatures=temperatures)
    without = _fit(kept, irradiance, now=START + 61 * DAY)

    assert dull not in with_temperature.excluded_days.get("east", {})
    assert dull in without.excluded_days.get("east", {})


def test_a_band_counts_only_the_half_hours_its_factor_rests_on():
    def rows(cell, band, ratio, count):
        return [("east", pv_model.TOTAL, cell, 30, sun.SKY_CLEAR, ratio, 1.0, 0, 100.0, 100.0, band) for _ in range(count)]

    factors = pv_model._temperature_factors(rows(100, 15, 0.9, 30) + rows(100, 30, 0.8, 2) + rows(200, 30, 0.8, 40))[("east", pv_model.TOTAL)]

    assert factors[30].n == 2
    assert factors[30].n < pv_model.TEMPERATURE_MIN_SAMPLES
    assert factors[15].n == 30

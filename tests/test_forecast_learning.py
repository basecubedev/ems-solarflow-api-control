# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How far the PV model has learned the sun's year, month by month, and when it will likely be done."""

import calendar
from datetime import date

import pytest

from ems.forecast import learning, pv_model, sun

pytestmark = pytest.mark.unit

LAT, LON = 51.2, 10.4
NOW = calendar.timegm((2026, 12, 30, 12, 0, 0))
EVEN_SKIES = {month: {sky: 0.3 for sky in sun.SKY_CLASSES} for month in range(1, 13)}


def _stat(n):
    return pv_model.BinStat(k=0.8, n=n, spread=0.0)


def _all_learned(visits, n=pv_model.MIN_SAMPLES):
    return {(az, el, sky): _stat(n) for az, el in visits for sky in sun.SKY_CLASSES}


def test_the_year_holds_every_position_the_sun_reaches_at_the_model_s_lowest_elevation_or_higher():
    visits = learning.year_visits(LAT, LON, 2026)

    assert 200 < len(visits) < 240
    for (az, el), days in visits.items():
        assert az % sun.AZIMUTH_BIN_DEG == 0 and el % sun.ELEVATION_BIN_DEG == 0
        assert all(1 <= month <= 12 and half_hours >= 1 for month, _day, half_hours in days)
    assert min(el for _az, el in visits) == 0
    assert sum(half_hours for days in visits.values() for _m, _d, half_hours in days) > 365 * 14


def test_an_empty_model_has_learned_none_of_the_year_s_fields_each_under_three_skies():
    progress = learning.progress({}, LAT, LON, NOW, EVEN_SKIES)
    positions = len(learning.year_visits(LAT, LON, 2026))

    assert (progress["learned"], progress["total"]) == (0, positions * 3)
    assert progress["by_sky"] == {sky: {"learned": 0, "total": positions} for sky in sun.SKY_CLASSES}
    assert len(progress["positions"]) == positions
    assert [entry["month"] for entry in progress["months"]] == list(range(1, 13))


def test_a_field_counts_once_its_own_bin_holds_the_samples_the_model_needs():
    visits = learning.year_visits(LAT, LON, 2026)
    (az, el) = sorted(visits)[0]
    table = {(az, el, sun.SKY_CLEAR): _stat(pv_model.MIN_SAMPLES), (az, el, sun.SKY_MIXED): _stat(pv_model.MIN_SAMPLES - 1)}

    progress = learning.progress(table, LAT, LON, NOW, EVEN_SKIES)

    assert progress["learned"] == 1
    assert progress["by_sky"][sun.SKY_CLEAR]["learned"] == 1
    assert progress["by_sky"][sun.SKY_MIXED]["learned"] == 0


def test_a_field_learned_in_october_counts_for_february_because_months_share_sun_positions():
    visits = learning.year_visits(LAT, LON, 2026)
    october = {cell for cell, days in visits.items() if any(month in (10, 11) for month, _d, _n in days)}
    table = {(az, el, sky): _stat(pv_model.MIN_SAMPLES) for az, el in october for sky in sun.SKY_CLASSES}

    months = {entry["month"]: entry for entry in learning.progress(table, LAT, LON, NOW, EVEN_SKIES)["months"]}

    assert months[2]["learned"] == months[2]["total"] > 0
    assert months[6]["learned"] < months[6]["total"]


def test_a_complete_model_says_so_and_needs_no_estimate():
    visits = learning.year_visits(LAT, LON, 2026)

    progress = learning.progress(_all_learned(visits), LAT, LON, NOW, EVEN_SKIES)

    assert progress["learned"] == progress["total"]
    assert (progress["finish"], progress["rare"]) == (None, 0)


def test_the_last_missing_field_is_likely_learned_on_the_next_day_the_sun_brings_it_enough_half_hours():
    visits = learning.year_visits(LAT, LON, 2026)
    cell = max(visits, key=lambda position: max(n for _m, _d, n in visits[position]))
    table = _all_learned(visits)
    table[(cell[0], cell[1], sun.SKY_CLEAR)] = _stat(pv_model.MIN_SAMPLES - 1)
    sure = {month: {sky: 1.0 for sky in sun.SKY_CLASSES} for month in range(1, 13)}
    today = date(2026, 12, 30)
    expected = min(
        date(year, month, day)
        for year in (2026, 2027)
        for month, day, _n in visits[cell]
        if date(year, month, day) > today
    )

    progress = learning.progress(table, LAT, LON, NOW, sure)

    assert progress["finish"] == calendar.timegm(expected.timetuple())
    assert progress["rare"] == 0


def test_a_field_whose_sky_never_comes_is_counted_rare_instead_of_pushing_the_date_out_of_sight():
    visits = learning.year_visits(LAT, LON, 2026)
    cell = sorted(visits)[0]
    table = _all_learned(visits)
    del table[(cell[0], cell[1], sun.SKY_CLEAR)]
    no_clear_sky = {month: {sun.SKY_CLEAR: 0.0, sun.SKY_MIXED: 0.5, sun.SKY_OVERCAST: 0.5} for month in range(1, 13)}

    progress = learning.progress(table, LAT, LON, NOW, no_clear_sky)

    assert (progress["finish"], progress["rare"], progress["estimated"]) == (None, 1, True)


def test_without_skies_from_the_history_there_is_no_estimate():
    progress = learning.progress({}, LAT, LON, NOW, {})

    assert (progress["finish"], progress["rare"], progress["estimated"]) == (None, 0, False)


def test_a_month_missing_from_the_history_borrows_the_mean_of_the_months_it_holds():
    visits = learning.year_visits(LAT, LON, 2026)
    cell = sorted(visits)[0]
    table = _all_learned(visits)
    del table[(cell[0], cell[1], sun.SKY_CLEAR)]
    only_june = {6: {sun.SKY_CLEAR: 1.0, sun.SKY_MIXED: 0.0, sun.SKY_OVERCAST: 0.0}}

    progress = learning.progress(table, LAT, LON, NOW, only_june)

    assert progress["finish"] is not None
    assert progress["rare"] == 0


def test_the_temperature_bands_list_each_band_the_history_holds_and_count_those_with_enough_half_hours():
    table = {
        30: pv_model.BandStat(factor=0.91, n=40),
        10: pv_model.BandStat(factor=1.0, n=300),
        40: pv_model.BandStat(factor=0.8, n=pv_model.TEMPERATURE_MIN_SAMPLES - 1),
    }

    progress = learning.temperature_progress(table)

    assert [entry["band"] for entry in progress["bands"]] == [10, 30, 40]
    assert progress["bands"][1] == {"band": 30, "factor": 0.91, "n": 40, "learned": True}
    assert progress["bands"][2]["factor"] is None and progress["bands"][2]["learned"] is False
    assert (progress["learned"], progress["total"]) == (2, 3)
    assert (progress["band_deg"], progress["lowest"], progress["highest"]) == (5, -10, 40)
    assert learning.temperature_progress({})["total"] == 0

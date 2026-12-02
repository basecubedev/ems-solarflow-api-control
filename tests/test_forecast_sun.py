# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the sun stands, from time and place alone.

The reference values are the published ones of the NOAA solar calculator and
the almanac: the solstices' declination, the equation of time's extremes, the
noon elevation that follows from latitude and declination, and Berlin's
sunrise and sunset at midsummer.
"""

import calendar
import math

import pytest

from ems.forecast import sun

pytestmark = pytest.mark.unit

BERLIN = (52.52, 13.41)


def _utc(year, month, day, hour=0, minute=0):
    return calendar.timegm((year, month, day, hour, minute, 0))


@pytest.mark.parametrize(
    ("when", "declination"),
    [
        (_utc(2026, 6, 21, 12), 23.44),
        (_utc(2026, 12, 21, 12), -23.44),
        (_utc(2026, 3, 20, 15), 0.0),
    ],
)
def test_the_declination_follows_the_season(when, declination):
    assert sun.solar_position(when, *BERLIN).declination == pytest.approx(declination, abs=0.15)


@pytest.mark.parametrize(
    ("when", "minutes"),
    [
        (_utc(2026, 2, 11, 12), -14.2),
        (_utc(2026, 11, 3, 12), 16.4),
        (_utc(2026, 6, 13, 12), 0.0),
    ],
)
def test_the_equation_of_time_matches_the_almanac(when, minutes):
    assert sun.solar_position(when, *BERLIN).equation_of_time_min == pytest.approx(minutes, abs=0.6)


@pytest.mark.parametrize(("month", "day"), [(6, 21), (12, 21), (3, 20), (9, 23)])
def test_at_solar_noon_the_sun_stands_south_at_ninety_minus_latitude_plus_declination(month, day):
    times = sun.sun_times(_utc(2026, month, day), *BERLIN)
    position = sun.solar_position(times.noon, *BERLIN)

    expected = 90.0 - BERLIN[0] + position.declination

    assert position.azimuth == pytest.approx(180.0, abs=0.5)
    assert position.elevation == pytest.approx(expected, abs=0.1)


def test_morning_and_afternoon_mirror_each_other_around_noon():
    noon = sun.sun_times(_utc(2026, 5, 1), *BERLIN).noon

    morning = sun.solar_position(noon - 3 * 3600, *BERLIN)
    afternoon = sun.solar_position(noon + 3 * 3600, *BERLIN)

    assert morning.elevation == pytest.approx(afternoon.elevation, abs=0.15)
    assert morning.azimuth + afternoon.azimuth == pytest.approx(360.0, abs=0.1)
    assert 90.0 < morning.azimuth < 180.0 < afternoon.azimuth < 270.0


def test_berlin_sunrise_and_sunset_at_midsummer():
    times = sun.sun_times(_utc(2026, 6, 21), *BERLIN)

    assert times.sunrise == pytest.approx(_utc(2026, 6, 21, 2, 43), abs=180)
    assert times.sunset == pytest.approx(_utc(2026, 6, 21, 19, 33), abs=180)


def test_polar_night_has_neither_sunrise_nor_sunset():
    times = sun.sun_times(_utc(2026, 12, 21), 78.2, 15.6)

    assert times.sunrise is None and times.sunset is None
    assert sun.solar_position(times.noon, 78.2, 15.6).elevation < 0


def test_the_southern_hemisphere_sees_the_noon_sun_in_the_north():
    times = sun.sun_times(_utc(2026, 6, 21), -33.9, 18.4)
    position = sun.solar_position(times.noon, -33.9, 18.4)

    assert position.azimuth < 1.0 or position.azimuth > 359.0
    assert position.elevation == pytest.approx(90.0 - 33.9 - 23.44, abs=0.3)


def test_a_cloudless_sky_brings_nothing_at_night_and_about_a_kilowatt_at_a_high_sun():
    assert sun.clear_sky_ghi(-5.0) == 0.0
    assert sun.clear_sky_ghi(0.0) == 0.0
    assert sun.clear_sky_ghi(60.0) == pytest.approx(1098.0 * math.sin(math.radians(60.0)) * math.exp(-0.057 / math.sin(math.radians(60.0))))
    assert 850.0 < sun.clear_sky_ghi(60.0) < 950.0
    assert sun.clear_sky_ghi(15.0) < sun.clear_sky_ghi(30.0) < sun.clear_sky_ghi(60.0)


@pytest.mark.parametrize(
    ("ghi", "clear", "expected"),
    [
        (800.0, 900.0, "clear"),
        (400.0, 900.0, "mixed"),
        (100.0, 900.0, "overcast"),
        (10.0, 15.0, None),
        (None, 900.0, None),
    ],
)
def test_the_sky_class_comes_from_the_clear_sky_index(ghi, clear, expected):
    assert sun.sky_class(sun.clear_sky_index(ghi, clear)) == expected


def test_the_clear_sky_index_is_capped_against_cloud_edge_spikes():
    assert sun.clear_sky_index(5000.0, 100.0) == sun.CLEAR_SKY_INDEX_CAP


@pytest.mark.parametrize(
    ("azimuth", "elevation", "bins"),
    [
        (0.0, 0.5, (0, 0)),
        (359.9, 4.99, (350, 0)),
        (181.2, 61.0, (180, 60)),
        (95.0, 90.0, (90, 85)),
    ],
)
def test_bins_take_the_lower_edge(azimuth, elevation, bins):
    assert (sun.azimuth_bin(azimuth), sun.elevation_bin(elevation)) == bins


def test_the_sun_below_the_horizon_has_no_elevation_bin():
    assert sun.elevation_bin(0.0) is None
    assert sun.elevation_bin(-3.0) is None

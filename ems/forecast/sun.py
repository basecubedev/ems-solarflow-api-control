# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the sun stands, and what a cloudless sky would bring, from time and place alone.

The NOAA solar calculator's formulas (Meeus, simplified): about 0.01 degree
for the declination and well under half a degree for elevation and azimuth
between 1950 and 2100, which is far finer than the half-hour slots and the
10/5 degree bins the forecast learns in. Offline, standard library only.

Import-side-effect-free.
"""

import math
from dataclasses import dataclass

SECONDS_PER_DAY = 86400
JULIAN_DAY_AT_EPOCH = 2440587.5
JULIAN_DAY_J2000 = 2451545.0
SUNRISE_ZENITH_DEG = 90.833

CLEAR_SKY_SCALE_W_M2 = 1098.0
CLEAR_SKY_EXTINCTION = 0.057
CLEAR_SKY_MIN_W_M2 = 20.0
CLEAR_SKY_INDEX_CAP = 1.5

SKY_CLEAR = "clear"
SKY_MIXED = "mixed"
SKY_OVERCAST = "overcast"
SKY_CLASSES = (SKY_CLEAR, SKY_MIXED, SKY_OVERCAST)
SKY_CLEAR_FROM = 0.75
SKY_MIXED_FROM = 0.35

AZIMUTH_BIN_DEG = 10
ELEVATION_BIN_DEG = 5


@dataclass(frozen=True)
class SunPosition:
    """The sun seen from one place at one instant; angles in degrees, azimuth clockwise from north."""

    elevation: float
    azimuth: float
    declination: float
    equation_of_time_min: float

    @property
    def above_horizon(self):
        return self.elevation > 0.0


@dataclass(frozen=True)
class SunTimes:
    """Sunrise, solar noon and sunset of one UTC day as epoch seconds; ``None`` in polar day or night."""

    sunrise: float | None
    noon: float
    sunset: float | None


def _julian_century(epoch_seconds):
    julian_day = epoch_seconds / SECONDS_PER_DAY + JULIAN_DAY_AT_EPOCH
    return (julian_day - JULIAN_DAY_J2000) / 36525.0


def _solar_terms(century):
    t = century
    mean_longitude = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    m = math.radians(mean_anomaly)
    center = (
        math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2 * m) * (0.019993 - 0.000101 * t)
        + math.sin(3 * m) * 0.000289
    )
    omega = math.radians(125.04 - 1934.136 * t)
    apparent_longitude = mean_longitude + center - 0.00569 - 0.00478 * math.sin(omega)
    mean_obliquity = 23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
    obliquity = math.radians(mean_obliquity + 0.00256 * math.cos(omega))
    declination = math.asin(math.sin(obliquity) * math.sin(math.radians(apparent_longitude)))
    y = math.tan(obliquity / 2.0) ** 2
    l0 = math.radians(mean_longitude)
    equation_of_time = 4.0 * math.degrees(
        y * math.sin(2 * l0)
        - 2 * eccentricity * math.sin(m)
        + 4 * eccentricity * y * math.sin(m) * math.cos(2 * l0)
        - 0.5 * y * y * math.sin(4 * l0)
        - 1.25 * eccentricity * eccentricity * math.sin(2 * m)
    )
    return declination, equation_of_time


def _refraction_deg(elevation):
    if elevation > 85.0:
        return 0.0
    tangent = math.tan(math.radians(elevation))
    if elevation > 5.0:
        arcsec = 58.1 / tangent - 0.07 / tangent**3 + 0.000086 / tangent**5
    elif elevation > -0.575:
        arcsec = 1735.0 + elevation * (-518.2 + elevation * (103.4 + elevation * (-12.79 + elevation * 0.711)))
    else:
        arcsec = -20.772 / tangent
    return arcsec / 3600.0


def solar_position(epoch_seconds, latitude, longitude):
    """The sun's position at ``epoch_seconds`` (UTC) for a place in decimal degrees (east positive)."""

    declination, equation_of_time = _solar_terms(_julian_century(epoch_seconds))
    minutes_of_day = (epoch_seconds % SECONDS_PER_DAY) / 60.0
    true_solar_minutes = (minutes_of_day + equation_of_time + 4.0 * longitude) % 1440.0
    hour_angle = true_solar_minutes / 4.0 - 180.0
    phi = math.radians(latitude)
    ha = math.radians(hour_angle)
    cos_zenith = math.sin(phi) * math.sin(declination) + math.cos(phi) * math.cos(declination) * math.cos(ha)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    zenith = math.acos(cos_zenith)
    elevation = 90.0 - math.degrees(zenith)
    denominator = math.cos(phi) * math.sin(zenith)
    if abs(denominator) < 1e-9:
        azimuth = 180.0 if latitude > math.degrees(declination) else 0.0
    else:
        ratio = (math.sin(phi) * cos_zenith - math.sin(declination)) / denominator
        angle = math.degrees(math.acos(max(-1.0, min(1.0, ratio))))
        azimuth = (angle + 180.0) % 360.0 if hour_angle > 0 else (540.0 - angle) % 360.0
    return SunPosition(
        elevation=elevation + _refraction_deg(elevation),
        azimuth=azimuth,
        declination=math.degrees(declination),
        equation_of_time_min=equation_of_time,
    )


def sun_times(day_start_epoch, latitude, longitude):
    """Sunrise, noon and sunset of the UTC day that starts at ``day_start_epoch``."""

    day_start = day_start_epoch - day_start_epoch % SECONDS_PER_DAY
    declination, equation_of_time = _solar_terms(_julian_century(day_start + SECONDS_PER_DAY / 2))
    noon_minutes = 720.0 - 4.0 * longitude - equation_of_time
    noon = day_start + noon_minutes * 60.0
    phi = math.radians(latitude)
    argument = math.cos(math.radians(SUNRISE_ZENITH_DEG)) / (math.cos(phi) * math.cos(declination)) - math.tan(
        phi
    ) * math.tan(declination)
    if argument > 1.0 or argument < -1.0:
        return SunTimes(sunrise=None, noon=noon, sunset=None)
    half_day_minutes = 4.0 * math.degrees(math.acos(argument))
    return SunTimes(sunrise=noon - half_day_minutes * 60.0, noon=noon, sunset=noon + half_day_minutes * 60.0)


def clear_sky_ghi(elevation):
    """Global horizontal irradiance under a cloudless sky in W/m² (Haurwitz), 0 with the sun down."""

    if elevation <= 0.0:
        return 0.0
    cos_zenith = math.sin(math.radians(elevation))
    return CLEAR_SKY_SCALE_W_M2 * cos_zenith * math.exp(-CLEAR_SKY_EXTINCTION / cos_zenith)


def clear_sky_index(ghi, clear_ghi):
    """Measured over cloudless irradiance, or ``None`` where the clear sky brings too little to divide by."""

    if ghi is None or clear_ghi is None or clear_ghi < CLEAR_SKY_MIN_W_M2:
        return None
    return max(0.0, min(CLEAR_SKY_INDEX_CAP, ghi / clear_ghi))


def sky_class(index):
    """``clear``, ``mixed`` or ``overcast`` for a clear-sky index; ``None`` stays ``None``."""

    if index is None:
        return None
    if index >= SKY_CLEAR_FROM:
        return SKY_CLEAR
    if index >= SKY_MIXED_FROM:
        return SKY_MIXED
    return SKY_OVERCAST


def azimuth_bin(azimuth):
    """The lower edge of the azimuth bin, ``0`` to ``350``."""

    return int(azimuth % 360.0 // AZIMUTH_BIN_DEG) * AZIMUTH_BIN_DEG


def elevation_bin(elevation):
    """The lower edge of the elevation bin; the sun below the horizon has none."""

    if elevation <= 0.0:
        return None
    return int(min(elevation, 89.999) // ELEVATION_BIN_DEG) * ELEVATION_BIN_DEG

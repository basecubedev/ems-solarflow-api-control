# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the house will draw, from what it drew: a half-hour profile per day type.

The profile is the weighted mean of the household load (``house_load``) per
local half-hour and day type (Monday to Friday, Saturday, Sunday), over the
last ``WINDOW_DAYS`` with newer days counting more. Local time, because a
household lives by the clock and not by UTC.

Where the daily consumption follows the outside temperature clearly (a heat
pump, electric heating), a straight line through daily kWh against the daily
mean temperature scales the profile by the forecast temperature; where it
does not (``MIN_R_SQUARED``), the temperature is left out.

Import-side-effect-free.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

WINDOW_DAYS = 56
HALF_LIFE_DAYS = 14.0
SLOT_SECONDS = 1800
SLOTS_PER_DAY = 48
MIN_DAYS_FOR_TEMPERATURE = 21
MIN_R_SQUARED = 0.5
TEMPERATURE_FACTOR_LIMITS = (0.5, 2.0)
DEFAULT_RELATIVE_SPREAD = 0.15
BASELOAD_SLOTS = range(2, 10)

WEEKDAY = "weekday"
SATURDAY = "saturday"
SUNDAY = "sunday"
DAY_TYPES = (WEEKDAY, SATURDAY, SUNDAY)


def day_type(local):
    """``weekday``, ``saturday`` or ``sunday`` for a local datetime."""

    weekday = local.weekday()
    if weekday == 5:
        return SATURDAY
    if weekday == 6:
        return SUNDAY
    return WEEKDAY


def _local(epoch, zone):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone)


def slot_of_day(local):
    return local.hour * 2 + (1 if local.minute >= 30 else 0)


@dataclass
class LoadModel:
    """The profile and, when it is clear enough, the temperature line."""

    zone: object
    profile: dict = field(default_factory=dict)
    fallback_w: float | None = None
    slope: float | None = None
    intercept: float | None = None
    reference_temperature: float | None = None
    r_squared: float | None = None
    relative_spread: float = DEFAULT_RELATIVE_SPREAD
    days: int = 0
    baseload_w: float | None = None

    @property
    def follows_temperature(self):
        return self.slope is not None

    def _temperature_factor(self, temperature):
        if not self.follows_temperature or temperature is None or self.reference_temperature is None:
            return 1.0
        reference = self.intercept + self.slope * self.reference_temperature
        if reference <= 0:
            return 1.0
        low, high = TEMPERATURE_FACTOR_LIMITS
        return min(high, max(low, (self.intercept + self.slope * temperature) / reference))

    def power(self, start, seconds=SLOT_SECONDS, temperature=None):
        """The mean household load expected over an interval, in W; ``None`` before anything is learned."""

        middle = start + seconds / 2
        local = _local(middle, self.zone)
        value = self.profile.get((day_type(local), slot_of_day(local)))
        if value is None:
            value = self.profile.get((WEEKDAY, slot_of_day(local)), self.fallback_w)
        if value is None:
            return None
        return value * self._temperature_factor(temperature)


def _fit_line(points):
    n = len(points)
    if n < MIN_DAYS_FOR_TEMPERATURE:
        return None
    mean_x = sum(x for x, _y in points) / n
    mean_y = sum(y for _x, y in points) / n
    sxx = sum((x - mean_x) ** 2 for x, _y in points)
    syy = sum((y - mean_y) ** 2 for _x, y in points)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    r_squared = sxy * sxy / (sxx * syy)
    return slope, intercept, r_squared, mean_x


def fit(samples, *, zone, now, daily_temperatures=None):
    """Learn the profile from ``(start, watts)`` half-hours; ``daily_temperatures`` maps a local date to its mean."""

    cutoff = now - WINDOW_DAYS * 86400
    decay = math.log(2) / (HALF_LIFE_DAYS * 86400)
    sums = defaultdict(float)
    weights = defaultdict(float)
    daily = defaultdict(lambda: [0.0, 0])
    every = []
    for start, watts in samples:
        if watts is None or start < cutoff or start > now or not math.isfinite(watts) or watts < 0:
            continue
        local = _local(start + SLOT_SECONDS / 2, zone)
        weight = math.exp(-decay * (now - start))
        key = (day_type(local), slot_of_day(local))
        sums[key] += watts * weight
        weights[key] += weight
        day = local.date()
        daily[day][0] += watts * SLOT_SECONDS / 3600 / 1000
        daily[day][1] += 1
        every.append(watts)
    model = LoadModel(zone=zone)
    model.profile = {key: sums[key] / weights[key] for key in sums if weights[key] > 0}
    model.fallback_w = sum(every) / len(every) if every else None
    complete = {day: kwh for day, (kwh, count) in daily.items() if count >= SLOTS_PER_DAY - 2}
    model.days = len(complete)
    night = [model.profile[(WEEKDAY, slot)] for slot in BASELOAD_SLOTS if (WEEKDAY, slot) in model.profile]
    model.baseload_w = min(night) if night else None
    if len(complete) >= 7:
        values = list(complete.values())
        mean = sum(values) / len(values)
        if mean > 0:
            deviation = math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))
            model.relative_spread = max(0.05, min(0.6, deviation / mean))
    if daily_temperatures:
        points = [(daily_temperatures[day], kwh) for day, kwh in complete.items() if daily_temperatures.get(day) is not None]
        line = _fit_line(points)
        if line is not None:
            slope, intercept, r_squared, mean_x = line
            if r_squared >= MIN_R_SQUARED and slope < 0:
                model.slope, model.intercept, model.r_squared = slope, intercept, r_squared
                model.reference_temperature = mean_x
            else:
                model.r_squared = r_squared
    return model


def local_day_bounds(day, zone):
    """``(start, end)`` epoch seconds of a local calendar day."""

    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    end = start + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp())

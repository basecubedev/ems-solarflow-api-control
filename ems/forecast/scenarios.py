# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How sure the forecast is: the same projection run many times with the errors the forecast is known to make.

The errors are drawn per local day, because a forecast that is wrong is
wrong for the whole day: one factor on the PV, by the day's sky class, and
one on the load. Their spread comes from the forecast's own past errors
(``ErrorModel.from_history``), and from cautious defaults until there are
enough of them. The day a forecast is issued on counts, from half an
hour before its sunrise (``morning_forecast_at``), as the morning's
forecast for it and takes the spread of the morning forecasts; the days
after take that of the forecasts made the evening before. The draws come
from a generator seeded with the issue time, so the same inputs give the
same answer. Each run hands the interpreter on, so the control loop's
thread is not kept waiting for the whole computation.

Import-side-effect-free.
"""

import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime

from ems.forecast import battery as battery_module
from ems.forecast import sun

RUNS = 100
DEFAULT_PV_SPREAD = {sun.SKY_CLEAR: 0.10, sun.SKY_MIXED: 0.25, sun.SKY_OVERCAST: 0.40}
DEFAULT_LOAD_SPREAD = 0.15
COARSE_SPREAD_FACTOR = 1.5
MIN_HISTORY_DAYS = 10
SPREAD_LIMITS = (0.03, 0.8)
MORNING_LEAD_SECONDS = 1800
MORNING_FALLBACK_LOCAL_HOUR = 6


def morning_forecast_at(day, zone, latitude, longitude):
    """When the morning's forecast for the local ``day`` starts: half an hour before sunrise, before any PV; 06:00 on a day without sunrise (polar night, or polar day with PV all night)."""

    noon = datetime(day.year, day.month, day.day, 12, tzinfo=zone).timestamp()
    times = min(
        (sun.sun_times(int(noon + shift), latitude, longitude) for shift in (-86400, 0, 86400)),
        key=lambda candidate: abs(candidate.noon - noon),
    )
    if times.sunrise is None:
        return int(datetime(day.year, day.month, day.day, MORNING_FALLBACK_LOCAL_HOUR, tzinfo=zone).timestamp())
    return int(times.sunrise - MORNING_LEAD_SECONDS)


def _learned_spreads(days):
    by_sky = {}
    for sky_class, forecast_kwh, actual_kwh in days:
        if not forecast_kwh or forecast_kwh <= 0.1 or actual_kwh is None:
            continue
        by_sky.setdefault(sky_class, []).append(actual_kwh / forecast_kwh - 1.0)
    spreads = {}
    for sky_class, errors in by_sky.items():
        if len(errors) < MIN_HISTORY_DAYS or sky_class not in DEFAULT_PV_SPREAD:
            continue
        spread = math.sqrt(sum(error * error for error in errors) / len(errors))
        spreads[sky_class] = min(SPREAD_LIMITS[1], max(SPREAD_LIMITS[0], spread))
    return spreads, sum(len(errors) for errors in by_sky.values())


@dataclass
class ErrorModel:
    """The relative spread of the PV forecast per sky class, made the evening before and that morning, and of the load forecast.

    ``pv_intraday`` holds only the sky classes the morning forecasts have
    enough days of; any other falls back to ``pv``.
    """

    pv: dict = field(default_factory=lambda: dict(DEFAULT_PV_SPREAD))
    pv_intraday: dict = field(default_factory=dict)
    load: float = DEFAULT_LOAD_SPREAD
    learned_days: int = 0
    learned_intraday_days: int = 0

    @classmethod
    def from_history(cls, days, load_spread=None, intraday=()):
        """From ``(sky_class, forecast_kwh, actual_kwh)`` of past days, ``days`` made the evening before, ``intraday`` that morning; defaults where too few."""

        model = cls()
        if load_spread is not None:
            model.load = min(SPREAD_LIMITS[1], max(SPREAD_LIMITS[0], float(load_spread)))
        learned, model.learned_days = _learned_spreads(days)
        model.pv.update(learned)
        model.pv_intraday, model.learned_intraday_days = _learned_spreads(intraday)
        return model

    def pv_spread(self, sky_class, intraday=False):
        """The PV spread of a day of ``sky_class``, of the morning's forecast for it when ``intraday``."""

        if intraday and sky_class in self.pv_intraday:
            return self.pv_intraday[sky_class]
        return self.pv.get(sky_class, DEFAULT_PV_SPREAD[sun.SKY_MIXED])


def quantile(values, q):
    """The ``q`` quantile of the numbers in ``values`` (``None``s left out), or ``None``."""

    numbers = sorted(value for value in values if value is not None)
    if not numbers:
        return None
    position = (len(numbers) - 1) * q
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return numbers[low]
    return numbers[low] + (numbers[high] - numbers[low]) * (position - low)


@dataclass
class Ensemble:
    """The base run (no error) and ``RUNS`` runs with drawn errors, with the factors each was drawn with."""

    base: battery_module.Run
    runs: list
    pv_factors: list
    load_factors: list


def run(batteries, pv_w, load_w, starts, step_seconds, day_of_step, day_sky, coarse_days, errors, seed, runs=RUNS, intraday_days=frozenset()):
    """The projection with no error and with ``runs`` drawn errors.

    ``day_of_step`` names the local day of each step, ``day_sky`` each day's
    sky class, ``coarse_days`` the days beyond the fine forecast, whose PV
    spread is wider, ``intraday_days`` the days forecast that morning, whose
    PV spread is that of the morning forecasts.
    """

    base = battery_module.project(batteries, pv_w, load_w, starts, step_seconds)
    generator = random.Random(seed)
    days = sorted(set(day_of_step))
    result = []
    pv_factors = []
    load_factors = []
    for _index in range(runs):
        pv_factor = {}
        load_factor = {}
        for day in days:
            spread = errors.pv_spread(day_sky.get(day), intraday=day in intraday_days)
            if day in coarse_days:
                spread *= COARSE_SPREAD_FACTOR
            pv_factor[day] = max(0.0, generator.gauss(1.0, spread))
            load_factor[day] = max(0.2, generator.gauss(1.0, errors.load))
        scaled_pv = {
            name: [None if value is None else value * pv_factor[day_of_step[index]] for index, value in enumerate(values)]
            for name, values in pv_w.items()
        }
        scaled_load = [None if value is None else value * load_factor[day_of_step[index]] for index, value in enumerate(load_w)]
        result.append(battery_module.project(batteries, scaled_pv, scaled_load, starts, step_seconds))
        time.sleep(0)
        pv_factors.append(pv_factor)
        load_factors.append(load_factor)
    return Ensemble(base=base, runs=result, pv_factors=pv_factors, load_factors=load_factors)

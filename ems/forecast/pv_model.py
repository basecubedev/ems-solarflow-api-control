# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What each PV input makes for a given sun and sky, learned from the installation's own half-hours.

The model is a table: for every PV input, the power it delivered divided by
the irradiance the satellites saw (``k``, in W per W/m²), by the sun's azimuth
and elevation bin and the sky class. Orientation and shading are never
estimated; they are what the table holds. Newer half-hours count more (a
half-life of ``HALF_LIFE_DAYS``), so soiling and ageing are followed.

A half-hour the installation could not show its PV in is left out before
learning (``learnable``): a device that was off, a full battery that was not
allowed to export, a battery charging at its limit. A day that delivered far
less than the model expects under a sunny sky (snow, a fault, curtailment the
states did not show) is left out on a second pass and reported.

Import-side-effect-free.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ems.forecast import sun

HALF_LIFE_DAYS = 90.0
MIN_SAMPLES = 3
MIN_GHI_W_M2 = 20.0
MIN_ELEVATION_DEG = 2.0
FULL_SOC_MARGIN = 1.0
CHARGE_LIMIT_SHARE = 0.97
OUTLIER_DAY_SHARE = 0.25
OUTLIER_DAY_MIN_INDEX = 0.5
OUTLIER_DAY_MIN_WH = 200.0
FALLBACK_PERFORMANCE_RATIO = 0.8
MAX_POWER_QUANTILE = 0.99
TOTAL = "total"
INPUTS = ("solar1", "solar2", "solar3", "solar4")
SLOT_SECONDS = 1800
DAY_SECONDS = 86400

SOURCE_BIN = "bin"
SOURCE_NEIGHBOURS = "neighbours"
SOURCE_SKY = "sky"
SOURCE_KWP = "kwp"


@dataclass(frozen=True)
class DeviceSlot:
    """One device's half-hour as the half-hour bucket holds it, keyed by the half-hour's start."""

    start: int
    device: str
    solar: dict
    soc: float | None = None
    max_soc: float | None = None
    soc_limit: float | None = None
    grid_reverse: float | None = None
    surplus_export: float | None = None
    pack_out: float | None = None
    output: float | None = None
    grid_input: float | None = None
    available: float | None = None


@dataclass(frozen=True)
class BinStat:
    k: float
    n: int
    spread: float


@dataclass
class PvModel:
    """The learned table, the largest power each input delivered, and what each device falls back to."""

    latitude: float
    longitude: float
    bins: dict = field(default_factory=dict)
    sky_k: dict = field(default_factory=dict)
    max_power: dict = field(default_factory=dict)
    kwp: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    excluded_days: dict = field(default_factory=dict)
    charge_ceilings: dict = field(default_factory=dict)
    fitted_at: int | None = None
    samples: int = 0
    sky_shares: dict = field(default_factory=dict)

    def series(self):
        """Every learned ``(device, input)`` and every device known only by its kWp."""

        keys = set(self.bins) | set(self.sky_k) | set(self.max_power)
        keys |= {(device, TOTAL) for device in self.kwp}
        return sorted(keys)

    def devices(self):
        return sorted({device for device, _input in self.series()})

    def lookup(self, device, input_name, azimuth, elevation, sky_class):
        """``(k, source)`` for a sun position and sky; ``(None, None)`` when nothing is known."""

        key = (device, input_name)
        az_bin = sun.azimuth_bin(azimuth)
        el_bin = sun.elevation_bin(elevation)
        table = self.bins.get(key, {})
        if el_bin is not None:
            stat = table.get((az_bin, el_bin, sky_class))
            if stat is not None and stat.n >= MIN_SAMPLES:
                return stat.k, SOURCE_BIN
            near = []
            for az_step in (-sun.AZIMUTH_BIN_DEG, 0, sun.AZIMUTH_BIN_DEG):
                for el_step in (-sun.ELEVATION_BIN_DEG, 0, sun.ELEVATION_BIN_DEG):
                    stat = table.get(((az_bin + az_step) % 360, el_bin + el_step, sky_class))
                    if stat is not None and stat.n >= MIN_SAMPLES:
                        near.append(stat)
            if near:
                total = sum(stat.n for stat in near)
                return sum(stat.k * stat.n for stat in near) / total, SOURCE_NEIGHBOURS
        sky_k = self.sky_k.get(key, {}).get(sky_class)
        if sky_k is not None:
            return sky_k, SOURCE_SKY
        kwp = self.kwp.get(device)
        if input_name == TOTAL and kwp:
            return kwp * FALLBACK_PERFORMANCE_RATIO, SOURCE_KWP
        return None, None

    def power(self, device, input_name, start, seconds, ghi):
        """``(watts, source)`` an input is expected to deliver over an interval with mean irradiance ``ghi``."""

        if ghi is None:
            return None, None
        middle = start + seconds / 2
        position = sun.solar_position(middle, self.latitude, self.longitude)
        if position.elevation <= 0 or ghi <= 0:
            return 0.0, None
        clear = sun.clear_sky_ghi(position.elevation)
        sky_class = sun.sky_class(sun.clear_sky_index(ghi, clear)) or sun.SKY_OVERCAST
        k, source = self.lookup(device, input_name, position.azimuth, position.elevation, sky_class)
        if k is None:
            return None, None
        watts = k * ghi
        ceiling = self.max_power.get((device, input_name))
        if ceiling:
            watts = min(watts, ceiling)
        return max(0.0, watts), source

    def coverage(self, device, input_name, positions):
        """The share of ``(azimuth, elevation, sky)`` positions the input's own learned bin answers; a neighbours' estimate is not learned."""

        if not positions:
            return 0.0
        hits = 0
        for azimuth, elevation, sky_class in positions:
            _k, source = self.lookup(device, input_name, azimuth, elevation, sky_class)
            hits += source == SOURCE_BIN
        return hits / len(positions)


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def learnable(slot, charge_ceiling=None):
    """``None`` when the half-hour shows what the PV could deliver, else the reason it does not.

    The charge is the device's ``pack_out``, the power it sends into its battery;
    ``pack_in`` is what the battery gives back.
    """

    available = _number(slot.available)
    if available is not None and available < 0.5:
        return "unavailable"
    exporting = (_number(slot.grid_reverse) == 1.0) or ((_number(slot.surplus_export) or 0.0) >= 0.5)
    soc = _number(slot.soc)
    max_soc = _number(slot.max_soc)
    full = _number(slot.soc_limit) == 1.0
    if soc is not None:
        full = full or soc >= (max_soc if max_soc else 100.0) - FULL_SOC_MARGIN
    if full and not exporting:
        return "battery_full"
    charge = _number(slot.pack_out)
    if charge_ceiling and charge is not None and charge >= CHARGE_LIMIT_SHARE * charge_ceiling:
        return "charge_limit"
    return None


def _weighted_median(pairs):
    pairs = sorted(pairs)
    total = sum(weight for _value, weight in pairs)
    if total <= 0:
        return None
    running = 0.0
    for value, weight in pairs:
        running += weight
        if running >= total / 2:
            return value
    return pairs[-1][0]


def _quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(q * len(ordered))) - 1))
    return ordered[index]


def _spread(pairs, median):
    if median is None or len(pairs) < 2:
        return 0.0
    return _weighted_median([(abs(value - median), weight) for value, weight in pairs]) or 0.0


def charge_ceilings(slots):
    """``{device: watts}``: the most each device sent into its battery, its ``MAX_POWER_QUANTILE``."""

    by_device = defaultdict(list)
    for slot in slots:
        value = _number(slot.pack_out)
        if value is not None and value > 0:
            by_device[slot.device].append(value)
    return {device: _quantile(values, MAX_POWER_QUANTILE) for device, values in by_device.items() if len(values) >= 20}


def _observations(slots, irradiance, latitude, longitude, now, ceilings, excluded_days):
    """``(device, input, az_bin, el_bin, sky, ratio, weight, day, watts, ghi)`` for every learnable half-hour."""

    decay = math.log(2) / (HALF_LIFE_DAYS * DAY_SECONDS)
    positions = {}
    rows = []
    reasons = defaultdict(int)
    for slot in slots:
        ghi = irradiance.get(slot.start)
        if ghi is None or ghi < MIN_GHI_W_M2:
            continue
        day = slot.start - slot.start % DAY_SECONDS
        if day in excluded_days.get(slot.device, {}):
            continue
        reason = learnable(slot, ceilings.get(slot.device))
        if reason is not None:
            reasons[reason] += 1
            continue
        position = positions.get(slot.start)
        if position is None:
            position = sun.solar_position(slot.start + SLOT_SECONDS / 2, latitude, longitude)
            positions[slot.start] = position
        if position.elevation < MIN_ELEVATION_DEG:
            continue
        clear = sun.clear_sky_ghi(position.elevation)
        sky_class = sun.sky_class(sun.clear_sky_index(ghi, clear)) or sun.SKY_OVERCAST
        weight = math.exp(-decay * max(0.0, now - slot.start))
        az_bin = sun.azimuth_bin(position.azimuth)
        el_bin = sun.elevation_bin(position.elevation)
        for input_name, watts in slot.solar.items():
            watts = _number(watts)
            if watts is None or watts < 0:
                continue
            rows.append((slot.device, input_name, az_bin, el_bin, sky_class, watts / ghi, weight, day, watts, ghi))
    return rows, dict(reasons)


def _tabulate(rows):
    grouped = defaultdict(list)
    by_sky = defaultdict(list)
    for device, input_name, az_bin, el_bin, sky_class, ratio, weight, *_rest in rows:
        grouped[(device, input_name)].append(((az_bin, el_bin, sky_class), ratio, weight))
        by_sky[(device, input_name, sky_class)].append((ratio, weight))
    bins = {}
    for key, items in grouped.items():
        cells = defaultdict(list)
        for cell, ratio, weight in items:
            cells[cell].append((ratio, weight))
        table = {}
        for cell, pairs in cells.items():
            median = _weighted_median(pairs)
            if median is not None:
                table[cell] = BinStat(k=median, n=len(pairs), spread=_spread(pairs, median))
        bins[key] = table
    sky_k = defaultdict(dict)
    for (device, input_name, sky_class), pairs in by_sky.items():
        if len(pairs) >= MIN_SAMPLES:
            sky_k[(device, input_name)][sky_class] = _weighted_median(pairs)
    return bins, dict(sky_k)


def sky_shares(irradiance, latitude, longitude):
    """``{month: {sky: share}}``: of each UTC month's daylight half-hours in ``irradiance``, the share the model can learn under each sky.

    Daylight is ``MIN_ELEVATION_DEG`` or higher; a half-hour below
    ``MIN_GHI_W_M2`` is daylight the model cannot learn from.
    """

    daylight = defaultdict(int)
    counts = defaultdict(lambda: defaultdict(int))
    for start, ghi in irradiance.items():
        if ghi is None:
            continue
        position = sun.solar_position(start + SLOT_SECONDS / 2, latitude, longitude)
        if position.elevation < MIN_ELEVATION_DEG:
            continue
        month = datetime.fromtimestamp(start, tz=timezone.utc).month
        daylight[month] += 1
        if ghi < MIN_GHI_W_M2:
            continue
        counts[month][sun.sky_class(sun.clear_sky_index(ghi, sun.clear_sky_ghi(position.elevation))) or sun.SKY_OVERCAST] += 1
    return {month: {sky: round(counts[month][sky] / total, 4) for sky in sun.SKY_CLASSES} for month, total in sorted(daylight.items())}


def fit(slots, irradiance, *, latitude, longitude, now, kwp=None):
    """Learn the model from half-hours and the irradiance of each half-hour's start.

    ``irradiance`` maps a half-hour's start to the mean global horizontal
    irradiance the satellites saw in it. ``kwp`` gives each device's peak
    power for the fallback before anything is learned.
    """

    slots = list(slots)
    model = PvModel(latitude=latitude, longitude=longitude, kwp=dict(kwp or {}), fitted_at=int(now))
    ceilings = charge_ceilings(slots)
    model.charge_ceilings = dict(ceilings)
    rows, _reasons = _observations(slots, irradiance, latitude, longitude, now, ceilings, {})
    model.bins, model.sky_k = _tabulate(rows)

    expected = defaultdict(float)
    delivered = defaultdict(float)
    sunny = defaultdict(list)
    for device, input_name, az_bin, el_bin, sky_class, _ratio, _weight, day, watts, ghi in rows:
        if input_name != TOTAL:
            continue
        stat = model.bins.get((device, input_name), {}).get((az_bin, el_bin, sky_class))
        if stat is None or stat.n < MIN_SAMPLES:
            continue
        expected[(device, day)] += stat.k * ghi * SLOT_SECONDS / 3600
        delivered[(device, day)] += watts * SLOT_SECONDS / 3600
        sunny[(device, day)].append(sky_class != sun.SKY_OVERCAST)
    excluded = defaultdict(dict)
    for key, wh in expected.items():
        flags = sunny[key]
        if wh < OUTLIER_DAY_MIN_WH or not flags or sum(flags) / len(flags) < OUTLIER_DAY_MIN_INDEX:
            continue
        if delivered[key] < OUTLIER_DAY_SHARE * wh:
            device, day = key
            excluded[device][day] = round(delivered[key] / wh, 3)
    if excluded:
        rows, _reasons = _observations(slots, irradiance, latitude, longitude, now, ceilings, excluded)
        model.bins, model.sky_k = _tabulate(rows)
    model.excluded_days = {device: dict(days) for device, days in excluded.items()}

    peaks = defaultdict(list)
    inputs = defaultdict(set)
    for device, input_name, *_rest in rows:
        inputs[device].add(input_name)
    for device, input_name, _az, _el, _sky, _ratio, _weight, _day, watts, _ghi in rows:
        peaks[(device, input_name)].append(watts)
    model.max_power = {key: _quantile(values, MAX_POWER_QUANTILE) for key, values in peaks.items() if values}
    model.inputs = {device: sorted(names) for device, names in inputs.items()}
    model.samples = len(rows)
    model.sky_shares = sky_shares(irradiance, latitude, longitude)
    return model

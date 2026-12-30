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

TEMPERATURE_BAND_DEG = 5
TEMPERATURE_BANDS = tuple(range(-10, 41, TEMPERATURE_BAND_DEG))
TEMPERATURE_MIN_SAMPLES = 12
TEMPERATURE_CELL_SAMPLES = 2
TEMPERATURE_FIT_ROUNDS = 200
TEMPERATURE_FACTOR_MIN = 0.5
TEMPERATURE_FACTOR_MAX = 1.25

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


@dataclass(frozen=True)
class BandStat:
    """What an input delivers in one temperature band against its bins (``factor``), from ``n`` half-hours."""

    factor: float
    n: int


def temperature_band(celsius):
    """The ``TEMPERATURE_BAND_DEG`` band an air temperature falls in, named by its lower end; the outermost bands take everything beyond them."""

    if celsius is None:
        return None
    band = int(math.floor(float(celsius) / TEMPERATURE_BAND_DEG)) * TEMPERATURE_BAND_DEG
    return max(TEMPERATURE_BANDS[0], min(TEMPERATURE_BANDS[-1], band))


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
    temperature: dict = field(default_factory=dict)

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

    def temperature_factor(self, device, input_name, celsius):
        """What the input delivers at this air temperature against its bins: its band's learned factor, else 1."""

        band = temperature_band(celsius)
        stat = self.temperature.get((device, input_name), {}).get(band) if band is not None else None
        return stat.factor if stat is not None and stat.n >= TEMPERATURE_MIN_SAMPLES else 1.0

    def power(self, device, input_name, start, seconds, ghi, temperature=None):
        """``(watts, source)`` an input is expected to deliver over an interval with mean irradiance ``ghi`` and, where known, air ``temperature``."""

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
        watts = k * ghi * self.temperature_factor(device, input_name, temperature)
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


def _observations(slots, irradiance, latitude, longitude, now, ceilings, excluded_days, temperatures=None):
    """``(device, input, az_bin, el_bin, sky, ratio, weight, day, watts, ghi, band)`` for every learnable half-hour; ``band`` is its air temperature's band, ``None`` where none is known."""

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
        band = temperature_band((temperatures or {}).get(slot.start))
        for input_name, watts in slot.solar.items():
            watts = _number(watts)
            if watts is None or watts < 0:
                continue
            rows.append((slot.device, input_name, az_bin, el_bin, sky_class, watts / ghi, weight, day, watts, ghi, band))
    return rows, dict(reasons)


def _factor(factors, device, input_name, band):
    stat = factors.get((device, input_name), {}).get(band) if band is not None else None
    return stat.factor if stat is not None and stat.n >= TEMPERATURE_MIN_SAMPLES else 1.0


def _tabulate(rows, factors=None):
    grouped = defaultdict(list)
    by_sky = defaultdict(list)
    for device, input_name, az_bin, el_bin, sky_class, ratio, weight, *_rest, band in rows:
        ratio = ratio / _factor(factors or {}, device, input_name, band)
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


def _connected(reference, cell_bands):
    """The bands the cells link to ``reference``: two bands are linked where one cell holds both."""

    reached = {reference}
    frontier = [reference]
    while frontier:
        band = frontier.pop()
        for bands in cell_bands:
            if band in bands:
                for other in bands:
                    if other not in reached:
                        reached.add(other)
                        frontier.append(other)
    return reached


def _temperature_factors(rows):
    """``{(device, input): {band: BandStat}}``: what each band of air temperature leaves of the band the input saw most, measured within the same bins.

    The log of each bin's median in each band (``TEMPERATURE_CELL_SAMPLES``
    half-hours at least) is split into the bin's own level and the band's,
    by weighted least squares over every bin and band at once (weights the
    half-hours), the most-seen band held at 1. So a sun position seen mostly
    on hot days still shows what the heat takes, against its own cooler
    days; a band no bin links to the most-seen one stays unlearned. A band's
    ``n`` counts its half-hours in the bins that hold another band too, the
    ones its factor rests on.
    """

    cells = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    counts = defaultdict(lambda: defaultdict(int))
    for device, input_name, az_bin, el_bin, sky_class, ratio, weight, _day, _watts, _ghi, band in rows:
        if band is None:
            continue
        cells[(device, input_name)][(az_bin, el_bin, sky_class)][band].append((ratio, weight))
        counts[(device, input_name)][band] += 1
    factors = {}
    for key, by_cell in cells.items():
        held = {}
        for cell, by_band in by_cell.items():
            levels = {}
            for band, pairs in by_band.items():
                median = _weighted_median(pairs) if len(pairs) >= TEMPERATURE_CELL_SAMPLES else None
                if median and median > 0:
                    levels[band] = (math.log(median), len(pairs))
            if levels:
                held[cell] = levels
        if not held:
            continue
        reference = max(counts[key], key=lambda band: (counts[key][band], -abs(band)))
        linked = _connected(reference, [set(levels) for levels in held.values()])
        bands = {band: 0.0 for band in linked}
        level = {cell: 0.0 for cell in held}
        for _round in range(TEMPERATURE_FIT_ROUNDS):
            for cell, levels in held.items():
                pairs = [(value - bands[band], weight) for band, (value, weight) in levels.items() if band in bands]
                if pairs:
                    level[cell] = sum(value * weight for value, weight in pairs) / sum(weight for _value, weight in pairs)
            moved = 0.0
            for band in bands:
                pairs = [(levels[band][0] - level[cell], levels[band][1]) for cell, levels in held.items() if band in levels]
                if pairs:
                    value = sum(item * weight for item, weight in pairs) / sum(weight for _item, weight in pairs)
                    moved = max(moved, abs(value - bands[band]))
                    bands[band] = value
            offset = bands[reference]
            bands = {band: value - offset for band, value in bands.items()}
            if moved < 1e-7:
                break
        compared = defaultdict(int)
        for levels in held.values():
            if len(levels) > 1:
                for band, (_value, weight) in levels.items():
                    compared[band] += weight
        factors[key] = {
            band: BandStat(factor=round(min(TEMPERATURE_FACTOR_MAX, max(TEMPERATURE_FACTOR_MIN, math.exp(value))), 4), n=compared[band])
            for band, value in bands.items()
        }
    return factors


def _learn(rows):
    """Bins, sky medians and temperature bands: the bands from what came within each bin (``_temperature_factors``), then the bins from what came divided by its band's factor."""

    factors = _temperature_factors(rows) if any(row[-1] is not None for row in rows) else {}
    bins, sky_k = _tabulate(rows, factors)
    return bins, sky_k, factors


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


def fit(slots, irradiance, *, latitude, longitude, now, kwp=None, temperatures=None):
    """Learn the model from half-hours and the irradiance of each half-hour's start.

    ``irradiance`` maps a half-hour's start to the mean global horizontal
    irradiance the satellites saw in it, ``temperatures`` to its air
    temperature where known. ``kwp`` gives each device's peak power for the
    fallback before anything is learned.

    With temperatures each band of air temperature is learned against the
    band the input saw most, within the same bins (``_temperature_factors``),
    and the bins from what came divided by its band's factor. So a bin holds
    what a sun position gives on an ordinary day, and a band what heat or cold
    make of it, whatever the cause: the modules, the inverter or anything
    else. A band counts once it holds ``TEMPERATURE_MIN_SAMPLES`` half-hours.
    """

    slots = list(slots)
    model = PvModel(latitude=latitude, longitude=longitude, kwp=dict(kwp or {}), fitted_at=int(now))
    ceilings = charge_ceilings(slots)
    model.charge_ceilings = dict(ceilings)
    rows, _reasons = _observations(slots, irradiance, latitude, longitude, now, ceilings, {}, temperatures)
    model.bins, model.sky_k, model.temperature = _learn(rows)

    expected = defaultdict(float)
    delivered = defaultdict(float)
    sunny = defaultdict(list)
    for device, input_name, az_bin, el_bin, sky_class, _ratio, _weight, day, watts, ghi, band in rows:
        if input_name != TOTAL:
            continue
        stat = model.bins.get((device, input_name), {}).get((az_bin, el_bin, sky_class))
        if stat is None or stat.n < MIN_SAMPLES:
            continue
        expected[(device, day)] += stat.k * _factor(model.temperature, device, input_name, band) * ghi * SLOT_SECONDS / 3600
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
        rows, _reasons = _observations(slots, irradiance, latitude, longitude, now, ceilings, excluded, temperatures)
        model.bins, model.sky_k, model.temperature = _learn(rows)
    model.excluded_days = {device: dict(days) for device, days in excluded.items()}

    peaks = defaultdict(list)
    inputs = defaultdict(set)
    for device, input_name, *_rest in rows:
        inputs[device].add(input_name)
    for device, input_name, _az, _el, _sky, _ratio, _weight, _day, watts, _ghi, _band in rows:
        peaks[(device, input_name)].append(watts)
    model.max_power = {key: _quantile(values, MAX_POWER_QUANTILE) for key, values in peaks.items() if values}
    model.inputs = {device: sorted(names) for device, names in inputs.items()}
    model.samples = len(rows)
    model.sky_shares = sky_shares(irradiance, latitude, longitude)
    return model

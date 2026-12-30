# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How far the PV model has learned the sun's year at its place, month by month, and when it will likely have learned the rest.

A field is one sun position, ``sun.AZIMUTH_BIN_DEG`` by
``sun.ELEVATION_BIN_DEG``, under one sky (clear, mixed, overcast); the model
has learned it once its own bin holds ``pv_model.MIN_SAMPLES`` half-hours. The
year's fields are the positions the sun reaches in the half-hours of the
current calendar year at ``pv_model.MIN_ELEVATION_DEG`` or higher, each under
every sky; a month's fields are the positions it reaches in that month, so
months share fields, and a field learned in October counts for February too.

When the rest will be learned is an estimate: from the next days on, each
missing field gathers, on every day the sun reaches it, its half-hours there
times the share of daylight half-hours the model could learn under that sky in
that month of the history it learned from (``pv_model.sky_shares``). A field
that gathers too little within ``HORIZON_DAYS`` is counted apart rather than
pushing the date out of sight. The estimate assumes the plant can be learned
from whenever the sun and the sky come; a battery that is full and holds the
modules back delays it.

A scored day counts as learned when at least ``LEARNED_DAY_SHARE`` of its
daylight steps came from the model's own learned bins.

Import-side-effect-free.
"""

import calendar
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from ems.forecast import pv_model, sun

HORIZON_DAYS = 730
LEARNED_DAY_SHARE = 0.95


@lru_cache(maxsize=8)
def year_visits(latitude, longitude, year):
    """``{(az_bin, el_bin): ((month, day, half_hours), ...)}``: the UTC days of ``year`` the sun reaches each position on, and for how many half-hours."""

    start = calendar.timegm((year, 1, 1, 0, 0, 0))
    days = 366 if calendar.isleap(year) else 365
    visits = {}
    for index in range(days * pv_model.DAY_SECONDS // pv_model.SLOT_SECONDS):
        slot = start + index * pv_model.SLOT_SECONDS
        position = sun.solar_position(slot + pv_model.SLOT_SECONDS / 2, latitude, longitude)
        if position.elevation < pv_model.MIN_ELEVATION_DEG:
            continue
        cell = (sun.azimuth_bin(position.azimuth), sun.elevation_bin(position.elevation))
        moment = datetime.fromtimestamp(slot, tz=timezone.utc)
        per_day = visits.setdefault(cell, {})
        per_day[(moment.month, moment.day)] = per_day.get((moment.month, moment.day), 0) + 1
    return {cell: tuple((month, day, count) for (month, day), count in sorted(per_day.items())) for cell, per_day in visits.items()}


def _share(sky_shares, month, sky_class):
    shares = sky_shares.get(month)
    if shares is None:
        known = [entry.get(sky_class, 0.0) for entry in sky_shares.values()]
        return sum(known) / len(known) if known else 0.0
    return shares.get(sky_class, 0.0)


def _learned_on(visits, have, sky_class, today, sky_shares):
    """The UTC day by which a field holding ``have`` half-hours likely holds ``pv_model.MIN_SAMPLES``, ``None`` beyond ``HORIZON_DAYS``."""

    last = today + timedelta(days=HORIZON_DAYS)
    gathered = float(have)
    for year in range(today.year, last.year + 1):
        for month, day, half_hours in visits:
            if month == 2 and day == 29 and not calendar.isleap(year):
                continue
            when = date(year, month, day)
            if when <= today:
                continue
            if when > last:
                return None
            gathered += half_hours * _share(sky_shares, month, sky_class)
            if gathered >= pv_model.MIN_SAMPLES:
                return when
    return None


def progress(table, latitude, longitude, now, sky_shares):
    """One input's learned fields of the year, by sky and by month, the year's sun positions, and when the missing ones will likely be learned.

    ``table`` is the input's bins (``PvModel.bins[(device, input)]``).
    ``finish`` is the UTC midnight by which every field but the ``rare`` ones
    will likely be learned, ``None`` while nothing is missing or the history
    gives no skies to estimate from; ``rare`` counts the fields that likely
    take longer than ``HORIZON_DAYS``.
    """

    today = datetime.fromtimestamp(now, tz=timezone.utc).date()
    visits = year_visits(round(float(latitude), 4), round(float(longitude), 4), today.year)

    def count(cell, sky_class):
        stat = table.get((cell[0], cell[1], sky_class))
        return stat.n if stat is not None else 0

    learned = {sky_class: {cell for cell in visits if count(cell, sky_class) >= pv_model.MIN_SAMPLES} for sky_class in sun.SKY_CLASSES}
    months = []
    for month in range(1, 13):
        cells = {cell for cell, days in visits.items() if any(entry[0] == month for entry in days)}
        months.append(
            {
                "month": month,
                "learned": sum(len(cells & learned[sky_class]) for sky_class in sun.SKY_CLASSES),
                "total": len(cells) * len(sun.SKY_CLASSES),
            }
        )
    missing = [(cell, sky_class) for cell in visits for sky_class in sun.SKY_CLASSES if cell not in learned[sky_class]]
    finish = None
    rare = 0
    if missing and sky_shares:
        latest = None
        for cell, sky_class in missing:
            when = _learned_on(visits[cell], count(cell, sky_class), sky_class, today, sky_shares)
            if when is None:
                rare += 1
            elif latest is None or when > latest:
                latest = when
        if latest is not None:
            finish = calendar.timegm(latest.timetuple())
    return {
        "learned": sum(len(cells) for cells in learned.values()),
        "total": len(visits) * len(sun.SKY_CLASSES),
        "by_sky": {sky_class: {"learned": len(learned[sky_class]), "total": len(visits)} for sky_class in sun.SKY_CLASSES},
        "months": months,
        "positions": [[az, el] for az, el in sorted(visits)],
        "finish": finish,
        "rare": rare,
        "estimated": bool(sky_shares),
    }


def temperature_progress(table):
    """One input's temperature bands (``PvModel.temperature[(device, input)]``): each band the history holds, lowest first, with its factor once it holds ``pv_model.TEMPERATURE_MIN_SAMPLES`` half-hours, and how many do."""

    bands = [
        {
            "band": band,
            "factor": stat.factor if stat.n >= pv_model.TEMPERATURE_MIN_SAMPLES else None,
            "n": stat.n,
            "learned": stat.n >= pv_model.TEMPERATURE_MIN_SAMPLES,
        }
        for band, stat in sorted(table.items())
    ]
    return {
        "bands": bands,
        "learned": sum(1 for band in bands if band["learned"]),
        "total": len(bands),
        "band_deg": pv_model.TEMPERATURE_BAND_DEG,
        "lowest": pv_model.TEMPERATURE_BANDS[0],
        "highest": pv_model.TEMPERATURE_BANDS[-1],
    }

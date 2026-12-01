# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Synthetic forecast answers for the dashboard preview: the real forecast code over invented history.

A south-east facing installation of two devices at an invented place is
learned from forty synthetic days and forecast for a week of invented
weather, so the Forecast page shows what a running EMS would show without
InfluxDB, Open-Meteo or a device. Deterministic: unless asked otherwise the
preview shows the morning of 18 May 2026.
"""

import calendar
import math
from datetime import timezone

from ems.config import normalize_forecast_config
from ems.forecast import assemble, battery, load_model, pv_model, scenarios, sun
from ems.forecast.weather import Sample

LATITUDE, LONGITUDE = 51.3, 9.5
ZONE_NAME = "Europe/Berlin"
DEVICES = (("Roof East", 1.6, 1.92, 95.0), ("Roof South", 1.2, 1.92, 135.0))
STEP = 900
DAY = 86400
PREVIEW_NOW = calendar.timegm((2026, 5, 18, 7, 40, 0))


def _zone():
    from zoneinfo import ZoneInfo

    return ZoneInfo(ZONE_NAME)


def _sky(start):
    """A changing sky: clear days, a cloudy spell, and the hours mixed."""

    day = start // DAY
    base = (0.92, 0.85, 0.35, 0.55, 0.95, 0.75, 0.25, 0.9)[day % 8]
    wobble = 0.12 * math.sin(start / 5400.0 + day)
    return max(0.08, min(1.0, base + wobble))


def _ghi(start, seconds=STEP, sky=True):
    position = sun.solar_position(start + seconds / 2, LATITUDE, LONGITUDE)
    clear = sun.clear_sky_ghi(position.elevation)
    return clear * (_sky(start) if sky else 1.0)


def _facing_factor(start, facing):
    position = sun.solar_position(start + 900, LATITUDE, LONGITUDE)
    if position.elevation <= 0:
        return 0.0
    difference = math.radians(position.azimuth - facing)
    return max(0.15, 0.75 + 0.55 * math.cos(difference))


def _history(now):
    slots, irradiance = [], {}
    first = now - now % DAY - 40 * DAY
    for start in range(first, now - now % 1800, 1800):
        ghi = _ghi(start, 1800)
        if ghi < 1:
            continue
        irradiance[start] = ghi
        for name, kwp, _kwh, facing in DEVICES:
            watts = kwp * 0.8 * _facing_factor(start, facing) * ghi
            share = 0.6 if name == "Roof East" else 1.0
            solar = {pv_model.TOTAL: watts}
            if name == "Roof East":
                solar["solar1"] = watts * share
                solar["solar2"] = watts * (1 - share) * (0.7 if start > now - 10 * DAY else 1.0)
            slots.append(pv_model.DeviceSlot(start=start, device=name, solar=solar, soc=55.0, max_soc=100.0, available=1.0))
    return slots, irradiance


def _load_samples(now):
    zone = _zone()
    samples = []
    for start in range(now - now % 1800 - 56 * DAY, now - now % 1800, 1800):
        local = load_model._local(start + 900, zone)
        hour = local.hour + local.minute / 60
        watts = 260.0 + 380.0 * math.exp(-((hour - 7.5) ** 2) / 1.5) + 620.0 * math.exp(-((hour - 19.0) ** 2) / 3.0)
        if load_model.day_type(local) != load_model.WEEKDAY:
            watts += 180.0 * math.exp(-((hour - 12.5) ** 2) / 4.0)
        samples.append((start, watts))
    return samples


_CACHE = {}


def forecast_answers(now=None):
    """``{"status": ..., "model": PvModel, "now": epoch}`` for the hour of ``now``, cached per hour."""

    now = int(now if now is not None else PREVIEW_NOW)
    hour = now - now % 3600
    if hour in _CACHE:
        return _CACHE[hour]
    zone = _zone()
    slots, irradiance = _history(hour)
    kwp = {name: value for name, value, _kwh, _facing in DEVICES}
    model = pv_model.fit(slots, irradiance, latitude=LATITUDE, longitude=LONGITUDE, now=hour, kwp=kwp)
    loads = load_model.fit(_load_samples(hour), zone=zone, now=hour)
    start = hour - hour % DAY - DAY
    quarter = [Sample(start=t, seconds=STEP, ghi=_ghi(t)) for t in range(start, hour + 2 * DAY, STEP)]
    hourly = [
        Sample(start=t, seconds=3600, ghi=_ghi(t, 3600), temperature=8.0 + 6.0 * math.sin((t % DAY) / DAY * 2 * math.pi - 2.0), cloud_cover=round((1 - _sky(t)) * 100), precipitation=0.4 if _sky(t) < 0.3 else 0.0, snowfall=0.0)
        for t in range(start, hour + 8 * DAY, 3600)
    ]
    batteries = [battery.Battery(name=name, soc=46.0 if index == 0 else 38.0, capacity_kwh=kwh, min_soc=10.0, max_soc=100.0) for index, (name, _kwp, kwh, _facing) in enumerate(DEVICES)]
    inputs = assemble.Inputs(
        now=hour + (now - hour),
        zone=zone,
        latitude=LATITUDE,
        longitude=LONGITUDE,
        pv_model=model,
        load_model=loads,
        quarter_weather=quarter,
        hourly_weather=hourly,
        batteries=batteries,
        settings=normalize_forecast_config({"enabled": True, "latitude": LATITUDE, "longitude": LONGITUDE}),
        errors=scenarios.ErrorModel(),
        today_actual={"pv_kwh": 1.4, "load_kwh": 3.1, "import_kwh": 1.9, "house_import_kwh": 1.6, "export_kwh": 0.2},
        status={"weather_at": hour, "model_fitted_at": model.fitted_at, "model_samples": model.samples, "backfill_done": True, "load_days": loads.days},
        runs=60,
    )
    snapshot = assemble.build(inputs)
    answer = {
        "status": {"schema_version": 1, "state": "ok", "updated_at": now, "problems": {}, "backfill_done": True, "publish": None, "snapshot": snapshot},
        "model": model,
        "quarter": quarter,
        "hourly": hourly,
        "now": now,
    }
    _CACHE.clear()
    _CACHE[hour] = answer
    return answer


def forecast_status(now=None):
    return {"enabled": True, "placed": True, "status": forecast_answers(now)["status"]}


def _grid(start, end, step):
    return list(range(start - start % step, end, step))


def forecast_series(query, now=None):
    """The preview's ``/api/forecast/series`` answer for one view."""

    answers = forecast_answers(now)
    now = answers["now"]
    view = (query.get("view") or ["today"])[0]
    snapshot = answers["status"]["snapshot"]
    if view == "today":
        day = dict(snapshot["days"][0])
        day["start"] = day["end"] - DAY
        grid = _grid(day["start"], day["end"], STEP)
        pv, load, soc, morning = [], [], [], []
        for t in grid:
            past = t < now
            ghi = _ghi(t) * (0.93 + 0.12 * math.sin(t / 2700.0))
            watts = sum(kwp * 0.8 * _facing_factor(t, facing) * ghi for _name, kwp, _kwh, facing in DEVICES)
            pv.append(round(watts, 1) if past else None)
            load.append(round(300 + 200 * math.sin(t / 7000.0) ** 2, 1) if past else None)
            soc.append(round(30 + 40 * max(0.0, math.sin((t - day["start"]) / DAY * math.pi - 0.6)), 1) if past else None)
            morning.append(round(watts * 1.06, 1) if t >= day["start"] + 6 * 3600 else None)
        return {"available": True, "view": "today", "start": day["start"], "end": day["end"], "step_seconds": STEP, "time": grid, "actual": {"pv": pv, "load": load, "soc": soc}, "issued": {"intraday": {"pv": morning, "load": [None] * len(grid), "issued_at": day["start"] + 6 * 3600}, "dayahead": {"pv": [None] * len(grid), "load": [None] * len(grid)}}}
    if view == "weather":
        span = {"24h": (12 * 3600, 12 * 3600, 900), "48h": (DAY, DAY, 900), "7d": (DAY, 6 * DAY, 3600)}.get((query.get("range") or ["48h"])[0], (DAY, DAY, 900))
        start, end = now - span[0], now + span[1]
        grid = _grid(start, end, span[2])
        hourly = {sample.start: sample for sample in answers["hourly"]}

        def hour_of(t):
            return hourly.get(t - t % 3600)

        return {
            "available": True,
            "view": "weather",
            "start": start,
            "end": end,
            "now": now,
            "step_seconds": span[2],
            "time": grid,
            "ghi_forecast": [round(_ghi(t, span[2]), 0) for t in grid],
            "ghi_actual": [round(_ghi(t, span[2]) * (0.9 + 0.15 * math.sin(t / 3000.0)), 0) if t < now else None for t in grid],
            "clear_sky": [round(_ghi(t, span[2], sky=False), 0) for t in grid],
            "temperature": [hour_of(t).temperature if hour_of(t) else None for t in grid],
            "cloud_cover": [hour_of(t).cloud_cover if hour_of(t) else None for t in grid],
            "precipitation": [hour_of(t).precipitation * span[2] / 3600 if hour_of(t) else None for t in grid],
            "snowfall": [0.0 for _t in grid],
        }
    if view == "accuracy":
        days = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}.get((query.get("range") or ["30d"])[0], 30)
        rows = []
        first = now - now % DAY - days * DAY
        for index in range(days):
            start = first + index * DAY
            sky = sun.sky_class(_sky(start + 12 * 3600))
            forecast = round(4 + 9 * _sky(start + 12 * 3600), 2)
            actual = round(forecast * (1 + 0.12 * math.sin(index * 1.7)), 2)
            intraday = round((forecast + actual) / 2, 2)
            excluded = index == days - 9
            rows.append(
                {
                    "date": _iso_date(start),
                    "sky": sky,
                    "excluded": excluded,
                    "pv_actual_kwh": 0.3 if excluded else actual,
                    "pv_dayahead_kwh": forecast,
                    "pv_dayahead_error_percent": None if excluded else round((actual / forecast - 1) * 100, 1),
                    "pv_intraday_kwh": intraday,
                    "pv_intraday_error_percent": None if excluded else round((actual / intraday - 1) * 100, 1),
                }
            )
        errors = [row["pv_dayahead_error_percent"] for row in rows if row["pv_dayahead_error_percent"] is not None]
        morning = [row["pv_intraday_error_percent"] for row in rows if row["pv_intraday_error_percent"] is not None]
        summary = {
            "pv_dayahead": {"days": len(errors), "mean_absolute_percent": round(sum(map(abs, errors)) / len(errors), 1), "bias_percent": round(sum(errors) / len(errors), 1)},
            "pv_intraday": {"days": len(morning), "mean_absolute_percent": round(sum(map(abs, morning)) / len(morning), 1), "bias_percent": round(sum(morning) / len(morning), 1)},
            "load_dayahead": {"days": len(errors), "mean_absolute_percent": 11.4, "bias_percent": -2.1},
        }
        return {"available": True, "view": "accuracy", "range": f"{days}d", "days": rows, "summary": summary}
    if view == "plant":
        model = answers["model"]
        devices = model.devices()
        device = (query.get("device") or [""])[0] or devices[0]
        device = device if device in devices else devices[0]
        inputs = model.inputs.get(device, [pv_model.TOTAL])
        input_name = (query.get("input") or [""])[0] or pv_model.TOTAL
        input_name = input_name if input_name in inputs else inputs[0]
        cells = [
            {"az": az, "el": el, "sky": sky, "k": round(stat.k, 4), "n": stat.n}
            for (az, el, sky), stat in sorted(model.bins.get((device, input_name), {}).items())
            if stat.n >= pv_model.MIN_SAMPLES
        ]
        year = time_year(now)

        def path(stamp):
            points = []
            for t in range(stamp, stamp + DAY, 900):
                position = sun.solar_position(t, LATITUDE, LONGITUDE)
                if position.elevation > 0:
                    points.append([round(position.azimuth, 1), round(position.elevation, 1)])
            return points

        strings = [
            {"input": name, "actual_kwh": 9.1 if name != "solar2" else 4.2, "expected_kwh": 9.3 if name != "solar2" else 6.0, "share": 0.978 if name != "solar2" else 0.7, "low": name == "solar2"}
            for name in inputs
        ]
        return {
            "available": True,
            "view": "plant",
            "model": {"fitted_at": model.fitted_at, "samples": model.samples},
            "devices": devices,
            "device": device,
            "inputs": inputs,
            "input": input_name,
            "cells": cells,
            "max_k": max((cell["k"] for cell in cells), default=None),
            "max_power_w": model.max_power.get((device, input_name)),
            "paths": {"summer": path(calendar.timegm((year, 6, 21, 0, 0, 0))), "winter": path(calendar.timegm((year, 12, 21, 0, 0, 0))), "today": path(now - now % DAY)},
            "strings": strings,
            "excluded_days": [],
        }
    return {"available": False, "reason": "unknown_view"}


def time_year(epoch):
    from datetime import datetime

    return datetime.fromtimestamp(epoch, tz=timezone.utc).year


def _iso_date(epoch):
    from datetime import datetime

    return datetime.fromtimestamp(epoch, tz=timezone.utc).date().isoformat()

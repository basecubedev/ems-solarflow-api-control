# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Synthetic forecast answers for the dashboard preview: the real forecast code over invented history.

A south-east facing installation of two devices at an invented place is
learned from forty synthetic days and forecast for a week of invented
weather, so the Forecast page shows what a running EMS would show without
InfluxDB, Open-Meteo or a device. Its past year of held-back PV and grid
energy, its oldest four months modelled, and its devices' efficiencies are
invented the same way and answered by the dashboard's own code, the battery
calculator included. Deterministic: unless asked otherwise the preview shows
the morning of 18 May 2026.
"""

import calendar
import math
import time
from datetime import datetime, timezone

from ems.config import normalize_forecast_config
from ems.forecast import assemble, battery, efficiency, learning, load_model, pv_model, scenarios, sun, unused
from ems.forecast.weather import Sample

LATITUDE, LONGITUDE = 51.3, 9.5
ZONE_NAME = "Europe/Berlin"
DEVICES = (("Roof East", 1.6, 1.92, 95.0), ("Roof South", 1.2, 1.92, 135.0))
STEP = 900
DAY = 86400
PREVIEW_NOW = calendar.timegm((2026, 5, 18, 7, 40, 0))
MODELLED_DAYS = 120
EFFICIENCY_DAYS = 90
PREVIEW_CONFIG = {
    "devices": [{"name": name, "battery_kwh": kwh, "pv_kwp": kwp, "max_power": 800, "max_charge_power_w": 1000} for name, kwp, kwh, _facing in DEVICES],
    "energy_savings": {"price_per_kwh": 0.32, "currency": "EUR"},
}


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


def _air_temperature(start):
    """A spring day's air temperature, warmest mid-afternoon, a little warmer or cooler from day to day, with a hot day every fifth."""

    hour = (start % DAY) / 3600
    day = start // DAY
    hot = 13.0 if day % 5 == 2 else 0.0
    return round(11.0 + 2.5 * (day % 4) + 7.0 * math.sin((hour - 9.0) / 24 * 2 * math.pi) + hot, 1)


def _history(now):
    slots, irradiance, temperatures = [], {}, {}
    first = now - now % DAY - 40 * DAY
    for start in range(first, now - now % 1800, 1800):
        ghi = _ghi(start, 1800)
        if ghi < 1:
            continue
        irradiance[start] = ghi
        temperatures[start] = _air_temperature(start)
        heat = 1.0 - 0.01 * max(0.0, temperatures[start] - 25.0)
        for name, kwp, _kwh, facing in DEVICES:
            watts = kwp * 0.8 * _facing_factor(start, facing) * ghi * heat
            share = 0.6 if name == "Roof East" else 1.0
            solar = {pv_model.TOTAL: watts}
            if name == "Roof East":
                solar["solar1"] = watts * share
                solar["solar2"] = watts * (1 - share) * (0.7 if start > now - 10 * DAY else 1.0)
            slots.append(pv_model.DeviceSlot(start=start, device=name, solar=solar, soc=55.0, max_soc=100.0, available=1.0))
    return slots, irradiance, temperatures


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
    slots, irradiance, temperatures = _history(hour)
    kwp = {name: value for name, value, _kwh, _facing in DEVICES}
    model = pv_model.fit(slots, irradiance, latitude=LATITUDE, longitude=LONGITUDE, now=hour, kwp=kwp, temperatures=temperatures)
    loads = load_model.fit(_load_samples(hour), zone=zone, now=hour)
    start = hour - hour % DAY - DAY
    quarter = [Sample(start=t, seconds=STEP, model="dwd_icon_d2", ghi=_ghi(t)) for t in range(start, hour + 2 * DAY, STEP)]
    hourly = [
        Sample(start=t, seconds=3600, model="best_match", ghi=_ghi(t, 3600), temperature=8.0 + 6.0 * math.sin((t % DAY) / DAY * 2 * math.pi - 2.0), cloud_cover=round((1 - _sky(t)) * 100), precipitation=0.4 if _sky(t) < 0.3 else 0.0, snowfall=0.0)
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
    if view in ("unused", "efficiency"):
        return history_series(view, query, now)
    snapshot = answers["status"]["snapshot"]
    if view == "today":
        day = dict(snapshot["days"][0])
        day["start"] = day["end"] - DAY
        grid = _grid(day["start"], day["end"], STEP)
        pv, load, soc, morning = [], [], [], []
        made = scenarios.morning_forecast_at(datetime.fromtimestamp(day["start"], tz=_zone()).date(), _zone(), LATITUDE, LONGITUDE)
        for t in grid:
            past = t < now
            ghi = _ghi(t) * (0.93 + 0.12 * math.sin(t / 2700.0))
            watts = sum(kwp * 0.8 * _facing_factor(t, facing) * ghi for _name, kwp, _kwh, facing in DEVICES)
            pv.append(round(watts, 1) if past else None)
            load.append(round(300 + 200 * math.sin(t / 7000.0) ** 2, 1) if past else None)
            soc.append(round(30 + 40 * max(0.0, math.sin((t - day["start"]) / DAY * math.pi - 0.6)), 1) if past else None)
            morning.append(round(watts * 1.06, 1) if t >= made else None)
        return {"available": True, "view": "today", "start": day["start"], "end": day["end"], "step_seconds": STEP, "time": grid, "actual": {"pv": pv, "load": load, "soc": soc}, "issued": {"intraday": {"pv": morning, "load": [None] * len(grid), "issued_at": made}, "dayahead": {"pv": [None] * len(grid), "load": [None] * len(grid)}}}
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
            actual = round(forecast * (1 + 0.25 * math.sin(index * 1.7)), 2)
            intraday = round((forecast + actual) / 2, 2)
            live = round(actual * (1 + 0.05 * math.sin(index * 2.3)), 2)
            load = round(9.5 + 1.5 * math.sin(index * 0.9), 2)
            load_forecast = round(9.5 + 1.2 * math.sin(index * 0.9 + 0.4), 2)
            load_morning = round((load + load_forecast) / 2, 2)
            load_live = round(load * (1 + 0.03 * math.sin(index * 1.3)), 2)
            excluded = index == days - 9
            if index % 6 == 2:
                live = round(actual / 1.3, 2)
            pv_actual = 0.3 if excluded else actual
            learned = round(min(1.0, 0.62 + 0.5 * index / days), 3)
            row = {"date": _iso_date(start), "sky": sky, "excluded": excluded, "pv_actual_kwh": pv_actual, "load_actual_kwh": load}
            for kind, measured, values in (("pv", pv_actual, (forecast, intraday, live)), ("load", load, (load_forecast, load_morning, load_live))):
                for issued, value in zip(("dayahead", "intraday", "latest"), values):
                    row[f"{kind}_{issued}_kwh"] = value
                    row[f"{kind}_{issued}_error_percent"] = None if excluded else round((measured / value - 1) * 100, 1)
                    row[f"{kind}_{issued}_hourly_deviation_kwh"] = round(abs(measured - value) * 1.4 + 0.08 * measured, 2)
                    row[f"{kind}_{issued}_hourly_actual_kwh"] = measured
                    row[f"{kind}_{issued}_learned"] = (round(max(0.0, learned - 0.02), 3) if issued == "dayahead" else learned) if kind == "pv" else None
            rows.append(row)
        from dashboard.forecast_api import accuracy_summary

        return {"available": True, "view": "accuracy", "range": f"{days}d", "days": rows, "summary": accuracy_summary(rows), "learned_day_share": learning.LEARNED_DAY_SHARE}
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
            "learning": learning.progress(model.bins.get((device, input_name), {}), LATITUDE, LONGITUDE, now, model.sky_shares),
            "temperature": learning.temperature_progress(model.temperature.get((device, input_name), {})),
        }
    return {"available": False, "reason": "unknown_view"}


def time_year(epoch):
    from datetime import datetime

    return datetime.fromtimestamp(epoch, tz=timezone.utc).year


def _iso_date(epoch):
    from datetime import datetime

    return datetime.fromtimestamp(epoch, tz=timezone.utc).date().isoformat()


class PreviewHistoryStore:
    """The two reads the dashboard's history views make, answered from invented half-hours and days."""

    forecast_bucket = "preview_forecast"

    def __init__(self, half_hours, stats):
        self.half_hours = half_hours
        self.stats = stats

    def flows(self, start, stop):
        return [half_hour for half_hour in self.half_hours if start <= half_hour.start < stop]

    def efficiency(self, start, stop):
        return [item for item in self.stats if start <= int(item.day) < stop]


def _year_half_hours(stop):
    """A year of half-hours before ``stop``: a sunny summer that fills the batteries by noon and exports, a winter that imports."""

    half_hours = []
    start = stop - 365 * DAY
    for slot_start in range(start, stop, 1800):
        day_index = (slot_start - start) // DAY
        summer = 0.5 + 0.5 * math.cos((time.gmtime(slot_start).tm_yday - 172) / 365.0 * 2 * math.pi)
        hour = ((slot_start + 3600) % DAY) / 3600.0
        sun_shape = max(0.0, math.sin((hour - 6.0) / 14.0 * math.pi)) if 6.0 <= hour <= 20.0 else 0.0
        sky = _sky(slot_start)
        surplus = max(0.0, 900.0 * summer * sun_shape * (0.4 + 0.6 * sky) - 250.0) * 0.5 if 11.0 <= hour <= 17.0 else 0.0
        night = 0.0 if 7.0 <= hour <= 19.0 else (140.0 + 90.0 * (1.0 - summer)) * 0.5
        evening = 160.0 * 0.5 if 19.0 <= hour <= 23.0 else 0.0
        modelled = day_index < MODELLED_DAYS
        common = {"import_wh": night + evening * (1.0 - summer), "output_wh": 180.0 * sun_shape * 0.5, "charge_wh": 300.0 * sun_shape * (1.0 - summer) * 0.5}
        if modelled:
            half_hours.append(unused.HalfHour(start=slot_start, surplus_wh=surplus, modelled=True, **common))
        else:
            half_hours.append(unused.HalfHour(start=slot_start, unused_full_wh=surplus * 0.6, export_wh=surplus * 0.4, unused_limit_wh=surplus * 0.1 * summer, **common))
    return half_hours


def _efficiency_stats(stop, zone):
    """``DayStats`` of two devices over ``EFFICIENCY_DAYS``, from windows of a device that needs 1.05 W in and 18 W besides per W out."""

    from datetime import datetime

    windows = []
    for index, (name, _kwp, _kwh, _facing) in enumerate(DEVICES):
        for start in range(stop - EFFICIENCY_DAYS * DAY, stop, 1800):
            hour = ((start + 3600) % DAY) / 3600.0
            wobble = 1.0 + 0.04 * math.sin(start / 7919.0 + index)
            if 9.0 <= hour < 16.0:
                out = 120.0 + 420.0 * abs(math.sin(start / 3600.0))
                windows.append(efficiency.Window(start=start, device=name, solar=(1.05 * out + 18.0) * wobble, output=out, grid_input=0.0, flow=0.0))
            elif 7.0 <= hour < 9.0:
                solar = 150.0 + 300.0 * abs(math.sin(start / 5400.0))
                windows.append(efficiency.Window(start=start, device=name, solar=solar, output=0.0, grid_input=0.0, flow=0.955 * solar / wobble))
            elif 19.0 <= hour or hour < 1.0:
                out = 90.0 + 260.0 * abs(math.sin(start / 4800.0))
                windows.append(efficiency.Window(start=start, device=name, solar=0.0, output=out, grid_input=0.0, flow=-(1.04 * out + 17.0) * wobble))
            else:
                windows.append(efficiency.Window(start=start, device=name, solar=0.0, output=0.0, grid_input=0.0, flow=-3.2))

    def day_of(epoch):
        local = datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone)
        return str(int(datetime(local.year, local.month, local.day, tzinfo=zone).timestamp()))

    return list(efficiency.day_stats(windows, day_of).values())


_HISTORY_CACHE = {}


def history_store(now=None):
    """The invented history up to the preview day's midnight, cached per day."""

    from datetime import datetime

    now = int(now if now is not None else PREVIEW_NOW)
    zone = _zone()
    local = datetime.fromtimestamp(now, tz=timezone.utc).astimezone(zone)
    stop = int(datetime(local.year, local.month, local.day, tzinfo=zone).timestamp())
    if stop not in _HISTORY_CACHE:
        _HISTORY_CACHE.clear()
        _HISTORY_CACHE[stop] = PreviewHistoryStore(_year_half_hours(stop), _efficiency_stats(stop, zone))
    return _HISTORY_CACHE[stop]


def history_series(view, query, now=None):
    """The preview's ``unused`` and ``efficiency`` views, from the dashboard's own code."""

    from dashboard.forecast_api import efficiency_series, unused_series

    answers = forecast_answers(now)
    store = history_store(answers["now"])
    status = answers["status"]
    if view == "unused":
        return {"available": True, "view": view, **unused_series(store, PREVIEW_CONFIG, status, answers["now"])}
    return {"available": True, "view": view, **efficiency_series(store, PREVIEW_CONFIG, status, (query.get("range") or ["30d"])[0], answers["now"])}


def forecast_calculator(query, now=None):
    """The preview's ``/api/forecast/calculator`` answer, from the dashboard's own code."""

    from dashboard.forecast_api import _zone as status_zone
    from dashboard.forecast_api import calculator_answer

    answers = forecast_answers(now)
    return calculator_answer(history_store(answers["now"]), PREVIEW_CONFIG, status_zone(answers["status"]), query, answers["now"])

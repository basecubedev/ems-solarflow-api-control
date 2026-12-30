# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the dashboard's Forecast page reads: the last forecast, and the series behind its views.

``/api/forecast`` answers the forecast's status file as the EMS wrote it.
``/api/forecast/series`` reads InfluxDB for the views the snapshot does not
carry: today's actual PV, load and charge beside what was forecast for it,
the weather (forecast, what the satellites saw, the cloudless sky), the
forecast's accuracy per day, the learned model of one PV input with the
sun's paths, the past year's held-back PV and grid energy by month, and the
devices' measured efficiencies. ``/api/forecast/calculator`` replays that
year with one more battery (``ems.forecast.calculator``). Read-only; nothing
here writes.

Import-side-effect-free.
"""

import json
import math
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ems.forecast import calculator, efficiency, learning, pv_model, sun, unused
from ems.forecast.store import ISSUED_DAYAHEAD, ISSUED_INTRADAY, ISSUED_LATEST, ForecastStore, epoch_of, flux_time, number_or_none
from ems.forecast.weather import on_grid, place_tag
from ems.forecast.worker import HISTORY_DAYS, devices_from_config, half_hour_irradiance, half_hour_temperature
from ems.paths import BASE_DIR, configured_forecast_status_path

VIEWS = ("today", "weather", "accuracy", "plant", "unused", "efficiency")
EFFICIENCY_RANGES = {"30d": 30, "90d": 90, "365d": 365}
MEASURED_EFFICIENCY_DAYS = 90
STEPS_CACHE_SECONDS = 600
CURVE_CACHE_SIZE = 32
_STEPS_CACHE = {}
_CURVE_CACHE = {}
WEATHER_RANGES = {"24h": (12 * 3600, 12 * 3600, 900), "48h": (24 * 3600, 24 * 3600, 900), "7d": (24 * 3600, 6 * 86400, 3600)}
ACCURACY_RANGES = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}
SCORED_FORECASTS = (ISSUED_DAYAHEAD, ISSUED_INTRADAY, ISSUED_LATEST)
STEP_SECONDS = 900
STRING_CHECK_DAYS = 14
UNDERPERFORMING_SHARE = 0.8
EMPTY_INPUT_PEAK_W = 5.0


def read_config(config_path):
    if not (config_path and os.path.exists(config_path)):
        return None
    try:
        with open(config_path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def read_runtime(runtime_state_path):
    """The runtime state's data as the EMS takes it, its last good copy standing in for a file it cannot read; None where there is none."""

    from ems.runtime_state import read_runtime_data

    return read_runtime_data(runtime_state_path) if runtime_state_path else None


def forecast_settings(config, runtime_data=None):
    """The forecast's settings as the EMS reads them: the runtime state's operating values over the config's."""

    from ems.config import forecast_over

    return forecast_over((config or {}).get("forecast"), runtime_data)


def status_payload(config_path, runtime_state_path):
    """The forecast as the EMS wrote it, with whether it is switched on and placed."""

    config = read_config(config_path)
    settings = forecast_settings(config, read_runtime(runtime_state_path))
    status = None
    if runtime_state_path:
        try:
            with open(configured_forecast_status_path(config, runtime_state_path, BASE_DIR), encoding="utf-8") as handle:
                status = json.load(handle)
        except (OSError, ValueError):
            status = None
    return {
        "enabled": bool(settings["enabled"]),
        "placed": settings["latitude"] is not None and settings["longitude"] is not None,
        "status": status if isinstance(status, dict) else None,
    }


def _zone(status):
    name = ((status or {}).get("snapshot") or {}).get("zone")
    try:
        return ZoneInfo(name) if name else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _midnight(epoch, zone, days=0):
    local = datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone)
    return int((datetime(local.year, local.month, local.day, tzinfo=zone) + timedelta(days=days)).timestamp())


def _grid(start, end, step):
    return list(range(start - start % step, end, step))


def _place(values, grid, step):
    index = {stamp: position for position, stamp in enumerate(grid)}
    result = [None] * len(grid)
    for stamp, value in values.items():
        slot = stamp - stamp % step
        if slot in index and value is not None:
            result[index[slot]] = round(value, 2)
    return result


def flux_string(text):
    """``text`` as the inside of a Flux string literal."""

    return str(text).replace("\\", "\\\\").replace('"', '\\"').replace("${", "\\${")


def _device_weights(config):
    weights = {}
    for entry in (config or {}).get("devices") or []:
        if isinstance(entry, dict) and entry.get("name"):
            weights[str(entry["name"])] = max(0.0, number_or_none(str(entry.get("battery_kwh"))) or 0.0)
    return weights


def today_series(store, config, status, device, now):
    """Today's actual PV, load and charge beside the forecasts issued for today, on a quarter-hour grid."""

    zone = _zone(status)
    start = _midnight(now, zone)
    end = _midnight(now, zone, 1)
    grid = _grid(start, end, STEP_SECONDS)
    if device not in _device_weights(config):
        device = None
    device_filter = f' and r.device == "{flux_string(device)}"' if device else ""
    flux = f'''devices = from(bucket: "{store.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(min(now, end))})
  |> filter(fn: (r) => r._measurement == "zendure_device" and (r._field == "solar" or r._field == "soc"){device_filter})
  |> aggregateWindow(every: 15m, fn: mean, createEmpty: false, timeSrc: "_start")
  |> keep(columns: ["_time", "_field", "_value", "device"])
meter = from(bucket: "{store.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(min(now, end))})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "house_load")
  |> aggregateWindow(every: 15m, fn: mean, createEmpty: false, timeSrc: "_start")
  |> keep(columns: ["_time", "_field", "_value"])
union(tables: [devices, meter])'''
    pv = defaultdict(float)
    load = {}
    soc_sum = defaultdict(float)
    soc_weight = defaultdict(float)
    weights = _device_weights(config)
    for row in store.query(flux):
        value = number_or_none(row.get("_value"))
        if value is None or not row.get("_time"):
            continue
        stamp = epoch_of(row["_time"])
        field = row.get("_field")
        if field == "solar":
            pv[stamp] += value
        elif field == "house_load":
            load[stamp] = value
        elif field == "soc":
            weight = weights.get(row.get("device"), 0.0) or 1.0
            soc_sum[stamp] += value * weight
            soc_weight[stamp] += weight
    soc = {stamp: soc_sum[stamp] / soc_weight[stamp] for stamp in soc_sum if soc_weight[stamp] > 0}
    issued = {}
    for kind in (ISSUED_INTRADAY, ISSUED_DAYAHEAD):
        flux = f'''from(bucket: "{store.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(end)})
  |> filter(fn: (r) => r._measurement == "forecast_curve" and r.issued == "{kind}" and (r._field == "pv_p50" or r._field == "load_p50"))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        curves = {"pv": {}, "load": {}}
        for row in store.query(flux):
            if not row.get("_time"):
                continue
            stamp = epoch_of(row["_time"])
            curves["pv"][stamp] = number_or_none(row.get("pv_p50"))
            curves["load"][stamp] = number_or_none(row.get("load_p50"))
        issued[kind] = {key: _place(values, grid, STEP_SECONDS) for key, values in curves.items()}
    flux = f'''from(bucket: "{store.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(end)})
  |> filter(fn: (r) => r._measurement == "forecast_day" and r._field == "issued_at")
  |> last()
  |> keep(columns: ["_value", "issued"])'''
    for row in store.query(flux):
        made = number_or_none(row.get("_value"))
        if row.get("issued") in issued and made is not None:
            issued[row["issued"]]["issued_at"] = int(made)
    return {
        "start": start,
        "end": end,
        "step_seconds": STEP_SECONDS,
        "time": grid,
        "actual": {
            "pv": _place(dict(pv), grid, STEP_SECONDS),
            "load": None if device else _place(load, grid, STEP_SECONDS),
            "soc": _place(soc, grid, STEP_SECONDS),
        },
        "issued": issued,
    }


def weather_series(store, settings, range_name, now):
    """Forecast and seen irradiance, the cloudless sky and the conditions around now."""

    before, after, step = WEATHER_RANGES.get(range_name, WEATHER_RANGES["48h"])
    start = now - before
    end = now + after
    grid = _grid(start, end, step)
    place = {"place": place_tag(settings["latitude"], settings["longitude"]) or ""}
    forecast_fine = store.weather("weather_forecast", start - 3600, end, {"series": "fine", **place})
    forecast_hours = store.weather("weather_forecast", start - 3600, end, {"series": "hourly", **place})
    actual = store.weather("weather_actual", start - 3600, min(now, end), place)

    def mean_by_slot(samples, attribute):
        sums = defaultdict(float)
        weights = defaultdict(float)
        for sample in samples:
            value = getattr(sample, attribute)
            if value is None:
                continue
            slot = sample.start - sample.start % step
            covered = min(sample.seconds, step)
            sums[slot] += value * covered
            weights[slot] += covered
        return {slot: sums[slot] / weights[slot] for slot in sums if weights[slot] > 0}

    fine = mean_by_slot(forecast_fine, "ghi") if step <= 900 else {}
    hourly = {}
    for sample in forecast_hours:
        for slot in range(sample.start, sample.start + sample.seconds, step):
            hourly.setdefault("ghi", {})[slot] = sample.ghi
            hourly.setdefault("temperature", {})[slot] = sample.temperature
            hourly.setdefault("cloud_cover", {})[slot] = sample.cloud_cover
            hourly.setdefault("precipitation", {})[slot] = None if sample.precipitation is None else sample.precipitation * step / 3600
            hourly.setdefault("snowfall", {})[slot] = None if sample.snowfall is None else sample.snowfall * step / 3600
    ghi_forecast = {**hourly.get("ghi", {}), **fine}
    clear = {}
    located = on_grid(settings)
    if located["latitude"] is not None and located["longitude"] is not None:
        for slot in grid:
            position = sun.solar_position(slot + step / 2, located["latitude"], located["longitude"])
            clear[slot] = sun.clear_sky_ghi(position.elevation)
    return {
        "start": start,
        "end": end,
        "now": now,
        "step_seconds": step,
        "time": grid,
        "ghi_forecast": _place(ghi_forecast, grid, step),
        "ghi_actual": _place(mean_by_slot(actual, "ghi"), grid, step),
        "clear_sky": _place(clear, grid, step),
        "temperature": _place(hourly.get("temperature", {}), grid, step),
        "cloud_cover": _place(hourly.get("cloud_cover", {}), grid, step),
        "precipitation": _place(hourly.get("precipitation", {}), grid, step),
        "snowfall": _place(hourly.get("snowfall", {}), grid, step),
    }


def accuracy_series(store, range_name, now):
    """Per past day: what was forecast the evening before, that morning and live, and what came; with the energy-weighted errors.

    The live forecast is each quarter hour as the forecast last had it before
    it ended, scored by the same rules as the two kept ones.

    A range's deviation is the sum of the days' distances between forecast
    and readings divided by the energy that came, so a day counts by its
    energy; its tendency is what came less what was forecast, of what came;
    hour by hour the same over the hours both the kept curve and the readings
    hold. A day left out of the learning counts in none of them.
    """

    days = ACCURACY_RANGES.get(range_name, ACCURACY_RANGES["30d"])
    flux = f'''from(bucket: "{store.forecast_bucket}")
  |> range(start: -{days * 86400 + 86400}s)
  |> filter(fn: (r) => r._measurement == "forecast_accuracy")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
    by_date = {}
    for row in store.query(flux):
        date = row.get("date")
        kind = row.get("kind")
        issued = row.get("issued")
        if not date or kind not in ("pv", "load") or issued not in SCORED_FORECASTS or row.get("unscored") == "true":
            continue
        entry = by_date.setdefault(date, {"date": date, "sky": row.get("sky"), "excluded": False})
        entry[f"{kind}_actual_kwh"] = number_or_none(row.get("actual_kwh"))
        entry[f"{kind}_{issued}_kwh"] = number_or_none(row.get("forecast_kwh"))
        entry[f"{kind}_{issued}_error_percent"] = number_or_none(row.get("error_percent"))
        entry[f"{kind}_{issued}_hourly_deviation_kwh"] = number_or_none(row.get("hourly_deviation_kwh"))
        entry[f"{kind}_{issued}_hourly_actual_kwh"] = number_or_none(row.get("hourly_actual_kwh"))
        entry[f"{kind}_{issued}_learned"] = number_or_none(row.get("learned_share"))
        if row.get("excluded") == "true":
            entry["excluded"] = True
    rows = sorted(by_date.values(), key=lambda item: item["date"])[-days:]
    return {"range": range_name, "days": rows, "summary": accuracy_summary(rows), "learned_day_share": learning.LEARNED_DAY_SHARE}


def accuracy_summary(rows):
    """Each scored forecast's range over the days not left out; a PV forecast's also apart over the days it had learned (``learning.LEARNED_DAY_SHARE`` or more of the day from its own bins) and the days it was still learning."""

    kept = [row for row in rows if not row["excluded"]]
    summary = {}
    for kind in ("pv", "load"):
        for issued in SCORED_FORECASTS:
            entry = weighted_errors(kept, kind, issued)
            if entry is None:
                continue
            if kind == "pv":
                shares = [(row, row.get(f"pv_{issued}_learned")) for row in kept]
                entry["learned"] = weighted_errors([row for row, share in shares if share is not None and share >= learning.LEARNED_DAY_SHARE], kind, issued)
                entry["learning"] = weighted_errors([row for row, share in shares if share is not None and share < learning.LEARNED_DAY_SHARE], kind, issued)
            summary[f"{kind}_{issued}"] = entry
    return summary


def _percent_of(part, whole):
    return round(part / whole * 100.0, 1) if whole and whole > 0 else None


def weighted_errors(rows, kind, issued):
    """One forecast's range: its days, the deviation in kWh and of what came, its tendency and its hourly deviation."""

    pairs = [
        (row[f"{kind}_{issued}_kwh"], row[f"{kind}_actual_kwh"])
        for row in rows
        if row.get(f"{kind}_{issued}_kwh") is not None and row.get(f"{kind}_actual_kwh") is not None
    ]
    if not pairs:
        return None
    forecast = sum(value for value, _actual in pairs)
    actual = sum(value for _forecast, value in pairs)
    deviation = sum(abs(value - forecast_kwh) for forecast_kwh, value in pairs)
    hours = [
        (row[f"{kind}_{issued}_hourly_deviation_kwh"], row[f"{kind}_{issued}_hourly_actual_kwh"])
        for row in rows
        if row.get(f"{kind}_{issued}_hourly_actual_kwh") and row.get(f"{kind}_{issued}_hourly_deviation_kwh") is not None
    ]
    hourly_actual = sum(value for _deviation, value in hours)
    return {
        "days": len(pairs),
        "deviation_kwh": round(deviation, 2),
        "actual_kwh": round(actual, 2),
        "mean_absolute_percent": _percent_of(deviation, actual),
        "bias_percent": _percent_of(actual - forecast, actual),
        "hourly_days": len(hours),
        "hourly_percent": _percent_of(sum(value for value, _actual in hours), hourly_actual),
    }


def _sun_path(settings, day_start):
    located = on_grid(settings)
    path = []
    for stamp in range(day_start, day_start + 86400, 900):
        position = sun.solar_position(stamp, located["latitude"], located["longitude"])
        if position.elevation > 0:
            path.append([round(position.azimuth, 1), round(position.elevation, 1)])
    return path


def plant_series(store, settings, device, input_name, now):
    """The learned table of one PV input, the sun's paths over it, and how each input did lately against it.

    An input whose learned peak stays at ``EMPTY_INPUT_PEAK_W`` or below has
    no panel on it (a device reports an empty input as 0 W): it is neither
    offered nor checked, and the device's whole output stands in for it.
    """

    model = store.read_model(seconds_back=14 * 86400)
    if model is None:
        return {"model": None}
    devices = model.devices()
    device = device if device in devices else (devices[0] if devices else None)
    inputs = [
        name
        for name in (model.inputs.get(device, [pv_model.TOTAL]) if device else [])
        if name == pv_model.TOTAL or (model.max_power.get((device, name)) or 0.0) > EMPTY_INPUT_PEAK_W
    ]
    input_name = input_name if input_name in inputs else (pv_model.TOTAL if pv_model.TOTAL in inputs else (inputs[0] if inputs else pv_model.TOTAL))
    table = model.bins.get((device, input_name), {})
    cells = [
        {"az": az, "el": el, "sky": sky, "k": round(stat.k, 4), "n": stat.n}
        for (az, el, sky), stat in sorted(table.items())
        if stat.n >= pv_model.MIN_SAMPLES
    ]
    paths = {}
    progress = None
    if settings["latitude"] is not None and settings["longitude"] is not None:
        progress = learning.progress(table, settings["latitude"], settings["longitude"], now, model.sky_shares)
        year = datetime.fromtimestamp(now, tz=timezone.utc).year
        for name, (month, day) in (("summer", (6, 21)), ("winter", (12, 21))):
            paths[name] = _sun_path(settings, int(datetime(year, month, day, tzinfo=timezone.utc).timestamp()))
        paths["today"] = _sun_path(settings, now - now % 86400)
    strings = []
    if device:
        start = now - STRING_CHECK_DAYS * 86400
        slots = [slot for slot in store.device_slots(start, now) if slot.device == device]
        place = place_tag(settings["latitude"], settings["longitude"]) or ""
        irradiance = half_hour_irradiance(store.weather("weather_actual", start, now, {"place": place}))
        temperatures = half_hour_temperature(store.weather("weather_temperature", start, now, {"place": place}))
        for name in inputs:
            delivered = expected = 0.0
            for slot in slots:
                watts = slot.solar.get(name)
                ghi = irradiance.get(slot.start)
                if watts is None or ghi is None or pv_model.learnable(slot, model.charge_ceilings.get(device)) is not None:
                    continue
                forecast, source = model.power(device, name, slot.start, 1800, ghi, temperatures.get(slot.start))
                if forecast is None or source == pv_model.SOURCE_KWP:
                    continue
                delivered += watts / 2000.0
                expected += forecast / 2000.0
            share = delivered / expected if expected > 0.5 else None
            strings.append(
                {
                    "input": name,
                    "actual_kwh": round(delivered, 2),
                    "expected_kwh": round(expected, 2),
                    "share": None if share is None else round(share, 3),
                    "low": share is not None and share < UNDERPERFORMING_SHARE and name != pv_model.TOTAL,
                }
            )
    excluded = model.excluded_days.get(device, {}) if device else {}
    return {
        "model": {"fitted_at": model.fitted_at, "samples": model.samples},
        "devices": devices,
        "device": device,
        "inputs": inputs,
        "input": input_name,
        "cells": cells,
        "max_k": max((cell["k"] for cell in cells), default=None),
        "max_power_w": model.max_power.get((device, input_name)),
        "paths": paths,
        "strings": strings,
        "excluded_days": sorted(int(day) for day in excluded),
        "learning": progress,
        "temperature": learning.temperature_progress(model.temperature.get((device, input_name), {})),
    }


def series_payload(provider, config_path, runtime_state_path, query, now=None):
    """The series of one view, or why there are none."""

    now = int(now if now is not None else time.time())
    config = read_config(config_path)
    settings = forecast_settings(config, read_runtime(runtime_state_path))
    if not settings["enabled"]:
        return {"available": False, "reason": "disabled"}
    if provider is None:
        return {"available": False, "reason": "not_configured"}
    view = (query.get("view") or ["today"])[0]
    if view not in VIEWS:
        return {"available": False, "reason": "unknown_view"}
    store = ForecastStore(provider.client(), provider.config)
    status = status_payload(config_path, runtime_state_path)["status"]
    device = (query.get("device") or [""])[0] or None
    if view == "today":
        data = today_series(store, config, status, device, now)
    elif view == "weather":
        data = weather_series(store, settings, (query.get("range") or ["48h"])[0], now)
    elif view == "accuracy":
        data = accuracy_series(store, (query.get("range") or ["30d"])[0], now)
    elif view == "plant":
        data = plant_series(store, settings, device, (query.get("input") or [""])[0] or None, now)
    elif view == "unused":
        data = unused_series(store, config, status, now)
    else:
        data = efficiency_series(store, config, status, (query.get("range") or ["30d"])[0], now)
    return {"available": True, "view": view, **data}


def _local_keys(zone):
    def day_of(epoch):
        return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone).strftime("%Y-%m-%d")

    def month_of(epoch):
        return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone).strftime("%Y-%m")

    return day_of, month_of


def _year(zone, now):
    return _midnight(now, zone, -HISTORY_DAYS), _midnight(now, zone)


def _configured(config):
    return devices_from_config(config or {})


def _efficiency_summaries(store, config, start, stop):
    names = {device.name for device in _configured(config)}
    stats = [item for item in store.efficiency(start, stop) if item.device in names]
    by_device = defaultdict(list)
    for item in stats:
        by_device[item.device].append(item)
    return {name: efficiency.summarize(items) for name, items in sorted(by_device.items())}, efficiency.summarize(stats)


def _prices(config):
    savings = (config or {}).get("energy_savings") or {}
    price = number_or_none(str(savings.get("price_per_kwh"))) if savings.get("price_per_kwh") is not None else None
    return {"price_per_kwh": max(0.0, price or 0.0), "currency": str(savings.get("currency") or "EUR")}


def calculator_defaults(store, config, now):
    """What the calculator starts from: each scenario's defaults, the devices' limits, the measured efficiencies and the price."""

    devices = [device for device in _configured(config) if device.battery_kwh > 0] or _configured(config)
    pack_limits = max(((device.charge_limit_w, device.discharge_limit_w) for device in devices), default=(1000.0, 800.0))
    _per_device, overall = _efficiency_summaries(store, config, now - MEASURED_EFFICIENCY_DAYS * 86400, now)
    return {
        "scenarios": {kind: {**values, **({"charge_w": pack_limits[0], "discharge_w": pack_limits[1]} if kind == "pack" else {})} for kind, values in calculator.DEFAULTS.items()},
        "measured": efficiency.measured_battery(overall),
        "bounds": {name: list(bounds) for name, bounds in calculator.BOUNDS.items()},
        **_prices(config),
    }


def unused_series(store, config, status, now):
    """The past year by month: held-back PV, export, import and how much of it is modelled; with the calculator's defaults."""

    zone = _zone(status)
    start, stop = _year(zone, now)
    half_hours = store.flows(start, stop)
    _day_of, month_of = _local_keys(zone)
    months = unused.month_totals(half_hours, month_of)
    rows = [{"month": month, **{key: round(value, 2) if isinstance(value, float) else value for key, value in entry.items()}} for month, entry in sorted(months.items())]
    totals = {unused.kwh_name(name): round(sum(half_hour.energies()[name] for half_hour in half_hours) / 1000.0, 1) for name in unused.ENERGY_FIELDS}
    modelled = sum(1 for half_hour in half_hours if half_hour.modelled)
    return {
        "range": "365d",
        "start": start,
        "stop": stop,
        "months": rows,
        "totals": totals,
        "coverage": {"days": round(len(half_hours) / 48.0, 1), "measured_days": round((len(half_hours) - modelled) / 48.0, 1), "modelled_days": round(modelled / 48.0, 1), "year_days": HISTORY_DAYS},
        "defaults": calculator_defaults(store, config, now),
    }


def efficiency_series(store, config, status, range_name, now):
    """Each configured device's measured efficiencies over the range, and all devices together."""

    days = EFFICIENCY_RANGES.get(range_name, EFFICIENCY_RANGES["30d"])
    zone = _zone(status)
    stop = _midnight(now, zone)
    per_device, overall = _efficiency_summaries(store, config, _midnight(now, zone, -days), stop)
    return {"range": range_name if range_name in EFFICIENCY_RANGES else "30d", "devices": per_device, "all": overall}


def _number(query, name):
    values = query.get(name) or []
    if not values:
        return None
    try:
        number = float(values[0])
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _steps(store, zone, now):
    start, stop = _year(zone, now)
    key = (store.forecast_bucket, start, stop, str(zone))
    cached = _STEPS_CACHE.get(key)
    if cached is not None and now - cached[0] < STEPS_CACHE_SECONDS:
        return cached[1]
    day_of, month_of = _local_keys(zone)
    steps = calculator.prepare(store.flows(start, stop), day_of, month_of)
    _STEPS_CACHE.clear()
    _CURVE_CACHE.clear()
    _STEPS_CACHE[key] = (now, steps)
    return steps


def calculator_payload(provider, config_path, runtime_state_path, query, now=None):
    """One more battery replayed over the past year: the request's scenario and prices, or why there is no answer."""

    now = int(now if now is not None else time.time())
    config = read_config(config_path)
    settings = forecast_settings(config, read_runtime(runtime_state_path))
    if not settings["enabled"]:
        return {"available": False, "reason": "disabled"}
    if provider is None:
        return {"available": False, "reason": "not_configured"}
    store = ForecastStore(provider.client(), provider.config)
    zone = _zone(status_payload(config_path, runtime_state_path)["status"])
    return calculator_answer(store, config, zone, query, now)


def calculator_answer(store, config, zone, query, now):
    """The calculator's answer from a store of the past year's half-hours."""

    steps = _steps(store, zone, now)
    if not steps:
        return {"available": False, "reason": "no_history"}
    devices = [device for device in _configured(config) if device.battery_kwh > 0] or _configured(config)
    limits = max(((device.charge_limit_w, device.discharge_limit_w) for device in devices), default=(1000.0, 800.0))
    kind = (query.get("scenario") or ["pack"])[0]
    names = ("capacity_kwh", "efficiency", "running_loss_w", "standby_w", "charge_w", "discharge_w")
    scenario = calculator.scenario_from(kind, {name: _number(query, name) for name in names}, limits, share=1.0 / max(1, len(devices)))
    configured_prices = _prices(config)

    def priced(name, default):
        value = _number(query, name)
        return calculator.clamp(name, value) if value is not None else default

    prices = calculator.Prices(
        price_per_kwh=priced("price_per_kwh", configured_prices["price_per_kwh"]),
        feed_in_per_kwh=priced("feed_in_per_kwh", 0.0),
        battery_price=priced("battery_price", 0.0),
        lifetime_years=priced("lifetime_years", 15.0),
    )
    with_curve = (query.get("curve") or ["1"])[0] != "0"
    result = calculator.calculate(steps, scenario, prices, with_curve=False)
    if with_curve:
        key = (id(steps), tuple(sorted({**scenario.__dict__, "capacity_kwh": 0}.items())), tuple(sorted(prices.__dict__.items())))
        cached = _CURVE_CACHE.get(key)
        if cached is None:
            cached = calculator.curve(steps, scenario, prices)
            if len(_CURVE_CACHE) >= CURVE_CACHE_SIZE:
                _CURVE_CACHE.clear()
            _CURVE_CACHE[key] = cached
        result["curve"], result["knee_kwh"] = cached
    return {"available": True, "currency": configured_prices["currency"], **result}

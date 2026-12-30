# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""One forecast: the learned models and the weather put together into the snapshot everything else reads.

Quarter-hour steps from now to the end of the seventh local day. The first
two days use the forecast's quarter hours where it has them; later steps (and
gaps) take its hourly values and count as coarse, as do quarter hours only
``best_match`` gave, whichever model it draws on. The status names the weather
models the steps came from (``weather_models``). Each step gets each
device's PV from the PV model, the house's load from the load model and its
day's temperature, and the batteries are run through it (``scenarios``).

The snapshot (``SCHEMA_VERSION``) is the one source for the dashboard, MQTT,
emsctl and diagnose. Times are epoch seconds; the local zone is named beside
them.

Import-side-effect-free.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ems.forecast import battery as battery_module
from ems.forecast import pv_model as pv_model_module
from ems.forecast import scenarios, sun
from ems.forecast.weather import FALLBACK_MODEL, WEATHER_MODELS

SCHEMA_VERSION = 1
STEP_SECONDS = 900
DAYS = 7
FINE_DAYS = 2
CURVE_HOURS = 48
ATTRIBUTION = "Weather data by Open-Meteo.com, CC BY 4.0, processed by the EMS"
ATTRIBUTION_URL = "https://open-meteo.com/"
LEVEL_POOR, LEVEL_FAIR, LEVEL_GOOD, LEVEL_EXCELLENT = 0, 1, 2, 3
FLOW_KEYS = ("home_from_pv", "battery_charge", "surplus", "battery_discharge", "import")


@dataclass
class Inputs:
    """Everything one forecast is made of."""

    now: int
    zone: object
    latitude: float
    longitude: float
    pv_model: object
    load_model: object
    quarter_weather: list
    hourly_weather: list
    batteries: list
    settings: dict
    errors: scenarios.ErrorModel = field(default_factory=scenarios.ErrorModel)
    today_actual: dict = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    runs: int = scenarios.RUNS
    devices: list | None = None


def _local_midnight(epoch, zone, days_ahead=0):
    local = datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone)
    midnight = datetime(local.year, local.month, local.day, tzinfo=zone) + timedelta(days=days_ahead)
    return int(midnight.timestamp())


def _local_date(epoch, zone):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(zone).date()


def _weather_by_step(inputs, starts):
    quarter = {sample.start: sample for sample in inputs.quarter_weather if sample.seconds == STEP_SECONDS}
    hourly = sorted(inputs.hourly_weather, key=lambda sample: sample.start)
    steps = []
    position = 0
    for start in starts:
        while position + 1 < len(hourly) and hourly[position + 1].start <= start:
            position += 1
        hour = hourly[position] if hourly and hourly[position].start <= start < hourly[position].start + hourly[position].seconds else None
        fine = quarter.get(start)
        quarter_value = fine is not None and fine.ghi is not None
        ghi = fine.ghi if quarter_value else (hour.ghi if hour is not None else None)
        source = fine if quarter_value else hour
        steps.append(
            {
                "ghi": ghi,
                "fine": quarter_value and fine.model != FALLBACK_MODEL,
                "model": source.model if source is not None else "",
                "temperature": hour.temperature if hour is not None else None,
                "cloud_cover": hour.cloud_cover if hour is not None else None,
                "precipitation": hour.precipitation if hour is not None else None,
                "snowfall": hour.snowfall if hour is not None else None,
            }
        )
    return steps


def _weather_models(starts, steps):
    """The models the steps' weather came from, as runs ``{model, name, km, start, end}`` in time order."""

    runs = []
    for start, step in zip(starts, steps):
        model = step.get("model")
        if not model:
            continue
        if runs and runs[-1]["model"] == model and runs[-1]["end"] == start:
            runs[-1]["end"] = start + STEP_SECONDS
            continue
        known = WEATHER_MODELS.get(model)
        runs.append(
            {
                "model": model,
                "name": known.name if known else model,
                "km": known.km if known else None,
                "start": start,
                "end": start + STEP_SECONDS,
            }
        )
    return runs


def _round(value, digits=2):
    return None if value is None else round(float(value), digits)


def _window(starts, flags, step):
    """The first run of consecutive flagged steps as ``{start, end}``, or ``None``."""

    begin = None
    for index, flagged in enumerate(flags):
        if flagged and begin is None:
            begin = starts[index]
        elif not flagged and begin is not None:
            return {"start": begin, "end": starts[index]}
    if begin is not None:
        return {"start": begin, "end": starts[-1] + step}
    return None


def _level(full_probability, surplus_after_full, settings):
    """The day level from the chance of a full battery and the surplus of the runs that got full."""

    if full_probability is None:
        return None
    if full_probability < settings["level_unlikely_probability"]:
        return LEVEL_POOR
    if full_probability < settings["level_full_probability"]:
        return LEVEL_FAIR
    if (scenarios.quantile(surplus_after_full, 0.5) or 0.0) >= settings["level_surplus_kwh"]:
        return LEVEL_EXCELLENT
    return LEVEL_GOOD


def _quantiles(values, digits=2):
    return {
        "p10": _round(scenarios.quantile(values, 0.1), digits),
        "p50": _round(scenarios.quantile(values, 0.5), digits),
        "p90": _round(scenarios.quantile(values, 0.9), digits),
    }


def _time_quantiles(values):
    def stamp(q):
        value = scenarios.quantile(values, q)
        return None if value is None else int(value)

    return {"p10": stamp(0.1), "p50": stamp(0.5), "p90": stamp(0.9)}


def build(inputs):
    """The forecast snapshot for ``inputs``."""

    now = int(inputs.now)
    zone = inputs.zone
    first = now - now % STEP_SECONDS
    end = _local_midnight(now, zone, DAYS)
    starts = list(range(first, end, STEP_SECONDS))
    weather_steps = _weather_by_step(inputs, starts)
    day_of_step = [_local_date(start + STEP_SECONDS / 2, zone) for start in starts]
    days = sorted(set(day_of_step))

    temperatures = defaultdict(list)
    for index, step in enumerate(weather_steps):
        if step["temperature"] is not None:
            temperatures[day_of_step[index]].append(step["temperature"])
    day_temperature = {day: sum(values) / len(values) for day, values in temperatures.items()}

    pv_devices = [device for device in inputs.pv_model.devices() if inputs.devices is None or device in inputs.devices]
    battery_names = {battery.name for battery in inputs.batteries}
    pv_w = {device: [] for device in pv_devices}
    clear_pv = []
    clear_ghi = []
    sky_sums = defaultdict(lambda: [0.0, 0.0])
    sources = defaultdict(int)
    learned_steps = []
    for index, start in enumerate(starts):
        ghi = weather_steps[index]["ghi"]
        position = sun.solar_position(start + STEP_SECONDS / 2, inputs.latitude, inputs.longitude)
        clear = sun.clear_sky_ghi(position.elevation)
        clear_ghi.append(clear)
        if clear > sun.CLEAR_SKY_MIN_W_M2 and ghi is not None:
            sky_sums[day_of_step[index]][0] += ghi
            sky_sums[day_of_step[index]][1] += clear
        clear_total = 0.0
        learned = 0
        for device in pv_devices:
            watts, source = inputs.pv_model.power(device, pv_model_module.TOTAL, start, STEP_SECONDS, ghi, weather_steps[index]["temperature"])
            pv_w[device].append(watts)
            if source:
                sources[source] += 1
            learned += source == pv_model_module.SOURCE_BIN
            clear_watts, _source = inputs.pv_model.power(device, pv_model_module.TOTAL, start, STEP_SECONDS, clear, weather_steps[index]["temperature"])
            clear_total += clear_watts or 0.0
        clear_pv.append(clear_total)
        daylight = pv_devices and ghi is not None and ghi > 0 and position.elevation >= pv_model_module.MIN_ELEVATION_DEG
        learned_steps.append(round(learned / len(pv_devices), 3) if daylight else None)
    load_w = [
        inputs.load_model.power(start, STEP_SECONDS, day_temperature.get(day_of_step[index]))
        for index, start in enumerate(starts)
    ]
    day_sky = {
        day: sun.sky_class(sums[0] / sums[1]) if sums[1] > 0 else sun.SKY_OVERCAST for day, sums in sky_sums.items()
    }
    fine_days = {day_of_step[index] for index, step in enumerate(weather_steps) if step["fine"]}
    coarse_days = {day for index, day in enumerate(days) if index >= FINE_DAYS or day not in fine_days}
    local_now = datetime.fromtimestamp(now, tz=timezone.utc).astimezone(zone)
    morning = scenarios.morning_forecast_at(local_now.date(), zone, inputs.latitude, inputs.longitude)
    intraday_days = {local_now.date()} if now >= morning else set()

    has_load = any(value is not None for value in load_w)
    load_for_run = [value if value is not None else 0.0 for value in load_w]
    pv_for_run = {device: [value or 0.0 for value in values] for device, values in pv_w.items()}
    ensemble = scenarios.run(
        inputs.batteries,
        pv_for_run,
        load_for_run,
        starts,
        STEP_SECONDS,
        day_of_step,
        day_sky,
        coarse_days,
        inputs.errors,
        seed=now,
        runs=inputs.runs,
        intraday_days=intraday_days,
    )

    summaries = []
    for day_index, day in enumerate(days):
        indexes = [index for index, value in enumerate(day_of_step) if value == day]
        summaries.append(
            _day_summary(
                inputs, ensemble, starts, indexes, day, day_index, day_sky, coarse_days, clear_pv, pv_w, has_load,
                day_temperature.get(day),
            )
        )

    device_days = {
        device: [_device_day(ensemble, device, starts, [i for i, value in enumerate(day_of_step) if value == day], pv_w, battery_names) for day in days]
        for device in sorted(set(pv_devices) | battery_names)
    }

    curve_end = min(len(starts), CURVE_HOURS * 3600 // STEP_SECONDS)
    curve = _curves(ensemble, starts[:curve_end], pv_w, load_w, clear_pv, clear_ghi, weather_steps, curve_end)
    curve["pv_learned"] = learned_steps[:curve_end]
    now_index = 0
    surplus_now = None
    if starts and has_load:
        surplus_now = _round(sum(values[now_index] or 0.0 for values in pv_w.values()) - (load_w[now_index] or 0.0), 0)

    coverage_positions = []
    for index, start in enumerate(starts[:curve_end]):
        if clear_ghi[index] > sun.CLEAR_SKY_MIN_W_M2:
            position = sun.solar_position(start + STEP_SECONDS / 2, inputs.latitude, inputs.longitude)
            ghi = weather_steps[index]["ghi"]
            sky_class = sun.sky_class(sun.clear_sky_index(ghi, clear_ghi[index])) or sun.SKY_OVERCAST
            coverage_positions.append((position.azimuth, position.elevation, sky_class))
    coverage = {
        device: _round(inputs.pv_model.coverage(device, pv_model_module.TOTAL, coverage_positions), 3) for device in pv_devices
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "issued_at": now,
        "zone": str(getattr(zone, "key", zone)),
        "status": {
            **inputs.status,
            "coverage": coverage,
            "sources": dict(sources),
            "error_days": inputs.errors.learned_days,
            "weather_models": _weather_models(starts, weather_steps),
        },
        "now": {"surplus_w": surplus_now, "level": summaries[0]["level"] if summaries else None},
        "days": summaries,
        "devices": device_days,
        "curve": curve,
        "attribution": ATTRIBUTION,
        "attribution_url": ATTRIBUTION_URL,
    }


def first_minimum(flags, starts, indexes, at_minimum_now=False):
    """When, within ``indexes``, the batteries first reach their minimum from above: the end of that step, or ``None``.

    Before the first step they stand where ``at_minimum_now`` says, so a
    battery already at its minimum has not just reached it.
    """

    for index in indexes:
        before = flags[index - 1] if index > 0 else at_minimum_now
        if index < len(flags) and flags[index] and not before:
            return starts[index] + STEP_SECONDS
    return None


def first_full(flags, starts, indexes):
    """When, within the day's steps ``indexes``, the battery is first full: the end of that step, or ``None``."""

    for index in indexes:
        if index < len(flags) and flags[index]:
            return starts[index] + STEP_SECONDS
    return None


def _sum_kwh(values, indexes, hours):
    total = 0.0
    seen = False
    for index in indexes:
        value = values[index]
        if value is None:
            continue
        seen = True
        total += value * hours
    return total / 1000.0 if seen else None


def _day_summary(inputs, ensemble, starts, indexes, day, day_index, day_sky, coarse_days, clear_pv, pv_w, has_load, temperature):
    hours = STEP_SECONDS / 3600
    so_far = inputs.today_actual if day_index == 0 else {}
    pv_runs = [sum(run.pv_wh[index] for index in indexes) / 1000.0 + (so_far.get("pv_kwh") or 0.0) for run in ensemble.runs]
    load_runs = [sum(run.load_wh[index] for index in indexes) / 1000.0 + (so_far.get("load_kwh") or 0.0) for run in ensemble.runs]
    base = ensemble.base
    day_start, day_end = starts[indexes[0]], starts[indexes[-1]] + STEP_SECONDS
    totals = [sum(values[index] or 0.0 for values in pv_w.values()) for index in indexes]
    peak = max(range(len(indexes)), key=lambda position: totals[position]) if indexes else None
    clear_kwh = _sum_kwh(clear_pv, indexes, hours)
    pv_base = sum(base.pv_wh[index] for index in indexes) / 1000.0
    quality = None
    if clear_kwh and clear_kwh > 0.05:
        quality = round(min(1.5, pv_base / clear_kwh) * 100)
    full_times = []
    surplus_after_full = []
    full_count = 0
    soc_max = []
    already_full = bool(inputs.batteries) and all(
        battery.soc >= battery.max_soc - 0.5 for battery in inputs.batteries
    )
    for run in ensemble.runs:
        full_at = first_full(run.all_full, starts, indexes)
        if full_at is None and day_index == 0 and already_full:
            full_at = starts[0]
        if full_at is not None:
            full_count += 1
            full_times.append(full_at)
            surplus_after_full.append(sum(run.surplus_wh[index] for index in indexes) / 1000.0)
        values = [run.total_soc[index] for index in indexes if run.total_soc[index] is not None]
        if values:
            soc_max.append(max(values))
    runs = len(ensemble.runs) or 1
    full_probability = round(full_count / runs, 3) if inputs.batteries else None
    surplus_runs = [sum(run.surplus_wh[index] for index in indexes) / 1000.0 + (so_far.get("export_kwh") or 0.0) for run in ensemble.runs]
    import_runs = [sum(run.import_wh[index] for index in indexes) / 1000.0 + (so_far.get("import_kwh") or 0.0) for run in ensemble.runs]
    house_import = so_far.get("house_import_kwh", so_far.get("import_kwh")) or 0.0
    house_runs = [sum(run.import_wh[index] for index in indexes) / 1000.0 + house_import for run in ensemble.runs]
    self_sufficiency = None
    if has_load:
        load_mid = scenarios.quantile(load_runs, 0.5)
        imported = scenarios.quantile(house_runs, 0.5)
        if load_mid and load_mid > 0 and imported is not None:
            self_sufficiency = round(max(0.0, min(1.0, 1.0 - imported / load_mid)) * 100)
    times = sun.sun_times(day_end + 43200, inputs.latitude, inputs.longitude)
    own = sun.sun_times(day_end - 43200, inputs.latitude, inputs.longitude)
    night_from = max(day_start, own.sunrise or day_start)
    night_to = times.sunrise if times.sunrise is not None else day_end + 12 * 3600
    evening = [index for index, start in enumerate(starts) if night_from <= start < night_to]
    at_minimum_now = bool(inputs.batteries) and all(
        battery.soc <= battery.min_soc + battery_module.MIN_MARGIN_PERCENT for battery in inputs.batteries
    )
    min_times = [
        reached
        for reached in (first_minimum(run.all_min, starts, evening, at_minimum_now) for run in ensemble.runs)
        if reached is not None
    ]
    soc_at_sunrise = None
    if times.sunrise is not None:
        sunrise_index = next((index for index, start in enumerate(starts) if start >= times.sunrise), None)
        if sunrise_index is not None:
            soc_at_sunrise = _quantiles([run.total_soc[sunrise_index] for run in ensemble.runs], 0)
    surplus_flags = []
    export_flags = []
    for index in indexes:
        pv = sum(values[index] or 0.0 for values in pv_w.values())
        load = base.load_wh[index] / hours
        surplus_flags.append(has_load and pv - load >= inputs.settings["surplus_window_w"])
        export_flags.append(base.surplus_wh[index] > 1.0)
    window_starts = [starts[index] for index in indexes]
    return {
        "date": day.isoformat(),
        "start": day_start,
        "end": day_end,
        "coarse": day in coarse_days,
        "sky": day_sky.get(day),
        "pv_kwh": _quantiles(pv_runs),
        "pv_kwh_so_far": _round(so_far.get("pv_kwh")),
        "peak_w": _round(totals[peak], 0) if peak is not None else None,
        "peak_at": starts[indexes[peak]] if peak is not None and totals[peak] > 0 else None,
        "quality_percent": quality,
        "load_kwh": _quantiles(load_runs) if has_load else None,
        "load_kwh_so_far": _round(so_far.get("load_kwh")),
        "battery_full_probability": full_probability,
        "battery_full_at": _time_quantiles(full_times) if full_probability and full_probability >= 0.5 else None,
        "soc_max": _quantiles(soc_max, 1) if soc_max else None,
        "min_soc_reached_at": _time_quantiles(min_times) if len(min_times) >= runs / 2 else None,
        "soc_at_sunrise": soc_at_sunrise,
        "import_kwh": _quantiles(import_runs) if has_load else None,
        "import_kwh_so_far": _round(so_far.get("import_kwh")),
        "surplus_kwh": _quantiles(surplus_runs) if has_load else None,
        "surplus_kwh_so_far": _round(so_far.get("export_kwh")),
        "self_sufficiency_percent": self_sufficiency,
        "level": _level(full_probability, surplus_after_full, inputs.settings),
        "surplus_window": _window(window_starts, surplus_flags, STEP_SECONDS),
        "export_window": _window(window_starts, export_flags, STEP_SECONDS),
        "temperature_c": _round(temperature, 1),
    }


def _device_day(ensemble, device, starts, indexes, pv_w, battery_names):
    if not indexes:
        return None
    hours = STEP_SECONDS / 3600
    values = pv_w.get(device)
    pv = _sum_kwh(values, indexes, hours) if values else None
    result = {"pv_kwh": _round(pv)}
    if device in battery_names:
        full = [first_full(run.devices[device].full, starts, indexes) for run in ensemble.runs]
        hits = [value for value in full if value is not None]
        probability = round(len(hits) / (len(ensemble.runs) or 1), 3)
        result["battery_full_probability"] = probability
        result["battery_full_at"] = _time_quantiles(hits) if probability >= 0.5 else None
        result["soc_max"] = _round(max((ensemble.base.devices[device].soc[index] for index in indexes), default=None), 1)
    return result


def _curves(ensemble, starts, pv_w, load_w, clear_pv, clear_ghi, weather_steps, count):
    def per_step(getter):
        return [_quantiles([getter(run, index) for run in ensemble.runs], 1) for index in range(count)]

    base = ensemble.base
    per_hour = 3600 / STEP_SECONDS

    def flow(index):
        pv_w_now = base.pv_wh[index] * per_hour
        load_w_now = base.load_wh[index] * per_hour
        charge = sum(device.charge_wh[index] for device in base.devices.values()) * per_hour
        discharge = sum(device.discharge_wh[index] for device in base.devices.values()) * per_hour
        return {
            "home_from_pv": min(pv_w_now, load_w_now),
            "battery_charge": charge,
            "surplus": base.surplus_wh[index] * per_hour,
            "battery_discharge": discharge,
            "import": base.import_wh[index] * per_hour,
        }

    flows = [flow(index) for index in range(count)]
    pv = per_step(lambda run, index: run.pv_wh[index] * 3600 / STEP_SECONDS)
    load = per_step(lambda run, index: run.load_wh[index] * 3600 / STEP_SECONDS)
    soc = per_step(lambda run, index: run.total_soc[index])
    return {
        "start": starts[0] if starts else None,
        "step_seconds": STEP_SECONDS,
        "times": starts,
        "pv_w": {key: [step[key] for step in pv] for key in ("p10", "p50", "p90")},
        "load_w": {key: [step[key] for step in load] for key in ("p10", "p50", "p90")} if any(value is not None for value in load_w[:count]) else None,
        "soc": {key: [step[key] for step in soc] for key in ("p10", "p50", "p90")},
        "flows_w": {key: [_round(step[key], 0) for step in flows] for key in FLOW_KEYS},
        "clear_sky_pv_w": [_round(value, 0) for value in clear_pv[:count]],
        "ghi": [_round(step["ghi"], 0) for step in weather_steps[:count]],
        "clear_sky_ghi": [_round(value, 0) for value in clear_ghi[:count]],
        "devices": {
            device: {
                "pv_w": [_round(value, 0) for value in pv_w[device][:count]] if device in pv_w else None,
                "soc": [_round(value, 1) for value in ensemble.base.devices[device].soc[:count]] if device in ensemble.base.devices else None,
            }
            for device in sorted(set(pv_w) | set(ensemble.base.devices))
        },
    }

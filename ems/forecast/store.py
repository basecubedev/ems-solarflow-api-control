# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the forecast reads from InfluxDB and writes to its own bucket.

Reads: the device and meter half-hours (``<prefix>_30m``), the devices' last
charge state (``<prefix>_raw``), today's PV and load so far (``<prefix>_1m``),
the devices', their batteries' and the meter's five-minute means
(``<prefix>_5m``) for the history of held-back PV and the efficiencies.
Writes, to ``<prefix>_forecast`` only: the weather the satellites saw
(``weather_actual``), the latest weather forecast (``weather_forecast``), the
model (``pv_model`` and ``forecast_meta``), the issued forecasts
(``forecast_curve``, ``forecast_day``), their accuracy (``forecast_accuracy``),
the past half-hours' held-back PV and grid energy (``forecast_flow``), the
devices' daily efficiency sums (``forecast_efficiency``) and which local days
those cover (``forecast_history_day``).

A downsampled point carries the END of its window as its time (InfluxDB's
``aggregateWindow``); a half-hour here is keyed by its START, so one is
subtracted from the other on the way in. The forecast's own points are
written at the start of what they describe.

Import-side-effect-free.
"""

import csv
import json
import math
from datetime import datetime, timezone

from ems.forecast.efficiency import DayStats, Window
from ems.forecast.pv_model import INPUTS, TOTAL, BandStat, BinStat, DeviceSlot, PvModel
from ems.forecast.unused import ENERGY_FIELDS, HalfHour
from ems.forecast.weather import Sample
from ems.history.schema import FORECAST_KEY, HALF_HOUR_KEY, bucket_name
from scripts.influx_utils import build_line_protocol

SLOT_SECONDS = 1800
DEVICE_FIELDS = ("solar", *INPUTS, "soc", "max_soc", "min_soc", "soc_limit", "grid_reverse", "surplus_export", "pack_out", "output", "grid_input", "available")
WEATHER_FIELDS = ("ghi", "direct", "diffuse", "cloud_cover", "temperature", "precipitation", "snowfall", "snow_depth")
FIVE_MINUTES = 300
WINDOW_FIELDS = ("solar", "output", "grid_input", "pack_in", "pack_out")
HISTORY_MEASUREMENTS = {"flow": "forecast_flow", "efficiency": "forecast_efficiency", "day": "forecast_history_day"}
ISSUED_LATEST = "latest"
ISSUED_DAYAHEAD = "dayahead"
ISSUED_INTRADAY = "intraday"


def flux_time(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_of(text):
    whole = str(text).strip().split(".", 1)[0].rstrip("Z")
    return int(datetime.fromisoformat(whole).replace(tzinfo=timezone.utc).timestamp())


def rows(text):
    """The rows of an annotated or plain Flux CSV answer, each table with its own header."""

    result = []
    header = None
    for line in (text or "").splitlines():
        if not line.strip():
            header = None
            continue
        if line.startswith("#"):
            continue
        values = next(csv.reader([line]))
        if header is None:
            header = values
            continue
        if values == header:
            continue
        result.append(dict(zip(header, values)))
    return result


def number_or_none(value):
    if value in (None, ""):
        return None
    if value == "true":
        return 1.0
    if value == "false":
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _string_list(values):
    return "[" + ", ".join(json.dumps(value) for value in values) + "]"


class ForecastStore:
    """The forecast's reads and writes over one InfluxDB client."""

    def __init__(self, client, influx_config):
        self.client = client
        self.prefix = influx_config["bucket_prefix"]
        self.forecast_bucket = bucket_name(self.prefix, FORECAST_KEY)
        self.half_hour_bucket = bucket_name(self.prefix, HALF_HOUR_KEY)
        self.raw_bucket = bucket_name(self.prefix, "raw")
        self.minute_bucket = bucket_name(self.prefix, "1m")
        self.five_minute_bucket = bucket_name(self.prefix, "5m")

    def query(self, flux):
        """The rows of a Flux query's answer."""

        return rows(self.client.query_csv(flux))

    def _write(self, lines):
        lines = [line for line in lines if line]
        for offset in range(0, len(lines), 2000):
            self.client.write_lines(self.forecast_bucket, lines[offset : offset + 2000])

    def device_slots(self, start, stop):
        """The devices' half-hours between two instants, keyed by each half-hour's start.

        Every field is read as a number: ``available`` and ``surplus_export``
        are written as booleans, and InfluxDB refuses a pivot over a boolean
        and a float field.
        """

        flux = f'''from(bucket: "{self.half_hour_bucket}")
  |> range(start: {flux_time(start + SLOT_SECONDS)}, stop: {flux_time(stop + SLOT_SECONDS)})
  |> filter(fn: (r) => r._measurement == "zendure_device" and contains(value: r._field, set: {_string_list(DEVICE_FIELDS)}))
  |> toFloat()
  |> group(columns: ["device"])
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        slots = []
        for row in self.query(flux):
            device = row.get("device")
            if not device or not row.get("_time"):
                continue
            solar = {}
            if number_or_none(row.get("solar")) is not None:
                solar[TOTAL] = number_or_none(row.get("solar"))
            for name in INPUTS:
                if number_or_none(row.get(name)) is not None:
                    solar[name] = number_or_none(row.get(name))
            if not solar:
                continue
            slots.append(
                DeviceSlot(
                    start=epoch_of(row["_time"]) - SLOT_SECONDS,
                    device=device,
                    solar=solar,
                    soc=number_or_none(row.get("soc")),
                    max_soc=number_or_none(row.get("max_soc")),
                    soc_limit=number_or_none(row.get("soc_limit")),
                    grid_reverse=number_or_none(row.get("grid_reverse")),
                    surplus_export=number_or_none(row.get("surplus_export")),
                    pack_out=number_or_none(row.get("pack_out")),
                    output=number_or_none(row.get("output")),
                    grid_input=number_or_none(row.get("grid_input")),
                    available=number_or_none(row.get("available")),
                )
            )
        return slots

    def house_load(self, start, stop):
        """``(start, watts)`` of the household load per half-hour."""

        flux = f'''from(bucket: "{self.half_hour_bucket}")
  |> range(start: {flux_time(start + SLOT_SECONDS)}, stop: {flux_time(stop + SLOT_SECONDS)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "house_load")
  |> keep(columns: ["_time", "_value"])'''
        return [
            (epoch_of(row["_time"]) - SLOT_SECONDS, number_or_none(row.get("_value")))
            for row in self.query(flux)
            if row.get("_time") and number_or_none(row.get("_value")) is not None
        ]

    def oldest_half_hour(self, seconds_back):
        flux = f'''from(bucket: "{self.half_hour_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "zendure_device" and r._field == "solar")
  |> first()
  |> group()
  |> sort(columns: ["_time"])
  |> limit(n: 1)
  |> keep(columns: ["_time"])'''
        found = [row for row in self.query(flux) if row.get("_time")]
        return epoch_of(found[0]["_time"]) - SLOT_SECONDS if found else None

    def latest_states(self, seconds_back=900):
        """``{device: {soc, min_soc, max_soc}}`` from the devices' last readings."""

        flux = f'''from(bucket: "{self.raw_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "zendure_device" and contains(value: r._field, set: ["soc", "min_soc", "max_soc"]))
  |> last()
  |> keep(columns: ["device", "_field", "_value"])'''
        states = {}
        for row in self.query(flux):
            value = number_or_none(row.get("_value"))
            if row.get("device") and row.get("_field") and value is not None:
                states.setdefault(row["device"], {})[row["_field"]] = value
        return states

    def energy_since(self, start, stop):
        """``{"pv_kwh", "load_kwh", "import_kwh", "house_import_kwh", "export_kwh"}`` since ``start``, from the minute bucket.

        Import and export are the grid meter's power on either side of zero;
        the house's import is the part of each minute's import the house drew,
        without what charged the batteries (``ems.energy_channels.self_sufficiency``).
        """

        flux = f'''pv = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "zendure_device" and r._field == "solar")
  |> group(columns: ["device"])
  |> integral(unit: 1h)
  |> group()
  |> sum()
  |> map(fn: (r) => ({{_value: r._value, kind: "pv"}}))
load = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "house_load")
  |> integral(unit: 1h)
  |> group()
  |> sum()
  |> map(fn: (r) => ({{_value: r._value, kind: "load"}}))
grid = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "grid_power")
imported = grid
  |> map(fn: (r) => ({{r with _value: if r._value > 0.0 then r._value else 0.0}}))
  |> integral(unit: 1h)
  |> group()
  |> sum()
  |> map(fn: (r) => ({{_value: r._value, kind: "import"}}))
exported = grid
  |> map(fn: (r) => ({{r with _value: if r._value < 0.0 then -r._value else 0.0}}))
  |> integral(unit: 1h)
  |> group()
  |> sum()
  |> map(fn: (r) => ({{_value: r._value, kind: "export"}}))
house = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and (r._field == "grid_power" or r._field == "house_load"))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> filter(fn: (r) => exists r.grid_power and exists r.house_load)
  |> map(fn: (r) => ({{r with _value: if r.grid_power <= 0.0 then 0.0 else if r.grid_power < r.house_load then r.grid_power else r.house_load}}))
  |> integral(unit: 1h)
  |> group()
  |> sum()
  |> map(fn: (r) => ({{_value: r._value, kind: "house_import"}}))
union(tables: [pv, load, imported, exported, house])'''
        result = {}
        for row in self.query(flux):
            value = number_or_none(row.get("_value"))
            if row.get("kind") in ("pv", "load", "import", "export", "house_import") and value is not None:
                result[f"{row['kind']}_kwh"] = value / 1000.0
        return result

    def write_weather(self, measurement, samples, tags=None):
        lines = []
        for sample in samples:
            fields = {name: getattr(sample, name) for name in WEATHER_FIELDS if getattr(sample, name) is not None}
            if not fields:
                continue
            fields["seconds"] = int(sample.seconds)
            lines.append(build_line_protocol(measurement, dict(tags or {}), fields, int(sample.start) * 1_000_000_000))
        self._write(lines)
        return len(lines)

    def weather(self, measurement, start, stop, tags=None):
        """The weather samples stored between two instants."""

        tag_filter = "".join(f' and r["{key}"] == "{value}"' for key, value in (tags or {}).items())
        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "{measurement}"{tag_filter})
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        samples = []
        for row in self.query(flux):
            if not row.get("_time"):
                continue
            seconds = number_or_none(row.get("seconds"))
            values = {name: number_or_none(row.get(name)) for name in WEATHER_FIELDS}
            samples.append(Sample(start=epoch_of(row["_time"]), seconds=int(seconds or SLOT_SECONDS), **values))
        return sorted(samples, key=lambda sample: sample.start)

    def temperature_days(self, start, stop, place):
        """``{utc_day_start: hours}``: how many hourly air temperatures ``weather_temperature`` holds per UTC day at ``place``."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "weather_temperature" and r["place"] == "{place}" and r._field == "temperature")
  |> aggregateWindow(every: 1d, fn: count, createEmpty: false, timeSrc: "_start")'''
        days = {}
        for row in self.query(flux):
            if row.get("_time"):
                stamp = epoch_of(row["_time"])
                days[stamp - stamp % 86400] = int(number_or_none(row.get("_value")) or 0)
        return days

    def weather_daylight_seconds(self, start, stop, place):
        """``{utc_day_start: {source: seconds}}``: how much time each source's irradiance above zero covers per UTC day at ``place``."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "weather_actual" and r["place"] == "{place}" and (r._field == "ghi" or r._field == "seconds"))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> filter(fn: (r) => exists r.ghi and exists r.seconds and r.ghi > 0.0)
  |> map(fn: (r) => ({{r with _value: int(v: r.seconds)}}))
  |> aggregateWindow(every: 1d, fn: sum, createEmpty: false, timeSrc: "_start")
  |> keep(columns: ["_time", "_value", "source"])'''
        days = {}
        for row in self.query(flux):
            seconds = number_or_none(row.get("_value"))
            if row.get("_time") and seconds is not None:
                day = epoch_of(row["_time"])
                sources = days.setdefault(day - day % 86400, {})
                source = row.get("source") or ""
                sources[source] = sources.get(source, 0) + int(seconds)
        return days

    def write_model(self, model):
        stamp = int(model.fitted_at) * 1_000_000_000
        lines = []
        for (device, input_name), table in model.bins.items():
            for (az_bin, el_bin, sky_class), stat in table.items():
                lines.append(
                    build_line_protocol(
                        "pv_model",
                        {"device": device, "input": input_name, "az": str(az_bin), "el": str(el_bin), "sky": sky_class},
                        {"k": float(stat.k), "n": int(stat.n), "spread": float(stat.spread)},
                        stamp,
                    )
                )
        meta = {
            "latitude": model.latitude,
            "longitude": model.longitude,
            "sky_k": {f"{device}|{input_name}": values for (device, input_name), values in model.sky_k.items()},
            "max_power": {f"{device}|{input_name}": value for (device, input_name), value in model.max_power.items()},
            "kwp": model.kwp,
            "inputs": model.inputs,
            "excluded_days": {device: {str(day): share for day, share in days.items()} for device, days in model.excluded_days.items()},
            "charge_ceilings": model.charge_ceilings,
            "samples": model.samples,
            "sky_shares": {str(month): shares for month, shares in model.sky_shares.items()},
            "temperature": {
                f"{device}|{input_name}": {str(band): [stat.factor, stat.n] for band, stat in table.items()}
                for (device, input_name), table in model.temperature.items()
            },
        }
        lines.append(build_line_protocol("forecast_meta", {"kind": "pv_model"}, {"fitted_at": int(model.fitted_at), "model": json.dumps(meta, sort_keys=True)}, stamp))
        self._write(lines)

    def read_model(self, seconds_back=7 * 86400):
        """The last model written, or ``None``."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "forecast_meta" and r.kind == "pv_model")
  |> last()
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        found = [row for row in self.query(flux) if row.get("model")]
        if not found:
            return None
        row = found[-1]
        meta = json.loads(row["model"])
        fitted_at = int(number_or_none(row.get("fitted_at")) or epoch_of(row["_time"]))
        model = PvModel(latitude=meta["latitude"], longitude=meta["longitude"], kwp=meta.get("kwp", {}), fitted_at=fitted_at)
        model.sky_k = {tuple(key.rsplit("|", 1)): values for key, values in meta.get("sky_k", {}).items()}
        model.max_power = {tuple(key.rsplit("|", 1)): value for key, value in meta.get("max_power", {}).items()}
        model.inputs = meta.get("inputs", {})
        model.excluded_days = {device: {int(day): share for day, share in days.items()} for device, days in meta.get("excluded_days", {}).items()}
        model.charge_ceilings = {device: float(value) for device, value in (meta.get("charge_ceilings") or {}).items() if number_or_none(value)}
        model.samples = int(meta.get("samples", 0))
        model.sky_shares = {int(month): shares for month, shares in (meta.get("sky_shares") or {}).items()}
        model.temperature = {}
        for key, table in (meta.get("temperature") or {}).items():
            bands = {}
            for band, value in (table or {}).items():
                try:
                    factor, count = value
                    bands[int(band)] = BandStat(factor=float(factor), n=int(count))
                except (TypeError, ValueError):
                    continue
            model.temperature[tuple(key.rsplit("|", 1))] = bands
        stamp = flux_time(fitted_at)
        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {stamp}, stop: {flux_time(fitted_at + 1)})
  |> filter(fn: (r) => r._measurement == "pv_model")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        for item in self.query(flux):
            try:
                key = (item["device"], item["input"])
                cell = (int(item["az"]), int(item["el"]), item["sky"])
            except (KeyError, ValueError):
                continue
            k = number_or_none(item.get("k"))
            if k is None:
                continue
            model.bins.setdefault(key, {})[cell] = BinStat(k=k, n=int(number_or_none(item.get("n")) or 0), spread=number_or_none(item.get("spread")) or 0.0)
        return model

    def write_snapshot(self, snapshot, issued, place=None):
        """The snapshot's curve and days under one ``issued`` tag (``latest``, ``dayahead`` or ``intraday``), each day naming the ``place`` it was made for."""

        lines = []
        curve = snapshot.get("curve") or {}
        times = curve.get("times") or []
        for index, start in enumerate(times):
            fields = {}
            for key in ("p10", "p50", "p90"):
                for series, name in (("pv_w", "pv"), ("load_w", "load"), ("soc", "soc")):
                    values = (curve.get(series) or {}).get(key)
                    if values and values[index] is not None:
                        fields[f"{name}_{key}"] = float(values[index])
            learned = curve.get("pv_learned") or []
            if index < len(learned) and learned[index] is not None:
                fields["pv_learned"] = float(learned[index])
            if fields:
                lines.append(build_line_protocol("forecast_curve", {"issued": issued}, fields, int(start) * 1_000_000_000))
        for day in snapshot.get("days") or []:
            fields = {"issued_at": int(snapshot["issued_at"])}
            if place:
                fields["place"] = place
            for key in ("pv_kwh", "load_kwh", "import_kwh", "surplus_kwh"):
                values = day.get(key) or {}
                for quantile in ("p10", "p50", "p90"):
                    if values.get(quantile) is not None:
                        fields[f"{key}_{quantile}"] = float(values[quantile])
            if day.get("battery_full_probability") is not None:
                fields["full_probability"] = float(day["battery_full_probability"])
            if day.get("level") is not None:
                fields["level"] = int(day["level"])
            if day.get("sky"):
                fields["sky"] = day["sky"]
            lines.append(build_line_protocol("forecast_day", {"issued": issued, "date": day["date"]}, fields, int(day["start"]) * 1_000_000_000))
        self._write(lines)

    def day_forecasts(self, start, stop, issued):
        """``{date: {field: value}}`` of the days issued under ``issued`` that start between two instants."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "forecast_day" and r.issued == "{issued}")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        result = {}
        for row in self.query(flux):
            date = row.get("date")
            if date:
                result[date] = {key: (number_or_none(value) if key not in ("sky", "place") else value) for key, value in row.items() if not key.startswith("_") and key not in ("result", "table", "date", "issued")}
        return result

    def write_accuracy(self, date, start, issued, sky, forecast_kwh, actual_kwh, kind="pv", excluded=False, place=None, hourly=None, late_capture=None, learned=None):
        """One day's score; ``hourly`` is ``(deviation_kwh, actual_kwh)`` over the hours both the curve and the readings hold, ``late_capture`` whether a morning forecast was kept late in the day, ``learned`` the share of the day's daylight steps the model made from its own learned bins."""

        fields = {"forecast_kwh": float(forecast_kwh), "actual_kwh": float(actual_kwh), "excluded": bool(excluded)}
        if forecast_kwh and forecast_kwh > 0:
            fields["error_percent"] = round((actual_kwh / forecast_kwh - 1.0) * 100.0, 1)
        if hourly is not None:
            fields["hourly_deviation_kwh"] = float(hourly[0])
            fields["hourly_actual_kwh"] = float(hourly[1])
        if late_capture is not None:
            fields["late_capture"] = bool(late_capture)
        if learned is not None:
            fields["learned_share"] = float(learned)
        tags = {"issued": issued, "kind": kind, "date": date, "sky": sky or "unknown", "place": place or "unknown"}
        self._write([build_line_protocol("forecast_accuracy", tags, fields, int(start) * 1_000_000_000)])

    def write_unscored(self, date, start, issued, kind="pv", place=None):
        """That a day could not be scored under ``issued``, so the rescoring does not try it again; no range reads it."""

        fields = {"unscored": True, "hourly_deviation_kwh": 0.0, "hourly_actual_kwh": 0.0}
        tags = {"issued": issued, "kind": kind, "date": date, "sky": "unknown", "place": place or "unknown"}
        self._write([build_line_protocol("forecast_accuracy", tags, fields, int(start) * 1_000_000_000)])

    def hourly_energy(self, start, stop):
        """``{hour_start: {"pv": kWh, "load": kWh}}`` between two instants: each hour with readings in the minute bucket, at their mean power."""

        flux = f'''pv = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "zendure_device" and r._field == "solar")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false, timeSrc: "_start")
  |> group(columns: ["_time"])
  |> sum()
  |> map(fn: (r) => ({{_time: r._time, _value: r._value, kind: "pv"}}))
load = from(bucket: "{self.minute_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "house_load")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false, timeSrc: "_start")
  |> group(columns: ["_time"])
  |> sum()
  |> map(fn: (r) => ({{_time: r._time, _value: r._value, kind: "load"}}))
union(tables: [pv, load])'''
        hours = {}
        for row in self.query(flux):
            value = number_or_none(row.get("_value"))
            if row.get("kind") in ("pv", "load") and value is not None and row.get("_time"):
                hours.setdefault(epoch_of(row["_time"]), {})[row["kind"]] = value / 1000.0
        return hours

    def issued_curve(self, start, stop, issued):
        """``{step_start: {"pv_w", "load_w", "pv_learned"}}`` of the curve kept under ``issued`` between two instants, the middle scenario; ``pv_learned`` is the share of the PV devices whose own learned bin made the step, ``None`` at night and in a curve kept before it was written."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "forecast_curve" and r.issued == "{issued}" and (r._field == "pv_p50" or r._field == "load_p50" or r._field == "pv_learned"))
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        return {
            epoch_of(row["_time"]): {
                "pv_w": number_or_none(row.get("pv_p50")),
                "load_w": number_or_none(row.get("load_p50")),
                "pv_learned": number_or_none(row.get("pv_learned")),
            }
            for row in self.query(flux)
            if row.get("_time")
        }

    def accuracy_days_without_hours(self, seconds_back):
        """``{date: excluded}`` of the scored days in the last ``seconds_back`` whose hours were not scored yet, with whether the day was left out."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "forecast_accuracy")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        rows = [row for row in self.query(flux) if row.get("date")]
        open_dates = {row["date"] for row in rows if number_or_none(row.get("hourly_actual_kwh")) is None}
        return {
            date: any(str(row.get("excluded")).lower() == "true" for row in rows if row["date"] == date)
            for date in sorted(open_dates)
        }

    def accuracy_days_without_issued(self, seconds_back, issued):
        """``{date: excluded}`` of the days scored in the last ``seconds_back`` that hold neither a score under ``issued`` nor the mark that it could not be scored, with whether the day was left out."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "forecast_accuracy")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        rows = [row for row in self.query(flux) if row.get("date")]
        held = {row["date"] for row in rows if row.get("issued") == issued}
        return {
            date: any(str(row.get("excluded")).lower() == "true" for row in rows if row["date"] == date)
            for date in sorted({row["date"] for row in rows} - held)
        }

    def accuracy(self, seconds_back, place, kind="pv", issued=ISSUED_DAYAHEAD):
        """``[(sky, forecast_kwh, actual_kwh)]`` of past days forecast for ``place`` that were not left out, nor kept late in the day."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: -{int(seconds_back)}s)
  |> filter(fn: (r) => r._measurement == "forecast_accuracy" and r.kind == "{kind}" and r.issued == "{issued}" and r.place == "{place}")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        result = []
        for row in self.query(flux):
            if row.get("excluded") == "true" or row.get("late_capture") == "true":
                continue
            result.append((row.get("sky"), number_or_none(row.get("forecast_kwh")), number_or_none(row.get("actual_kwh"))))
        return result

    def grid_samples(self, start, stop):
        """``(start, watts, seconds)`` of the grid meter's five-minute means, positive while the house imports."""

        flux = f'''from(bucket: "{self.five_minute_bucket}")
  |> range(start: {flux_time(start + FIVE_MINUTES)}, stop: {flux_time(stop + FIVE_MINUTES)})
  |> filter(fn: (r) => r._measurement == "shelly_meter" and r._field == "grid_power")
  |> keep(columns: ["_time", "_value"])'''
        samples = []
        for row in self.query(flux):
            value = number_or_none(row.get("_value"))
            if row.get("_time") and value is not None:
                samples.append((epoch_of(row["_time"]) - FIVE_MINUTES, value, FIVE_MINUTES))
        return samples

    def efficiency_windows(self, start, stop):
        """Every device's five-minute ``Window``s, with its packs' measured battery power summed where the BMS reports it."""

        window = f"range(start: {flux_time(start + FIVE_MINUTES)}, stop: {flux_time(stop + FIVE_MINUTES)})"
        devices = f'''from(bucket: "{self.five_minute_bucket}")
  |> {window}
  |> filter(fn: (r) => r._measurement == "zendure_device" and contains(value: r._field, set: {_string_list(WINDOW_FIELDS)}))
  |> group(columns: ["device"])
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'''
        packs = f'''from(bucket: "{self.five_minute_bucket}")
  |> {window}
  |> filter(fn: (r) => r._measurement == "battery_pack" and r._field == "flow_w")
  |> group(columns: ["device", "_time"])
  |> sum()
  |> group()
  |> keep(columns: ["device", "_time", "_value"])'''
        flows = {}
        for row in self.query(packs):
            value = number_or_none(row.get("_value"))
            if row.get("device") and row.get("_time") and value is not None:
                flows[(row["device"], row["_time"])] = value
        result = []
        for row in self.query(devices):
            device, stamp = row.get("device"), row.get("_time")
            if not device or not stamp:
                continue
            values = {name: number_or_none(row.get(name)) for name in WINDOW_FIELDS}
            result.append(
                Window(
                    start=epoch_of(stamp) - FIVE_MINUTES,
                    device=device,
                    solar=values["solar"] or 0.0,
                    output=values["output"] or 0.0,
                    grid_input=values["grid_input"] or 0.0,
                    flow=flows.get((device, stamp)),
                    pack_in=values["pack_in"],
                    pack_out=values["pack_out"],
                )
            )
        return result

    def write_flows(self, half_hours):
        lines = []
        for half_hour in half_hours:
            fields = {name: round(float(value), 2) for name, value in half_hour.energies().items()}
            tags = {"source": "modelled" if half_hour.modelled else "measured"}
            lines.append(build_line_protocol(HISTORY_MEASUREMENTS["flow"], tags, fields, int(half_hour.start) * 1_000_000_000))
        self._write(lines)
        return len(lines)

    def flows(self, start, stop):
        """The stored ``HalfHour``s between two instants, a measured one before a modelled one of the same start."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "{HISTORY_MEASUREMENTS["flow"]}")
  |> pivot(rowKey: ["_time", "source"], columnKey: ["_field"], valueColumn: "_value")'''
        result = {}
        for row in self.query(flux):
            if not row.get("_time"):
                continue
            modelled = row.get("source") == "modelled"
            start_epoch = epoch_of(row["_time"])
            if modelled and start_epoch in result:
                continue
            values = {name: number_or_none(row.get(name)) or 0.0 for name in ENERGY_FIELDS}
            result[start_epoch] = HalfHour(start=start_epoch, modelled=modelled, **values)
        return [result[key] for key in sorted(result)]

    def write_efficiency(self, stats, day_start):
        """One local day's ``DayStats`` per device, at ``day_start(stats.day)``."""

        lines = []
        for item in stats:
            lines.append(build_line_protocol(HISTORY_MEASUREMENTS["efficiency"], {"device": item.device}, item.fields(), int(day_start(item.day)) * 1_000_000_000))
        self._write(lines)
        return len(lines)

    def efficiency(self, start, stop):
        """``DayStats`` stored between two instants; a day is named by its start as an epoch string."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "{HISTORY_MEASUREMENTS["efficiency"]}")
  |> pivot(rowKey: ["_time", "device"], columnKey: ["_field"], valueColumn: "_value")'''
        return [
            DayStats.from_fields(row["device"], str(epoch_of(row["_time"])), row)
            for row in self.query(flux)
            if row.get("device") and row.get("_time")
        ]

    def history_days(self, start, stop):
        """``{day start: kind}`` of the local days the history already holds."""

        flux = f'''from(bucket: "{self.forecast_bucket}")
  |> range(start: {flux_time(start)}, stop: {flux_time(stop)})
  |> filter(fn: (r) => r._measurement == "{HISTORY_MEASUREMENTS["day"]}" and r._field == "kind")
  |> keep(columns: ["_time", "_value"])'''
        return {epoch_of(row["_time"]): row.get("_value") for row in self.query(flux) if row.get("_time")}

    def mark_history_days(self, kinds):
        """Record ``{day start: kind}``: ``measured``, ``provisional`` (measured without a charge ceiling, read again) or ``empty``, a day without readings."""

        lines = [build_line_protocol(HISTORY_MEASUREMENTS["day"], {}, {"kind": kind}, int(day) * 1_000_000_000) for day, kind in sorted(kinds.items())]
        self._write(lines)
        return len(lines)

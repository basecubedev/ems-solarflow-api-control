// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { ENERGY, CHART, UNIT_TOKENS } from "./palette.js";

/**
 * What the Forecast page draws from the EMS's forecast snapshot (``/api/forecast``)
 * and its series (``/api/forecast/series``): which views it has, which series each
 * chart shows in which colour, and the small reductions a view needs.
 * Pure functions; the page only lays them out.
 */

export const FORECAST_VIEWS = Object.freeze([
  { id: "today", icon: "sun" },
  { id: "tomorrow", icon: "sunrise" },
  { id: "week", icon: "calendar-days" },
  { id: "weather", icon: "cloud-sun" },
  { id: "accuracy", icon: "target" },
  { id: "plant", icon: "compass" },
  { id: "unused", icon: "battery-charging" },
]);

/** What the "How to read this view" fold of each view explains, one point per key, in order. */
const DAY_GUIDE = Object.freeze(["forecast.guide.day.1", "forecast.guide.day.2", "forecast.guide.day.3", "forecast.guide.day.4", "forecast.guide.day.5"]);
export const FORECAST_GUIDES = Object.freeze({
  today: DAY_GUIDE,
  tomorrow: DAY_GUIDE,
  week: Object.freeze(["forecast.guide.week.1", "forecast.guide.week.2", "forecast.guide.day.2"]),
  weather: Object.freeze(["forecast.guide.weather.1", "forecast.guide.weather.2", "forecast.guide.weather.3"]),
  accuracy: Object.freeze(["forecast.guide.accuracy.1", "forecast.guide.accuracy.2", "forecast.guide.accuracy.3", "forecast.guide.accuracy.4", "forecast.guide.accuracy.5", "forecast.guide.accuracy.6", "forecast.guide.accuracy.7"]),
  plant: Object.freeze(["forecast.guide.plant.1", "forecast.guide.plant.2", "forecast.guide.plant.3", "forecast.guide.plant.4", "forecast.guide.plant.6", "forecast.guide.plant.5"]),
  unused: Object.freeze(["forecast.guide.unused.1", "forecast.guide.unused.2", "forecast.guide.unused.3", "forecast.guide.unused.4"]),
});

export const WEATHER_RANGES = Object.freeze(["24h", "48h", "7d"]);
export const ACCURACY_RANGES = Object.freeze(["7d", "30d", "90d", "365d"]);
export const LEVELS = Object.freeze([0, 1, 2, 3]);
export const SKY_ICONS = Object.freeze({ clear: "sun", mixed: "cloud-sun", overcast: "cloud" });

/** The parts the hourly bars stack: what the PV feeds above the axis, what the house draws from elsewhere below it. */
export const FLOW_PARTS = Object.freeze([
  { id: "home_from_pv", token: ENERGY.home, side: "up" },
  { id: "battery_charge", token: ENERGY.battery, side: "up" },
  { id: "surplus", token: ENERGY.pv, side: "up", hatch: true },
  { id: "battery_discharge", token: ENERGY.battery, side: "down", hatch: true },
  { id: "import", token: ENERGY.grid, side: "down" },
]);

/**
 * The past year's month bars: above the axis the sun's energy nobody took --
 * held back with the battery full, held back at the charge limit, sent to the
 * grid, and for a modelled stretch both together, hatched -- below it what the
 * house bought, hatched where modelled.
 */
export const UNUSED_PARTS = Object.freeze([
  { id: "unused_full", token: ENERGY.pv, side: "up" },
  { id: "unused_limit", token: ENERGY.inverter, side: "up" },
  { id: "export", token: ENERGY.grid, side: "up", light: true },
  { id: "surplus", token: ENERGY.pv, side: "up", hatch: true },
  { id: "import", token: ENERGY.grid, side: "down" },
  { id: "import_modelled", token: ENERGY.grid, side: "down", hatch: true },
]);

/** The battery calculator's capacity bars: what each size would have given the house in a year. */
export const CAPACITY_PARTS = Object.freeze([{ id: "net", token: ENERGY.battery, side: "up" }]);

/** The calculator's inputs: the scenario's own, shown or under "Advanced", and the prices. */
export const CALCULATOR_FIELDS = Object.freeze([
  { id: "capacity_kwh", unit: "kWh", step: 0.01, digits: 2 },
  { id: "efficiency", unit: "%", step: 1, digits: 0, percent: true },
  { id: "battery_price", unit: "money", step: 10, digits: 0 },
  { id: "lifetime_years", unit: "years", step: 1, digits: 0 },
  { id: "price_per_kwh", unit: "money/kWh", step: 0.01, digits: 2 },
  { id: "feed_in_per_kwh", unit: "money/kWh", step: 0.01, digits: 2 },
  { id: "running_loss_w", unit: "W", step: 1, digits: 0, advanced: true },
  { id: "standby_w", unit: "W", step: 0.5, digits: 1, advanced: true },
  { id: "charge_w", unit: "W", step: 50, digits: 0, advanced: true },
  { id: "discharge_w", unit: "W", step: 50, digits: 0, advanced: true },
]);

export const CALCULATOR_SCENARIOS = Object.freeze(["pack", "device"]);
export const SCENARIO_FIELDS = Object.freeze(["capacity_kwh", "efficiency", "running_loss_w", "standby_w", "charge_w", "discharge_w"]);

/** The month bars of the ``unused`` view: one per month, keyed by the epoch of its first day. */
export function unusedMonths(series) {
  return (series?.months || []).map((row) => {
    const [year, month] = String(row.month).split("-").map(Number);
    const modelledImport = row.import_modelled_kwh || 0;
    return {
      start: Date.UTC(year, month - 1, 1) / 1000,
      year,
      month,
      modelled: row.half_hours ? row.modelled / row.half_hours : 0,
      values: {
        unused_full: row.unused_full_kwh || 0,
        unused_limit: row.unused_limit_kwh || 0,
        export: row.export_kwh || 0,
        surplus: row.surplus_kwh || 0,
        import: Math.max(0, (row.import_kwh || 0) - modelledImport),
        import_modelled: modelledImport,
      },
    };
  });
}

/**
 * The inputs a scenario starts from: its defaults, the measured efficiency
 * where the history has one and ``useMeasured`` asks for it, the price of the
 * Energy page.
 */
export function calculatorStart(defaults, scenario, useMeasured = false) {
  const base = { ...(defaults?.scenarios?.[scenario] || {}) };
  const measured = defaults?.measured?.[scenario];
  if (useMeasured && measured) {
    for (const key of ["efficiency", "running_loss_w", "standby_w"]) {
      if (Number.isFinite(measured[key])) base[key] = measured[key];
    }
  }
  return {
    ...base,
    price_per_kwh: defaults?.price_per_kwh ?? 0,
    feed_in_per_kwh: 0,
    battery_price: 0,
    lifetime_years: 15,
  };
}

/** The query of one calculation: the scenario and every finite input; ``curve`` only when a size-independent input changed. */
export function calculatorQuery(scenario, values, withCurve = true) {
  const query = { scenario };
  for (const field of CALCULATOR_FIELDS) {
    const value = Number(values?.[field.id]);
    if (Number.isFinite(value)) query[field.id] = value;
  }
  if (!withCurve) query.curve = 0;
  return query;
}

/** The key of what the capacity curve depends on: everything but the size. */
export function curveKey(scenario, values) {
  const query = calculatorQuery(scenario, values);
  delete query.capacity_kwh;
  return JSON.stringify(query);
}

/** The capacity bars, the chosen size and the knee marked by index. */
export function capacityBars(answer, capacity) {
  const rows = answer?.curve || [];
  const bars = rows.map((row, index) => ({ start: index + 1, capacity: row.capacity_kwh, values: { net: Math.max(0, row.net_kwh) } }));
  let marked = null;
  let best = Infinity;
  rows.forEach((row, index) => {
    const distance = Math.abs(row.capacity_kwh - Number(capacity));
    if (distance < best) {
      best = distance;
      marked = index;
    }
  });
  const knee = rows.findIndex((row) => row.capacity_kwh === answer?.knee_kwh);
  return { bars, marked, knee: knee >= 0 ? knee : null };
}


/** The efficiency table's ranges and paths, in the order the Energy page shows them. */
export const EFFICIENCY_RANGES = Object.freeze(["30d", "90d", "365d"]);
export const EFFICIENCY_PATHS = Object.freeze(["direct", "pv_charge", "discharge", "battery_path", "ac_round_trip"]);

/**
 * One row per device and one for all of them: each path's efficiency at its
 * typical power, with the fitted curve (best efficiency and the loss while it
 * runs) where the path has one, and the idle draw. A row with nothing
 * measured is left out.
 */
export function efficiencyRows(answer) {
  if (!answer?.available) return [];
  const row = (key, summary, all = false) => {
    if (!summary) return null;
    const line = (figures) => (figures ? { value: figures.typical, max: figures.efficiency, loss: figures.running_loss_w } : null);
    const ratio = (figures) => (figures ? { value: figures.efficiency } : null);
    const scalar = (value) => (value === null || value === undefined ? null : { value });
    const paths = {
      direct: line(summary.direct),
      pv_charge: ratio(summary.pv_charge),
      discharge: line(summary.discharge),
      battery_path: scalar(summary.battery_path),
      ac_round_trip: scalar(summary.ac_round_trip),
    };
    const idle = summary.idle_w ?? null;
    if (!Object.values(paths).some(Boolean) && idle === null) return null;
    return { key, all, paths, idle };
  };
  const devices = Object.entries(answer.devices || {}).map(([name, summary]) => row(name, summary)).filter(Boolean);
  const total = devices.length > 1 ? row("all", answer.all, true) : null;
  return total ? [...devices, total] : devices;
}

/** A forecast's line: dashed, in every chart of the page. */
export const FORECAST_DASH = Object.freeze([6, 4]);
/** A line drawn for comparison -- this morning's forecast, the cloudless sky: dotted, in grey rather than an energy's colour. */
export const REFERENCE_DASH = Object.freeze([2, 4]);

/**
 * One rule for the page's charts: the energy's colour says what is drawn, the
 * line how it is known -- dashed the forecast, solid or filled what was
 * measured, the shaded band the forecast's range (its two bounds read as one
 * legend entry), dotted grey this morning's forecast.
 */
export const POWER_SERIES = Object.freeze({
  pv: { token: ENERGY.pv, fill: false, dash: FORECAST_DASH },
  pv_p10: { token: ENERGY.pv, edge: true, fill: false },
  pv_p90: { token: ENERGY.pv, edge: true, fill: false },
  pv_actual: { token: ENERGY.pv },
  pv_morning: { token: CHART.muted, fill: false, dash: REFERENCE_DASH },
  load: { token: ENERGY.home, fill: false, dash: FORECAST_DASH },
  load_actual: { token: ENERGY.home, fill: false },
});

export const SOC_SERIES = Object.freeze({
  soc: { token: ENERGY.soc, fill: false, dash: FORECAST_DASH },
  soc_p10: { token: ENERGY.soc, edge: true, fill: false },
  soc_p90: { token: ENERGY.soc, edge: true, fill: false },
  soc_actual: { token: ENERGY.soc, fill: false },
});

/** The weather's own lines: no energy wears them, so they borrow no energy's colour. */
export const CONDITION_TOKENS = Object.freeze({ temperature: UNIT_TOKENS[0], cloud_cover: CHART.muted });

export const WEATHER_SERIES = Object.freeze({
  clear_sky: { token: CHART.muted, fill: false, dash: REFERENCE_DASH },
  ghi_forecast: { token: ENERGY.pv, fill: false, dash: FORECAST_DASH },
  ghi_actual: { token: ENERGY.pv },
});

/** The level as a word key and as filled steps of a four-step meter. */
export function levelView(level) {
  if (!LEVELS.includes(level)) return { key: "forecast.level.none", filled: 0 };
  return { key: `forecast.level.${level}`, filled: level + 1 };
}

export function skyIcon(sky) {
  return SKY_ICONS[sky] || "cloud";
}

/** The day the view shows: today is the snapshot's first day, tomorrow its second. */
export function viewDay(snapshot, view) {
  const days = snapshot?.days || [];
  if (view === "today") return days[0] || null;
  if (view === "tomorrow") return days[1] || null;
  return null;
}

/** The time axis of a day: today from its midnight, where the series says when that was, else from the forecast's first step. */
export function dayRange(day, view, series) {
  if (!day) return null;
  if (view === "today" && Number.isFinite(series?.start) && Number.isFinite(series?.end)) return [series.start, series.end];
  return [day.start, day.end];
}

/** Indexes of the snapshot curve's steps that fall inside one day. */
export function stepsOf(curve, day) {
  if (!curve?.times || !day) return [];
  const result = [];
  curve.times.forEach((time, index) => {
    if (time >= day.start && time < day.end) result.push(index);
  });
  return result;
}

const pick = (list, indexes) => indexes.map((index) => (list ? (list[index] ?? null) : null));

/**
 * The power chart of one day: the forecast's middle and range, and for today
 * what came so far and what the morning's forecast said, on one time axis.
 * ``device`` narrows the forecast to one device's PV.
 */
export function powerChart(snapshot, view, series, device = "") {
  const day = viewDay(snapshot, view);
  const curve = snapshot?.curve;
  const indexes = stepsOf(curve, day);
  const forecastTimes = pick(curve?.times, indexes);
  const values = {};
  const byTime = new Map();
  const put = (id, times, list) => {
    times.forEach((time, position) => {
      if (!byTime.has(time)) byTime.set(time, {});
      byTime.get(time)[id] = list[position];
    });
  };
  if (device) {
    put("pv", forecastTimes, pick(curve?.devices?.[device]?.pv_w, indexes));
  } else {
    put("pv", forecastTimes, pick(curve?.pv_w?.p50, indexes));
    put("pv_p10", forecastTimes, pick(curve?.pv_w?.p10, indexes));
    put("pv_p90", forecastTimes, pick(curve?.pv_w?.p90, indexes));
    if (curve?.load_w) put("load", forecastTimes, pick(curve.load_w.p50, indexes));
  }
  if (view === "today" && series?.time) {
    put("pv_actual", series.time, series.actual?.pv || []);
    if (!device && series.actual?.load) put("load_actual", series.time, series.actual.load);
    if (!device && series.issued?.intraday?.pv) put("pv_morning", series.time, series.issued.intraday.pv);
  }
  const time = [...byTime.keys()].sort((a, b) => a - b);
  const ids = new Set();
  byTime.forEach((entry) => Object.keys(entry).forEach((id) => ids.add(id)));
  ids.forEach((id) => {
    values[id] = time.map((stamp) => byTime.get(stamp)[id] ?? null);
  });
  const shown = Object.keys(POWER_SERIES).filter((id) => ids.has(id) && values[id].some((value) => value !== null));
  return { time, values, ids: shown, range: dayRange(day, view, series) };
}

/** The charge chart of one day: the forecast's middle and range, today's actual charge beside it. */
export function socChart(snapshot, view, series, device = "") {
  const day = viewDay(snapshot, view);
  const curve = snapshot?.curve;
  const indexes = stepsOf(curve, day);
  const forecastTimes = pick(curve?.times, indexes);
  const byTime = new Map();
  const put = (id, times, list) => {
    times.forEach((time, position) => {
      if (!byTime.has(time)) byTime.set(time, {});
      byTime.get(time)[id] = list[position];
    });
  };
  if (device) {
    put("soc", forecastTimes, pick(curve?.devices?.[device]?.soc, indexes));
  } else {
    put("soc", forecastTimes, pick(curve?.soc?.p50, indexes));
    put("soc_p10", forecastTimes, pick(curve?.soc?.p10, indexes));
    put("soc_p90", forecastTimes, pick(curve?.soc?.p90, indexes));
  }
  if (view === "today" && series?.time) put("soc_actual", series.time, series.actual?.soc || []);
  const time = [...byTime.keys()].sort((a, b) => a - b);
  const values = {};
  const ids = Object.keys(SOC_SERIES).filter((id) => [...byTime.values()].some((entry) => entry[id] !== undefined && entry[id] !== null));
  ids.forEach((id) => {
    values[id] = time.map((stamp) => byTime.get(stamp)[id] ?? null);
  });
  return { time, values, ids, range: dayRange(day, view, series) };
}

/** The day's hours with the energy of each flow part in kWh, from the quarter-hour flows. */
export function hourlyFlows(snapshot, view) {
  const day = viewDay(snapshot, view);
  const curve = snapshot?.curve;
  const indexes = stepsOf(curve, day);
  const flows = curve?.flows_w;
  if (!flows || !indexes.length) return [];
  const hours = new Map();
  const quarter = (curve.step_seconds || 900) / 3600;
  indexes.forEach((index) => {
    const time = curve.times[index];
    const hour = time - (time % 3600);
    if (!hours.has(hour)) hours.set(hour, Object.fromEntries(FLOW_PARTS.map((part) => [part.id, 0])));
    const entry = hours.get(hour);
    FLOW_PARTS.forEach((part) => {
      entry[part.id] += ((flows[part.id]?.[index] || 0) * quarter) / 1000;
    });
  });
  return [...hours.entries()].sort((a, b) => a[0] - b[0]).map(([start, values]) => ({ start, values }));
}

/** A window ``{start, end}`` as two times, or null. */
export function windowTimes(window) {
  if (!window || window.start === null || window.end === null) return null;
  return [window.start, window.end];
}

/** The week's days as bars: PV and load with their ranges, the level and the sky. */
export function weekBars(snapshot) {
  return (snapshot?.days || []).map((day) => ({
    date: day.date,
    start: day.start,
    coarse: Boolean(day.coarse),
    sky: day.sky,
    level: day.level,
    full: day.battery_full_probability,
    pv: day.pv_kwh || null,
    load: day.load_kwh || null,
  }));
}

/** What the page names while the forecast is switched off: four things it does, each in its own colour. */
export const INTRO_FEATURES = Object.freeze([
  { id: "pv", icon: "sun", tone: "c-pv", title: "forecast.intro.pv", text: "forecast.intro.pvText" },
  { id: "full", icon: "battery-full", tone: "c-bat", title: "forecast.intro.full", text: "forecast.intro.fullText" },
  { id: "window", icon: "washing-machine", tone: "c-out", title: "forecast.intro.window", text: "forecast.intro.windowText" },
  { id: "learns", icon: "graduation-cap", tone: "c-acc", title: "forecast.intro.learns", text: "forecast.intro.learnsText" },
]);

/** And what it needs and what it leaves alone: the internet, InfluxDB, the control. */
export const INTRO_FACTS = Object.freeze([
  { id: "online", icon: "globe", title: "forecast.intro.online", text: "forecast.intro.onlineText" },
  { id: "influx", icon: "database", title: "forecast.intro.influx", text: "forecast.intro.influxText" },
  { id: "display", icon: "shield-check", title: "forecast.intro.display", text: "forecast.intro.displayText" },
]);

const EXAMPLE_WEEK = Object.freeze([
  ["mixed", 2, 0.8],
  ["clear", 3, 0.95],
  ["overcast", 0, 0.1],
  ["mixed", 1, 0.45],
  ["clear", 3, 0.95],
  ["clear", 2, 0.85],
  ["mixed", 1, 0.3],
]);
const EXAMPLE_PV_KWH = Object.freeze([null, 31.5, 9.8, 19.6, 33.1, 29.4, 16.2]);

const bump = (hour, middle, width) => Math.exp(-(((hour - middle) / width) ** 2));

/** The local midnight ``days`` calendar days after the one given: 23 or 25 hours on, across a clock change. */
function localMidnight(midnight, days) {
  const date = new Date(midnight * 1000);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days).getTime() / 1000;
}

function localDate(epoch) {
  const date = new Date(epoch * 1000);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

/**
 * A made-up summer day and week in the snapshot's shape, from the local
 * midnight given, for the page to draw while the forecast is switched off:
 * a PV day with a passing cloud in the afternoon and a household's morning,
 * noon and evening, then six days, one per calendar day. Never an
 * installation's figures.
 */
export function exampleSnapshot(midnight) {
  const times = [];
  const pv = { p10: [], p50: [], p90: [] };
  const load = [];
  for (let step = 0; step < 96; step += 1) {
    const hour = step / 4;
    const sun = hour > 6 && hour < 20.5 ? Math.sin((Math.PI * (hour - 6)) / 14.5) ** 1.6 : 0;
    const middle = Math.round(4200 * sun * (1 - 0.3 * bump(hour, 15.5, 0.7)));
    times.push(midnight + step * 900);
    pv.p10.push(Math.round(middle * 0.7));
    pv.p50.push(middle);
    pv.p90.push(Math.round(middle * 1.15));
    load.push(Math.round(260 + 550 * bump(hour, 7.25, 0.8) + 650 * bump(hour, 12.5, 1) + 700 * bump(hour, 18.75, 1.3)));
  }
  const energy = (list) => Math.round(list.reduce((total, value) => total + value, 0) / 400) / 10;
  const today = energy(pv.p50);
  const house = energy(load);
  const days = EXAMPLE_WEEK.map(([sky, level, full], index) => {
    const start = localMidnight(midnight, index);
    const middle = EXAMPLE_PV_KWH[index] ?? today;
    return {
      date: localDate(start),
      start,
      end: localMidnight(midnight, index + 1),
      coarse: index > 1,
      sky,
      level,
      battery_full_probability: full,
      pv_kwh: { p10: Math.round(middle * 7) / 10, p50: middle, p90: Math.round(middle * 11.5) / 10 },
      load_kwh: { p10: Math.round(house * 8.5) / 10, p50: house, p90: Math.round(house * 11.5) / 10 },
    };
  });
  return { days, curve: { times, pv_w: pv, load_w: { p50: load } } };
}

/** The highest value a chart of the week reaches, rounded up to a clean figure. */
export function niceMax(values, floor = 1) {
  const max = Math.max(floor, ...values.filter((value) => Number.isFinite(value)));
  const magnitude = 10 ** Math.floor(Math.log10(max));
  const steps = [1, 2, 2.5, 5, 10];
  return steps.map((step) => step * magnitude).find((value) => value >= max) || max;
}

export const SUN_SCALE_QUANTILE = 0.9;

/**
 * Cells of the learned table for one sky class, each with its share of the
 * strong end of the scale: the ``SUN_SCALE_QUANTILE`` of the cells' values,
 * so a lone cell at the horizon, where a little irradiance makes a large
 * factor, does not pale everything else. A cell above it counts as full.
 */
export function sunCells(plant, sky) {
  const cells = (plant?.cells || []).filter((cell) => cell.sky === sky);
  const values = cells.map((cell) => cell.k).sort((a, b) => a - b);
  let strong = 0;
  if (values.length) {
    const position = (values.length - 1) * SUN_SCALE_QUANTILE;
    const low = Math.floor(position);
    const high = Math.min(low + 1, values.length - 1);
    strong = values[low] + (values[high] - values[low]) * (position - low);
  }
  return cells.map((cell) => ({ ...cell, share: strong > 0 ? Math.min(1, cell.k / strong) : 0 }));
}

/** A temperature band in words, ``{key, vars}``: the lowest band reads "below", the highest "and warmer", the others "from to". */
export function temperatureBandLabel(entry, temperature) {
  const deg = temperature?.band_deg ?? 5;
  if (entry.band <= (temperature?.lowest ?? -Infinity)) return { key: "forecast.temperature.below", vars: { high: entry.band + deg } };
  if (entry.band >= (temperature?.highest ?? Infinity)) return { key: "forecast.temperature.above", vars: { low: entry.band } };
  return { key: "forecast.temperature.band", vars: { low: entry.band, high: entry.band + deg } };
}

/** The year's sun positions (``plant.learning.positions``) the input has not learned under ``sky``: those without a learned cell. */
export function missingPositions(plant, sky) {
  const learned = new Set((plant?.cells || []).filter((cell) => cell.sky === sky).map((cell) => `${cell.az}|${cell.el}`));
  return (plant?.learning?.positions || []).filter(([az, el]) => !learned.has(`${az}|${el}`)).map(([az, el]) => ({ az, el }));
}

/** A sun position as a point of the polar map: the zenith in the middle, the horizon at ``radius``, north up. */
export function polarPoint(azimuth, elevation, radius) {
  const distance = ((90 - Math.max(0, Math.min(90, elevation))) / 90) * radius;
  const angle = (azimuth * Math.PI) / 180;
  return { x: distance * Math.sin(angle), y: -distance * Math.cos(angle) };
}

/** The outline of a bin (azimuth from ``az`` for 10°, elevation from ``el`` for 5°) as an SVG path on the polar map. */
export function binPath(az, el, radius, azStep = 10, elStep = 5) {
  const corners = [
    polarPoint(az, el, radius),
    polarPoint(az + azStep, el, radius),
    polarPoint(az + azStep, el + elStep, radius),
    polarPoint(az, el + elStep, radius),
  ];
  const outer = ((90 - el) / 90) * radius;
  const inner = ((90 - Math.min(90, el + elStep)) / 90) * radius;
  const [a, b, c, d] = corners.map((point) => `${point.x.toFixed(2)} ${point.y.toFixed(2)}`);
  return `M ${a} A ${outer.toFixed(2)} ${outer.toFixed(2)} 0 0 1 ${b} L ${c} A ${inner.toFixed(2)} ${inner.toFixed(2)} 0 0 0 ${d} Z`;
}

/** The accuracy rows in the order the table lists them: newest first. */
export function accuracyRows(series) {
  return [...(series?.days || [])].reverse();
}

/** The forecasts the accuracy view scores, in the order its table lists them: the evening before, that morning, live. */
export const SCORED_FORECASTS = Object.freeze(["dayahead", "intraday", "latest"]);

/**
 * The accuracy view's tiles: each scored forecast of PV and of consumption,
 * named by the day it is for, a row per quantity; ``narrow`` is a tile's
 * place where two tiles share a row, a row per forecast.
 */
export const ACCURACY_TILES = Object.freeze([
  Object.freeze({ key: "pv_dayahead", kind: "pv", issued: "dayahead", tone: "c-pv", icon: "calendar-clock", narrow: 1 }),
  Object.freeze({ key: "pv_intraday", kind: "pv", issued: "intraday", tone: "c-pv", icon: "sunrise", narrow: 3 }),
  Object.freeze({ key: "pv_latest", kind: "pv", issued: "latest", tone: "c-pv", icon: "activity", narrow: 5 }),
  Object.freeze({ key: "load_dayahead", kind: "load", issued: "dayahead", tone: "c-out", icon: "calendar-clock", narrow: 2 }),
  Object.freeze({ key: "load_intraday", kind: "load", issued: "intraday", tone: "c-out", icon: "sunrise", narrow: 4 }),
  Object.freeze({ key: "load_latest", kind: "load", issued: "latest", tone: "c-out", icon: "activity", narrow: 6 }),
]);

const given = (value) => typeof value === "number" && Number.isFinite(value);

/**
 * Which way a forecast leaned, in words: ``{key, vars}`` for "more came than
 * forecast" when ``bias`` (what came less the forecast, in percent of what
 * came, as the accuracy ranges give it) is above zero, "less came" below it,
 * "right on average" where it rounds to nothing; ``null`` without a bias or a
 * forecast. The words count in percent of the forecast, as "more than
 * forecast" reads: 10 kWh against 20 kWh forecast is 50 % less, not the
 * range's −100 %.
 */
export function biasWords(format, bias) {
  if (!given(bias) || bias >= 100) return null;
  const ofForecast = bias / (1 - bias / 100);
  const shown = format.percent(Math.abs(ofForecast));
  if (shown === format.percent(0)) return { key: "forecast.accuracy.biasNone", vars: {} };
  return { key: ofForecast > 0 ? "forecast.accuracy.biasMore" : "forecast.accuracy.biasLess", vars: { value: shown } };
}

/** A percent with its sign, as ``format`` writes it: "+5 %", "−3 %", and no sign where it rounds to nothing. */
export function signedPercent(format, value) {
  const zero = format.percent(0);
  const shown = format.percent(value);
  if (shown === zero || shown.replace(/^[-−]/, "") === zero) return zero;
  return `${value > 0 ? "+" : ""}${shown}`.replace("-", "−");
}

/**
 * An accuracy table figure: kWh with two decimals, so a dull day's 0.31 and
 * 0.36 stay apart: "8.44", signed "+0.30", "−1.06", without a sign where it
 * rounds to nothing, and with "kWh" where no column head names the unit.
 */
export function accuracyKwh(format, value, { signed = false, unit = false } = {}) {
  if (!given(value)) return format.number(value, 2);
  const shown = format.number(signed ? Math.abs(value) : value, 2);
  const sign = !signed || shown === format.number(0, 2) ? "" : value > 0 ? "+" : "−";
  return `${sign}${shown}${unit ? "\u00a0kWh" : ""}`;
}

/** How far a forecast may be off, in percent of it, and still count as on target in ``accuracyCause``. */
export const CAUSE_PERCENT = 20;

/** How far a forecast may be off in kWh and still count as on target, so a day with almost no PV is not a miss for its percent alone. */
export const CAUSE_KWH = 0.2;

/** The causes ``accuracyCause`` names besides a day left out, each with its own words. */
export const CAUSES = Object.freeze(["fine", "weather", "model", "learning"]);

/** Whether one forecast of a day was off: by more than ``CAUSE_PERCENT`` of it and more than ``CAUSE_KWH`` at once, the kWh to the hundredth the table shows. */
function missed(row, issued) {
  const percent = row?.[`pv_${issued}_error_percent`];
  const forecast = row?.[`pv_${issued}_kwh`];
  const actual = row?.pv_actual_kwh;
  if (!given(percent)) return null;
  const kwh = given(forecast) && given(actual) ? Math.round(Math.abs(actual - forecast) * 100) / 100 : Infinity;
  return Math.abs(percent) > CAUSE_PERCENT && kwh > CAUSE_KWH;
}

/**
 * Why a day's PV forecast was off: "excluded" for a day left out, "fine"
 * while neither the live nor the evening before's forecast missed
 * (``missed``), "weather" where the live forecast, which already knows the
 * weather from the satellites, hit and the evening before's did not, and
 * "model" where the live forecast missed too, "learning" when the model made
 * less than ``learnedFrom`` of that day from its own positions; a missed day
 * whose learned share is not known is "model", since the weather is ruled out
 * either way. ``null`` without a scored live forecast.
 */
export function accuracyCause(row, learnedFrom) {
  if (row?.excluded) return "excluded";
  const live = missed(row, "latest");
  if (live === null) return null;
  if (live) {
    const learned = row?.pv_latest_learned;
    return given(learned) && given(learnedFrom) && learned < learnedFrom ? "learning" : "model";
  }
  return missed(row, "dayahead") ? "weather" : "fine";
}

/** One kept forecast of one day: what it said, how far what came was from it in kWh (positive: more came), and its percent; ``null`` without a forecast. */
export function accuracyCell(row, kind, issued) {
  const forecast = row?.[`${kind}_${issued}_kwh`];
  if (!given(forecast)) return null;
  const actual = row?.[`${kind}_actual_kwh`];
  const percent = row?.[`${kind}_${issued}_error_percent`];
  return {
    forecast,
    deviation: given(actual) ? Math.round((actual - forecast) * 100) / 100 : null,
    percent: given(percent) ? percent : null,
  };
}

const PUBLISH_REASONS = Object.freeze({
  forecast_publish_broker_missing: "missing",
  forecast_publish_broker_unknown: "unknown",
  forecast_publish_broker_invalid: "invalid",
  forecast_publish_broker_is_cloud: "cloud",
  forecast_publish_broker_off: "off",
  forecast_publish_broker_unused: "unused",
  forecast_publish_credentials_unresolved: "credentials",
  unreachable: "unreachable",
});

export const PUBLISH_REASON_KEYS = Object.freeze([...Object.values(PUBLISH_REASONS), "refused"]);

/**
 * Why the forecast's MQTT publishing does not run, from its status:
 * ``{broker, reason, code}``, the reason a key of ``forecast.publish.reason``
 * (null for a code it has no words for), or null while it runs or is off.
 */
export function publishProblem(status) {
  const publish = status?.publish;
  if (!publish || typeof publish !== "object" || !publish.error) return null;
  const code = String(publish.error);
  const reason = PUBLISH_REASONS[code] || (code.startsWith("refused_") ? "refused" : null);
  return { broker: publish.broker ? String(publish.broker) : "", reason, code };
}

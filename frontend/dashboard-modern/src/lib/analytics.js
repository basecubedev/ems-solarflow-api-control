// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The Analytics views. Each view requests exactly the series it shows and
 * integrates only those: a KPI that read a series its view never asked for
 * would silently show nothing (agent-rules, paired registries).
 */

import { integrateKwh } from "./history.js";
import { consumerSeriesId } from "./consumers.js";
import { cellSeriesIds, cellStyle } from "./cells.js";
import { CHART, ENERGY } from "./palette.js";

export const ANALYTICS_RANGES = Object.freeze(["1h", "6h", "24h", "7d", "30d", "365d"]);

export const ANALYTICS_VIEWS = Object.freeze([
  { id: "overview", series: ["pv", "output", "battery"], kpis: ["pv", "output", "charge", "discharge"] },
  // AC charging is grid power the battery took, drawn in the grid's colour but
  // dotted and unfilled beside the grid's own line.
  { id: "grid", series: ["grid", "home", "ac_charge"], kpis: ["gridImport", "gridExport", "home", "acCharge"], styles: { ac_charge: { fill: false, dash: [2, 4] } } },
  { id: "pv", series: ["pv", "output"], kpis: ["pv", "pvPeak", "output"] },
  // Modern only: the consumers that drew most, each its own series, stacked on
  // the rest of the house, which is Home less them (consumers.js restOfHouse).
  { id: "consumers", series: ["home"], kpis: [], consumers: true, modernOnly: true },
  // Everything about the battery: its power, charge, temperature, cells and
  // winter, for every device or one (battery.js BATTERY_MEASURES).
  { id: "battery", series: [], kpis: [], cells: true, modernOnly: true },
]);

export const ANALYTICS_OVERLAYS = Object.freeze(["target", "grid", "ac_charge", "soc"]);

export const SERIES_STYLE = Object.freeze({
  pv: { token: ENERGY.pv },
  output: { token: ENERGY.output },
  battery: { token: ENERGY.battery },
  grid: { token: ENERGY.grid, signed: true },
  home: { token: ENERGY.home },
  home_other: { token: CHART.other },
  ac_charge: { token: ENERGY.ac_charge },
  target: { token: ENERGY.target, fill: false },
  soc: { token: ENERGY.soc, ink: ENERGY.socInk, unit: "%", fill: false, dash: [6, 4] },
});

const pos = (v) => Math.max(0, v);
const neg = (v) => Math.max(0, -v);

export const KPIS = Object.freeze({
  pv: { series: "pv", kind: "energy", transform: pos, token: ENERGY.pv },
  output: { series: "output", kind: "energy", transform: pos, token: ENERGY.output },
  charge: { series: "battery", kind: "energy", transform: pos, token: ENERGY.battery },
  discharge: { series: "battery", kind: "energy", transform: neg, token: ENERGY.battery },
  gridImport: { series: "grid", kind: "energy", transform: pos, token: ENERGY.grid },
  gridExport: { series: "grid", kind: "energy", transform: neg, token: ENERGY.grid },
  home: { series: "home", kind: "energy", transform: pos, token: ENERGY.output },
  acCharge: { series: "ac_charge", kind: "energy", transform: pos, token: ENERGY.grid },
  pvPeak: { series: "pv", kind: "peak", token: ENERGY.pv },
});

export function viewById(id) {
  return ANALYTICS_VIEWS.find((view) => view.id === id) || ANALYTICS_VIEWS[0];
}

/** The series one request asks for: the view's own plus the overlays the reader switched on. */
export function requestedSeries(view, overlays, consumers = [], pack = null) {
  if (view.consumers) return [...consumers.map(consumerSeriesId), ...view.series];
  if (view.cells) return pack === null ? [] : cellSeriesIds(pack);
  const ids = [...view.series];
  overlays.forEach((id) => {
    if (ANALYTICS_OVERLAYS.includes(id) && !ids.includes(id)) ids.push(id);
  });
  return ids;
}

/**
 * How one series is drawn in a view: an overlay, a series the view does not
 * carry itself, is a dashed line without a fill, as Classic draws every
 * overlay; the view's own series keep their style.
 */
export function seriesStyle(view, id) {
  const cell = cellStyle(id);
  if (cell) return { token: cell.token, fill: cell.fill };
  const style = { ...(SERIES_STYLE[id] || {}), ...(view.styles?.[id] || {}) };
  return view.series.includes(id) ? style : { ...style, fill: false, dash: [6, 4] };
}

/** Classic's runtimeRoleLabel: AC input wherever a writable device has acMode 1, output elsewhere. */
export function runtimeRole(snapshot, deviceName = "") {
  const devices = snapshot?.devices || {};
  const names = deviceName ? [deviceName] : Object.keys(devices);
  let input = false;
  let output = false;
  names.forEach((name) => {
    const device = devices[name];
    if (!device || device.read_only === true) return;
    if (Number(device.ac_mode) === 1) input = true;
    else output = true;
  });
  if (input && output) return "mixed";
  if (input) return "input";
  return output ? "output" : null;
}

/** The energy one series of an answer carries, positive only; null when the answer has no such series. */
export function seriesKwh(data, id) {
  const values = data?.series?.[id];
  return values ? integrateKwh(data.time, values, { transform: pos }) : null;
}

export function computeKpi(id, data) {
  const kpi = KPIS[id];
  if (!kpi || !data) return null;
  const values = data.series?.[kpi.series];
  if (!values) return null;
  if (kpi.kind === "peak") {
    const numbers = values.filter((v) => v !== null && v !== undefined && Number.isFinite(Number(v))).map(Number);
    return numbers.length ? Math.max(...numbers) : null;
  }
  return integrateKwh(data.time, values, { transform: kpi.transform });
}

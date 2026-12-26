// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The Analytics battery view: what the batteries did over a range, as
 * InfluxDB records it (ems.history.schema BATTERY_DOWNSAMPLED), for every
 * device at once or for one.
 *
 * One measure is drawn at a time, each on its own unit: the battery's power
 * beside the packs', the packs' states of charge, their temperatures beside
 * the inverter's, one pack's cell voltages, their voltages beside the
 * device's, their currents, or what the battery accepts. For every device a
 * measure with an ``each`` series draws that series once per device (the
 * device's battery power, charge, warmest pack, lowest cell or voltage,
 * ``<series>@<device>``); the others need one device. The winter measure
 * shows what a cold morning does in one view: what charged the battery, PV
 * or AC, where the device's power went, its charge against the minimum, and
 * the packs' temperatures in a second chart under it. A pack's power and
 * current are kept positive while it charges, as the battery is, and drawn
 * below zero while it charges, as the battery is (history.shownValue). The
 * states the device and the EMS report (heating, too cold, charging role,
 * winter hold) are no lines but lanes under the chart. Basic shows what a
 * battery in the cold needs and how its packs share the work; Expert adds
 * the rest, among it the device's states no hardware has yet been seen to
 * report as anything but missing or off (too cold, derating).
 */

import { MISSING } from "../../../shared/lib/format.js";
import { SERIES_STYLE } from "./analytics.js";
import { ampText } from "./batteryAxes.js";
import { cellSeriesIds, MAX_PACK_NUMBER } from "./cells.js";
import { gapLimit, sampleSpacing, zoomSpan } from "./history.js";
import { CHART, ENERGY, STATE_TOKENS, unitDash, unitToken } from "./palette.js";

const WINTER_POWER = Object.freeze(["pv", "ac_charge", "battery", "output"]);
const WINTER_SERIES = Object.freeze([...WINTER_POWER, "soc", "min_soc", "winter_target"]);
const LOW_HIGH = (low, high, format) => [{ label: low, reach: "min", format }, { label: high, reach: "max", format }];
const BOTH_WAYS = (format) => [{ label: "battery.strongestDischarge", reach: "discharge", format }, { label: "battery.strongestCharge", reach: "charge", format }];

/**
 * What the batteries view can draw. ``perPack`` names the series a measure
 * reads once per pack, ``device`` the device's own line beside them, and
 * ``kpis`` what the cards under the chart show over the range, a card with a
 * ``series`` reading that series of the pack shown rather than the chart's.
 * The winter measure draws the device's ``own`` series instead, which bring
 * their charge levels along and so take no overlays, a second chart of the
 * measure named ``beside`` under it, and in Basic too the ``lanes`` that say
 * what the EMS decided.
 */
export const BATTERY_MEASURES = Object.freeze([
  { id: "power", unit: "W", perPack: "pack_power", device: "battery", each: "battery", energy: ["charge", "discharge"], kpis: [], eachKpis: [] },
  { id: "charge", unit: "%", perPack: "pack_soc", each: "soc", kpis: LOW_HIGH("battery.lowestCharge", "battery.highestCharge", "percent"), eachKpis: LOW_HIGH("battery.lowestDeviceCharge", "battery.highestDeviceCharge", "percent") },
  { id: "temperature", unit: "°C", perPack: "pack_temp", device: "device_temp", each: "pack_temp_max", kpis: LOW_HIGH("battery.coldest", "battery.warmest", "temperature"), eachKpis: [{ label: "battery.warmest", reach: "max", format: "temperature" }] },
  { id: "cells", unit: "V", each: "cell_low", kpis: [...LOW_HIGH("series.cellMin", "series.cellMax", "voltage"), { label: "battery.cellSpread", reach: "max", format: "millivolt", series: "cell_spread" }], eachKpis: [{ label: "series.cellMin", reach: "min", format: "voltage" }] },
  { id: "winter", unit: "W", own: WINTER_SERIES, beside: "temperature", lanes: ["ac_input", "winter_hold"], overlays: false, kpis: [] },
  { id: "voltage", unit: "V", perPack: "pack_voltage", device: "device_voltage", each: "device_voltage", expert: true, kpis: LOW_HIGH("battery.lowestVoltage", "battery.highestVoltage", "voltage"), eachKpis: LOW_HIGH("battery.lowestDeviceVoltage", "battery.highestDeviceVoltage", "voltage") },
  { id: "current", unit: "A", perPack: "pack_current", expert: true, kpis: BOTH_WAYS("current") },
  { id: "limits", unit: "W", expert: true, kpis: [] },
]);

export const BATTERY_OVERLAYS = Object.freeze([
  { id: "soc" },
  { id: "min_soc", expert: true },
  { id: "winter_target", expert: true },
]);

export const STATE_LANES = Object.freeze([
  { id: "heat_state", token: STATE_TOKENS.heat_state, source: "device" },
  { id: "low_temp", token: STATE_TOKENS.low_temp, expert: true, source: "device" },
  { id: "ac_input", token: STATE_TOKENS.ac_input, expert: true, source: "ems" },
  { id: "winter_hold", token: STATE_TOKENS.winter_hold, expert: true, source: "ems" },
  { id: "derate", token: STATE_TOKENS.derate, expert: true, source: "device" },
  { id: "error_flag", token: STATE_TOKENS.error_flag, expert: true, source: "device" },
]);

const LIMIT_SERIES = Object.freeze(["charge_avail", "discharge_avail", "input_limit"]);
const PERCENT_SERIES = Object.freeze({ soc: ENERGY.soc, min_soc: ENERGY.battery, winter_target: ENERGY.target });
const LIMIT_TOKENS = Object.freeze({ charge_avail: ENERGY.battery, discharge_avail: ENERGY.output, input_limit: ENERGY.grid });

/** What a detail level offers: every entry in Expert, the ones not marked ``expert`` in Basic. */
function offered(entries, expert) {
  return entries.filter((entry) => expert || !entry.expert);
}

export function batteryMeasures(expert) {
  return offered(BATTERY_MEASURES, expert);
}

function measureEntry(id) {
  return BATTERY_MEASURES.find((entry) => entry.id === id);
}

/** The measure shown: the one asked for while the detail level offers it, else the power. */
export function shownMeasure(wanted, expert) {
  return batteryMeasures(expert).find((measure) => measure.id === wanted) || BATTERY_MEASURES[0];
}

/** The overlays a detail level offers, every measure taking all of them but one whose series bring their own; for every device only the charge of all of them. */
export function batteryOverlays(expert, measure, everyDevice = false) {
  if (measureEntry(measure)?.overlays === false) return [];
  return offered(BATTERY_OVERLAYS, expert).filter((overlay) => !everyDevice || overlay.id === "soc");
}

/** Whether a measure can be drawn for every device at once, one line each. */
export function measureForEveryDevice(measure) {
  return Boolean(measureEntry(measure)?.each);
}

/** The id that reads ``series`` of one device: ``<series>@<device>``, the device percent-encoded. */
export function deviceSeriesId(series, device) {
  return `${series}@${encodeURIComponent(device)}`;
}

/** The series and the device a ``<series>@<device>`` id reads, or null for any other id. */
export function seriesDevice(id) {
  const text = String(id);
  const at = text.lastIndexOf("@");
  if (at <= 0 || at === text.length - 1) return null;
  try {
    return { series: text.slice(0, at), device: decodeURIComponent(text.slice(at + 1)) };
  } catch {
    return null;
  }
}

/** The series a measure draws for every device: its ``each`` series once per device, then the overlays it takes. */
export function everyDeviceChartIds(measure, names, overlays, expert) {
  const each = measureEntry(measure)?.each;
  if (!each || !names.length) return [];
  const allowed = new Set(batteryOverlays(expert, measure, true).map((overlay) => overlay.id));
  return [...names.map((name) => deviceSeriesId(each, name)), ...overlays.filter((id) => allowed.has(id))];
}

/** The lanes' series: each lane once, or for every device once per device. */
export function laneSeriesIds(lanes, names = null) {
  return names ? lanes.flatMap((lane) => names.map((name) => deviceSeriesId(lane.id, name))) : lanes.map((lane) => lane.id);
}

/** The lanes a detail level offers, and in Basic the ones a measure names besides. */
export function stateLanes(expert, measure) {
  const named = measureEntry(measure)?.lanes || [];
  return STATE_LANES.filter((lane) => expert || !lane.expert || named.includes(lane.id));
}

/**
 * The packs a measure with a line per pack draws: every pack the device
 * reports, one with a temperature or a charge but no cell voltage too, the
 * ones the history view offers for it, and as many as it counts.
 */
export function shownPacks(device, offered) {
  const numbers = new Set([...(offered?.cells || []), ...(device?.cells || [])].map((entry) => entry.pack));
  const counted = Math.min(Number(device?.packs) || 0, MAX_PACK_NUMBER);
  for (let pack = 1; pack <= counted; pack += 1) numbers.add(pack);
  return [...numbers].filter((pack) => Number.isInteger(pack) && pack > 0 && pack <= MAX_PACK_NUMBER).sort((a, b) => a - b);
}

/** The series a measure with a line per pack reads for its packs, none for another measure. */
export function packSeriesIds(measure, packs) {
  const kind = BATTERY_MEASURES.find((entry) => entry.id === measure)?.perPack;
  return kind ? packs.map((pack) => `${kind}:${pack}`) : [];
}

const PER_PACK_KINDS = Object.freeze(BATTERY_MEASURES.filter((entry) => entry.perPack).map((entry) => entry.perPack));

/** The pack a per-pack series (``pack_temp:<n>``, ``pack_soc:<n>``) reads, or null for any other series. */
export function seriesPack(id) {
  const match = /^([a-z_]+):([1-9][0-9]*)$/.exec(String(id));
  return match && PER_PACK_KINDS.includes(match[1]) ? Number(match[2]) : null;
}

/**
 * The series the chart draws: a line per pack and the device's own line
 * beside them, one pack's cell voltages, or the limits, then the overlays
 * switched on that the measure takes.
 */
export function batteryChartIds(measure, packs, pack, overlays, expert) {
  const entry = measureEntry(measure);
  const perPack = packSeriesIds(measure, packs);
  const device = entry?.device;
  const own = entry?.own ? [...entry.own] : perPack.length ? [...perPack, ...(device ? [device] : [])] : measure === "cells" ? (pack === null ? [] : cellSeriesIds(pack)) : measure === "limits" ? [...LIMIT_SERIES] : [];
  const allowed = new Set(batteryOverlays(expert, measure).map((overlay) => overlay.id));
  return own.length ? [...own, ...overlays.filter((id) => allowed.has(id))] : [];
}

/** What the device says it accepts now: a device that never says, as several Zendure models, reports 0 W all along. */
const ACCEPTED_SERIES = Object.freeze(["charge_avail", "discharge_avail"]);

/**
 * The chart's series without a charge or discharge accepted that never rose
 * above 0 W in the range read, so a device that does not report them draws no
 * flat line; every series stays while nothing is read yet.
 */
export function reportedSeriesIds(ids, values) {
  if (!values) return ids;
  return ids.filter((id) => !ACCEPTED_SERIES.includes(id) || (Array.isArray(values[id]) && values[id].some((value) => Number(value) > 0)));
}

/** The series of the second chart a measure draws under its own, the measure it names ``beside``; none without one. */
export function besideChartIds(measure, packs) {
  const beside = measureEntry(measure)?.beside;
  return beside ? batteryChartIds(beside, packs, null, [], false) : [];
}

/** A pack's or a device's line: its unit colour, dotted once the colours come round again. */
function unitLine(named, index) {
  const dash = unitDash(index);
  return { ...named, token: unitToken(index), fill: false, ...(dash ? { dash } : {}) };
}

/** The sum of several series point by point, null where none of them has a value: the battery of every device drawn. */
export function sumSeries(lists) {
  const length = Math.max(0, ...lists.map((list) => (Array.isArray(list) ? list.length : 0)));
  return Array.from({ length }, (_, index) => {
    const values = lists.map((list) => list?.[index]).filter((value) => value !== null && value !== undefined && Number.isFinite(Number(value)));
    return values.length ? values.reduce((total, value) => total + Number(value), 0) : null;
  });
}

/** What one request asks for: the charts' series, the cards' and the lanes the measure shows, for every device once per device. */
export function batteryRequest(chartIds, expert, cards = [], measure = null, names = null) {
  return chartIds.length ? [...chartIds, ...cards, ...laneSeriesIds(stateLanes(expert, measure), names)] : [];
}

/** The series a measure's cards read beside its chart, for the pack shown. */
export function cardSeriesIds(measure, pack) {
  const kpis = BATTERY_MEASURES.find((entry) => entry.id === measure)?.kpis || [];
  return pack === null ? [] : kpis.filter((kpi) => kpi.series).map((kpi) => `${kpi.series}:${pack}`);
}

/**
 * How a battery series is drawn and named; ``label`` is a string key, ``args``
 * its values. In the winter measure the device's power is drawn as the other
 * views draw it.
 */
export function batteryStyle(id, measure = null, names = []) {
  const one = seriesDevice(id);
  if (one) return unitLine({ text: one.device }, Math.max(0, names.indexOf(one.device)));
  if (id === "battery") return { label: "series.battery", ...SERIES_STYLE.battery };
  const pack = seriesPack(id);
  if (pack !== null) return unitLine({ label: "series.pack", args: { n: pack } }, pack - 1);
  if (id in PERCENT_SERIES) return { label: `series.${id}`, token: PERCENT_SERIES[id], unit: "%", ink: CHART.muted, fill: false, dash: [6, 4] };
  if (measure === "winter" && WINTER_POWER.includes(id)) return { label: `series.${id}`, ...SERIES_STYLE[id] };
  if (id === "device_temp" || id === "device_voltage") return { label: `series.${id}`, token: ENERGY.inverter, fill: false };
  if (LIMIT_SERIES.includes(id)) return { label: `series.${id}`, token: LIMIT_TOKENS[id], fill: false };
  return null;
}

/**
 * The stretches a lane is on, as ``{start, end}`` in epoch seconds. A point
 * is on while its value is above zero; it lasts until the next point, or one
 * typical step when it is the last one or the next one is further away than
 * the gap limit (``history.gapLimit``): a gap in the data, a null or a
 * stretch without points, ends a stretch rather than bridging it.
 */
export function laneSegments(time, values) {
  const segments = [];
  if (!Array.isArray(time) || !Array.isArray(values)) return segments;
  const spacing = sampleSpacing(time) || 0;
  const limit = gapLimit(time);
  let open = null;
  for (let index = 0; index < time.length; index += 1) {
    const value = values[index];
    const on = value !== null && value !== undefined && Number(value) > 0;
    const joined = index + 1 < time.length && time[index + 1] - time[index] <= limit;
    const end = joined ? time[index + 1] : time[index] + spacing;
    if (on && open) open.end = end;
    else if (on) open = { start: time[index], end };
    else if (open) {
      segments.push(open);
      open = null;
    }
    if (open && !joined) {
      segments.push(open);
      open = null;
    }
  }
  return segments;
}

/** How long a lane was on, in seconds. */
export function laneSeconds(segments) {
  return segments.reduce((total, segment) => total + (segment.end - segment.start), 0);
}

/** Whether a lane has any reading at all; one the device never reported is left out rather than shown off. */
export function laneReported(values) {
  return Array.isArray(values) && values.some((value) => value !== null && value !== undefined);
}

/** Each lane with its stretches, how long it was on and whether the device reported it at all. */
export function laneTotals(time, lanes) {
  return lanes.map((lane) => {
    const segments = laneSegments(time, lane.values);
    return { ...lane, reported: laneReported(lane.values), segments, seconds: laneSeconds(segments) };
  });
}

/**
 * Whether the lanes' points lie further apart than a minute. A point of a
 * long range is on when its state was on at any time of its window, so a
 * total over such points is an upper bound rather than a measurement.
 */
export function lanesCoarse(time) {
  const spacing = sampleSpacing(time);
  return spacing !== null && spacing > 60;
}

/** How long a lane was on, in the chart's span words and as an upper bound over coarse points; empty for no time. */
export function laneTime(seconds, t, f, coarse = false) {
  const span = zoomSpan(seconds);
  if (!span) return "";
  const time = t(span.key, { n: f.number(span.n, Number.isInteger(span.n) ? 0 : 1) });
  return coarse ? t("lanes.upTo", { time }) : time;
}

/**
 * What the folded States card says under its title: the states that were on
 * and for how long, that none was, or nothing while no state was reported.
 */
export function laneSummary(rows, t, f, coarse = false) {
  const on = rows.filter((row) => row.segments.length).map((row) => [row.label, laneTime(row.seconds, t, f, coarse)].filter(Boolean).join(" "));
  if (on.length) return on.join(" · ");
  return rows.some((row) => row.reported) ? t("lanes.noneOn") : "";
}

/**
 * Where a stretch sits in a time window, as shares of its width: ``left`` and
 * ``width`` cut to the window, or null for a stretch outside it, so a lane
 * draws what the chart above it shows, zoomed or not.
 */
export function laneSpan(segment, start, end) {
  if (!(end > start)) return null;
  const from = Math.max(segment.start, start);
  const to = Math.min(segment.end, end);
  if (!(to > from)) return null;
  return { left: (from - start) / (end - start), width: (to - from) / (end - start) };
}

/** Where the lanes' time scale is labelled: its start, its end and the points between, in epoch seconds. */
export function laneTicks(start, end, count = 5) {
  if (!(end > start) || count < 2) return [];
  return Array.from({ length: count }, (_, index) => start + ((end - start) * index) / (count - 1));
}

/**
 * What one card under the chart shows: the lowest or highest reading over
 * the range, or the strongest charge or discharge, each as a size, from
 * values kept positive while charging; null without a reading.
 */
export function batteryKpi(data, ids, reach) {
  if (reach === "charge" || reach === "discharge") {
    const value = packExtreme(data, ids, reach === "charge" ? "max" : "min");
    return value === null ? null : Math.max(0, reach === "charge" ? value : -value);
  }
  return packExtreme(data, ids, reach);
}

/** A card's value in its measure's unit. */
export function batteryKpiText(value, format, f) {
  if (format === "current") return ampText(value, f);
  if (format === "millivolt") return Number.isFinite(value) ? `${f.number(value * 1000, 0)}\u00a0mV` : MISSING;
  return f[format](value);
}

/** The lowest or the highest value any of the series reached over the range, null without a reading. */
export function packExtreme(data, ids, kind) {
  const values = ids
    .flatMap((id) => data?.series?.[id] || [])
    .filter((value) => value !== null && value !== undefined && Number.isFinite(Number(value)))
    .map(Number);
  if (!values.length) return null;
  return kind === "min" ? Math.min(...values) : Math.max(...values);
}

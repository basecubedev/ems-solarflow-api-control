// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Columnar history from /api/history/series and /api/analytics/series.
 *
 * Missing samples stay missing: a stretch without samples is a gap in the
 * chart and contributes nothing to an energy figure. It is never bridged by
 * interpolation and never counted as zero.
 */

export const DEFAULT_MAX_GAP_SECONDS = 15 * 60;

function value(values, index) {
  const raw = values?.[index];
  if (raw === null || raw === undefined) return null;
  const number = Number(raw);
  return Number.isFinite(number) ? number : null;
}

/** Median sample spacing (the lower one for an even count, as Classic), so the gap limit follows the data. */
export function sampleSpacing(time) {
  if (!Array.isArray(time) || time.length < 2) return null;
  const steps = [];
  for (let i = 1; i < time.length; i += 1) {
    const step = Number(time[i]) - Number(time[i - 1]);
    if (step > 0) steps.push(step);
  }
  if (!steps.length) return null;
  steps.sort((a, b) => a - b);
  return steps[Math.floor((steps.length - 1) / 2)];
}

export const GAP_FACTOR = 3;

/** Classic's integrationMaxGap: the longest step still integrated or drawn is three typical steps. */
export function gapLimit(time) {
  const spacing = sampleSpacing(time);
  if (!spacing) return DEFAULT_MAX_GAP_SECONDS;
  return spacing * GAP_FACTOR;
}

/**
 * Trapezoid integration in kWh over [from, to). A step whose ends are not both
 * measured, or that is longer than the gap limit, adds nothing.
 */
export function integrateKwh(time, values, { from = -Infinity, to = Infinity, transform = (v) => v, maxGap } = {}) {
  if (!Array.isArray(time) || time.length < 2) return null;
  const limit = maxGap ?? gapLimit(time);
  let wattSeconds = 0;
  let measured = false;
  for (let i = 1; i < time.length; i += 1) {
    const t0 = Number(time[i - 1]);
    const t1 = Number(time[i]);
    if (t1 <= from || t0 >= to) continue;
    const a = value(values, i - 1);
    const b = value(values, i);
    if (a === null || b === null) continue;
    const dt = t1 - t0;
    if (dt <= 0 || dt > limit) continue;
    const start = Math.max(t0, from);
    const end = Math.min(t1, to);
    const span = end - start;
    if (span <= 0) continue;
    const va = transform(a);
    const vb = transform(b);
    wattSeconds += ((va + vb) / 2) * span;
    measured = true;
  }
  return measured ? wattSeconds / 3600 / 1000 : null;
}

function localHour(day, hour) {
  return Math.floor(new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour).getTime() / 1000);
}

const NICE_STEPS = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];

/** The top of an hourly bar scale: the next round figure at or above the largest bar, or null when nothing is above zero. */
export function niceCeiling(value) {
  const number = Math.abs(Number(value));
  if (!Number.isFinite(number) || number <= 0) return null;
  const power = 10 ** Math.floor(Math.log10(number));
  const step = NICE_STEPS.find((candidate) => candidate * power >= number * (1 - 1e-9));
  return Number((step * power).toPrecision(6));
}

/**
 * Energy per local clock hour of one day; an hour without a measured step is
 * null, not zero. On the day the clocks go back, hour 2 holds both 02:00 hours;
 * on the day they go forward, the hour that does not exist is null.
 */
export function hourlyKwh(time, values, dayStartSeconds, { transform, maxGap } = {}) {
  const day = new Date(dayStartSeconds * 1000);
  return Array.from({ length: 24 }, (_, hour) => {
    const from = localHour(day, hour);
    const to = localHour(day, hour + 1);
    if (to <= from) return null;
    return integrateKwh(time, values, { from, to, transform, maxGap });
  });
}

/**
 * Runs without samples inside the measured span, for hatched "no data" bands.
 * With the ``span`` a chart shows, as [start, end], the stretch before the
 * first sample and after the last one counts too once it is longer than a
 * gap, so a range whose data begins late says so.
 */
export function gapRanges(time, seriesList, { maxGap, span } = {}) {
  if (!Array.isArray(time) || time.length < 2) return [];
  const limit = maxGap ?? gapLimit(time);
  const measuredAt = (index) => seriesList.some((values) => value(values, index) !== null);
  const ranges = [];
  let gapStart = null;
  let firstMeasured = null;
  let lastMeasured = null;
  for (let i = 0; i < time.length; i += 1) {
    const t = Number(time[i]);
    if (measuredAt(i)) {
      if (gapStart !== null) {
        ranges.push({ from: gapStart, to: t });
        gapStart = null;
      } else if (lastMeasured !== null && t - lastMeasured > limit) {
        ranges.push({ from: lastMeasured, to: t });
      }
      if (firstMeasured === null) firstMeasured = t;
      lastMeasured = t;
    } else if (lastMeasured !== null && gapStart === null) {
      gapStart = lastMeasured;
    }
  }
  if (!Array.isArray(span) || span.length !== 2 || firstMeasured === null) return ranges;
  const [from, to] = span.map(Number);
  if (firstMeasured - from > limit) ranges.unshift({ from, to: firstMeasured });
  if (to - lastMeasured > limit) ranges.push({ from: lastMeasured, to });
  return ranges;
}

/**
 * Running sums for a stacked chart: each list drawn on top of the ones before
 * it. A list with no value at a time adds nothing there; a time no list has
 * stays empty, so a gap remains a gap. Negative values add nothing.
 */
export function stackLists(lists) {
  const length = Math.max(0, ...lists.map((list) => list.length));
  const sums = new Array(length).fill(null);
  return lists.map((list) => {
    const out = new Array(length).fill(null);
    for (let i = 0; i < length; i += 1) {
      const value = Number(list[i]);
      if (list[i] !== null && list[i] !== undefined && Number.isFinite(value)) sums[i] = (sums[i] ?? 0) + Math.max(0, value);
      out[i] = sums[i];
    }
    return out;
  });
}

/**
 * uPlot draws a line between neighbouring points even across a missing hour
 * when the samples simply are not there. A null inserted into every gap longer
 * than the limit makes the chart show the gap.
 */
export function withGapBreaks(time, seriesList, { maxGap } = {}) {
  if (!Array.isArray(time) || time.length < 2) return { time: time || [], series: seriesList };
  const limit = maxGap ?? gapLimit(time);
  const outTime = [];
  const outSeries = seriesList.map(() => []);
  for (let i = 0; i < time.length; i += 1) {
    if (i > 0 && Number(time[i]) - Number(time[i - 1]) > limit) {
      outTime.push(Number(time[i - 1]) + limit / 2);
      outSeries.forEach((values) => values.push(null));
    }
    outTime.push(Number(time[i]));
    seriesList.forEach((values, index) => outSeries[index].push(value(values, i)));
  }
  return { time: outTime, series: outSeries };
}

/**
 * Classic's analyticsChartDisplayValue: a chart draws the battery charging
 * below zero and discharging above, so power into the battery and out of it
 * part at the axis, and each pack's power and current the same way. Display
 * only -- the API, the table's source data, the KPIs and every energy figure
 * keep charging positive.
 */
export function shownValue(id, raw) {
  if (raw === null || raw === undefined) return raw;
  return batteryPowerSeries(id) || /^pack_current:/.test(id) ? 0 - Number(raw) : raw;
}

/** Whether a series is a battery's power, the device's, one device's of several (``battery@<device>``) or a pack's: drawn below zero while it charges. */
export function batteryPowerSeries(id) {
  const text = String(id || "");
  return text === "battery" || text.startsWith("battery@") || /^pack_power:/.test(text);
}

/**
 * The span a chart's time axis shows for an answer's ``[start, end]``: up to
 * now at most, as a range reaching into the future has no data there yet,
 * but never short of the ``latest`` point, which a browser clock behind the
 * server's would cut off; null for none, or for one that starts later.
 */
export function shownSpan(span, now, latest = -Infinity) {
  if (!Array.isArray(span) || span.length !== 2) return null;
  const end = Math.min(Number(span[1]), Math.max(now, latest));
  return Number(span[0]) < end ? [Number(span[0]), end] : null;
}

/**
 * Classic's analyticsSeriesTooltip for the drawn battery: the value reads back
 * as Charge or Discharge and its size, never as the flipped sign. Below a
 * kilowatt the size is the whole watts Classic rounds it to; a kilowatt figure
 * keeps its exact size, so the formatter rounds it once, as every other
 * series. ``key`` is null for a value that rounds to no power at all.
 */
export function batteryReading(shown) {
  const rounded = Math.round(Number(shown));
  const watts = Math.abs(rounded) < 1000 ? Math.abs(rounded) : Math.abs(Number(shown));
  if (rounded < 0) return { key: "chart.charge", watts };
  if (rounded > 0) return { key: "chart.discharge", watts };
  return { key: null, watts: 0 };
}

/** A power axis label in W or kW; a negative one carries the minus sign every other power figure here uses. */
export function axisPower(value, f) {
  if (value === 0) return "0";
  const sign = value < 0 ? "−" : "";
  const size = Math.abs(value);
  return size >= 1000 ? `${sign}${f.number(size / 1000, 1)} kW` : `${sign}${f.number(size, 0)} W`;
}

/** Local midnight of the day ``days`` away from ``date``: a calendar day is 23, 24 or 25 hours long. */
export function localDayStart(date = new Date(), days = 0) {
  const start = new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
  return Math.floor(start.getTime() / 1000);
}

/**
 * Today so far against yesterday up to the same clock time, both integrated
 * from the same history the same way, so the comparison is like for like.
 */
export function sameTimeComparison(history, seriesId, nowSeconds, dayStartSeconds, transform) {
  const values = history?.series?.[seriesId];
  if (!values) return null;
  const now = new Date(nowSeconds * 1000);
  const yesterdayStart = localDayStart(new Date(dayStartSeconds * 1000), -1);
  const sameTimeYesterday = Math.floor(
    new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, now.getHours(), now.getMinutes(), now.getSeconds()).getTime() / 1000,
  );
  const today = integrateKwh(history.time, values, { from: dayStartSeconds, to: nowSeconds, transform });
  const yesterday = integrateKwh(history.time, values, {
    from: yesterdayStart,
    to: sameTimeYesterday,
    transform,
  });
  if (today === null || yesterday === null) return null;
  const firstSample = Number(history.time?.[0]);
  if (!Number.isFinite(firstSample) || firstSample > yesterdayStart + gapLimit(history.time)) return null;
  return { today, yesterday, delta: today - yesterday };
}

/** Span multiplier for one wheel notch or one button press, and the narrowest window, as Classic's chart zoom. */
export const ZOOM_STEP = 1.6;
export const MIN_ZOOM_SPAN_S = 60;

/**
 * Whether an x window differs from the extent it lies in, either way; a
 * window equal to it within half a percent is no zoom at all.
 */
export function zoomDiffers(min, max, start, end) {
  const nums = [min, max, start, end];
  if (!nums.every((n) => typeof n === "number" && Number.isFinite(n))) return false;
  const span = end - start;
  if (!(span > 0)) return false;
  const eps = span * 0.005;
  return Math.abs(min - start) > eps || Math.abs(max - end) > eps;
}

/**
 * The x window that zooming by ``factor`` (a span multiplier, below 1 zooms
 * in) around ``center`` gives, clamped into the outer bounds; what lies under
 * the pointer stays under it. Null when the inputs describe no window.
 */
export function zoomStep(min, max, center, factor, start, end) {
  const nums = [min, max, center, factor, start, end];
  if (!nums.every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  const outer = end - start;
  if (!(outer > 0) || !(max > min) || !(factor > 0)) return null;
  const span = max - min;
  const next = Math.min(Math.max(span * factor, Math.min(MIN_ZOOM_SPAN_S, outer)), outer);
  const anchor = Math.min(Math.max(center, min), max);
  let low = anchor - ((anchor - min) / span) * next;
  if (low < start) low = start;
  if (low + next > end) low = end - next;
  return { min: low, max: low + next };
}

/** How far one press of the earlier or later button moves a zoomed window: a quarter of its span. */
export const PAN_STEP = 0.25;

/**
 * The x window moved by ``shift`` seconds (negative is earlier) at its own
 * span, stopping at the outer bounds. Null when the inputs describe no window.
 */
export function panStep(min, max, shift, start, end) {
  const nums = [min, max, shift, start, end];
  if (!nums.every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  const outer = end - start;
  if (!(outer > 0) || !(max > min)) return null;
  const span = Math.min(max - min, outer);
  const low = Math.min(Math.max(min + shift, start), end - span);
  return { min: low, max: low + span };
}

/** The pixels one mouse-wheel notch counts as when zooming: one zoom step (``wheelZoomFactor``). */
const NOTCH_PX = 100;
/** The pixels macOS reports for one line of a mouse wheel, in every browser. */
const MAC_LINE_PX = 4.000244140625;

/**
 * What a wheel event over a chart asks for, in pixels: a sideways scroll (a
 * touchpad swipe, or Shift with a mouse wheel) moves the window, anything
 * else zooms it. A mouse wheel's notch zooms one step however many pixels
 * its platform reports for it; it shows by counting in lines or pages, by a
 * ``wheelDeltaY`` in whole notches of 120 that is not a touchpad's three
 * times its pixels, or by macOS's line of pixels. A touchpad's scroll zooms
 * by its pixels, and its pinch, a wheel with Ctrl held in tiny steps, tenfold.
 * ``pagePx`` is a page's width, for a wheel that counts in pages.
 */
export function wheelGesture({ deltaX = 0, deltaY = 0, deltaMode = 0, wheelDeltaY = 0, shiftKey = false, ctrlKey = false } = {}, pagePx = 800) {
  const unit = deltaMode === 1 ? 33 : deltaMode === 2 ? pagePx : 1;
  const x = deltaX * unit;
  const y = deltaY * unit;
  if (shiftKey && !x) return { pan: y };
  if (Math.abs(x) > Math.abs(y)) return { pan: x };
  const touchpad = wheelDeltaY === -3 * deltaY;
  const notch =
    deltaMode !== 0 ||
    (wheelDeltaY !== 0 && wheelDeltaY % 120 === 0 && !touchpad) ||
    (deltaY !== 0 && Number.isInteger(Math.abs(deltaY) / MAC_LINE_PX));
  if (notch) return { zoom: Math.sign(y) * NOTCH_PX };
  return { zoom: ctrlKey ? y * 10 : y };
}

/** The span multiplier for a wheel's pixels: a mouse notch (100 px) or more is one zoom step, a touchpad's small deltas a share of one. */
export function wheelZoomFactor(pixels) {
  if (!Number.isFinite(pixels) || pixels === 0) return 1;
  return ZOOM_STEP ** Math.max(-1, Math.min(1, pixels / NOTCH_PX));
}

/**
 * The x window a two-finger pinch gives: the span ``pinch`` began with,
 * scaled by how much nearer or further apart the fingers are than at its
 * start, the time first under their midpoint kept under it at ``fraction``
 * of the plot's width. Clamped like a zoom step; null when the inputs
 * describe no window.
 */
export function pinchWindow(pinch, distance, fraction, start, end) {
  const { span, anchor, distance: from } = pinch || {};
  const nums = [span, anchor, from, distance, fraction, start, end];
  if (!nums.every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  const outer = end - start;
  if (!(outer > 0) || !(span > 0) || !(from > 0) || !(distance > 0)) return null;
  const next = Math.min(Math.max((span * from) / distance, Math.min(MIN_ZOOM_SPAN_S, outer)), outer);
  const low = Math.min(Math.max(anchor - fraction * next, start), end - next);
  return { min: low, max: low + next };
}

/**
 * Escape leaves a zoom only when no dialog or popover is open to take it for
 * itself: closing the sign-in or the appearance menu keeps the chart as it is.
 */
export function escapeLeavesZoom(event, root = globalThis.document) {
  if (event?.key !== "Escape" || event.defaultPrevented) return false;
  if (!root) return true;
  try {
    return !root.querySelector("dialog[open], [popover]:popover-open");
  } catch {
    return !root.querySelector("dialog[open]");
  }
}

/**
 * Where the + and − buttons zoom around: the middle of the data inside the
 * window, so a fixed day that has data only up to now is never zoomed into
 * its empty future; the window's middle when no data falls inside it.
 */
export function zoomCenter(min, max, first, last) {
  const low = Math.max(min, first);
  const high = Math.min(max, last);
  return Number.isFinite(low) && Number.isFinite(high) && low <= high ? (low + high) / 2 : (min + max) / 2;
}

/** A week less the hour a clock may skip: seven local days apart, two ticks share a weekday and time. */
const WEEK_S = 7 * 86400 - 3600;
/** A day tick names the day an hour on: where a clock skips its midnight, the tick falls on 23:00 the evening before. */
const HOUR_MS = 3600000;

function isMidnight(ms) {
  const date = new Date(ms);
  return date.getHours() === 0 && date.getMinutes() === 0 && date.getSeconds() === 0;
}

/**
 * The time axis' ticks as a strip under the chart draws them: one per grid
 * line the chart drew (``splits``), each with the label the chart wrote there,
 * or an empty one where it left that line unlabelled (``values``).
 */
export function frameTicks(splits, values) {
  if (!Array.isArray(splits)) return [];
  return splits.map((at, index) => ({ at, text: values?.[index] == null ? "" : String(values[index]) }));
}

/**
 * The labels of a time axis, in the shortest form in which no two ticks share
 * one. Ticks a day or more apart: the date, else the date with its year. Closer
 * ones: the clock time (with its seconds for ticks less than a minute apart), a
 * later midnight naming its weekday; else the weekday and time; else the date
 * and time. Where no form tells every tick apart, as in the hour a clock goes
 * back, the form that tells the most apart, the shorter on a tie. A tick that
 * a skipped hour brought closer than the step to the one before it stays
 * unlabelled (null) in the wider forms, so two wide labels do not overlap; a
 * plain clock time fits there and keeps its label unless it would repeat one.
 */
export function tickLabels(splits, step, f) {
  const seconds = step < 60;
  const crowded = (index) => step < 86400 && index > 0 && splits[index] - splits[index - 1] < step;
  const forms = step >= 86400
    ? [(ms) => f.date(ms + HOUR_MS, { short: true }), (ms) => f.date(ms + HOUR_MS, { numeric: true })]
    : [
        (ms, index) => (index > 0 && isMidnight(ms) ? `${f.weekday(ms)} ${f.time(ms, { seconds })}` : f.time(ms, { seconds })),
        (ms) => `${f.weekday(ms)} ${f.time(ms, { seconds })}`,
        (ms) => f.dateTime(ms, { seconds }),
      ];
  const labelled = forms.map((form) => splits.map((at, index) => (crowded(index) ? null : form(at * 1000, index))));
  const distinct = (labels) => new Set(labels.filter((label) => label !== null)).size;
  const best = labelled.reduce((best, labels) => (distinct(labels) > distinct(best) ? labels : best));
  if (step >= 86400 || best !== labelled[0]) return best;
  return best.map((label, index) => {
    if (label !== null) return label;
    const clock = forms[0](splits[index] * 1000, index);
    return best.includes(clock) ? null : clock;
  });
}

/** Room between ticks: a date and time from a week on is wider than a clock time, and wider still with a past year. */
export function tickSpace(min, max) {
  if (!(max - min >= WEEK_S)) return 72;
  return new Date(min * 1000).getFullYear() === new Date().getFullYear() ? 100 : 125;
}

/** Room right of the plot for half the last tick's label: a date and time, or a weekday with seconds at a closing midnight. */
export function tickPad(min, max) {
  if (max - min >= WEEK_S) return 64;
  return max - min < 1800 ? 44 : 32;
}

/** A window of at least a minute around its middle: a shorter one would be ticked in fractions of a second. */
export function atLeastAMinute(min, max) {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max - min >= MIN_ZOOM_SPAN_S) return [min, max];
  const middle = (min + max) / 2;
  return [middle - MIN_ZOOM_SPAN_S / 2, middle + MIN_ZOOM_SPAN_S / 2];
}

/**
 * The length of a zoomed window as Classic names its KPIs' period: minutes
 * below an hour, tenths of hours below two days, tenths of days beyond.
 */
export function zoomSpan(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  const tenths = (value) => Math.round(value * 10) / 10;
  if (seconds < 3600) return { key: "chart.span.m", n: Math.max(1, Math.round(seconds / 60)) };
  if (seconds < 2 * 86400) return { key: "chart.span.h", n: tenths(seconds / 3600) };
  return { key: "chart.span.d", n: tenths(seconds / 86400) };
}

const SOURCE_KEYS = Object.freeze({ sqlite: "source.sqlite", influxdb: "source.influxdb", preview: "source.preview", demo: "source.demo" });

/** Where a series answer came from, as the chart's badge names it; null for a source it does not name. */
export function sourceKey(source) {
  return Object.hasOwn(SOURCE_KEYS, source) ? SOURCE_KEYS[source] : null;
}

/** What an empty chart says: still loading, unavailable, or no samples in this range. */
export function emptyKey(data, failed) {
  if (!data) return failed ? "chart.unavailable" : "chart.loading";
  return data.meta?.unavailable ? "chart.unavailable" : "chart.empty";
}

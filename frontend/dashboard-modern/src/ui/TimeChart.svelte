<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { untrack } from "svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { prefs } from "../state/prefs.svelte.js";
  import Icon from "../../../shared/ui/Icon.svelte";
  import { batteryPowerSeries, frameTicks, withGapBreaks, stackLists, gapRanges, sampleSpacing, shownValue, batteryReading, axisPower, tickLabels, tickPad, tickSpace, atLeastAMinute, ZOOM_STEP, PAN_STEP, escapeLeavesZoom, zoomCenter, zoomDiffers, zoomStep, panStep, pinchWindow, wheelGesture, wheelZoomFactor } from "../lib/history.js";
  import { voltRange } from "../lib/cells.js";
  import { CHART } from "../lib/palette.js";
  import { ampRange, ampText, celsiusRange, celsiusTick, currentReading } from "../lib/batteryAxes.js";

  /**
   * One uPlot instance per chart, kept across data refreshes (setData) and
   * rebuilt only when its structure changes: the series, the colour scheme,
   * the language or the height. A mouse
   * drag across the plot zooms into that stretch; a refresh of the same data
   * keeps the zoom, and a new range, device or view (``scope``) drops it.
   * The wheel, a two-finger pinch and the + and − buttons zoom too; a
   * sideways scroll, a one-finger swipe and the earlier and later buttons
   * move a zoomed window. Escape and Reset zoom leave
   * it, and a rebuild for a new scheme or language keeps it. How far out it
   * may zoom is the fixed ``xRange``, else ``bounds``, else the loaded data;
   * ``onzoom`` hears every window, and null for the way back, so a page can
   * read the window from the server. A page that leaves the zoom by itself
   * changes ``scope``. A series in percent reads against its own 0-100
   * scale on the right, as the SoC is drawn, labelled in the series'
   * ``ink`` -- a text colour, since the line's own may be too dark to read.
   * The battery is drawn charging below zero, and its
   * legend and table read Charge or Discharge (``shownValue``).
   * ``stacked`` draws each series on top of the ones before it, as parts of
   * one whole; the legend and the table keep each series' own value.
   * ``unit`` "V" reads the left axis in volts, close around the data, for
   * cell voltages; "°C" in degrees, always showing 0 °C, for temperatures;
   * "A" in whole amps, always showing 0 A, for currents;
   * "%" from 0 to 100 %, for charge levels, with a series in percent on that
   * same axis rather than a second one; every other chart reads it in watts
   * from zero. A fixed ``xRange`` marks the stretch at its start or end
   * without data as it marks a gap. ``busy``
   * lays a Loading pill over the plot, or over its empty frame, while a page
   * reads new data for it, taking no room, so nothing around the chart moves.
   * Charts under one ``sync`` key show the same moment under the cursor, but only the chart
   * dragged across draws the selection and zooms; a chart given
   * ``follow`` takes the window ``{start, end}`` the page last heard from
   * ``onzoom``, or null for the way back, so charts drawn one over the other
   * zoom together; one without it keeps its own. ``alignPercent`` keeps the
   * room a percent scale takes on the right free, so a chart drawn under one
   * with that scale ends its time axis where that one does.
   * ``onframe`` hears, after every redraw, the window the time axis shows
   * (``min``, ``max``), how far the plot sits from the chart's left and right
   * edges in pixels and the axis' ``ticks`` ``{at, text}`` -- one per grid
   * line, ``text`` empty where the axis leaves it unlabelled -- so a strip
   * drawn under it keeps its time axis; ``oncursor`` hears the moment under
   * the cursor, or null once it leaves. Neither is told when the chart goes:
   * the page knows when it has nothing to draw.
   * ``bands`` ({ upper, lower, token, label }) shades the room between two series,
   * a forecast's range around its middle; a series with ``edge`` is such a
   * bound, drawn as a faint thin line. A band with a ``label`` stands in the
   * legend for its two bounds, as one entry reading lower to upper. A dashed
   * series' legend mark is a dashed line, a dotted one's (``dash`` of 2 or
   * less) a dotted line. ``unit`` "W/m²" reads the axis as
   * irradiance from zero.
   * ``restAt`` (epoch seconds, a page's now) is the moment the legend reads
   * while nothing points at the chart: the last step at or before it that
   * holds a value, so a chart that runs on into a forecast reads now rather
   * than its last step. Outside the window shown, and without it, the legend
   * rests on the last step that holds a value, as a chart of the past does.
   * ``roam`` (``[start, end]``, epoch seconds) lets the window travel and zoom
   * out across that whole stretch rather than only the range shown: the range
   * is a window into it, moved by a swipe, a sideways scroll or the Earlier and
   * Later buttons whether or not it is zoomed, and Reset zoom, Escape or a
   * window that is the range again return to it.
   */
  let {
    series,
    time = [],
    values = {},
    xRange = null,
    height = 300,
    showTable = false,
    label = "",
    emptyText = "",
    scope = "",
    bounds = null,
    onzoom = null,
    busy = false,
    stacked = false,
    unit = "W",
    sync = "",
    follow = undefined,
    alignPercent = false,
    onframe = null,
    oncursor = null,
    roam = null,
    bands = [],
    restAt = null,
  } = $props();

  let host = $state();
  const PERCENT_AXIS_PX = 56;
  let chart = null;
  let signature = "";
  let cursorIndex = $state(null);
  let zoomed = $state(false);
  let viewWindow = $state.raw(null);
  let zoomWindow = null;
  let zoomScope = null;
  const touches = new Map();
  /** How far one finger travels sideways before it moves the chart, so a tap or a page scroll that drifts does not. */
  const SWIPE_START_PX = 8;
  let gesture = null;
  let pendingWindow = null;
  let frame = 0;

  const f = $derived(fmt());
  const prepared = $derived.by(() => {
    const lists = series.map((s) => (values?.[s.id] || []).map((raw) => shownValue(s.id, raw)));
    const broken = withGapBreaks(time, lists);
    return { time: broken.time, lists: broken.series, shown: lists };
  });
  /**
   * Stretches without data, and at the range's start or end. A window a
   * ``roam`` lets travel marks only the gaps inside its data: a stretch at its
   * edges it has not read yet stays blank rather than drawn as no data.
   */
  const gaps = $derived(gapRanges(time, prepared.shown, { span: roams && viewWindow ? null : xRange }));
  const plotted = $derived(stacked ? stackLists(prepared.lists) : prepared.lists);
  const roams = $derived(Array.isArray(roam) && roam.length === 2 && roam[1] > roam[0]);
  /** Whether the window shown touches the start or the end of where it may go, re-read as new data widens it. */
  const atEdge = $derived.by(() => {
    const limits = outer();
    const shownNow = viewWindow ?? (roams && home() ? { min: home()[0], max: home()[1] } : null);
    if (!shownNow || !limits) return { start: false, end: false };
    const slack = roams ? (shownNow.max - shownNow.min) * 0.005 : 0;
    return { start: shownNow.min - limits[0] <= slack, end: limits[1] - shownNow.max <= slack };
  });
  const hasData = $derived(prepared.lists.some((list) => list.some((v) => v !== null)));
  /** A chart given a ``roam`` keeps its axes and controls over a window without data, so it can move on from there. */
  const drawable = $derived(hasData || roams);
  const shown = $derived.by(() => {
    if (xRange) return { from: xRange[0], to: xRange[1] - 1 };
    const stamps = prepared.time;
    return stamps.length ? { from: stamps[0], to: stamps[stamps.length - 1] } : { from: 0, to: 0 };
  });
  const windowShown = $derived(viewWindow ? { from: viewWindow.min, to: viewWindow.max } : shown);
  /** Whether a moment is named with its date: the window spans days, or a window zoomed or moved to another day than today. */
  const multiDay = $derived.by(() => {
    const to = new Date(windowShown.to * 1000).toDateString();
    return new Date(windowShown.from * 1000).toDateString() !== to || (viewWindow !== null && to !== new Date().toDateString());
  });
  /** Samples less than a minute apart: a time without its seconds would name several of them. */
  const subMinute = $derived((sampleSpacing(time) ?? 60) < 60);

  function stampText(seconds) {
    return multiDay ? f.dateTime(seconds * 1000, { seconds: subMinute }) : f.time(seconds * 1000, { seconds: subMinute });
  }

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function alpha(color, a) {
    const hex = color.replace("#", "");
    if (!/^[0-9a-f]{6}$/i.test(hex)) return color;
    const n = parseInt(hex, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }

  function areaFill(color) {
    return (u) => {
      const { top, height: h } = u.bbox;
      const y0 = u.valToPos(0, "y", true);
      const zero = Math.min(1, Math.max(0, (y0 - top) / h));
      const gradient = u.ctx.createLinearGradient(0, top, 0, top + h);
      gradient.addColorStop(0, alpha(color, 0.3));
      gradient.addColorStop(zero, alpha(color, 0.02));
      gradient.addColorStop(1, alpha(color, 0.24));
      return gradient;
    };
  }

  const IRRADIANCE = "W/m²";

  function irradianceText(value) {
    return `${f.number(Number(value), 0)} ${IRRADIANCE}`;
  }

  function valueText(value, s) {
    if (value === null || value === undefined) return "—";
    if (s?.unit === "%" || unit === "%") return f.percent(value);
    if (unit === "V") return f.voltage(value);
    if (unit === "A" && /^pack_current:/.test(s?.id || "") && Number.isFinite(Number(value))) {
      const reading = currentReading(value);
      return reading.key ? t(reading.key, { v: ampText(reading.amps, f) }) : ampText(0, f);
    }
    if (unit === "A") return ampText(value, f);
    if (unit === "°C" && s?.unit !== "%") return f.temperature(value);
    if (unit === IRRADIANCE) return irradianceText(value);
    if (batteryPowerSeries(s?.id) && Number.isFinite(Number(value))) {
      const reading = batteryReading(value);
      return reading.key ? t(reading.key, { v: f.power(reading.watts) }) : f.power(0);
    }
    return f.power(value, { signed: Boolean(s?.signed) });
  }

  function shadedBands() {
    return (bands || [])
      .map((band) => ({ upper: series.findIndex((s) => s.id === band.upper), lower: series.findIndex((s) => s.id === band.lower), token: band.token }))
      .filter((band) => band.upper >= 0 && band.lower >= 0)
      .map((band) => ({ series: [band.upper + 1, band.lower + 1], fill: alpha(token(band.token), 0.16) }));
  }

  function onPercentScale(s) {
    return unit !== "%" && s.unit === "%";
  }

  /** Tells ``onframe`` the window, the plot's place in the chart and the time axis' labels just drawn. */
  function reportFrame(u) {
    if (!onframe || !host) return;
    const plot = u.over.getBoundingClientRect();
    const box = host.getBoundingClientRect();
    const axis = u.axes[0];
    const ticks = frameTicks(axis._splits, axis._values);
    onframe({ min: u.scales.x.min, max: u.scales.x.max, left: plot.left - box.left, right: box.right - plot.right, ticks });
  }

  function reportCursor(u) {
    if (!oncursor) return;
    const left = u.cursor.left;
    oncursor(Number.isFinite(left) && left >= 0 ? u.posToVal(left, "x") : null);
  }

  function drawGaps(u) {
    const ranges = gaps;
    if (!ranges.length) return;
    const { ctx } = u;
    const { top, height: h, left, width } = u.bbox;
    const ratio = globalThis.devicePixelRatio || 1;
    const muted = token(CHART.muted);
    ctx.save();
    for (const range of ranges) {
      const x1 = Math.max(left, u.valToPos(range.from, "x", true));
      const x2 = Math.min(left + width, u.valToPos(range.to, "x", true));
      if (!Number.isFinite(x1) || !Number.isFinite(x2) || x2 - x1 < 2) continue;
      ctx.save();
      ctx.beginPath();
      ctx.rect(x1, top, x2 - x1, h);
      ctx.clip();
      ctx.strokeStyle = alpha(muted, 0.18);
      ctx.lineWidth = ratio;
      for (let x = x1 - h; x < x2; x += 7 * ratio) {
        ctx.beginPath();
        ctx.moveTo(x, top + h);
        ctx.lineTo(x + h, top);
        ctx.stroke();
      }
      ctx.restore();
      if (x2 - x1 > 48 * ratio) {
        ctx.fillStyle = muted;
        ctx.font = `${11 * ratio}px InterVariable, sans-serif`;
        ctx.textAlign = "center";
        ctx.fillText(t("chart.noData"), (x1 + x2) / 2, top + 14 * ratio);
      }
    }
    ctx.restore();
  }

  function applyZoom(next) {
    zoomWindow = next;
    viewWindow = next;
    zoomed = true;
    chart?.setScale("x", next);
    onzoom?.(next);
  }

  function zoomToSelection(u) {
    const { left, width } = u.select;
    if (width < 6) return;
    const min = u.posToVal(left, "x");
    const max = u.posToVal(left + width, "x");
    u.setSelect({ left: 0, top: 0, width: 0, height: 0 }, false);
    const limits = outer();
    const next = limits ? zoomStep(min, max, (min + max) / 2, 1, limits[0], limits[1]) : { min, max };
    if (!next || wayBack(next, limits)) return;
    applyZoom(next);
  }

  function resetZoom(heard = true) {
    dropPending();
    zoomWindow = null;
    viewWindow = null;
    zoomed = false;
    const stamps = prepared.time;
    const span = xRange ? [xRange[0], xRange[1]] : stamps.length ? [stamps[0], stamps[stamps.length - 1]] : null;
    if (chart && span) chart.setScale("x", { min: span[0], max: span[1] });
    if (heard) onzoom?.(null);
  }

  /** Takes the window a chart beside this one zoomed to, or its way back, without telling ``onzoom`` again. */
  function followZoom(window) {
    if (!window) {
      if (zoomed) resetZoom(false);
      return;
    }
    const next = { min: window.start, max: window.end };
    if (zoomWindow && Math.abs(zoomWindow.min - next.min) <= 1 && Math.abs(zoomWindow.max - next.max) <= 1) return;
    dropPending();
    zoomWindow = next;
    viewWindow = next;
    zoomed = true;
    chart?.setScale("x", next);
  }

  /** How far out the chart may zoom and move: its roam, else its fixed range, else the bounds it was given, else its loaded data. */
  function outer() {
    if (roams) return [roam[0], roam[1]];
    if (xRange) return [xRange[0], xRange[1]];
    if (Array.isArray(bounds) && bounds.length === 2) return bounds;
    const stamps = prepared.time;
    return stamps.length > 1 ? [stamps[0], stamps[stamps.length - 1]] : null;
  }

  /** The window the chart shows unzoomed: its fixed range, else its loaded data. */
  function home() {
    if (xRange) return [xRange[0], xRange[1]];
    const stamps = prepared.time;
    return stamps.length > 1 ? [stamps[0], stamps[stamps.length - 1]] : null;
  }

  /** Whether a window is the way back, as Reset zoom: all the way out, or with a ``roam`` the range itself. */
  function wayBack(next, limits) {
    const back = roams ? home() : limits;
    return Boolean(back) && !zoomDiffers(next.min, next.max, back[0], back[1]);
  }

  /** One zoom step around a point; zoomed all the way out is the way back, as Reset zoom. */
  function zoomBy(factor, center) {
    const limits = outer();
    if (!chart || !limits) return;
    const { min, max } = chart.scales.x;
    const stamps = prepared.time;
    const middle = center ?? zoomCenter(min, max, stamps[0], stamps[stamps.length - 1]);
    const next = zoomStep(min, max, middle, factor, limits[0], limits[1]);
    if (!next || (Math.abs(next.min - min) < 0.5 && Math.abs(next.max - max) < 0.5)) return;
    if (wayBack(next, limits) || (zoomed && factor > 1 && backToRange(min, max, next))) {
      if (zoomed) resetZoom();
      return;
    }
    applyZoom(next);
  }

  /** With a ``roam``, zooming out of a window inside the range reaches the range itself before anything wider. */
  function backToRange(min, max, next) {
    const back = roams ? home() : null;
    if (!back) return false;
    const slack = (back[1] - back[0]) * 0.005;
    return min >= back[0] - slack && max <= back[1] + slack && next.max - next.min >= back[1] - back[0] - slack;
  }

  /**
   * Move a zoomed window by ``shift`` seconds, stopping at the bounds; a chart
   * neither zoomed nor given a ``roam`` has nothing to move. A window that new
   * data left partly outside the range never moves against the asked
   * direction to get back into it; one moved back onto the range is the way back.
   */
  function panBy(shift) {
    const limits = outer();
    if (!chart || !limits || !(zoomed || roams) || !shift) return;
    const { min, max } = chart.scales.x;
    const next = panStep(min, max, shift, limits[0], limits[1]);
    if (!next || Math.sign(next.min - min) !== Math.sign(shift)) return;
    if (roams && wayBack(next, limits)) {
      if (zoomed) resetZoom();
      return;
    }
    applyZoom(next);
  }

  function panByStep(direction) {
    if (!chart) return;
    const { min, max } = chart.scales.x;
    panBy(direction * PAN_STEP * (max - min));
  }

  function onWheel(event) {
    event.preventDefault();
    if (!chart) return;
    const rect = chart.over.getBoundingClientRect();
    const wheel = wheelGesture(event, rect.width);
    if ("pan" in wheel) {
      const { min, max } = chart.scales.x;
      if (rect.width > 0 && wheel.pan) panBy((wheel.pan / rect.width) * (max - min));
      return;
    }
    if (!wheel.zoom) return;
    const center = chart.posToVal(event.clientX - rect.left, "x");
    zoomBy(wheelZoomFactor(wheel.zoom), Number.isFinite(center) ? center : undefined);
  }

  /** The share of the plot's width at ``clientX``, for a gesture's fingers. */
  function plotFraction(clientX) {
    const rect = chart.over.getBoundingClientRect();
    return rect.width > 0 ? (clientX - rect.left) / rect.width : 0.5;
  }

  function fingerSpan(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }

  /** Start what the fingers now on the plot do: two pinch, one moves a zoomed window, each from the window shown now. */
  function beginGesture() {
    const points = [...touches.values()];
    if (!chart || !points.length) {
      gesture = null;
      return;
    }
    const { min, max } = pendingWindow ?? chart.scales.x;
    if (points.length === 1) {
      gesture = { pan: { min, max, x: points[0].x, y: points[0].y, width: chart.over.getBoundingClientRect().width, moving: false } };
      return;
    }
    const [a, b] = points;
    gesture = { pinch: { span: max - min, anchor: min + plotFraction((a.x + b.x) / 2) * (max - min), distance: fingerSpan(a, b) } };
  }

  /** Keep a finger's moves on this plot when it slides off; false for a pointer the browser no longer tracks. */
  function capturePointer(id) {
    try {
      chart.over.setPointerCapture(id);
      return true;
    } catch {
      return false;
    }
  }

  function onPointerDown(event) {
    if (event.pointerType !== "touch" || !chart) return;
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    capturePointer(event.pointerId);
    beginGesture();
  }

  function onPointerMove(event) {
    if (!gesture || !touches.has(event.pointerId)) return;
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const limits = outer();
    if (!limits) return;
    if (gesture.pinch) {
      const [a, b] = [...touches.values()];
      showWindow(pinchWindow(gesture.pinch, fingerSpan(a, b), plotFraction((a.x + b.x) / 2), limits[0], limits[1]));
    } else if ((zoomed || roams) && gesture.pan.width > 0) {
      const pan = gesture.pan;
      if (!pan.moving) {
        const dx = event.clientX - pan.x;
        if (Math.abs(dx) < SWIPE_START_PX || Math.abs(dx) <= Math.abs(event.clientY - pan.y)) return;
        pan.moving = true;
        pan.x = event.clientX;
      }
      const { min, max, x, width } = pan;
      showWindow(panStep(min, max, ((x - event.clientX) / width) * (max - min), limits[0], limits[1]));
    }
  }

  function onPointerEnd(event) {
    if (touches.delete(event.pointerId)) beginGesture();
  }

  /** The browser took the touch for itself, as a page scroll: the frame not yet drawn is dropped, not drawn. */
  function onPointerCancel(event) {
    if (!touches.delete(event.pointerId)) return;
    dropPending();
    beginGesture();
  }

  /** Draw a gesture's window once a frame, however often the fingers report; all the way out is the way back. */
  function showWindow(next) {
    if (!next) return;
    pendingWindow = next;
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const shown = pendingWindow;
      pendingWindow = null;
      const limits = outer();
      if (!chart || !shown || !limits) return;
      if (wayBack(shown, limits)) {
        if (zoomed) resetZoom();
        return;
      }
      if (shown.min !== chart.scales.x.min || shown.max !== chart.scales.x.max) applyZoom(shown);
    });
  }

  function dropPending() {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    pendingWindow = null;
  }

  function dropGesture() {
    touches.clear();
    gesture = null;
    dropPending();
  }

  function build() {
    const uPlot = globalThis.uPlot;
    if (!host || !uPlot) return;
    dropGesture();
    chart?.destroy();
    const font = "12px InterVariable, sans-serif";
    const axis = {
      stroke: token(CHART.axis),
      font,
      ticks: { show: false },
      grid: { stroke: token(CHART.grid), width: 1 },
    };
    const percent = series.find(onPercentScale);
    chart = new uPlot(
      {
        width: host.clientWidth || 600,
        height,
        padding: [8, (u) => (percent ? Math.max(0, tickPad(u.scales.x.min, u.scales.x.max) - PERCENT_AXIS_PX) : Math.max(tickPad(u.scales.x.min, u.scales.x.max), alignPercent ? PERCENT_AXIS_PX : 0)), 0, 0],
        legend: { show: false },
        cursor: { y: false, drag: { x: true, y: false, setScale: false }, points: { size: 7, width: 2 }, ...(sync ? { sync: { key: sync, filters: { pub: (type) => type === "mousemove" } } } : {}) },
        scales: {
          x: {
            time: true,
            range: (u, min, max) => (zoomWindow ? atLeastAMinute(zoomWindow.min, zoomWindow.max) : xRange ? [xRange[0], xRange[1]] : atLeastAMinute(min, max)),
          },
          y: { range: (u, min, max) => (unit === "%" ? [0, 100] : unit === "V" ? voltRange(min, max) : unit === "A" ? ampRange(min, max) : unit === "°C" ? celsiusRange(min, max) : unit === IRRADIANCE ? [0, Math.max(200, Math.ceil((max || 0) / 200) * 200)] : [Math.min(0, Math.floor((min || 0) / 500) * 500), Math.max(500, Math.ceil((max || 0) / 500) * 500)]) },
          ...(percent ? { pct: { range: [0, 100] } } : {}),
        },
        axes: [
          {
            ...axis,
            gap: 9,
            space: (u, axis, min, max) => tickSpace(min, max),
            values: (u, splits, axis, space, step) => tickLabels(splits, step, f),
          },
          { ...axis, size: 66, values: (u, splits) => splits.map((value) => (unit === "%" ? f.percent(value) : unit === "V" ? f.voltage(value) : unit === "A" ? ampText(value, f) : unit === "°C" ? celsiusTick(value, f) : unit === IRRADIANCE ? f.number(value, 0) : axisPower(value, f))) },
          ...(percent
            ? [{ ...axis, scale: "pct", side: 1, size: PERCENT_AXIS_PX, stroke: token(percent.ink || CHART.axis), grid: { show: false }, values: (u, splits) => splits.map((value) => f.percent(value)) }]
            : []),
        ],
        series: [
          {},
          ...series.map((s, index) => {
            const color = token(s.token);
            return {
              label: s.id,
              scale: onPercentScale(s) ? "pct" : "y",
              stroke: s.edge ? alpha(color, 0.45) : color,
              dash: s.dash,
              width: s.edge ? 1 : 1.75,
              fill: s.fill === false || s.edge || (stacked && index > 0) ? undefined : areaFill(color),
              points: { show: false },
              spanGaps: false,
            };
          }),
        ],
        bands: stacked ? series.slice(1).map((s, index) => ({ series: [index + 2, index + 1], fill: alpha(token(s.token), 0.28) })) : shadedBands(),
        hooks: {
          setCursor: [(u) => (cursorIndex = u.cursor.idx ?? null), reportCursor],
          setSelect: [zoomToSelection],
          draw: [drawGaps, reportFrame],
        },
      },
      [prepared.time, ...plotted],
      host,
    );
    chart.over.addEventListener("wheel", onWheel, { passive: false });
    chart.over.addEventListener("pointerdown", onPointerDown);
    chart.over.addEventListener("pointermove", onPointerMove);
    chart.over.addEventListener("pointerup", onPointerEnd);
    chart.over.addEventListener("pointercancel", onPointerCancel);
  }

  $effect(() => {
    const next = [series.map((s) => `${s.id}=${s.token}`).join(","), stacked, unit, prefs.theme, prefs.lang, height, alignPercent, (bands || []).map((band) => `${band.upper}/${band.lower}`).join(",")].join("|");
    const reach = `${scope}|${xRange ? xRange.join("-") : ""}`;
    if (zoomScope !== null && reach !== zoomScope) {
      zoomWindow = null;
      viewWindow = null;
      zoomed = false;
    }
    zoomScope = reach;
    if (!host || !drawable) return;
    if (next !== signature || !chart) {
      signature = next;
      build();
    } else {
      chart.setData([prepared.time, ...plotted]);
    }
  });

  $effect(() => {
    const window = follow;
    if (window !== undefined) untrack(() => followZoom(window));
  });

  $effect(() => {
    const onKey = (event) => {
      if (zoomed && escapeLeavesZoom(event)) resetZoom();
    };
    globalThis.addEventListener("keydown", onKey);
    return () => globalThis.removeEventListener("keydown", onKey);
  });

  $effect(() => {
    if (!host) return;
    const observer = new ResizeObserver(() => chart?.setSize({ width: host.clientWidth, height }));
    observer.observe(host);
    return () => {
      observer.disconnect();
      dropGesture();
      chart?.destroy();
      chart = null;
      signature = "";
    };
  });

  const lastIndex = $derived.by(() => {
    for (let i = prepared.time.length - 1; i >= 0; i -= 1) {
      if (prepared.time[i] < windowShown.from || prepared.time[i] > (viewWindow ? viewWindow.max : xRange ? xRange[1] : shown.to)) continue;
      if (prepared.lists.some((list) => list[i] !== null && list[i] !== undefined)) return i;
    }
    return null;
  });
  const restIndex = $derived.by(() => {
    const upper = viewWindow ? viewWindow.max : xRange ? xRange[1] : shown.to;
    if (!Number.isFinite(restAt) || restAt < windowShown.from || restAt > upper) return lastIndex;
    for (let i = prepared.time.length - 1; i >= 0; i -= 1) {
      if (prepared.time[i] > restAt || prepared.time[i] < windowShown.from) continue;
      if (prepared.lists.some((list) => list[i] !== null && list[i] !== undefined)) return i;
    }
    return lastIndex;
  });
  const shownIndex = $derived(cursorIndex ?? restIndex);

  /** The legend's entries: each series, but a labelled band's two bounds as one entry where the first of them stands. */
  const legendEntries = $derived.by(() => {
    const banded = new Map();
    for (const band of bands || []) {
      if (!band.label) continue;
      const upper = series.findIndex((s) => s.id === band.upper);
      const lower = series.findIndex((s) => s.id === band.lower);
      if (upper < 0 || lower < 0) continue;
      const entry = { key: `band:${band.upper}/${band.lower}`, band, upper, lower };
      banded.set(upper, entry);
      banded.set(lower, entry);
    }
    const entries = [];
    const placed = new Set();
    series.forEach((s, index) => {
      const entry = banded.get(index);
      if (!entry) entries.push({ key: s.id, s, index });
      else if (!placed.has(entry.key)) {
        placed.add(entry.key);
        entries.push(entry);
      }
    });
    return entries;
  });

  function bandText(entry, at) {
    const low = prepared.lists[entry.lower]?.[at];
    const high = prepared.lists[entry.upper]?.[at];
    if ((low === null || low === undefined) && (high === null || high === undefined)) return "—";
    return `${valueText(low, series[entry.lower])} – ${valueText(high, series[entry.upper])}`;
  }

  const dotted = (dash) => Boolean(dash) && dash[0] <= 2;
</script>

{#snippet loadingPill()}
  {#if busy}<span class="pill busy">{t("common.loading")}</span>{/if}
{/snippet}

{#if !drawable}
  <div class="plot">
    <div class="empty chart-empty" role="status">{emptyText || t("chart.empty")}</div>
    {@render loadingPill()}
  </div>
{:else}
  <div class="legend" aria-live="off">
    <span class="legend-time num">{shownIndex !== null ? stampText(prepared.time[shownIndex]) : ""}</span>
    {#each legendEntries as entry (entry.key)}
      {#if entry.band}
        <span class="legend-item" style:--c={`var(${entry.band.token})`} data-band={entry.key}>
          <i class="band"></i>{entry.band.label}<b class="num">{shownIndex !== null ? bandText(entry, shownIndex) : "—"}</b>
        </span>
      {:else}
        <span class="legend-item" style:--c={`var(${entry.s.token})`}>
          <i class:dash={Boolean(entry.s.dash) && !dotted(entry.s.dash)} class:dot={dotted(entry.s.dash)}></i>{entry.s.label}<b class="num">{shownIndex !== null ? valueText(prepared.lists[entry.index][shownIndex], entry.s) : "—"}</b>
        </span>
      {/if}
    {/each}
    <span class="zoom">
      {#if zoomed}
        <button class="btn secondary small" type="button" onclick={() => resetZoom()} data-testid="chart-zoom-reset">{t("chart.zoomReset")}</button>
      {:else}
        <span class="zoom-hint">{t("chart.zoomHint")}</span>
        <span class="zoom-hint touch">{t("chart.pinchHint")}</span>
      {/if}
      {#if zoomed || roams}
        <button class="icon-btn small" type="button" onclick={() => panByStep(-1)} disabled={atEdge.start} aria-label={t("chart.panEarlier")} title={t("chart.panEarlier")} data-testid="chart-pan-earlier"><Icon name="chevron-left" size="sm" /></button>
        <button class="icon-btn small" type="button" onclick={() => panByStep(1)} disabled={atEdge.end} aria-label={t("chart.panLater")} title={t("chart.panLater")} data-testid="chart-pan-later"><Icon name="chevron-right" size="sm" /></button>
      {/if}
      <button class="icon-btn small" type="button" onclick={() => zoomBy(1 / ZOOM_STEP)} aria-label={t("chart.zoomIn")} title={t("chart.zoomIn")} data-testid="chart-zoom-in"><Icon name="zoom-in" size="sm" /></button>
      <button class="icon-btn small" type="button" onclick={() => zoomBy(ZOOM_STEP)} aria-label={t("chart.zoomOut")} title={t("chart.zoomOut")} data-testid="chart-zoom-out"><Icon name="zoom-out" size="sm" /></button>
    </span>
  </div>
  <div class="plot">
    <div class="chart" bind:this={host} role="img" aria-label={label} data-gaps={gaps.length}></div>
    {#if !hasData && !busy}<span class="pill nothing" role="status" data-testid="chart-nothing">{emptyText || t("chart.empty")}</span>{/if}
    {@render loadingPill()}
  </div>
  {#if showTable}
    <div class="table-scroll">
      <table class="data">
        <thead>
          <tr><th>{t("chart.time")}</th>{#each series as s (s.id)}<th class="r">{s.label}</th>{/each}</tr>
        </thead>
        <tbody>
          {#each time as stamp, i (i)}
            {#if i % Math.max(1, Math.ceil(time.length / 96)) === 0}
              <tr>
                <td class="num">{f.dateTime(stamp * 1000, { seconds: subMinute })}</td>
                {#each series as s (s.id)}<td class="r num">{valueText(shownValue(s.id, values?.[s.id]?.[i] ?? null), s)}</td>{/each}
              </tr>
            {/if}
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
{/if}

<style>
  .legend { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); align-items: center; margin-bottom: var(--s3); font-size: 12.5px; min-height: 20px; }
  .legend-time { color: var(--m-muted); min-width: 44px; }
  .zoom { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; }
  .zoom-hint { font-size: 11.5px; color: var(--m-muted-2); }
  .zoom-hint.touch { display: none; }
  @media (pointer: coarse) {
    .zoom-hint { display: none; }
    .zoom-hint.touch { display: inline; }
  }
  .legend-item { display: inline-flex; align-items: center; gap: 7px; color: var(--m-muted); }
  .legend-item i { width: 10px; height: 10px; border-radius: 3px; background: var(--c); }
  .legend-item i.dash, .legend-item i.dot { width: 16px; height: 0; border-radius: 0; background: none; border-top: 2px dashed var(--c); }
  .legend-item i.dot { border-top-style: dotted; }
  .legend-item i.band { background: color-mix(in srgb, var(--c) 30%, transparent); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c) 65%, transparent); }
  .legend-item b { color: var(--m-text); font-weight: 600; min-width: 54px; }
  .plot { position: relative; }
  .busy, .nothing { position: absolute; top: var(--s2); left: 50%; transform: translateX(-50%); pointer-events: none; }
  .chart { width: 100%; min-height: 120px; cursor: crosshair; }
  .chart :global(.u-over) { cursor: crosshair; touch-action: pan-y; }
  .chart-empty { min-height: 160px; justify-content: center; }
  .table-scroll { max-height: 420px; overflow: auto; margin-top: var(--s4); }
</style>

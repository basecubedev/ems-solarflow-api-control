<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { untrack } from "svelte";
  import Card from "../../../shared/ui/Card.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import TimeChart from "../ui/TimeChart.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { getJson } from "../../../shared/lib/api.js";
  import { fetchSeries } from "../lib/historyApi.js";
  import { escapeLeavesZoom, shownSpan, zoomSpan } from "../lib/history.js";
  import { ANALYTICS_RANGES, ANALYTICS_VIEWS, ANALYTICS_OVERLAYS, viewById, requestedSeries, seriesStyle, seriesKwh, computeKpi, runtimeRole, KPIS } from "../lib/analytics.js";
  import { analyticsCellDevices, cellStyle, shownPack } from "../lib/cells.js";
  import CellPicker from "../ui/CellPicker.svelte";
  import StateLanes from "../ui/StateLanes.svelte";
  import { ENERGY } from "../lib/palette.js";
  import { batteryChartIds, batteryMeasures, batteryOverlays, besideChartIds, batteryKpi, batteryKpiText, batteryRequest, batteryStyle, cardSeriesIds, deviceSeriesId, everyDeviceChartIds, laneSummary, lanesCoarse, laneTotals, measureForEveryDevice, packSeriesIds, shownMeasure, shownPacks, stateLanes, sumSeries } from "../lib/battery.js";
  import { analyticsDetail, setAnalyticsDetail } from "../state/prefs.svelte.js";
  import { chartConsumers, chartTokens, consumerPalette, consumerSeriesId, restOfHouse, OTHER_TOKEN } from "../lib/consumers.js";
  import { devices } from "../state/derived.svelte.js";
  import { live } from "../state/live.svelte.js";

  const REFRESH_MS = 30000;

  let status = $state.raw(null);
  let viewId = $state("overview");
  let range = $state("24h");
  let custom = $state({ start: "", end: "" });
  let applied = $state(null);
  let device = $state("");
  let wantedCellDevice = $state("");
  let wantedPack = $state(1);
  let wantedMeasure = $state("power");
  let statesOpen = $state(false);
  let overlays = $state([]);
  let data = $state.raw(null);
  let loading = $state(false);
  let error = $state(false);
  let showTable = $state(false);
  let unavailable = $state.raw(null);
  let zoom = $state.raw(null);
  let dataPeriod = $state.raw(null);
  let dataKey = "";
  let dataSelection = "";
  let failedKey = "";
  let zoomEpoch = $state(0);
  let liveExtent = $state.raw(null);
  let plotFrame = $state.raw(null);
  let earliest = $state(null);
  let latest = $state(null);
  let cursorAt = $state(null);
  let liveSpan = $state.raw(null);
  let controller = null;
  let zoomTimer = null;

  const f = $derived(fmt());
  const view = $derived(viewById(viewId));
  const names = $derived(devices().map((d) => d.name));
  const withCells = $derived(analyticsCellDevices(devices(), live.cellPacks));
  const deviceNames = $derived(withCells.map((entry) => entry.name));
  const expert = $derived(analyticsDetail.detail === "expert");
  const measure = $derived(shownMeasure(wantedMeasure, expert));
  /** The device the battery view shows: the one picked, else every device for a measure that draws each, else the first reporting one. */
  const cellDevice = $derived(
    withCells.find((entry) => entry.name === wantedCellDevice) || (measureForEveryDevice(measure.id) ? null : withCells.find((entry) => entry.reporting) || withCells[0] || null),
  );
  const everyDevice = $derived(view.cells && !cellDevice && withCells.length > 0);
  const pack = $derived(view.cells && cellDevice ? shownPack(cellDevice.cells, wantedPack) : null);
  const shownDevice = $derived(view.cells ? cellDevice?.name || "" : device);
  const packList = $derived(view.cells && cellDevice ? shownPacks(devices().find((entry) => entry.name === cellDevice.name), cellDevice) : []);
  const batteryIds = $derived(view.cells ? (everyDevice ? everyDeviceChartIds(measure.id, deviceNames, overlays, expert) : batteryChartIds(measure.id, packList, pack, overlays, expert)) : []);
  const eachIds = $derived(everyDevice ? deviceNames.map((name) => deviceSeriesId(measure.each, name)) : []);
  const perPackIds = $derived(view.cells && !everyDevice ? packSeriesIds(measure.id, packList) : []);
  const besideIds = $derived(view.cells && !everyDevice ? besideChartIds(measure.id, packList) : []);
  const besideSeries = $derived(
    besideIds.map((id) => {
      const { label, args, ...style } = batteryStyle(id, measure.beside) || { label: `series.${id}` };
      return { id, label: t(label, args), ...style };
    }),
  );
  const overlayIds = $derived(view.cells ? batteryOverlays(expert, measure.id, everyDevice).map((entry) => entry.id) : ANALYTICS_OVERLAYS);
  const energyCards = $derived(view.cells ? measure.energy || [] : []);
  const measureKpis = $derived(view.cells ? (everyDevice ? measure.eachKpis || [] : measure.kpis) : []);
  /** The answer the energy cards read: for every device the sum of the lines drawn, so the cards count the devices the chart shows. */
  const energyData = $derived(everyDevice && data ? { ...data, series: { ...data.series, battery: sumSeries(eachIds.map((id) => data.series?.[id])) } } : data);
  const chosen = $derived(view.consumers ? chartConsumers(live.snapshot, live.snapshot?.energy_stats?.lifetime) : { shown: [], rest: false });
  const palette = $derived(view.consumers ? consumerPalette(live.snapshot, live.snapshot?.energy_stats?.lifetime) : null);
  // A string, so a live frame naming the same consumers in the same colours
  // reloads and redraws nothing.
  const consumerKey = $derived(JSON.stringify(chartTokens(chosen.shown, palette)));
  const consumers = $derived(JSON.parse(consumerKey));
  const rest = $derived(chosen.rest);
  const seriesIds = $derived(
    view.cells
      ? [...new Set(batteryRequest([...batteryIds, ...besideIds], expert, [...(everyDevice ? [] : cardSeriesIds(measure.id, pack)), ...(energyCards.length && !everyDevice ? ["battery"] : [])], measure.id, everyDevice ? deviceNames : null))]
      : requestedSeries(view, overlays, consumers.map((item) => item.key), pack),
  );
  const chartIds = $derived(view.cells ? batteryIds : seriesIds);
  const seriesKey = $derived(seriesIds.join(","));
  const chartSeries = $derived(
    view.consumers
      ? [
          ...consumers.map((item) => ({ id: consumerSeriesId(item.key), label: item.name, token: item.token })),
          { id: "rest", label: t(rest ? "flow.otherConsumers" : "consumers.unmeasured"), token: OTHER_TOKEN },
        ]
      : view.cells
        ? chartIds.map((id) => {
            const { label, args, text, ...style } = cellStyle(id) || batteryStyle(id, measure.id, deviceNames) || { label: `series.${id}` };
            return { id, label: text ?? t(label, args), ...style };
          })
        : seriesIds.map((id) => ({ id, label: t(cellStyle(id)?.label || `series.${id}`), ...seriesStyle(view, id) })),
  );
  const chartData = $derived(
    view.consumers && data
      ? { ...data, series: { ...data.series, rest: restOfHouse(data.series?.home || [], consumers.map((item) => data.series?.[consumerSeriesId(item.key)])) } }
      : data,
  );
  const rangeLabel = $derived(periodLabel(data && dataPeriod ? dataPeriod : { zoom, applied, range }));
  const chartHasData = $derived([...chartIds, ...besideIds].some((id) => (data?.series?.[id] || []).some((value) => value !== null && value !== undefined)));
  const laneRows = $derived(
    view.cells && data?.series
      ? stateLanes(expert, measure.id)
          .flatMap((lane) =>
            everyDevice
              ? deviceNames.map((name) => ({ ...lane, key: deviceSeriesId(lane.id, name), label: `${t(`series.${lane.id}`)} · ${name}` }))
              : [{ ...lane, key: lane.id, label: t(`series.${lane.id}`) }],
          )
          .filter((lane) => lane.key in data.series)
          .map((lane) => ({ id: lane.key, token: lane.token, label: lane.label, source: lane.source, values: data.series[lane.key] }))
      : [],
  );
  const statesSummary = $derived(data ? laneSummary(laneTotals(data.time || [], laneRows), t, f, lanesCoarse(data.time || [])) : "");

  /** A window that is not one of the ranges is named by its length, as Classic names the KPIs' period. */
  function spanText(seconds) {
    const span = zoomSpan(seconds);
    return span ? t(span.key, { n: f.number(span.n, Number.isInteger(span.n) ? 0 : 1) }) : "";
  }

  /** A window moved off the range's end, by its dates and times: the length alone would read as the latest stretch. */
  function windowText(start, end) {
    const from = new Date(start * 1000);
    const to = new Date(end * 1000);
    if (from.toDateString() === to.toDateString()) return `${f.date(start * 1000, { short: true })}, ${f.time(start * 1000)}–${f.time(end * 1000)}`;
    return `${f.dateTime(start * 1000)}–${f.dateTime(end * 1000)}`;
  }

  /** The KPIs' period is the one their answer was read for, as Classic takes it from the answer. */
  function periodLabel(period) {
    if (period.zoom && liveSpan && period.zoom.end < liveSpan[1] - 60) return windowText(period.zoom.start, period.zoom.end);
    if (period.zoom) return spanText(period.zoom.end - period.zoom.start);
    if (period.applied) return spanText(period.applied.end - period.applied.start) || t("analytics.custom");
    return t(`chart.range.${period.range}`);
  }

  async function loadStatus() {
    try {
      status = await getJson("/api/analytics/status");
    } catch {
      status = { available: false, reason: "unreachable" };
    }
  }

  function timeParams() {
    if (zoom) return { start: zoom.start, end: zoom.end };
    if (applied) return { start: applied.start, end: applied.end };
    return { range };
  }

  /**
   * A zoom re-reads the window from the server, which answers with a finer
   * profile; the live refresh pauses until the way back, which reads the
   * range again. Several steps in a row send one request. A zoom whose
   * answer has nothing to draw, or is unavailable, has its way back here,
   * because the chart then has no buttons; leaving it from the page tells
   * the charts through their scope.
   */
  function onzoom(window) {
    zoom = window ? { start: Math.floor(window.min), end: Math.ceil(window.max) } : null;
    controller?.abort();
    clearTimeout(zoomTimer);
    zoomTimer = setTimeout(load, 180);
  }

  function leaveZoom() {
    clearTimeout(zoomTimer);
    zoom = null;
    zoomEpoch += 1;
    load();
  }

  async function load() {
    if (!status?.available) return;
    if (!seriesIds.length) {
      controller?.abort();
      data = null;
      loading = false;
      return;
    }
    controller?.abort();
    const mine = new AbortController();
    controller = mine;
    loading = true;
    const asked = zoom;
    const period = { zoom, applied, range };
    const key = JSON.stringify([seriesIds, timeParams(), shownDevice]);
    if (key !== failedKey) error = false;
    const devicesParam = shownDevice ? [shownDevice] : undefined;
    const selection = `${shownDevice}|${pack ?? ""}|${measure.id}`;
    if (view.cells && dataSelection !== selection) data = null;
    try {
      const main = await fetchSeries({ source: "analytics", ...timeParams(), series: seriesIds, devices: devicesParam, signal: mine.signal });
      if (!main.available) {
        unavailable = { reason: main.reason, hint: main.hint };
        data = null;
        dataKey = "";
        clearTimeout(zoomTimer);
        zoom = asked;
      } else {
        unavailable = null;
        data = main;
        dataPeriod = period;
        dataKey = key;
        dataSelection = selection;
        failedKey = "";
        if (!asked && main.time.length > 1) liveExtent = [main.time[0], main.time[main.time.length - 1]];
        if (!asked) liveSpan = shownSpan(main.span, Date.now() / 1000, main.time[main.time.length - 1]);
        if (!asked) latest = applied ? Date.now() / 1000 : null;
        if (Number.isFinite(main.meta?.earliest)) earliest = main.meta.earliest;
      }
      error = false;
    } catch (err) {
      if (err?.name !== "AbortError") {
        error = true;
        failedKey = key;
        if (key !== dataKey) data = null;
      }
    } finally {
      if (controller === mine) loading = false;
    }
  }

  $effect(() => {
    loadStatus();
  });

  $effect(() => {
    void status?.available;
    void viewId;
    void seriesKey;
    void range;
    void applied;
    void shownDevice;
    untrack(() => {
      clearTimeout(zoomTimer);
      zoom = null;
      zoomEpoch += 1;
      liveExtent = null;
      liveSpan = null;
      load();
    });
  });

  $effect(() => {
    const timer = setInterval(() => {
      if (document.hidden) return;
      if (!status?.available) loadStatus();
      else if (!applied && !zoom && !loading) load();
    }, REFRESH_MS);
    return () => {
      clearInterval(timer);
      clearTimeout(zoomTimer);
    };
  });

  $effect(() => {
    if (!zoom || !(unavailable || (error && !data))) return;
    const onKey = (event) => {
      if (escapeLeavesZoom(event)) leaveZoom();
    };
    globalThis.addEventListener("keydown", onKey);
    return () => globalThis.removeEventListener("keydown", onKey);
  });

  function setView(value) {
    if (value === viewId) {
      again();
      return;
    }
    viewId = value;
  }

  function toggleOverlay(id) {
    overlays = overlays.includes(id) ? overlays.filter((item) => item !== id) : [...overlays, id];
  }

  function applyCustom(event) {
    event.preventDefault();
    const start = Date.parse(custom.start);
    const end = Date.parse(custom.end);
    if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) return;
    applied = { start: start / 1000, end: end / 1000 };
  }

  /** A click on the range or view already shown leaves a zoom and reads it again, as in Classic. */
  function again() {
    if (zoom) leaveZoom();
    else load();
  }

  function setRange(value) {
    if (value === range && !applied) {
      again();
      return;
    }
    applied = null;
    range = value;
  }

  const socNow = $derived.by(() => {
    const snapshot = live.snapshot;
    if (!snapshot) return null;
    if (!shownDevice) return snapshot.average_soc ?? null;
    const d = devices().find((item) => item.name === shownDevice);
    return d?.socReported ? d.soc : null;
  });
  const role = $derived(runtimeRole(live.snapshot, shownDevice));
  /** Where the window may travel: back to the oldest point InfluxDB holds, forward to the range's end, or to now from a range of its own. */
  const roam = $derived(liveSpan && Number.isFinite(earliest) ? [Math.min(earliest, liveSpan[0]), Math.max(latest ?? liveSpan[1], liveSpan[1])] : null);
  const zoomScope = $derived(`${view.id}|${measure.id}|${range}|${shownDevice}|${pack ?? ""}|${applied ? `${applied.start}-${applied.end}` : ""}|${zoomEpoch}`);
  const kpiIds = $derived(everyDevice ? eachIds : measure.perPack ? perPackIds : chartIds.filter((id) => cellStyle(id)));
  const chartTitle = $derived(view.cells ? `${t("analytics.view.battery")} · ${t(`battery.measure.${measure.id}`)}` : t(`analytics.view.${view.id}`));
</script>

{#snippet retrying()}
  <div class="retrying"><span class="pill" class:on={loading}>{t("common.loading")}</span></div>
{/snippet}

{#snippet unavailableInfo(info)}
  <div class="unavailable" data-testid="analytics-unavailable" data-reason={info.reason || ""}>
    <h3 class="sub">{info.reason === "schema_incomplete" ? t("analytics.schemaIncomplete") : info.hint || info.reason === "unreachable" ? t("analytics.notReachable") : t("analytics.notConfiguredTitle")}</h3>
    {#if info.hint}<pre class="hint" lang="en">{info.hint}</pre>{:else}<p class="muted">{t(info.reason === "unreachable" ? "analytics.unreachable" : "analytics.notConfigured")}</p>{/if}
  </div>
{/snippet}

{#if !status}
  <div class="span-12"><Empty text={t("common.loading")} icon="loader" /></div>
{:else if !status.available}
  <Card icon="chart-spline" tone={status.hint || status.reason === "unreachable" ? "c-warn" : "c-soc"} title={t("analytics.unavailableTitle")} span="span-12">
    {@render unavailableInfo(status)}
  </Card>
{:else}
  <div class="block span-12" role="group" aria-label={t("analytics.view")} data-testid="analytics-view-block">
    <div class="controls">
      <Segmented options={ANALYTICS_VIEWS.map((v) => ({ value: v.id, label: t(`analytics.view.${v.id}`) }))} value={viewId} label={t("analytics.view")} onchange={setView} />
      {#if view.cells}
        <label class="inline">
          <span>{t("chart.device")}</span>
          <select class="input" value={cellDevice?.name || ""} onchange={(event) => (wantedCellDevice = event.currentTarget.value)} data-testid="battery-device">
            {#if measureForEveryDevice(measure.id)}<option value="">{t("chart.allDevices")}</option>{/if}
            {#each withCells as entry (entry.name)}<option value={entry.name}>{entry.name}</option>{/each}
          </select>
        </label>
        {#if cellDevice && measure.id === "cells"}
          <CellPicker devices={[cellDevice]} device={cellDevice.name} {pack} ondevice={() => {}} onpack={(value) => (wantedPack = value)} />
        {/if}
      {:else if !view.consumers}
        <label class="inline">
          <span>{t("chart.device")}</span>
          <select class="input" bind:value={device}>
            <option value="">{t("chart.allDevices")}</option>
            {#each names as name (name)}<option value={name}>{name}</option>{/each}
          </select>
        </label>
      {/if}
    </div>
    {#if view.cells}
      <div class="controls" data-testid="battery-controls">
        <Segmented options={batteryMeasures(expert).map((entry) => ({ value: entry.id, label: t(`battery.measure.${entry.id}`) }))} value={measure.id} label={t("battery.measure")} onchange={(value) => (wantedMeasure = value)} />
        <span class="detail">
          <Segmented options={[{ value: "basic", label: t("energy.detail.basic") }, { value: "expert", label: t("energy.detail.expert") }]} value={analyticsDetail.detail} label={t("battery.detail")} onchange={setAnalyticsDetail} />
        </span>
      </div>
    {/if}
    {#if !view.consumers && overlayIds.length}
      <div class="controls overlays" role="group" aria-label={t("analytics.overlays")}>
        <span class="row-label">{t("analytics.overlays")}</span>
        {#each overlayIds as id (id)}
          <button type="button" class="chip" aria-pressed={overlays.includes(id) ? "true" : "false"} onclick={() => toggleOverlay(id)}>{t(`series.${id}`)}</button>
        {/each}
      </div>
    {/if}
  </div>
  <div class="block span-12" role="group" aria-label={t("analytics.range")} data-testid="analytics-range-block">
    <div class="controls">
      <Segmented options={ANALYTICS_RANGES.map((value) => ({ value, label: t(`chart.range.${value}`) }))} value={applied ? "" : range} label={t("analytics.range")} onchange={setRange} />
      <form class="custom" onsubmit={applyCustom}>
        <label class="inline"><span>{t("analytics.from")}</span><input class="input" type="datetime-local" bind:value={custom.start} required /></label>
        <label class="inline"><span>{t("analytics.to")}</span><input class="input" type="datetime-local" bind:value={custom.end} required /></label>
        <button class="btn secondary small" type="submit">{t("analytics.apply")}</button>
      </form>
    </div>
  </div>

  {#snippet actions()}
    {#if zoom && (unavailable || (error && !data) || (!chartHasData && !roam))}<button class="btn secondary small" type="button" onclick={leaveZoom} data-testid="analytics-zoom-reset">{t("chart.zoomReset")}</button>{/if}
    <button class="btn secondary small" type="button" aria-pressed={showTable ? "true" : "false"} onclick={() => (showTable = !showTable)}>
      <Icon name="table" size="sm" />{t("chart.table")}
    </button>
  {/snippet}

  <Card icon={view.cells ? "battery-medium" : "chart-spline"} tone={unavailable || (error && !data) ? "c-warn" : view.cells ? "c-bat" : "c-out"} title={chartTitle} subtitle={t(view.cells ? `analytics.${everyDevice ? "sourceBatteryAll" : "sourceBattery"}.${measure.id}` : "analytics.source")} span="span-12" testid="analytics-chart" {actions}>
    {#if unavailable}
      {@render unavailableInfo(unavailable)}
      {@render retrying()}
    {:else if error && !data}
      <div class="empty error">{t("error.load")}</div>
      {@render retrying()}
    {:else if view.cells && !withCells.length}
      <Empty text={t("cells.none")} icon="battery-medium" />
    {:else}
      <TimeChart series={chartSeries} unit={view.cells ? measure.unit : "W"} stacked={Boolean(view.consumers)} time={data?.time || []} values={chartData?.series || {}} {showTable} label={chartTitle} scope={zoomScope} xRange={liveSpan} bounds={liveExtent} {roam} {onzoom} busy={loading && data !== null} emptyText={data ? "" : t("chart.loading")} sync={besideIds.length ? "battery" : ""} follow={besideIds.length ? zoom : undefined} onframe={(next) => (plotFrame = next)} oncursor={(moment) => (cursorAt = moment)} />
      {#if error && data}<p class="note" role="status"><Icon name="circle-alert" />{t("chart.stale")}</p>{/if}
    {/if}
  </Card>

  {#if besideIds.length && withCells.length && !unavailable && !(error && !data)}
    <Card icon="thermometer" tone="c-bat" title={t(`battery.measure.${measure.beside}`)} subtitle={t(`analytics.sourceBattery.${measure.beside}`)} span="span-12" testid="battery-beside">
      <TimeChart series={besideSeries} unit={shownMeasure(measure.beside, true).unit} height={220} time={data?.time || []} values={data?.series || {}} {showTable} label={t(`battery.measure.${measure.beside}`)} scope={zoomScope} xRange={liveSpan} bounds={liveExtent} {roam} {onzoom} busy={loading && data !== null} emptyText={data ? "" : t("chart.loading")} sync="battery" follow={zoom} alignPercent={chartSeries.some((entry) => entry.unit === "%")} onframe={(next) => (plotFrame = next)} oncursor={(moment) => (cursorAt = moment)} />
    </Card>
  {/if}

  {#if view.cells && withCells.length && !unavailable}
    <Card icon="activity" tone="c-bat" title={t("battery.states")} subtitle={t(expert || measure.lanes ? "battery.statesExpert" : "battery.statesBasic")} span="span-12" fold bind:open={statesOpen} summary={statesSummary} testid="battery-states">
      {#if data}
        <StateLanes time={data.time || []} lanes={laneRows} label={t("battery.states")} frame={chartHasData ? plotFrame : null} cursor={chartHasData ? cursorAt : null} />
      {:else}
        <Empty text={t("chart.loading")} icon="loader" />
      {/if}
    </Card>
  {/if}

  <div class="kpis span-12">
    {#each view.consumers ? chartSeries : [] as item (item.id)}
      <div class="card kpi" style:--c={`var(${item.token})`} data-testid="analytics-consumer-kpi">
        <div class="kpi-label">{item.label} · {rangeLabel}</div>
        <div class="kpi-value num">{f.energy(seriesKwh(chartData, item.id))}</div>
      </div>
    {/each}
    {#each energyCards as id (id)}
      <div class="card kpi" style:--c={`var(${KPIS[id].token})`} data-testid={`analytics-${measure.id}-kpi`}>
        <div class="kpi-label">{t(`analytics.kpi.${id}`)} · {rangeLabel}</div>
        <div class="kpi-value num">{f.energy(computeKpi(id, energyData))}</div>
      </div>
    {/each}
    {#each measureKpis as kpi (kpi.label)}
      <div class="card kpi c-bat" data-testid={`analytics-${measure.id}-kpi`}>
        <div class="kpi-label">{t(kpi.label)} · {rangeLabel}</div>
        <div class="kpi-value num">{batteryKpiText(batteryKpi(data, kpi.series ? [`${kpi.series}:${pack}`] : kpiIds, kpi.reach), kpi.format, f)}</div>
      </div>
    {/each}
    {#each view.kpis as id (id)}
      {@const value = computeKpi(id, data)}
      <div class="card kpi" style:--c={`var(${KPIS[id].token})`}>
        <div class="kpi-label">{t(`analytics.kpi.${id}`)} · {rangeLabel}</div>
        <div class="kpi-value num">{KPIS[id].kind === "peak" ? f.power(value) : f.energy(value)}</div>
      </div>
    {/each}
    <div class="card kpi" style:--c={`var(${ENERGY.soc})`}>
      <div class="kpi-label">{t("analytics.kpi.soc")}</div>
      <div class="kpi-value num">{f.percent(socNow)}</div>
    </div>
    <div class="card kpi c-out">
      <div class="kpi-label">{t("analytics.kpi.role")}</div>
      <div class="kpi-value">{role ? t(`analytics.role.${role}`) : "—"}</div>
    </div>
  </div>
{/if}

<style>
  .block { display: flex; flex-direction: column; gap: var(--s2); }
  .controls { display: flex; flex-wrap: wrap; gap: var(--s3); align-items: center; }
  .row-label { font-size: 12.5px; color: var(--m-muted); margin-right: 2px; }
  .inline { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--m-muted); }
  .inline .input { width: auto; height: 32px; }
  .custom { display: inline-flex; flex-wrap: wrap; gap: var(--s2); align-items: center; }
  .overlays { gap: 6px; }
  .detail { margin-left: auto; }
  .chip { border: 1px solid var(--m-line-strong); background: transparent; color: var(--m-muted); border-radius: var(--m-radius-pill); padding: 4px 10px; font-size: 12px; cursor: pointer; }
  .chip[aria-pressed="true"] { background: var(--m-selected-bg); color: var(--m-selected-ink); border-color: transparent; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--s4); }
  .kpi { padding: var(--s4); border-left: 3px solid var(--c); }
  .kpi-label { font-size: 12px; color: var(--m-muted); }
  .kpi-value { font-size: 20px; font-weight: 650; margin-top: 2px; }
  .unavailable { display: flex; flex-direction: column; gap: var(--s2); }
  .unavailable .sub { margin: 0; font-size: 14px; font-weight: 620; }
  .unavailable p { margin: 0; }
  .hint { white-space: pre-wrap; font-family: var(--m-mono); font-size: 12.5px; background: var(--m-well); border-radius: var(--m-radius-inner); padding: var(--s3); margin: var(--s3) 0 0; }
  .small { font-size: 12px; }
  .retrying { margin-top: var(--s3); }
  .retrying .pill { visibility: hidden; }
  .retrying .pill.on { visibility: visible; }
</style>

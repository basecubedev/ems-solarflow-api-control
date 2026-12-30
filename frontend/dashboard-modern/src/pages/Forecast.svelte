<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import TimeChart from "../ui/TimeChart.svelte";
  import FlowBars from "../widgets/FlowBars.svelte";
  import WeekChart from "../widgets/WeekChart.svelte";
  import SunMap from "../widgets/SunMap.svelte";
  import ForecastIntro from "../widgets/ForecastIntro.svelte";
  import BatteryCalculator from "../widgets/BatteryCalculator.svelte";
  import { untrack } from "svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { getJson, query } from "../../../shared/lib/api.js";
  import { ENERGY } from "../lib/palette.js";
  import {
    ACCURACY_RANGES,
    CONDITION_TOKENS,
    FORECAST_VIEWS,
    POWER_SERIES,
    SOC_SERIES,
    UNUSED_PARTS,
    WEATHER_RANGES,
    WEATHER_SERIES,
    ACCURACY_TILES,
    SCORED_FORECASTS,
    CAUSE_KWH,
    FORECAST_GUIDES,
    CAUSE_PERCENT,
    accuracyCause,
    accuracyCell,
    accuracyKwh,
    biasWords,
    accuracyRows,
    signedPercent,
    hourlyFlows,
    levelView,
    powerChart,
    publishProblem,
    skyIcon,
    temperatureBandLabel,
    socChart,
    unusedMonths,
    viewDay,
    weekBars,
  } from "../lib/forecast.js";
  import { forecastView, setForecastView } from "../state/prefs.svelte.js";
  import { live } from "../state/live.svelte.js";
  import { keepOpen, keptOpen, readOpenSections } from "../lib/openSections.js";

  const f = $derived(fmt());
  let status = $state.raw(null);
  const forecastOn = $derived(status?.enabled === true);
  let statusFailed = $state(false);
  let series = $state.raw(null);
  let seriesFor = $state("");
  let loading = $state(false);
  let device = $state("");
  let weatherRange = $state("48h");
  let weatherZoom = $state.raw(null);
  let accuracyRange = $state("30d");
  let plantDevice = $state("");
  let plantInput = $state("");
  let plantSky = $state("clear");
  let controller = null;

  const viewId = $derived(forecastView.view);
  const snapshot = $derived(status?.status?.snapshot || null);
  const placed = $derived(status?.placed === true);
  const issuedAt = $derived(snapshot?.issued_at ?? null);
  /** The weather models the forecast's steps came from, in time order: "AROME (2.5 km) until 13:00, then best match". */
  const weatherModels = $derived.by(() => {
    const runs = snapshot?.status?.weather_models || [];
    return runs
      .map((run, index) => {
        const name = run.km ? `${run.name} (${f.number(run.km, Number.isInteger(run.km) ? 0 : 1)} km)` : run.name;
        return index < runs.length - 1 ? t("forecast.weatherModels.until", { model: name, time: f.when(run.end * 1000) }) : name;
      })
      .join(t("forecast.weatherModels.then"));
  });
  const state = $derived(status?.status?.state || null);
  const problems = $derived(Object.entries(status?.status?.problems || {}));
  const publishing = $derived(publishProblem(status?.status));
  const day = $derived(viewDay(snapshot, viewId));
  const devices = $derived(Object.keys(snapshot?.devices || {}).sort());
  const nowSeconds = () => Math.floor(Date.now() / 1000);

  async function loadStatus() {
    try {
      status = await getJson("/api/forecast");
      statusFailed = false;
    } catch {
      statusFailed = true;
    }
  }

  /** The window one weather chart was zoomed to, as ``{start, end}``, which the other two follow: the three read as one picture. */
  function weatherZoomed(window) {
    weatherZoom = window ? { start: window.min, end: window.max } : null;
  }

  function seriesRequest() {
    if (viewId === "today") return { view: "today", device };
    if (viewId === "weather") return { view: "weather", range: weatherRange };
    if (viewId === "accuracy") return { view: "accuracy", range: accuracyRange };
    if (viewId === "plant") return { view: "plant", device: plantDevice, input: plantInput };
    if (viewId === "unused") return { view: "unused" };
    return null;
  }

  async function loadSeries() {
    const request = seriesRequest();
    controller?.abort();
    if (!request || !forecastOn) {
      series = null;
      seriesFor = "";
      return;
    }
    controller = new AbortController();
    const key = JSON.stringify(request);
    loading = true;
    try {
      const data = await getJson(`/api/forecast/series${query(request)}`, { signal: controller.signal });
      series = data;
      seriesFor = key;
    } catch (error) {
      if (error?.name !== "AbortError") series = { available: false, reason: "unreachable" };
    } finally {
      loading = false;
    }
  }

  let clockNow = $state(nowSeconds());

  $effect(() => {
    loadStatus();
    const timer = setInterval(() => {
      clockNow = nowSeconds();
      if (!document.hidden) loadStatus();
    }, 60000);
    return () => clearInterval(timer);
  });

  $effect(() => {
    void [viewId, device, weatherRange, accuracyRange, plantDevice, plantInput, forecastOn, placed, issuedAt];
    loadSeries();
    const timer = viewId === "today" ? setInterval(() => !document.hidden && loadSeries(), 120000) : null;
    return () => {
      if (timer) clearInterval(timer);
      controller?.abort();
    };
  });

  const ready = $derived(series?.available && seriesFor === JSON.stringify(seriesRequest()) ? series : null);

  $effect(() => {
    void [viewId, ready?.start, ready?.end];
    untrack(() => {
      weatherZoom = null;
    });
  });
  const power = $derived(day ? powerChart(snapshot, viewId, viewId === "today" ? ready : null, device) : null);
  const soc = $derived(day ? socChart(snapshot, viewId, viewId === "today" ? ready : null, device) : null);
  const flows = $derived(day && !device ? hourlyFlows(snapshot, viewId) : []);
  /** The two PV forecasts of today told apart by name and by the time each was made. */
  function powerLabel(id) {
    if (id === "pv" && snapshot?.issued_at && power?.ids?.includes("pv_morning")) return t("forecast.series.pvIssued", { time: f.time(snapshot.issued_at * 1000) });
    const morning = ready?.issued?.intraday?.issued_at;
    if (id === "pv_morning" && morning) return t("forecast.series.pvMorningIssued", { time: f.time(morning * 1000) });
    return t(`forecast.series.${id}`);
  }
  const powerSeries = $derived((power?.ids || []).map((id) => ({ id, label: powerLabel(id), ...POWER_SERIES[id] })));
  const socSeries = $derived((soc?.ids || []).map((id) => ({ id, label: t(`forecast.series.${id}`), ...SOC_SERIES[id], unit: "%" })));
  const viewOptions = $derived(FORECAST_VIEWS.map((view) => ({ value: view.id, label: t(`forecast.view.${view.id}`), icon: view.icon })));
  const coverage = $derived.by(() => {
    const values = Object.values(snapshot?.status?.coverage || {}).filter((value) => Number.isFinite(value));
    return values.length ? values.reduce((total, value) => total + value, 0) / values.length : null;
  });

  const range = (values, digits = 1) => (values && Number.isFinite(values.p10) && Number.isFinite(values.p90) ? `${f.number(values.p10, digits)} – ${f.number(values.p90, digits)} kWh` : "");
  const clock = (epoch) => (epoch ? f.time(epoch * 1000) : "—");
  const window = (value) => (value ? `${clock(value.start)} – ${clock(value.end)}` : t("forecast.window.none"));

  const kpis = $derived.by(() => {
    if (!day) return [];
    const level = levelView(day.level);
    const full = day.battery_full_at;
    const soFar = (value, key = "forecast.kpi.soFar") => (viewId === "today" && value != null ? t(key, { value: f.energy(value) }) : "");
    const items = [
      { id: "pv", tone: "c-pv", icon: skyIcon(day.sky), value: f.energy(day.pv_kwh?.p50), sub: range(day.pv_kwh), extra: soFar(day.pv_kwh_so_far) },
      { id: "load", tone: "c-out", icon: "house", value: f.energy(day.load_kwh?.p50), sub: range(day.load_kwh), extra: soFar(day.load_kwh_so_far) },
      {
        id: "full",
        tone: "c-bat",
        icon: "battery-full",
        value: full ? clock(full.p50) : day.battery_full_probability === null ? "—" : t("forecast.kpi.notFull"),
        sub: day.battery_full_probability === null ? "" : t("forecast.kpi.chance", { value: f.percent(day.battery_full_probability * 100) }),
      },
      { id: "level", tone: "c-pv", icon: "gauge", value: t(level.key), level },
      { id: "import", tone: "c-grid", icon: "utility-pole", value: f.energy(day.import_kwh?.p50), sub: range(day.import_kwh), extra: soFar(day.import_kwh_so_far) },
      { id: "surplus", tone: "c-pv", icon: "sun-medium", value: f.energy(day.surplus_kwh?.p50), sub: range(day.surplus_kwh), extra: soFar(day.surplus_kwh_so_far, "forecast.kpi.exportedSoFar") },
      { id: "selfSufficiency", tone: "c-ok", icon: "shield-check", value: day.self_sufficiency_percent === null ? "—" : f.percent(day.self_sufficiency_percent) },
      { id: "peak", tone: "c-pv", icon: "trending-up", value: day.peak_w === null ? "—" : f.power(day.peak_w), sub: day.peak_at ? t("forecast.kpi.at", { time: clock(day.peak_at) }) : "" },
    ];
    return items;
  });

  const weatherChart = $derived.by(() => {
    if (viewId !== "weather" || !ready?.time) return null;
    const ids = Object.keys(WEATHER_SERIES).filter((id) => (ready[id] || []).some((value) => value !== null));
    return { ids, series: ids.map((id) => ({ id, label: t(`forecast.series.${id}`), ...WEATHER_SERIES[id] })), values: Object.fromEntries(ids.map((id) => [id, ready[id]])) };
  });
  const conditions = $derived.by(() => {
    if (viewId !== "weather" || !ready?.time) return null;
    const ahead = ready.time.map((time, index) => [time, index]).filter(([time]) => time >= ready.now && time < ready.now + 86400).map(([, index]) => index);
    const sum = (list) => ahead.reduce((total, index) => total + (list?.[index] || 0), 0);
    const temps = ahead.map((index) => ready.temperature?.[index]).filter((value) => value !== null && value !== undefined);
    return {
      precipitation: sum(ready.precipitation),
      snowfall: sum(ready.snowfall),
      low: temps.length ? Math.min(...temps) : null,
      high: temps.length ? Math.max(...temps) : null,
    };
  });
  const accuracySummary = $derived(viewId === "accuracy" ? ready?.summary || {} : {});
  const accuracyDays = $derived(viewId === "accuracy" ? accuracyRows(ready) : []);
  const signed = (value) => signedPercent(f, value);
  const biasText = (value) => {
    const words = biasWords(f, value);
    return words ? t(words.key, words.vars) : f.percent(null);
  };
  const hourlyLine = (entry) => {
    if (entry.hourly_percent == null) return t("forecast.accuracy.hourlyNone", { bias: biasText(entry.bias_percent) });
    const values = { value: f.percent(entry.hourly_percent), bias: biasText(entry.bias_percent), days: entry.hourly_days };
    return entry.hourly_days === entry.days ? t("forecast.accuracy.hourly", values) : t("forecast.accuracy.hourlyDays", values);
  };
  const GUIDE_OWNER = "@forecast";
  let guideChosen = $state({});
  const guideKept = $derived(live.rememberSections ? readOpenSections() : {});
  const guideOpen = (view) => guideChosen[view] ?? keptOpen(guideKept, GUIDE_OWNER, `guide-${view}`) ?? false;
  const guideToggled = (view, event) => {
    const open = event.currentTarget.open;
    if (open === guideOpen(view)) return;
    guideChosen[view] = open;
    if (live.rememberSections) keepOpen(GUIDE_OWNER, `guide-${view}`, open);
  };
  const learningLine = (entry) => {
    const learned = entry.learned?.mean_absolute_percent;
    const learning = entry.learning?.mean_absolute_percent;
    const shown = (value) => `± ${f.percent(value)}`;
    if (learned != null && learning != null) return t("forecast.learning.split", { learned: shown(learned), learning: shown(learning) });
    if (learned != null) return t("forecast.learning.splitLearned", { learned: shown(learned) });
    if (learning != null) return t("forecast.learning.splitLearning", { learning: shown(learning) });
    return "";
  };
  const CAUSE_ICONS = Object.freeze({ weather: "cloud-sun", model: "target", learning: "graduation-cap" });
  const SKIES = ["clear", "mixed", "overcast"];
  const shareOf = (part, whole) => (whole ? Math.min(100, (part / whole) * 100) : 0);
  const finishLine = (learning) => {
    if (learning.learned >= learning.total) return t("forecast.learning.complete");
    if (learning.finish) {
      const day = new Date(learning.finish * 1000);
      return t("forecast.learning.finish", { date: f.monthYear(day.getUTCFullYear(), day.getUTCMonth() + 1) });
    }
    return learning.estimated ? "" : t("forecast.learning.unknown");
  };
  const plant = $derived(viewId === "plant" && ready?.model ? ready : null);
  const unusedYear = $derived(viewId === "unused" && ready?.months ? ready : null);
  const unusedBars = $derived(unusedMonths(unusedYear));
  const unusedKpis = $derived.by(() => {
    if (!unusedYear) return [];
    const totals = unusedYear.totals || {};
    const offered = (totals.unused_full_kwh || 0) + (totals.export_kwh || 0) + (totals.surplus_kwh || 0);
    return [
      { id: "offered", tone: "c-pv", icon: "sun-medium", value: f.energy(offered) },
      { id: "full", tone: "c-bat", icon: "battery-full", value: f.energy(totals.unused_full_kwh) },
      { id: "limit", tone: "c-inv", icon: "gauge", value: f.energy(totals.unused_limit_kwh) },
      { id: "export", tone: "c-grid", icon: "arrow-up-from-line", value: f.energy(totals.export_kwh) },
      { id: "import", tone: "c-grid", icon: "arrow-down-to-line", value: f.energy(totals.import_kwh) },
    ];
  });
  const monthLabel = (start) => {
    const date = new Date(start * 1000);
    return f.month(date.getUTCMonth() + 1);
  };
  const monthSpan = (bar) => `${f.monthYear(bar.year, bar.month)}${bar.modelled >= 0.5 ? ` · ${t("forecast.unused.modelled")}` : ""}`;
</script>

{#snippet publishNote()}
  {#if publishing}
    <p class="note warn small" data-testid="forecast-publish-problem"><Icon name="triangle-alert" />{t(publishing.broker ? "forecast.publish.failed" : "forecast.publish.failedBare", { broker: publishing.broker, reason: publishing.reason ? t(`forecast.publish.reason.${publishing.reason}`) : publishing.code })}</p>
  {/if}
{/snippet}

{#snippet levelMeter(level)}
  <span class="meter c-pv" aria-hidden="true">
    {#each [0, 1, 2, 3] as step (step)}<span class="tick" class:on={step < level.filled}></span>{/each}
  </span>
{/snippet}

{#snippet attribution()}
  <p class="attribution muted span-12">
    <Icon name="cloud-sun" size="sm" />
    <span>{t("forecast.attribution")}</span>
    <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo.com</a>
    <span>· CC BY 4.0</span>
  </p>
  {#if weatherModels}
    <p class="attribution muted span-12" data-testid="forecast-weather-models">
      <Icon name="globe" size="sm" />
      <span>{t("forecast.weatherModels", { models: weatherModels })}</span>
    </p>
  {/if}
  <p class="attribution muted span-12" data-testid="forecast-privacy">
    <Icon name="shield-check" size="sm" />
    <span>{t("forecast.privacy")}</span>
  </p>
{/snippet}

{#if statusFailed && !status}
  <Card icon="cloud-sun" tone="c-warn" title={t("forecast.title")} span="span-12">
    <Empty icon="cloud-off" error text={t("forecast.unreachable")} />
  </Card>
{:else if !status}
  <Card icon="cloud-sun" tone="c-pv" title={t("forecast.title")} span="span-12">
    <Empty icon="loader" text={t("chart.loading")} />
  </Card>
{:else if !status.enabled}
  <ForecastIntro />
{:else if !status.placed}
  <ForecastIntro unplaced />
{:else if !snapshot}
  <Card icon="cloud-sun" tone="c-pv" title={t("forecast.title")} span="span-12" testid="forecast-learning">
    <Empty icon="graduation-cap" text={t(`forecast.state.${state || "starting"}`)}>
      {#each problems as [event, reason] (event)}
        <p class="note warn small"><Icon name="triangle-alert" />{t("forecast.problem", { event, reason })}</p>
      {/each}
      {@render publishNote()}
    </Empty>
  </Card>
  {@render attribution()}
{:else}
  <div class="block span-12" role="group" aria-label={t("forecast.view")} data-testid="forecast-controls">
    <div class="controls">
      <Segmented large options={viewOptions} value={viewId} label={t("forecast.view")} onchange={setForecastView} />
    </div>
    <div class="controls sub">
      {#if (viewId === "today" || viewId === "tomorrow") && devices.length > 1}
        <label class="inline">
          <span>{t("chart.device")}</span>
          <select class="input" bind:value={device} data-testid="forecast-device">
            <option value="">{t("chart.allDevices")}</option>
            {#each devices as name (name)}<option value={name}>{name}</option>{/each}
          </select>
        </label>
      {/if}
      {#if viewId === "weather"}
        <Segmented options={WEATHER_RANGES.map((value) => ({ value, label: t(`forecast.range.${value}`) }))} value={weatherRange} label={t("chart.rangeLabel")} onchange={(value) => { weatherRange = value; weatherZoom = null; }} />
      {/if}
      {#if viewId === "accuracy"}
        <Segmented options={ACCURACY_RANGES.map((value) => ({ value, label: t(`forecast.range.${value}`) }))} value={accuracyRange} label={t("chart.rangeLabel")} onchange={(value) => (accuracyRange = value)} />
      {/if}
      {#if viewId === "plant" && plant}
        {#if plant.devices.length > 1}
          <label class="inline">
            <span>{t("chart.device")}</span>
            <select class="input" value={plant.device} onchange={(event) => ((plantDevice = event.currentTarget.value), (plantInput = ""))}>
              {#each plant.devices as name (name)}<option value={name}>{name}</option>{/each}
            </select>
          </label>
        {/if}
        {#if plant.inputs.length > 1}
          <Segmented options={plant.inputs.map((value) => ({ value, label: t(`forecast.input.${value}`) }))} value={plant.input} label={t("forecast.plant.input")} onchange={(value) => (plantInput = value)} />
        {/if}
        <Segmented options={["clear", "mixed", "overcast"].map((value) => ({ value, label: t(`forecast.sky.${value}`), icon: skyIcon(value) }))} value={plantSky} label={t("forecast.plant.sky")} onchange={(value) => (plantSky = value)} />
      {/if}
      <span class="issued muted num" data-testid="forecast-issued">
        <Icon name="clock" size="sm" />{t("forecast.issued", { time: f.when(snapshot.issued_at * 1000) })}
        {#if coverage !== null}· {t("forecast.coverage", { value: f.percent(coverage * 100) })}{/if}
        {#if state === "weather_stale"}<span class="stale"><Icon name="triangle-alert" size="sm" />{t("forecast.state.weather_stale")}</span>{/if}
      </span>
    </div>
    {@render publishNote()}
    {#if FORECAST_GUIDES[viewId]}
      {#key viewId}
        <details class="more guide" data-testid="forecast-guide" open={guideOpen(viewId)} ontoggle={(event) => guideToggled(viewId, event)}>
          <summary><Icon name="chevron-right" />{t("forecast.guide.title")}</summary>
          <ul class="body guide-list">
            {#each FORECAST_GUIDES[viewId] as key (key)}<li>{t(key)}</li>{/each}
          </ul>
        </details>
      {/key}
    {/if}
  </div>

  {#if viewId === "today" || viewId === "tomorrow"}
    {#if day}
      <div class="kpis span-12" data-testid="forecast-kpis">
        {#each kpis as kpi (kpi.id)}
          <div class="card kpi {kpi.tone}" data-testid={`forecast-kpi-${kpi.id}`}>
            <div class="kpi-head"><span class="icon-tile sm {kpi.tone}" aria-hidden="true"><Icon name={kpi.icon} /></span><span class="kpi-label">{t(`forecast.kpi.${kpi.id}`)}</span></div>
            <div class="kpi-value num">{kpi.value}{#if kpi.level}{@render levelMeter(kpi.level)}{/if}</div>
            {#if kpi.sub}<div class="kpi-sub muted num">{kpi.sub}</div>{/if}
            {#if kpi.extra}<div class="kpi-sub muted num">{kpi.extra}</div>{/if}
          </div>
        {/each}
      </div>
      <Card icon="chart-spline" tone="c-pv" title={t("forecast.chart.power")} subtitle={t(viewId === "today" ? "forecast.chart.powerTodaySub" : "forecast.chart.powerSub")} span="span-12" testid="forecast-power">
        <TimeChart restAt={clockNow} series={powerSeries} time={power?.time || []} values={power?.values || {}} xRange={power?.range} bands={device ? [] : [{ upper: "pv_p90", lower: "pv_p10", token: ENERGY.pv, label: t("forecast.series.pv_range") }]} label={t("forecast.chart.power")} scope={`${viewId}|${device}`} busy={loading && viewId === "today"} emptyText={t("chart.noData")} sync="forecast" height={300} />
        <div class="windows">
          <span class="window-chip c-pv"><Icon name="sun" size="sm" />{t("forecast.window.surplus")}: <strong class="num">{window(day.surplus_window)}</strong></span>
          <span class="window-chip c-bat"><Icon name="battery-full" size="sm" />{t("forecast.window.export")}: <strong class="num">{window(day.export_window)}</strong></span>
        </div>
      </Card>
      {#if !device}
        <Card icon="chart-column" tone="c-out" title={t("forecast.chart.flows")} subtitle={t("forecast.chart.flowsSub")} span="span-6" testid="forecast-flows">
          {#if flows.length}<FlowBars hours={flows} label={t("forecast.chart.flows")} now={viewId === "today" ? nowSeconds() : null} />{:else}<Empty text={t("chart.noData")} />{/if}
        </Card>
      {/if}
      <Card icon="battery-medium" tone="c-soc" title={t("forecast.chart.soc")} subtitle={t("forecast.chart.socSub")} span={device ? "span-12" : "span-6"} testid="forecast-soc">
        {#if soc?.ids?.length}
          <TimeChart restAt={clockNow} series={socSeries} unit="%" time={soc.time} values={soc.values} xRange={soc.range} bands={device ? [] : [{ upper: "soc_p90", lower: "soc_p10", token: ENERGY.soc, label: t("forecast.series.soc_range") }]} label={t("forecast.chart.soc")} scope={`${viewId}|${device}|soc`} sync="forecast" height={240} />
          <div class="extras">
            {#if day.soc_at_sunrise}<span class="extra"><Icon name="sunrise" size="sm" />{t("forecast.fact.sunrise")}: <strong class="num">{f.percent(day.soc_at_sunrise.p50)}</strong></span>{/if}
            {#if day.min_soc_reached_at}<span class="extra"><Icon name="battery-low" size="sm" />{t("forecast.fact.minimum")}: <strong class="num">{clock(day.min_soc_reached_at.p50)}</strong></span>{/if}
            {#if day.soc_max}<span class="extra"><Icon name="battery-full" size="sm" />{t("forecast.fact.highest")}: <strong class="num">{f.percent(day.soc_max.p50)}</strong></span>{/if}
          </div>
        {:else}
          <Empty text={t("forecast.noBattery")} />
        {/if}
      </Card>
    {:else}
      <Card icon="sun" tone="c-pv" title={t("forecast.title")} span="span-12"><Empty text={t("chart.noData")} /></Card>
    {/if}
  {:else if viewId === "week"}
    <Card icon="calendar-days" tone="c-pv" title={t("forecast.chart.week")} subtitle={t("forecast.chart.weekSub")} span="span-12" testid="forecast-week">
      <WeekChart days={weekBars(snapshot)} label={t("forecast.chart.week")} onpick={(index) => setForecastView(index === 0 ? "today" : "tomorrow")} />
    </Card>
  {:else if viewId === "weather"}
    {#if ready && weatherChart}
      <Card icon="sun" tone="c-pv" title={t("forecast.chart.irradiance")} subtitle={t("forecast.chart.irradianceSub")} span="span-12" testid="forecast-irradiance">
        <TimeChart restAt={clockNow} series={weatherChart.series} unit="W/m²" time={ready.time} values={weatherChart.values} xRange={[ready.start, ready.end]} label={t("forecast.chart.irradiance")} scope={`weather|${weatherRange}`} busy={loading} sync="weather" onzoom={weatherZoomed} follow={weatherZoom} height={280} />
      </Card>
      <Card icon="thermometer" tone="c-idle" title={t("forecast.chart.temperature")} span="span-6" testid="forecast-temperature">
        <TimeChart restAt={clockNow} series={[{ id: "temperature", label: t("forecast.series.temperature"), token: CONDITION_TOKENS.temperature, fill: false }]} unit="°C" time={ready.time} values={{ temperature: ready.temperature }} xRange={[ready.start, ready.end]} label={t("forecast.chart.temperature")} scope={`weather|${weatherRange}|t`} sync="weather" onzoom={weatherZoomed} follow={weatherZoom} height={220} />
      </Card>
      <Card icon="cloud" tone="c-idle" title={t("forecast.chart.cloud")} span="span-6" testid="forecast-cloud">
        <TimeChart restAt={clockNow} series={[{ id: "cloud_cover", label: t("forecast.series.cloud_cover"), token: CONDITION_TOKENS.cloud_cover, unit: "%" }]} unit="%" time={ready.time} values={{ cloud_cover: ready.cloud_cover }} xRange={[ready.start, ready.end]} label={t("forecast.chart.cloud")} scope={`weather|${weatherRange}|c`} sync="weather" onzoom={weatherZoomed} follow={weatherZoom} height={220} />
        {#if conditions}
          <div class="extras">
            <span class="extra"><Icon name="cloud-rain" size="sm" />{t("forecast.fact.rain")}: <strong class="num">{f.number(conditions.precipitation, 1)} mm</strong></span>
            <span class="extra"><Icon name="cloud-snow" size="sm" />{t("forecast.fact.snow")}: <strong class="num">{f.number(conditions.snowfall, 1)} cm</strong></span>
            {#if conditions.low !== null}<span class="extra"><Icon name="thermometer" size="sm" />{t("forecast.fact.temperatures")}: <strong class="num">{f.temperature(conditions.low)} – {f.temperature(conditions.high)}</strong></span>{/if}
          </div>
        {/if}
      </Card>
    {:else}
      <Card icon="cloud-sun" tone="c-pv" title={t("forecast.chart.irradiance")} span="span-12"><Empty icon={loading ? "loader" : "cloud-off"} text={t(loading ? "chart.loading" : `forecast.unavailable.${series?.reason || "unreachable"}`)} /></Card>
    {/if}
  {:else if viewId === "accuracy"}
    <div class="kpis accuracy-kpis span-12" data-testid="forecast-accuracy-kpis">
      {#each ACCURACY_TILES as tile (tile.key)}
        {@const entry = accuracySummary[tile.key]}
        <div class="card kpi {tile.tone}" data-tile={tile.key} style:--narrow={tile.narrow}>
          <div class="kpi-head"><span class="icon-tile sm {tile.tone}" aria-hidden="true"><Icon name={tile.icon} /></span><span class="kpi-label">{t(`forecast.accuracy.${tile.key}`)}</span></div>
          <div class="kpi-sub muted">{t(`forecast.accuracy.made.${tile.issued}`)}</div>
          <div class="kpi-value num">{entry?.mean_absolute_percent != null ? `± ${f.percent(entry.mean_absolute_percent)}` : "—"}</div>
          {#if entry}
            <div class="kpi-sub muted num" data-testid="accuracy-energy">{t("forecast.accuracy.energy", { deviation: f.energy(entry.deviation_kwh), actual: f.energy(entry.actual_kwh), days: entry.days })}</div>
            <div class="kpi-sub muted num" data-testid="accuracy-hourly">{hourlyLine(entry)}</div>
            {#if tile.kind === "pv" && learningLine(entry)}<div class="kpi-sub muted num" data-testid="accuracy-learning">{learningLine(entry)}</div>{/if}
          {:else}
            <div class="kpi-sub muted">{t("forecast.accuracy.noDays")}</div>
          {/if}
        </div>
      {/each}
    </div>
    <p class="muted small accuracy-note span-12" data-testid="forecast-accuracy-note">{t("forecast.accuracy.note")}</p>
    <Card icon="target" tone="c-pv" title={t("forecast.chart.accuracy")} subtitle={t("forecast.chart.accuracySub")} span="span-12" testid="forecast-accuracy">
      {#if accuracyDays.length}
        <div class="table-wrap">
          <table class="table accuracy">
            <thead>
              <tr>
                <th>{t("forecast.accuracy.date")}</th>
                <th class="num">{t("forecast.accuracy.actual")}<span class="unit narrow-only">kWh</span></th>
                {#each SCORED_FORECASTS as issued (issued)}<th class="num">{t(issued === "latest" ? "forecast.accuracy.latestShort" : `forecast.accuracy.${issued}`)}<span class="unit narrow-only">kWh</span></th>{/each}
              </tr>
            </thead>
            <tbody>
              {#each accuracyDays as row (row.date)}
                {@const sky = t(`forecast.sky.${row.sky || "overcast"}`)}
                <tr class:excluded={row.excluded}>
                  <td class="date"><span class="day"><span>{f.date(row.date, { short: true })}</span><span class="sky c-pv" title={sky}><Icon name={skyIcon(row.sky)} size="sm" /></span><span class="sr-only">{`, ${sky}`}</span>{#if row.excluded}<span class="cell-note muted" title={t("forecast.accuracy.excludedHint")}>{t("forecast.accuracy.excluded")}</span>{/if}</span></td>
                  <td class="num"><span class="wide-only">{accuracyKwh(f, row.pv_actual_kwh, { unit: true })}</span><span class="narrow-only">{accuracyKwh(f, row.pv_actual_kwh)}</span></td>
                  {#each SCORED_FORECASTS as issued (issued)}
                    {@const cell = accuracyCell(row, "pv", issued)}
                    <td class="num" data-issued={issued}>
                      {#if cell}
                        <span class="wide-only">{accuracyKwh(f, cell.forecast, { unit: true })}</span><span class="narrow-only">{accuracyKwh(f, cell.forecast)}</span>
                        {#if cell.deviation !== null && !row.excluded}<span class="cell-note muted"><span class="wide-only">{accuracyKwh(f, cell.deviation, { signed: true, unit: true })}{#if cell.percent !== null}{" · "}{/if}</span>{#if cell.percent !== null}<span class="pct">{signed(cell.percent)}</span>{:else}<span class="narrow-only">{accuracyKwh(f, cell.deviation, { signed: true })}</span>{/if}</span>{/if}
                      {:else}—{/if}
                    </td>
                  {/each}
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {:else}
        <Empty icon={loading ? "loader" : "target"} text={t(loading ? "chart.loading" : "forecast.accuracy.empty")} />
      {/if}
    </Card>
    {#if accuracyDays.length}
      <Card icon="crosshair" tone="c-pv" title={t("forecast.chart.cause")} subtitle={t("forecast.chart.causeSub")} span="span-12" testid="forecast-cause">
        <div class="table-wrap">
          <table class="table cause">
            <thead>
              <tr>
                <th>{t("forecast.accuracy.date")}</th>
                <th class="num">{t("forecast.cause.learned")}</th>
                <th class="num">{t("forecast.accuracy.latestShort")}</th>
                <th>{t("forecast.cause.cause")}</th>
              </tr>
            </thead>
            <tbody>
              {#each accuracyDays as row (row.date)}
                {@const cause = accuracyCause(row, ready?.learned_day_share)}
                <tr class:excluded={row.excluded}>
                  <td class="date">{f.date(row.date, { short: true })}</td>
                  <td class="num">{row.pv_latest_learned == null ? "—" : f.percent(row.pv_latest_learned * 100)}</td>
                  <td class="num">{row.excluded || row.pv_latest_error_percent == null ? "—" : signed(row.pv_latest_error_percent)}</td>
                  <td data-cause={cause || ""}>
                    {#if cause}<span class="cause-cell" class:muted={cause === "fine" || cause === "excluded"} class:warn={cause === "model" || cause === "learning"}>{#if CAUSE_ICONS[cause]}<Icon name={CAUSE_ICONS[cause]} size="sm" />{/if}{cause === "excluded" ? t("forecast.accuracy.excluded") : t(`forecast.cause.${cause}`)}</span>{:else}—{/if}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        <p class="muted small cause-note" data-testid="forecast-cause-note">{t("forecast.cause.note", { limit: f.percent(CAUSE_PERCENT), kwh: accuracyKwh(f, CAUSE_KWH, { unit: true }), share: f.percent((ready?.learned_day_share ?? 0) * 100) })}</p>
      </Card>
    {/if}
  {:else if viewId === "plant"}
    {#if plant}
      <Card icon="compass" tone="c-pv" title={t("forecast.chart.plant")} subtitle={t("forecast.chart.plantSub")} span="span-8" testid="forecast-plant">
        <SunMap {plant} sky={plantSky} label={t("forecast.chart.plant")} />
      </Card>
      <Card icon="graduation-cap" tone="c-inv" title={t("forecast.chart.model")} span="span-4" testid="forecast-model">
        <div class="model-facts">
          <div class="row"><span class="muted">{t("forecast.model.fitted")}</span><span class="num">{f.when(plant.model.fitted_at * 1000)}</span></div>
          <div class="row"><span class="muted">{t("forecast.model.samples")}</span><span class="num">{f.number(plant.model.samples, 0)}</span></div>
          <div class="row"><span class="muted">{t("forecast.model.cells")}</span><span class="num">{f.number(plant.cells.length, 0)}</span></div>
          <div class="row"><span class="muted">{t("forecast.model.peak")}</span><span class="num">{plant.max_power_w ? f.power(plant.max_power_w) : "—"}</span></div>
          <div class="row"><span class="muted">{t("forecast.model.excluded")}</span><span class="num">{f.number(plant.excluded_days.length, 0)}</span></div>
          {#if coverage !== null}<div class="row"><span class="muted">{t("forecast.model.coverage")}</span><span class="num">{f.percent(coverage * 100)}</span></div>{/if}
        </div>
        <p class="muted small">{t("forecast.model.note")}</p>
      </Card>
      {#if plant.learning}
        {@const learning = plant.learning}
        <Card icon="graduation-cap" tone="c-pv" title={t("forecast.chart.learning")} subtitle={t("forecast.chart.learningSub")} span="span-12" testid="forecast-learned">
          <div class="learning">
            <div class="learning-year">
              <div class="learning-total num" data-testid="learning-total">{t("forecast.learning.total", { learned: f.number(learning.learned, 0), total: f.number(learning.total, 0) })}</div>
              <ul class="meters c-pv" data-testid="learning-skies">
                {#each SKIES as sky (sky)}
                  {@const entry = learning.by_sky[sky]}
                  <li class="meter" data-sky={sky}>
                    <span class="meter-name"><Icon name={skyIcon(sky)} size="sm" />{t(`forecast.sky.${sky}`)}</span>
                    <span class="string-track"><span class="string-fill" style:width={`${shareOf(entry.learned, entry.total)}%`}></span></span>
                    <span class="num small">{f.number(entry.learned, 0)} / {f.number(entry.total, 0)}</span>
                  </li>
                {/each}
              </ul>
              {#if finishLine(learning)}<p class="learning-finish" data-testid="learning-finish">{finishLine(learning)}</p>{/if}
              {#if learning.rare}<p class="muted small" data-testid="learning-rare">{t("forecast.learning.rare", { count: f.number(learning.rare, 0) })}</p>{/if}
              {#if learning.finish}<p class="muted small">{t("forecast.learning.estimate")}</p>{/if}
              {#if plant.temperature}
                {@const temperature = plant.temperature}
                <h3 class="learning-head">{t("forecast.temperature.title")}</h3>
                {#if temperature.total}
                  <div class="learning-finish num" data-testid="temperature-total">{t("forecast.temperature.total", { learned: f.number(temperature.learned, 0), total: f.number(temperature.total, 0) })}</div>
                  <ul class="meters c-pv" data-testid="temperature-bands">
                    {#each temperature.bands as entry (entry.band)}
                      {@const label = temperatureBandLabel(entry, temperature)}
                      <li class="meter band" data-band={entry.band} class:pending={!entry.learned}>
                        <span class="meter-name num">{t(label.key, { low: f.number(label.vars.low, 0), high: f.number(label.vars.high, 0) })}</span>
                        <span class="num">{entry.learned ? f.percent(entry.factor * 100) : t("forecast.temperature.tooFew")}</span>
                        <span class="num small muted samples">{t("forecast.temperature.samples", { n: f.number(entry.n, 0) })}</span>
                      </li>
                    {/each}
                  </ul>
                  <p class="muted small">{t("forecast.temperature.note")}</p>
                {:else}
                  <p class="muted small" data-testid="temperature-empty">{t("forecast.temperature.empty")}</p>
                {/if}
              {/if}
            </div>
            <div class="learning-months">
              <h3 class="learning-head">{t("forecast.learning.months")}</h3>
              <ul class="meters c-pv" data-testid="learning-months">
                {#each learning.months as entry (entry.month)}
                  <li class="meter" data-month={entry.month}>
                    <span class="meter-name">{f.month(entry.month)}</span>
                    <span class="string-track"><span class="string-fill" style:width={`${shareOf(entry.learned, entry.total)}%`}></span></span>
                    <span class="num small">{f.percent(shareOf(entry.learned, entry.total))}</span>
                  </li>
                {/each}
              </ul>
              <p class="muted small">{t("forecast.learning.monthsNote")}</p>
            </div>
          </div>
        </Card>
      {/if}
      <Card icon="activity" tone="c-pv" title={t("forecast.chart.strings")} subtitle={t("forecast.chart.stringsSub")} span="span-12" testid="forecast-strings">
        {#if plant.strings.length}
          <ul class="strings c-pv">
            {#each plant.strings as entry (entry.input)}
              <li class="string" class:low={entry.low}>
                <span class="string-name">{t(`forecast.input.${entry.input}`)}</span>
                <span class="string-track"><span class="string-fill" style:width={`${Math.min(100, (entry.share || 0) * 100)}%`}></span></span>
                <span class="num">{entry.share === null ? "—" : f.percent(entry.share * 100)}</span>
                <span class="muted small num">{f.energy(entry.actual_kwh)} / {f.energy(entry.expected_kwh)}</span>
                {#if entry.low}<span class="status c-warn"><Icon name="triangle-alert" size="sm" />{t("forecast.strings.low")}</span>{/if}
              </li>
            {/each}
          </ul>
        {:else}
          <Empty text={t("forecast.strings.empty")} />
        {/if}
      </Card>
    {:else}
      <Card icon="compass" tone="c-pv" title={t("forecast.chart.plant")} span="span-12"><Empty icon={loading ? "loader" : "graduation-cap"} text={t(loading ? "chart.loading" : "forecast.plant.empty")} /></Card>
    {/if}
  {:else if viewId === "unused"}
    {#if unusedYear && unusedYear.coverage.days > 0}
      <div class="kpis span-12" data-testid="unused-kpis">
        {#each unusedKpis as kpi (kpi.id)}
          <div class="card kpi {kpi.tone}" data-testid={`unused-kpi-${kpi.id}`}>
            <div class="kpi-head"><span class="icon-tile sm {kpi.tone}" aria-hidden="true"><Icon name={kpi.icon} /></span><span class="kpi-label">{t(`forecast.unused.kpi.${kpi.id}`)}</span></div>
            <div class="kpi-value num">{kpi.value}</div>
            <div class="kpi-sub muted">{t(`forecast.unused.kpiSub.${kpi.id}`)}</div>
          </div>
        {/each}
      </div>
      <Card icon="sun-medium" tone="c-pv" title={t("forecast.unused.months")} subtitle={t("forecast.unused.monthsSub")} span="span-12" testid="unused-months">
        <FlowBars
          hours={unusedBars}
          label={t("forecast.unused.months")}
          parts={UNUSED_PARTS}
          partLabel={(id) => t(`forecast.unused.part.${id}`)}
          stepLabel={monthLabel}
          spanLabel={monthSpan}
          labelEvery={1}
        />
        <p class="note" data-testid="unused-coverage">
          <Icon name="info" />
          <span>{t("forecast.unused.coverage", { measured: f.number(unusedYear.coverage.measured_days, 0), modelled: f.number(unusedYear.coverage.modelled_days, 0) })}</span>
        </p>
        <p class="muted small">{t("forecast.unused.estimate")}</p>
      </Card>
      <BatteryCalculator defaults={unusedYear.defaults} currency={unusedYear.defaults?.currency || "EUR"} />
    {:else}
      <Card icon="battery-charging" tone="c-bat" title={t("forecast.unused.months")} span="span-12" testid="unused-empty"><Empty icon={loading ? "loader" : "graduation-cap"} text={t(loading ? "chart.loading" : "forecast.unused.empty")} /></Card>
    {/if}
  {/if}
  {@render attribution()}
{/if}

<style>
  .block { display: flex; flex-direction: column; gap: var(--s3); }
  .controls { display: flex; flex-wrap: wrap; gap: var(--s3); align-items: center; }
  .controls.sub { min-height: 32px; }
  .inline { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--m-muted); }
  .inline .input { width: auto; height: 32px; }
  .issued { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; flex-wrap: wrap; }
  .stale { display: inline-flex; align-items: center; gap: 4px; color: var(--m-warn); }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: var(--s4); }
  .kpis.accuracy-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .kpi { padding: var(--s4); display: flex; flex-direction: column; gap: 4px; }
  .kpi-head { display: flex; align-items: center; gap: var(--s2); }
  .kpi-label { font-size: 12.5px; color: var(--m-muted); }
  .kpi-value { font-size: 21px; font-weight: 650; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .kpi-sub { font-size: 12px; }
  .meter { display: inline-flex; gap: 3px; }
  .tick { width: 12px; height: 6px; border-radius: 3px; background: var(--m-line-strong); }
  .tick.on { background: var(--c); }
  .windows, .extras { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s4); margin-top: var(--s3); font-size: 12.5px; }
  .window-chip, .extra { display: inline-flex; align-items: center; gap: 6px; color: var(--m-muted); }
  .window-chip :global(svg.i), .extra :global(svg.i) { color: var(--c, var(--m-muted)); }
  .window-chip strong, .extra strong { color: var(--m-text); font-weight: 600; }
  .table-wrap { overflow-x: auto; }
  .table { width: 100%; border-collapse: collapse; font-size: 13px; }
  .table th { text-align: left; font-weight: 600; color: var(--m-muted); font-size: 12px; padding: 6px 8px; border-bottom: 1px solid var(--m-line); }
  .table td { padding: 7px 8px; border-bottom: 1px solid var(--m-line); }
  .table .num { text-align: right; }
  .table tr.excluded td { color: var(--m-muted); }
  .table.accuracy .day { display: flex; flex-wrap: wrap; align-items: center; column-gap: 6px; }
  .table.accuracy .sky { display: inline-flex; order: -1; }
  .table.accuracy .day .cell-note { flex-basis: 100%; }
  .table.accuracy .sky :global(svg.i) { color: var(--c); }
  .cell-note { display: block; font-size: 11.5px; white-space: nowrap; }
  .table.accuracy td { vertical-align: top; }
  .table.accuracy .date { white-space: nowrap; font-variant-numeric: tabular-nums; }
  .accuracy-note { margin: calc(var(--s2) * -1) 0 0; }
  .table.accuracy .narrow-only { display: none; }
  .model-facts { display: flex; flex-direction: column; gap: 8px; font-size: 13px; }
  .model-facts .row { display: flex; justify-content: space-between; gap: var(--s3); }
  .strings { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s3); }
  .string { display: grid; grid-template-columns: minmax(80px, 140px) minmax(80px, 1fr) 56px auto auto; align-items: center; gap: var(--s3); font-size: 13px; }
  .string-track { height: 8px; border-radius: var(--m-radius-pill); background: var(--m-well); overflow: hidden; }
  .string-fill { display: block; height: 100%; background: var(--c); border-radius: var(--m-radius-pill); }
  .string.low .string-fill { background: var(--m-warn); }
  .small { font-size: 12.5px; }
  .guide-list { margin: var(--s3) 0 0; padding-left: 1.2em; display: flex; flex-direction: column; gap: 6px; font-size: 13px; color: var(--m-text); max-width: 72ch; }
  .learning { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--s5); }
  .learning-year, .learning-months { display: flex; flex-direction: column; gap: var(--s3); }
  .learning-total { font-size: 21px; font-weight: 650; }
  .learning-head { margin: 0; font-size: 12.5px; font-weight: 600; color: var(--m-muted); }
  .learning-finish { margin: 0; font-weight: 600; }
  .learning p { margin: 0; }
  .meters { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
  .meter { display: grid; grid-template-columns: minmax(90px, 120px) minmax(60px, 1fr) 64px; align-items: center; gap: var(--s3); font-size: 13px; }
  .meter-name { display: inline-flex; align-items: center; gap: 6px; }
  .meter-name :global(svg.i) { color: var(--c); }
  .meter .num { text-align: right; }
  .meter.band { grid-template-columns: minmax(90px, 1fr) 64px 132px; }
  .meter.band.pending .num:first-of-type { color: var(--m-muted); }
  .table.cause .date { white-space: nowrap; }
  .table.cause tr.excluded td { color: var(--m-muted); }
  .cause-cell { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
  .cause-cell.warn { color: var(--m-warn); }
  .cause-note { margin: var(--s3) 0 0; }
  .attribution { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; margin: 0; }
  .attribution a { color: var(--m-text); }
  @container content (max-width: 720px) {
    .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3); }
    .kpis.accuracy-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .accuracy-kpis .kpi { order: var(--narrow); }
    .kpi { padding: var(--s3); }
    .kpi-value { font-size: 18px; }
    .kpi-head .icon-tile { display: none; }
    .table.accuracy th, .table.accuracy td { padding: 6px 4px; }
    .table.accuracy th { hyphens: auto; }
    .table.accuracy .day { flex-direction: column; align-items: flex-start; row-gap: 2px; }
    .table.accuracy .sky { order: 0; }
    .table.accuracy .day .cell-note { flex-basis: auto; white-space: normal; hyphens: auto; }
    .table.accuracy .wide-only { display: none; }
    .table.accuracy .narrow-only { display: inline; }
    .table.accuracy .unit { display: block; font-weight: 400; color: var(--m-muted); }
    .issued { margin-left: 0; }
    .string { grid-template-columns: minmax(70px, 1fr) minmax(60px, 2fr) 48px; }
    .learning { grid-template-columns: minmax(0, 1fr); }
    .meter.band { grid-template-columns: minmax(0, 1fr) 48px 96px; }
    .meter.band .samples { font-size: 11.5px; }
    .meter { grid-template-columns: minmax(72px, 96px) minmax(48px, 1fr) 56px; gap: var(--s2); }
    .table.cause th, .table.cause td { padding: 6px 4px; }
    .table.cause th { hyphens: auto; }
    .cause-cell { white-space: normal; hyphens: auto; }
    .cause-cell :global(svg.i) { flex: none; }
    .string .small, .string .status { grid-column: 1 / -1; }
  }
</style>

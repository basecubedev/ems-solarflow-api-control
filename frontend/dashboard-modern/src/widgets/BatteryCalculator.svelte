<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import FlowBars from "./FlowBars.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { getJson, query } from "../../../shared/lib/api.js";
  import { readStoredText, writeStored } from "../../../shared/state/prefs.svelte.js";
  import { CALCULATOR_FIELDS, CALCULATOR_SCENARIOS, CAPACITY_PARTS, SCENARIO_FIELDS, calculatorQuery, calculatorStart, capacityBars, curveKey } from "../lib/forecast.js";

  /**
   * One more battery, replayed over the past year by the EMS: the scenario
   * (a battery on a device already there, or a second device on the grid
   * side), its size, efficiency and price, and what it would have given the
   * house, month by month and size by size. The inputs stay in this browser.
   */
  let { defaults = null, currency = "EUR" } = $props();

  const STORE_KEY = "ems-modern.batteryCalculator";
  const VERDICTS = { pays: { icon: "piggy-bank", tone: "ok" }, costs: { icon: "triangle-alert", tone: "warn" } };
  const DEBOUNCE_MS = 350;
  const f = $derived(fmt());

  function stored() {
    try {
      const value = JSON.parse(readStoredText(STORE_KEY) || "null");
      return value && typeof value === "object" ? value : null;
    } catch {
      return null;
    }
  }

  const saved = stored();
  let scenario = $state(CALCULATOR_SCENARIOS.includes(saved?.scenario) ? saved.scenario : "pack");
  let values = $state({});
  let started = $state(false);
  let answer = $state.raw(null);
  let curve = $state.raw(null);
  let curveFor = "";
  let loading = $state(false);
  let failed = $state(false);
  let timer = null;
  let controller = null;

  $effect(() => {
    if (started || !defaults) return;
    started = true;
    const start = calculatorStart(defaults, scenario);
    const own = saved?.values && typeof saved.values === "object" ? saved.values : {};
    values = { ...start, ...Object.fromEntries(Object.entries(own).filter(([, value]) => Number.isFinite(Number(value)))) };
  });

  function setScenario(next) {
    if (next === scenario) return;
    const start = calculatorStart(defaults, next);
    const kept = Object.fromEntries(Object.entries(values).filter(([key]) => !SCENARIO_FIELDS.includes(key) || key === "capacity_kwh"));
    scenario = next;
    values = { ...start, ...kept };
  }

  function useMeasured() {
    const measured = calculatorStart(defaults, scenario, true);
    const taken = {};
    for (const key of ["efficiency", "running_loss_w", "standby_w"]) {
      const [low, high] = defaults?.bounds?.[key] || [-Infinity, Infinity];
      if (Number.isFinite(measured[key])) taken[key] = Math.min(high, Math.max(low, measured[key]));
    }
    values = { ...values, ...taken };
  }

  /** A typed value within the field's bounds; an emptied field goes back to the scenario's start. */
  function setValue(field, raw) {
    const text = String(raw ?? "").trim().replace(",", ".");
    const fallback = calculatorStart(defaults, scenario)[field.id];
    let number = text === "" ? fallback : Number(text);
    if (!Number.isFinite(number)) return;
    if (text !== "" && field.percent) number /= 100;
    const [low, high] = defaults?.bounds?.[field.id] || [-Infinity, Infinity];
    values = { ...values, [field.id]: Math.min(high, Math.max(low, number)) };
  }

  async function calculate() {
    const key = curveKey(scenario, values);
    const withCurve = key !== curveFor;
    controller?.abort();
    controller = new AbortController();
    loading = true;
    try {
      const data = await getJson(`/api/forecast/calculator${query(calculatorQuery(scenario, values, withCurve))}`, { signal: controller.signal });
      answer = data;
      failed = !data?.available;
      if (data?.available && withCurve) {
        curve = { curve: data.curve, knee_kwh: data.knee_kwh };
        curveFor = key;
      }
    } catch (error) {
      if (error?.name !== "AbortError") failed = true;
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (!started || !Object.keys(values).length) return;
    const snapshot = JSON.stringify({ scenario, values });
    writeStored(STORE_KEY, snapshot);
    clearTimeout(timer);
    timer = setTimeout(calculate, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  });

  $effect(() => () => controller?.abort());

  const year = $derived(answer?.available ? answer.year : null);
  const months = $derived(answer?.available ? answer.months || [] : []);
  const bars = $derived(capacityBars(curve, values.capacity_kwh));
  const measured = $derived(defaults?.measured?.[scenario] || null);
  const shown = (field) => {
    const value = Number(values[field.id]);
    if (!Number.isFinite(value)) return "";
    return field.percent ? String(Math.round(value * 1000) / 10) : String(value);
  };
  const unitOf = (field) =>
    field.unit === "money" ? currency : field.unit === "money/kWh" ? `${currency}/kWh` : field.unit === "years" ? t("forecast.calculator.years") : field.unit;
  const bounds = (field) => {
    const [low, high] = defaults?.bounds?.[field.id] || [0, 100000];
    return field.percent ? [low * 100, high * 100] : [low, high];
  };
  const verdict = $derived.by(() => {
    if (!year || year.cost_per_kwh === null || year.cost_per_kwh === undefined) return null;
    const price = Number(values.price_per_kwh) || 0;
    return year.cost_per_kwh <= price ? "pays" : "costs";
  });
  const monthMax = $derived(Math.max(0.001, ...months.map((row) => row.delivered_kwh)));
  const monthName = (key) => {
    const [y, m] = String(key).split("-").map(Number);
    return f.monthYear(y, m);
  };
</script>

<Card icon="battery-charging" tone="c-bat" title={t("forecast.calculator.title")} subtitle={t("forecast.calculator.subtitle")} span="span-12" testid="battery-calculator">
  {#if !defaults}
    <Empty icon="loader" text={t("chart.loading")} />
  {:else}
    <div class="calc">
      <div class="inputs">
        <Segmented
          options={CALCULATOR_SCENARIOS.map((value) => ({ value, label: t(`forecast.calculator.scenario.${value}`), icon: value === "pack" ? "battery-medium" : "plug-zap" }))}
          value={scenario}
          label={t("forecast.calculator.scenario")}
          onchange={setScenario}
        />
        <p class="muted small scenario-text">{t(`forecast.calculator.scenarioText.${scenario}`)}</p>
        <div class="fields">
          {#each CALCULATOR_FIELDS.filter((field) => !field.advanced) as field (field.id)}
            {@const [low, high] = bounds(field)}
            <label class="field">
              <span>{t(`forecast.calculator.field.${field.id}`)}</span>
              <span class="with-unit">
                <input class="input num" type="number" min={low} max={high} step={field.step} value={shown(field)} onchange={(event) => ((setValue(field, event.currentTarget.value)), (event.currentTarget.value = shown(field)))} data-testid={`calc-${field.id}`} />
                <span class="unit muted">{unitOf(field)}</span>
              </span>
            </label>
          {/each}
        </div>
        <input
          class="slider c-bat"
          type="range"
          min="0.5"
          max="8"
          step="0.01"
          value={values.capacity_kwh ?? 1.92}
          oninput={(event) => setValue(CALCULATOR_FIELDS[0], event.currentTarget.value)}
          aria-label={t("forecast.calculator.field.capacity_kwh")}
          data-testid="calc-capacity-slider"
        />
        {#if measured}
          <p class="note ok" data-testid="calc-measured">
            <Icon name="gauge" />
            <span>{t("forecast.calculator.measured", { efficiency: f.percent(measured.efficiency, { fraction: true }), loss: f.number(measured.running_loss_w, 0) })}</span>
            <button class="btn small secondary" type="button" onclick={useMeasured}>{t("forecast.calculator.useMeasured")}</button>
          </p>
        {/if}
        <details class="advanced">
          <summary>{t("forecast.calculator.advanced")}</summary>
          <div class="fields">
            {#each CALCULATOR_FIELDS.filter((field) => field.advanced) as field (field.id)}
              {@const [low, high] = bounds(field)}
              <label class="field">
                <span>{t(`forecast.calculator.field.${field.id}`)}</span>
                <span class="with-unit">
                  <input class="input num" type="number" min={low} max={high} step={field.step} value={shown(field)} onchange={(event) => ((setValue(field, event.currentTarget.value)), (event.currentTarget.value = shown(field)))} data-testid={`calc-${field.id}`} />
                  <span class="unit muted">{unitOf(field)}</span>
                </span>
              </label>
            {/each}
          </div>
          <p class="muted small">{t("forecast.calculator.advancedText")}</p>
        </details>
      </div>

      <div class="results" aria-live="polite" aria-busy={loading}>
        {#if failed && !year}
          <Empty icon="cloud-off" text={t(answer?.reason === "no_history" ? "forecast.calculator.noHistory" : "forecast.unreachable")} />
        {:else if !year}
          <Empty icon="loader" text={t("chart.loading")} />
        {:else}
          <div class="tiles">
            <div class="tile c-bat" data-testid="calc-result-net">
              <span class="tile-label">{t("forecast.calculator.result.net")}</span>
              <span class="tile-value num">{f.energy(year.net_kwh)}</span>
              <span class="tile-sub muted num">{t("forecast.calculator.perYear")}{year.standby_kwh > 0 ? ` · ${t("forecast.calculator.result.standby", { value: f.energy(year.standby_kwh) })}` : ""}</span>
            </div>
            <div class="tile c-pv" data-testid="calc-result-savings">
              <span class="tile-label">{t("forecast.calculator.result.savings")}</span>
              <span class="tile-value num">{f.money(year.savings, currency)}</span>
              <span class="tile-sub muted num">{t("forecast.calculator.perYear")}</span>
            </div>
            <div class="tile c-inv" data-testid="calc-result-cycles">
              <span class="tile-label">{t("forecast.calculator.result.cycles")}</span>
              <span class="tile-value num">{f.number(year.full_cycles, 0)}</span>
              <span class="tile-sub muted num">{t("forecast.calculator.result.fullDays", { days: f.number(year.full_days, 0) })}</span>
            </div>
            <div class="tile c-out" data-testid="calc-result-payback">
              <span class="tile-label">{t("forecast.calculator.result.payback")}</span>
              <span class="tile-value num">{year.payback_years !== null && year.payback_years !== undefined ? t("forecast.calculator.yearsValue", { value: f.number(year.payback_years, 1) }) : "—"}</span>
              <span class="tile-sub muted num">{year.cost_per_kwh !== null && year.cost_per_kwh !== undefined ? t("forecast.calculator.result.costPerKwh", { value: f.money(year.cost_per_kwh, currency) }) : t("forecast.calculator.result.enterPrice")}</span>
            </div>
          </div>
          {#if verdict}
            <p class="note {VERDICTS[verdict].tone}" data-testid="calc-verdict">
              <Icon name={VERDICTS[verdict].icon} />
              <span>{t(`forecast.calculator.verdict.${verdict}`, { cost: f.money(year.cost_per_kwh, currency), price: f.money(values.price_per_kwh, currency) })}</span>
            </p>
          {/if}
          {#if year.scaled}
            <p class="note"><Icon name="info" /><span>{t("forecast.calculator.scaled", { days: f.number(year.covered_days, 0) })}</span></p>
          {/if}
        {/if}
      </div>
    </div>

    {#if curve?.curve?.length}
      <div class="curve" data-testid="calc-curve">
        <h4>{t("forecast.calculator.curve")}</h4>
        <FlowBars
          hours={bars.bars}
          label={t("forecast.calculator.curve")}
          parts={CAPACITY_PARTS}
          partLabel={() => t("forecast.calculator.result.net")}
          stepLabel={(start) => f.number(bars.bars[start - 1]?.capacity, 1)}
          spanLabel={(bar) => t("forecast.calculator.size", { value: f.number(bar.capacity, 1) })}
          labelEvery={1}
          marked={bars.marked}
        />
        <p class="muted small" data-testid="calc-knee">
          {curve.knee_kwh ? t("forecast.calculator.knee", { value: f.number(curve.knee_kwh, 1) }) : t("forecast.calculator.noKnee")}
        </p>
      </div>
    {/if}

    {#if months.length}
      <div class="months c-bat" data-testid="calc-months">
        <h4>{t("forecast.calculator.months")}</h4>
        <ul>
          {#each months as row (row.month)}
            <li>
              <span class="month-name">{monthName(row.month)}</span>
              <span class="track"><span class="fill" style:width={`${(row.delivered_kwh / monthMax) * 100}%`}></span></span>
              <span class="num">{f.energy(row.delivered_kwh)}</span>
              <span class="muted small num">{t("forecast.calculator.fullShare", { value: f.percent(row.full_share, { fraction: true }) })}</span>
            </li>
          {/each}
        </ul>
      </div>
    {/if}
  {/if}
</Card>

<style>
  .calc { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: var(--s5); }
  .inputs, .results { display: flex; flex-direction: column; gap: var(--s3); min-width: 0; }
  .fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--s3); }
  .with-unit { display: flex; align-items: center; gap: 6px; }
  .with-unit .input { width: 100%; }
  .unit { font-size: 12px; white-space: nowrap; }
  .slider { width: 100%; accent-color: var(--c); }
  .scenario-text { margin: 0; }
  .small { font-size: 12.5px; }
  .advanced summary { cursor: pointer; font-size: 13px; color: var(--m-muted); }
  .advanced[open] summary { margin-bottom: var(--s3); }
  .note .btn { margin-left: auto; }
  .tiles { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3); }
  .tile { display: flex; flex-direction: column; gap: 3px; padding: var(--s3); border: 1px solid var(--m-line); border-radius: var(--m-radius-inner); background: var(--m-surface-2); border-left: 3px solid var(--c); }
  .tile-label { font-size: 12.5px; color: var(--m-muted); }
  .tile-value { font-size: 20px; font-weight: 650; }
  .tile-sub { font-size: 12px; }
  .curve, .months { margin-top: var(--s4); display: flex; flex-direction: column; gap: var(--s2); }
  h4 { margin: 0; font-size: 13px; font-weight: 600; }
  .months ul { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 8px var(--s5); }
  .months li { display: grid; grid-template-columns: 112px minmax(60px, 1fr) 72px 132px; align-items: center; gap: var(--s2); font-size: 13px; }
  .month-name { white-space: nowrap; }
  .track { height: 8px; border-radius: var(--m-radius-pill); background: var(--m-well); overflow: hidden; }
  .fill { display: block; height: 100%; background: var(--c); border-radius: var(--m-radius-pill); }
  @container content (max-width: 720px) {
    .calc { grid-template-columns: 1fr; }
    .tiles { grid-template-columns: 1fr 1fr; }
    .months ul { grid-template-columns: minmax(0, 1fr); }
    .months li { grid-template-columns: 96px minmax(40px, 1fr) 64px; }
    .months li .small { grid-column: 1 / -1; }
  }
</style>

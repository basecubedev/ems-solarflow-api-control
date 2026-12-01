<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { ENERGY } from "../lib/palette.js";
  import { levelView, niceMax, skyIcon } from "../lib/forecast.js";

  /**
   * The week as one column per day: the PV and the load the forecast expects,
   * each a bar to its middle with a whisker from its cautious to its good
   * figure, the sky above, the day level and the chance of a full battery
   * below. Days beyond the fine forecast are drawn paler and marked rough.
   * A click or Enter on today or tomorrow opens that day.
   */
  let { days = [], onpick = null, label = "" } = $props();

  const HEIGHT = 220;
  const PAD_T = 16;
  const PAD_B = 8;
  const f = $derived(fmt());
  let width = $state(720);

  const max = $derived(niceMax(days.flatMap((day) => [day.pv?.p90, day.load?.p90, day.pv?.p50, day.load?.p50]).filter((value) => Number.isFinite(value)), 1));
  const y = (value) => HEIGHT - PAD_B - (Math.max(0, value || 0) / max) * (HEIGHT - PAD_T - PAD_B);
  const column = $derived(days.length ? width / days.length : 0);
  const bar = $derived(Math.min(26, column * 0.22));
  const pickable = (index) => Boolean(onpick) && index < 2;

  function keyPick(event, index) {
    if (!pickable(index)) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onpick(index);
    }
  }

  const dayName = (day, index) => (index === 0 ? t("forecast.view.today") : index === 1 ? t("forecast.view.tomorrow") : f.weekday(day.start * 1000));
</script>

<div class="week" bind:clientWidth={width}>
  <div class="heads" role="list" aria-label={label}>
    {#each days as day, index (day.date)}
      {@const level = levelView(day.level)}
      <div
        class="day"
        class:coarse={day.coarse}
        class:pickable={pickable(index)}
        role="listitem"
        data-testid="forecast-week-day"
      >
        <button
          type="button"
          class="day-button"
          disabled={!pickable(index)}
          aria-label={`${dayName(day, index)}, ${f.date(day.date, { short: true })}: PV ${f.energy(day.pv?.p50)}, ${t(level.key)}`}
          onclick={() => pickable(index) && onpick(index)}
          onkeydown={(event) => keyPick(event, index)}
        >
          <span class="name">{dayName(day, index)}</span>
          <span class="muted small num">{f.date(day.date, { short: true })}</span>
          <span class="sky c-pv"><Icon name={skyIcon(day.sky)} /></span>
        </button>
      </div>
    {/each}
  </div>
  <svg class="bars" viewBox={`0 0 ${width} ${HEIGHT}`} aria-hidden="true">
    {#each [0, 0.5, 1] as share (share)}
      <line class="gridline" x1="0" x2={width} y1={y(max * share)} y2={y(max * share)}></line>
      <text class="axis num" x="2" y={y(max * share) - 3}>{f.number(max * share, max * share < 10 && share > 0 ? 1 : 0)} kWh</text>
    {/each}
    {#each days as day, index (day.date)}
      {@const center = index * column + column / 2}
      {#each [["pv", ENERGY.pv, -1], ["load", ENERGY.home, 1]] as [key, token, side] (key)}
        {@const values = day[key]}
        {#if values && Number.isFinite(values.p50)}
          {@const x = center + side * (bar / 2 + 2) - bar / 2}
          <g class="pair" class:coarse={day.coarse} style:--c={`var(${token})`}>
            <rect class="day-bar" x={x} y={y(values.p50)} width={bar} height={Math.max(0, y(0) - y(values.p50))} rx="3"></rect>
            {#if Number.isFinite(values.p10) && Number.isFinite(values.p90)}
              <line class="whisker" x1={x + bar / 2} x2={x + bar / 2} y1={y(values.p90)} y2={y(values.p10)}></line>
              <line class="whisker" x1={x + bar / 2 - 4} x2={x + bar / 2 + 4} y1={y(values.p90)} y2={y(values.p90)}></line>
              <line class="whisker" x1={x + bar / 2 - 4} x2={x + bar / 2 + 4} y1={y(values.p10)} y2={y(values.p10)}></line>
            {/if}
            <text class="val num" x={x + bar / 2} y={Math.min(y(values.p50), y(values.p90 ?? values.p50)) - 5} text-anchor="middle">{f.number(values.p50, values.p50 < 10 ? 1 : 0)}</text>
          </g>
        {/if}
      {/each}
    {/each}
  </svg>
  <div class="feet">
    {#each days as day (day.date)}
      {@const level = levelView(day.level)}
      <div class="foot" class:coarse={day.coarse}>
        <span class="meter c-pv" aria-hidden="true">
          {#each [0, 1, 2, 3] as step (step)}<span class="tick" class:on={step < level.filled}></span>{/each}
        </span>
        <span class="small">{t(level.key)}</span>
        {#if day.full !== null && day.full !== undefined}
          <span class="muted small num" title={t("forecast.kpi.fullChance")}><Icon name="battery-full" size="sm" />{f.percent(day.full * 100)}</span>
        {/if}
        {#if day.coarse}<span class="rough-tag">{t("forecast.rough")}</span>{/if}
      </div>
    {/each}
  </div>
  <ul class="legend">
    <li><span class="swatch" style:--c={`var(${ENERGY.pv})`}></span>{t("forecast.series.pv")}</li>
    <li><span class="swatch" style:--c={`var(${ENERGY.home})`}></span>{t("forecast.series.load")}</li>
    <li><span class="whisker-mark"></span>{t("forecast.range")}</li>
  </ul>
</div>

<style>
  .week { width: 100%; display: flex; flex-direction: column; gap: var(--s2); }
  .heads, .feet { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); }
  .day-button { all: unset; box-sizing: border-box; width: 100%; display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 6px 2px; border-radius: var(--m-radius-inner); text-align: center; }
  .pickable .day-button { cursor: pointer; }
  .pickable .day-button:hover { background: var(--m-surface-3); }
  .day-button:focus-visible { outline: 2px solid var(--m-accent); outline-offset: 2px; }
  .name { font-weight: 600; font-size: 13px; }
  .small { font-size: 12px; }
  .sky { color: var(--c); display: grid; place-items: center; height: 24px; }
  .coarse .sky, .coarse .name { opacity: 0.75; }
  .bars { width: 100%; height: 220px; display: block; }
  .bars text { fill: var(--m-muted); font-size: 11px; font-family: var(--m-font); }
  .bars .val { fill: var(--m-text); font-weight: 600; }
  .gridline { stroke: var(--m-line); }
  .day-bar { fill: var(--c); fill-opacity: 0.85; }
  .pair.coarse .day-bar { fill-opacity: 0.4; }
  .whisker { stroke: var(--m-text); stroke-width: 1.25; stroke-opacity: 0.7; }
  .foot { display: flex; flex-direction: column; align-items: center; gap: 3px; padding-top: 2px; text-align: center; }
  .foot .num { display: inline-flex; align-items: center; gap: 3px; }
  .meter { display: inline-flex; gap: 3px; }
  .tick { width: 8px; height: 4px; border-radius: 2px; background: var(--m-line-strong); }
  .tick.on { background: var(--c); }
  .rough-tag { font-size: 10.5px; color: var(--m-muted); border: 1px dashed var(--m-line-strong); border-radius: var(--m-radius-pill); padding: 0 6px; }
  .legend { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12px; color: var(--m-muted); }
  .legend li { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 10px; height: 10px; border-radius: 3px; background: var(--c); }
  .whisker-mark { width: 2px; height: 12px; background: var(--m-text); opacity: 0.7; border-radius: 1px; }
</style>

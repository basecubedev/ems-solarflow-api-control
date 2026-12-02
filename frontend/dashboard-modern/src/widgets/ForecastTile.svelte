<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "forecast-tile", data: ["forecast"], refresh: "5min", minWidth: 280, states: ["off", "learning", "ready"] };
</script>

<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { getJson } from "../../../shared/lib/api.js";
  import { href } from "../app/router.svelte.js";
  import { levelView, skyIcon } from "../lib/forecast.js";

  /**
   * Today and tomorrow in one line on the Overview: the PV the forecast
   * expects, when the battery is full and how likely, the day level, and a way
   * to the Forecast page. Nothing is shown while the forecast is switched off.
   */
  let forecast = $state.raw(null);
  const f = $derived(fmt());

  async function load() {
    try {
      forecast = await getJson("/api/forecast");
    } catch {
      forecast = null;
    }
  }

  $effect(() => {
    load();
    const timer = setInterval(() => {
      if (!document.hidden) load();
    }, 300000);
    return () => clearInterval(timer);
  });

  const snapshot = $derived(forecast?.enabled ? forecast?.status?.snapshot || null : null);
  const days = $derived((snapshot?.days || []).slice(0, 2));
  const clock = (epoch) => (epoch ? f.time(epoch * 1000) : "—");
</script>

{#if forecast?.enabled}
  <section class="card forecast-tile span-12" aria-label={t("forecast.title")} data-testid="forecast-tile">
    <a class="head" href={href("forecast")}>
      <span class="icon-tile sm c-pv" aria-hidden="true"><Icon name="cloud-sun" /></span>
      <span class="title">{t("forecast.title")}</span>
      <span class="more muted">{t("forecast.tile.open")}<Icon name="chevron-right" size="sm" /></span>
    </a>
    {#if days.length}
      <div class="days">
        {#each days as day, index (day.date)}
          {@const level = levelView(day.level)}
          <div class="day inner">
            <div class="day-head">
              <span class="sky c-pv"><Icon name={skyIcon(day.sky)} size="sm" /></span>
              <span class="name">{t(index === 0 ? "forecast.view.today" : "forecast.view.tomorrow")}</span>
              <span class="meter c-pv" aria-hidden="true">{#each [0, 1, 2, 3] as step (step)}<span class="tick" class:on={step < level.filled}></span>{/each}</span>
              <span class="muted small">{t(level.key)}</span>
            </div>
            <div class="figures">
              <span class="figure"><span class="muted small">{t("forecast.kpi.pv")}</span><strong class="num">{f.energy(day.pv_kwh?.p50)}</strong></span>
              <span class="figure">
                <span class="muted small">{t("forecast.kpi.full")}</span>
                <strong class="num">{day.battery_full_at ? clock(day.battery_full_at.p50) : day.battery_full_probability === null ? "—" : t("forecast.kpi.notFull")}</strong>
              </span>
              {#if day.battery_full_probability !== null && day.battery_full_probability !== undefined}
                <span class="figure"><span class="muted small">{t("forecast.kpi.fullChance")}</span><strong class="num">{f.percent(day.battery_full_probability * 100)}</strong></span>
              {/if}
            </div>
          </div>
        {/each}
      </div>
    {:else}
      <p class="muted small">{t(`forecast.state.${forecast?.status?.state || "starting"}`)}</p>
    {/if}
  </section>
{/if}

<style>
  .forecast-tile { display: flex; flex-direction: column; gap: var(--s3); }
  .head { display: flex; align-items: center; gap: var(--s3); color: inherit; text-decoration: none; }
  .head:focus-visible { outline: 2px solid var(--m-accent); outline-offset: 4px; border-radius: 8px; }
  .title { font-weight: 620; font-size: 15px; }
  .more { margin-left: auto; display: inline-flex; align-items: center; gap: 2px; font-size: 12.5px; }
  .head:hover .more { color: var(--m-text); }
  .days { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3); }
  .day { display: flex; flex-direction: column; gap: var(--s2); }
  .day-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .sky { color: var(--c); display: inline-flex; }
  .name { font-weight: 600; }
  .meter { display: inline-flex; gap: 3px; margin-left: auto; }
  .tick { width: 10px; height: 5px; border-radius: 3px; background: var(--m-line-strong); }
  .tick.on { background: var(--c); }
  .figures { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s5); }
  .figure { display: flex; flex-direction: column; gap: 1px; }
  .figure strong { font-size: 17px; font-weight: 650; }
  .small { font-size: 12px; }
  @container content (max-width: 620px) { .days { grid-template-columns: minmax(0, 1fr); } }
</style>

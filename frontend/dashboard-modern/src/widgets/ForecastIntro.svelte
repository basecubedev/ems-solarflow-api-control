<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import TimeChart from "../ui/TimeChart.svelte";
  import WeekChart from "./WeekChart.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { ENERGY } from "../lib/palette.js";
  import { DOCS_SITE } from "../../../shared/lib/about.js";
  import { useShell } from "../../../shared/shell/context.js";
  import { INTRO_FACTS, INTRO_FEATURES, POWER_SERIES, exampleSnapshot, powerChart, weekBars } from "../lib/forecast.js";

  /**
   * The Forecast page while it forecasts nothing: first, plainly, that the
   * forecast is switched off (or, ``unplaced``, on without the installation's
   * place) and, where the console carries the page, a button straight to the
   * forecast's section in its settings, else the way there. Then what it does
   * in four lines, that it goes online for the weather and what it sends, and
   * what it needs. Below, a made-up day and week drawn with the page's own
   * charts, softened and marked as an example, so the figures are never read
   * as the installation's and the look stays the page's in every theme and
   * language.
   */
  let { unplaced = false } = $props();

  const HELP = `${DOCS_SITE}/user/dashboard/forecast.html`;
  const shell = useShell();
  const settingsHref = shell?.pageSet?.pages?.some((page) => page.id === "settings") ? `${shell.nav.href("settings")}/features/forecast` : null;
  const today = new Date();
  const example = exampleSnapshot(new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime() / 1000);
  const power = powerChart(example, "today", null);
  const week = weekBars(example);
  const series = $derived(power.ids.map((id) => ({ id, label: t(`forecast.series.${id}`), ...POWER_SERIES[id] })));
</script>

<section class="card gate span-12" aria-labelledby="forecast-gate-title" data-testid={unplaced ? "forecast-unplaced" : "forecast-off"}>
  <span class="icon-tile c-warn" aria-hidden="true"><Icon name={unplaced ? "map-pin" : "power-off"} /></span>
  <div class="gate-words">
    <h2 id="forecast-gate-title" class="gate-title">{t(unplaced ? "forecast.gate.unplaced" : "forecast.gate.off")}</h2>
    <p class="gate-text">{t(unplaced ? "forecast.gate.unplacedText" : "forecast.gate.offText")}</p>
    {#if !settingsHref}
      <p class="path" data-testid="forecast-gate-path">
        <Icon name="settings" size="sm" />
        <span>{t("forecast.intro.console")}</span>
        <Icon name="chevron-right" size="sm" />
        <span>{t("forecast.intro.settings")}</span>
        <Icon name="chevron-right" size="sm" />
        <span>{t("forecast.intro.features")}</span>
        <Icon name="chevron-right" size="sm" />
        <strong>{t("forecast.title")}</strong>
      </p>
    {/if}
  </div>
  {#if settingsHref}
    <a class="btn gate-action" href={settingsHref} data-testid="forecast-gate-open"><Icon name="settings" size="sm" />{t(unplaced ? "forecast.gate.openPlace" : "forecast.gate.open")}</a>
  {/if}
</section>

<section class="card intro span-12" aria-labelledby="forecast-intro-title" data-testid="forecast-intro">
  <div class="intro-head">
    <span class="icon-tile c-pv" aria-hidden="true"><Icon name="cloud-sun" /></span>
    <h2 id="forecast-intro-title" class="headline">{t("forecast.intro.headline")}</h2>
  </div>
  <p class="lead">{t("forecast.intro.lead")}</p>

  <ul class="features">
    {#each INTRO_FEATURES as feature (feature.id)}
      <li class="feature inner {feature.tone}" data-testid={`forecast-intro-${feature.id}`}>
        <span class="icon-tile sm {feature.tone}" aria-hidden="true"><Icon name={feature.icon} /></span>
        <span class="feature-text"><strong>{t(feature.title)}</strong><span class="muted">{t(feature.text)}</span></span>
      </li>
    {/each}
  </ul>

  <ul class="facts">
    {#each INTRO_FACTS as fact (fact.id)}
      <li data-testid={`forecast-intro-${fact.id}`}>
        <Icon name={fact.icon} />
        <span><strong>{t(fact.title)}</strong> <span class="muted">{t(fact.text)}</span></span>
      </li>
    {/each}
  </ul>
  <a class="more" href={HELP} target="_blank" rel="noopener noreferrer" data-testid="forecast-intro-help">{t("forecast.intro.help")}<Icon name="arrow-up-right" size="sm" /></a>
</section>

<section class="card preview span-12" aria-hidden="true" inert data-testid="forecast-preview">
  <div class="preview-body">
    <div><TimeChart {series} time={power.time} values={power.values} xRange={power.range} bands={[{ upper: "pv_p90", lower: "pv_p10", token: ENERGY.pv, label: t("forecast.series.pv_range") }]} scope="example" height={220} /></div>
    <div class="preview-week"><WeekChart days={week} /></div>
  </div>
  <span class="example"><Icon name="eye" size="sm" />{t("forecast.intro.example")}</span>
</section>

<style>
  .gate { display: flex; align-items: center; gap: var(--s4); flex-wrap: wrap; background: color-mix(in srgb, var(--m-warn) 9%, var(--m-surface-1)); border: 1px solid color-mix(in srgb, var(--m-warn) 55%, var(--m-line)); }
  .gate .icon-tile { flex: none; }
  .gate-words { flex: 1 1 320px; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  .gate-title { margin: 0; font-size: 19px; font-weight: 680; line-height: 1.3; }
  .gate-text { margin: 0; font-size: 14px; line-height: 1.5; color: var(--m-text); }
  .gate-action { flex: none; }
  .path { margin: 4px 0 0; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 13.5px; }
  .path :global(svg.i) { color: var(--m-muted); }
  .intro { display: flex; flex-direction: column; gap: var(--s4); }
  .intro-head { display: flex; align-items: center; gap: var(--s3); }
  .headline { margin: 0; font-size: 21px; font-weight: 650; line-height: 1.25; min-width: 0; }
  .lead { margin: 0; max-width: 70ch; font-size: 14.5px; line-height: 1.55; color: var(--m-text); }
  .features { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: var(--s3); }
  .feature { display: flex; flex-direction: column; gap: var(--s3); padding: var(--s4); font-size: 13px; line-height: 1.45; border-top: 2px solid var(--c); }
  .feature .icon-tile { flex: none; }
  .feature-text { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .feature strong { font-size: 14px; font-weight: 620; }
  .facts { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: var(--s3) var(--s4); font-size: 13px; line-height: 1.45; }
  .facts li { display: grid; grid-template-columns: 20px minmax(0, 1fr); gap: var(--s2); align-items: start; }
  .facts li :global(svg.i) { color: var(--m-muted); margin-top: 1px; }
  .facts strong { font-weight: 620; }
  .more { display: inline-flex; align-items: center; gap: 4px; align-self: flex-start; font-size: 13px; font-weight: 600; color: var(--m-text); }
  .more:focus-visible { outline: 2px solid var(--m-accent); outline-offset: 3px; border-radius: 4px; }
  .preview { position: relative; overflow: hidden; }
  .preview-body { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: var(--s4); align-items: center; filter: blur(2.5px); opacity: 0.8; pointer-events: none; user-select: none; mask-image: linear-gradient(to bottom, var(--m-text) 55%, transparent); }
  .example { position: absolute; top: 45%; left: 50%; transform: translate(-50%, -50%); display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: var(--m-radius-pill); background: var(--m-surface-3); border: 1px solid var(--m-line-strong); font-size: 13px; font-weight: 600; }
  @container content (max-width: 860px) {
    .preview-body { grid-template-columns: minmax(0, 1fr); }
  }
  @container content (max-width: 520px) {
    .gate { align-items: flex-start; }
    .gate-action { width: 100%; justify-content: center; }
    .headline { font-size: 18px; }
    .features { grid-template-columns: minmax(0, 1fr); }
    .feature { flex-direction: row; align-items: flex-start; padding: var(--s3); }
    .preview-week { display: none; }
  }
</style>

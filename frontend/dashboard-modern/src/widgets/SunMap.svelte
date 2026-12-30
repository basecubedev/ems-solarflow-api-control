<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { binPath, missingPositions, polarPoint, sunCells } from "../lib/forecast.js";

  /**
   * The learned table of one PV input as a map of the sky: north up, the
   * horizon on the rim, the zenith in the middle. Each learned patch of sun
   * positions is shaded by how much the input made per W/m² there, against the
   * strong end of the sky's patches (``sunCells``), in the PV's colour; an
   * east-facing array glows on the right, shade leaves a gap. The sun's path
   * today, at midsummer and at midwinter is drawn over it, and the patches the
   * sun reaches in the year that are not learned yet under the sky are hatched.
   * The pointer or the keyboard on a patch names its figures.
   */
  let { plant = null, sky = "clear", label = "" } = $props();

  const SIZE = 320;
  const R = 140;
  const f = $derived(fmt());
  let active = $state(null);

  const cells = $derived(sunCells(plant, sky));
  const missing = $derived(missingPositions(plant, sky));
  const pathLine = (points) =>
    (points || [])
      .map(([az, el], index) => {
        const point = polarPoint(az, el, R);
        return `${index ? "L" : "M"} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`;
      })
      .join(" ");
  const compass = [
    { az: 0, key: "forecast.compass.n" },
    { az: 90, key: "forecast.compass.e" },
    { az: 180, key: "forecast.compass.s" },
    { az: 270, key: "forecast.compass.w" },
  ];
  const cellLabel = (cell) =>
    t("forecast.plant.cell", { az: f.number(cell.az, 0), el: f.number(cell.el, 0), k: f.number(cell.k, 2), n: f.number(cell.n, 0) });
</script>

<div class="sunmap c-pv">
  <svg viewBox={`${-SIZE / 2} ${-SIZE / 2} ${SIZE} ${SIZE}`} role="group" aria-label={label}>
    {#each [0, 30, 60] as elevation (elevation)}
      <circle class="ring" r={((90 - elevation) / 90) * R}></circle>
      {#if elevation}<text class="ring-label num" x="4" y={-((90 - elevation) / 90) * R + 12}>{elevation}°</text>{/if}
    {/each}
    <line class="axis-line" x1={-R} x2={R} y1="0" y2="0"></line>
    <line class="axis-line" x1="0" x2="0" y1={-R} y2={R}></line>
    <defs>
      <pattern id="sunmap-missing" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line class="hatch" x1="0" y1="0" x2="0" y2="5"></line>
      </pattern>
    </defs>
    {#each missing as cell (`${cell.az}-${cell.el}`)}
      <path class="missing" d={binPath(cell.az, cell.el, R)} aria-hidden="true"></path>
    {/each}
    {#each cells as cell (`${cell.az}-${cell.el}`)}
      <path
        class="cell"
        class:active={active === cell}
        d={binPath(cell.az, cell.el, R)}
        fill-opacity={0.05 + cell.share * 0.9}
        role="img"
        tabindex="0"
        aria-label={cellLabel(cell)}
        onpointerenter={() => (active = cell)}
        onpointerleave={() => (active = null)}
        onfocus={() => (active = cell)}
        onblur={() => (active = null)}
      ></path>
    {/each}
    {#if plant?.paths?.summer?.length}<path class="sunpath summer" d={pathLine(plant.paths.summer)}></path>{/if}
    {#if plant?.paths?.winter?.length}<path class="sunpath winter" d={pathLine(plant.paths.winter)}></path>{/if}
    {#if plant?.paths?.today?.length}<path class="sunpath today" d={pathLine(plant.paths.today)}></path>{/if}
    {#each compass as point (point.az)}
      {@const at = polarPoint(point.az, -9, R)}
      <text class="compass" x={at.x} y={at.y + 4} text-anchor="middle">{t(point.key)}</text>
    {/each}
  </svg>
  <div class="side">
    <div class="scale" aria-hidden="true">
      <span class="muted small">{t("forecast.plant.weak")}</span>
      <span class="ramp"></span>
      <span class="muted small">{t("forecast.plant.strong")}</span>
    </div>
    <ul class="legend">
      <li><span class="line today"></span>{t("forecast.plant.pathToday")}</li>
      <li><span class="line summer"></span>{t("forecast.plant.pathSummer")}</li>
      <li><span class="line winter"></span>{t("forecast.plant.pathWinter")}</li>
      {#if plant?.learning}<li data-testid="sunmap-missing"><svg class="swatch" viewBox="0 0 22 12" aria-hidden="true"><rect width="22" height="12" fill="url(#sunmap-missing)"></rect></svg>{t("forecast.plant.missing")}</li>{/if}
    </ul>
    <p class="readout small" role="status">{active ? cellLabel(active) : t("forecast.plant.hint")}</p>
  </div>
</div>

<style>
  .sunmap { display: flex; flex-wrap: wrap; gap: var(--s4); align-items: center; }
  svg { width: min(100%, 360px); height: auto; display: block; flex: 0 1 360px; }
  .ring { fill: none; stroke: var(--m-line); }
  .ring:first-of-type { stroke: var(--m-line-strong); }
  .axis-line { stroke: var(--m-line); stroke-dasharray: 2 4; }
  .ring-label, .compass { fill: var(--m-muted); font-size: 10.5px; font-family: var(--m-font); }
  .compass { font-weight: 650; fill: var(--m-text); }
  .cell { fill: var(--c); stroke: var(--m-surface-1); stroke-width: 1; outline: none; cursor: default; }
  .cell.active, .cell:focus-visible { stroke: var(--m-accent); stroke-width: 2; }
  .missing { fill: url(#sunmap-missing); stroke: var(--m-line); stroke-width: 0.5; }
  .hatch { stroke: var(--m-muted); stroke-width: 1.2; }
  .swatch { flex: 0 0 22px; width: 22px; height: 12px; border: 1px solid var(--m-line); border-radius: 2px; }
  .sunpath { fill: none; stroke-width: 1.75; stroke-linecap: round; }
  .sunpath.today { stroke: var(--m-text); }
  .sunpath.summer { stroke: var(--m-muted); stroke-dasharray: 6 4; }
  .sunpath.winter { stroke: var(--m-muted); stroke-dasharray: 2 4; }
  .side { display: flex; flex-direction: column; gap: var(--s3); min-width: 200px; flex: 1 1 200px; }
  .scale { display: flex; align-items: center; gap: 8px; }
  .ramp { flex: 1; height: 10px; border-radius: var(--m-radius-pill); background: linear-gradient(90deg, color-mix(in srgb, var(--c) 5%, transparent), var(--c)); }
  .legend { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; color: var(--m-muted); }
  .legend li { display: inline-flex; align-items: center; gap: 8px; }
  .line { width: 22px; height: 0; border-top: 2px solid var(--m-text); }
  .line.summer { border-top: 2px dashed var(--m-muted); }
  .line.winter { border-top: 2px dotted var(--m-muted); }
  .small { font-size: 12.5px; }
  .readout { margin: 0; min-height: 2.6em; }
</style>

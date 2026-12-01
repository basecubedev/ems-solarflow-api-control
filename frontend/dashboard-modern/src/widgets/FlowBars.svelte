<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { FLOW_PARTS, niceMax } from "../lib/forecast.js";

  /**
   * One bar per hour of a day: above the axis where the PV goes (the house,
   * the battery, the surplus no battery takes), below it where the house draws
   * from otherwise (the battery, the grid), each part in its energy's colour,
   * stacked with a hair's gap. The pointer or the keyboard on an hour shows
   * its figures. Other stacked bars take the same chart with their own
   * ``parts``, names and labels: a month per bar, a battery size per bar;
   * ``marked`` outlines one bar.
   */
  let {
    hours = [],
    label = "",
    now = null,
    parts = FLOW_PARTS,
    partLabel = null,
    stepLabel = null,
    spanLabel = null,
    labelEvery = null,
    marked = null,
    unit = "kWh",
  } = $props();

  const HEIGHT = 240;
  const PAD_T = 22;
  const PAD_B = 24;
  const PAD_L = 44;
  const GAP = 2;
  const uid = $props.id();

  let width = $state(720);
  let active = $state(null);

  const f = $derived(fmt());
  const ups = $derived(parts.filter((part) => part.side === "up"));
  const downs = $derived(parts.filter((part) => part.side === "down"));
  const arrowOf = (part) => (part.side === "down" ? "arrow-down" : "arrow-up");
  const sided = $derived(parts.some((part) => part.side === "up") && parts.some((part) => part.side === "down"));
  const nameOf = (id) => (partLabel ? partLabel(id) : t(`forecast.flow.${id}`));
  const sum = (hour, parts) => parts.reduce((total, part) => total + (hour.values[part.id] || 0), 0);
  const topMax = $derived(niceMax(hours.map((hour) => sum(hour, ups)), 0.1));
  const bottomMax = $derived(Math.max(0, ...hours.map((hour) => sum(hour, downs))));
  const bottom = $derived(bottomMax > 0 ? niceMax([bottomMax], 0.05) : 0);
  const plotHeight = HEIGHT - PAD_T - PAD_B;
  const zero = $derived(PAD_T + (plotHeight * topMax) / (topMax + bottom));
  const scale = $derived((topMax + bottom) > 0 ? plotHeight / (topMax + bottom) : 0);
  const step = $derived(hours.length ? (width - PAD_L) / hours.length : 0);
  const barWidth = $derived(Math.max(2, step * 0.66));

  function stacks(hour) {
    const rects = [];
    let above = 0;
    for (const part of ups) {
      const value = hour.values[part.id] || 0;
      if (value <= 0) continue;
      const height = value * scale;
      rects.push({ part, y: zero - above - height, height: Math.max(0, height - GAP) });
      above += height;
    }
    let below = 0;
    for (const part of downs) {
      const value = hour.values[part.id] || 0;
      if (value <= 0) continue;
      const height = value * scale;
      rects.push({ part, y: zero + below + GAP, height: Math.max(0, height - GAP) });
      below += height;
    }
    return rects;
  }

  const ticks = $derived([topMax, topMax / 2, 0, ...(bottom > 0 ? [-bottom] : [])]);
  const hourLabel = (start) => (stepLabel ? stepLabel(start) : f.time(start * 1000));
  const spanOf = (hour) => (spanLabel ? spanLabel(hour) : `${hourLabel(hour.start)} – ${hourLabel(hour.start + 3600)}`);
  const every = $derived(labelEvery ?? (step < 22 ? 6 : 3));
  const tipFor = (hour) => parts.filter((part) => (hour.values[part.id] || 0) > 0.0005);
  const activeHour = $derived(active === null ? null : hours[active] || null);
  const tipLeft = $derived(active === null ? 0 : Math.min(Math.max(PAD_L + active * step + step / 2, 90), Math.max(90, width - 90)));
</script>

<div class="flow-wrap" bind:clientWidth={width}>
  <svg class="flow" viewBox={`0 0 ${width} ${HEIGHT}`} role="group" aria-label={label}>
    <defs>
      {#each parts.filter((part) => part.hatch) as part (part.id)}
        <pattern id={`flow-hatch-${uid}-${part.id}`} width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)" style:--c={`var(${part.token})`}>
          <rect width="5" height="5" class="hatch-bg"></rect>
          <rect width="2" height="5" class="hatch-line"></rect>
        </pattern>
      {/each}
    </defs>
    {#each ticks as value (value)}
      <line class="gridline" class:zero={value === 0} x1={PAD_L} x2={width} y1={zero - value * scale} y2={zero - value * scale}></line>
      <text class="axis num" x={PAD_L - 6} y={zero - value * scale + 4} text-anchor="end">{f.number(Math.abs(value), value !== 0 && Math.abs(value) < 1 ? 1 : 0)}</text>
    {/each}
    {#each hours as hour, index (hour.start)}
      {@const x = PAD_L + index * step + (step - barWidth) / 2}
      <g
        class="hour"
        class:past={now !== null && hour.start + 3600 <= now}
        class:marked={marked === index}
        role="button"
        tabindex="0"
        aria-label={`${spanLabel ? spanLabel(hour) : hourLabel(hour.start)}: ${tipFor(hour).map((part) => `${nameOf(part.id)} ${f.energy(hour.values[part.id])}`).join(", ") || f.energy(0)}`}
        onpointerenter={() => (active = index)}
        onpointerleave={() => (active = null)}
        onfocus={() => (active = index)}
        onblur={() => (active = null)}
      >
        <rect class="hit" x={PAD_L + index * step} y="0" width={step} height={HEIGHT - PAD_B + 4}></rect>
        {#each stacks(hour) as rect (rect.part.id)}
          <rect class="part" class:hatched={rect.part.hatch} class:light={rect.part.light} x={x} y={rect.y} width={barWidth} height={rect.height} rx="2" style:--c={`var(${rect.part.token})`} style:fill={rect.part.hatch ? `url(#flow-hatch-${uid}-${rect.part.id})` : undefined}></rect>
        {/each}
        {#if index % every === 0}
          <text class="axis num" x={PAD_L + index * step + step / 2} y={HEIGHT - 6} text-anchor="middle">{hourLabel(hour.start)}</text>
        {/if}
      </g>
    {/each}
    <text class="axis unit" x={PAD_L - 6} y="10" text-anchor="end">{unit}</text>
  </svg>
  {#if activeHour}
    <div class="tip" role="status" style:left={`${tipLeft}px`}>
      <div class="tip-title num">{spanOf(activeHour)}</div>
      {#each tipFor(activeHour) as part (part.id)}
        <div class="tip-row"><span class="swatch" class:hatched={part.hatch} class:light={part.light} style:--c={`var(${part.token})`}></span>{nameOf(part.id)}<span class="num">{f.energy(activeHour.values[part.id])}</span></div>
      {:else}
        <div class="tip-row muted">{t("forecast.flow.none")}</div>
      {/each}
    </div>
  {/if}
  <ul class="legend" aria-label={t("forecast.legend")}>
    {#each parts as part (part.id)}
      <li data-side={part.side}><span class="swatch" class:hatched={part.hatch} class:light={part.light} style:--c={`var(${part.token})`}></span>{#if sided}<Icon name={arrowOf(part)} size="sm" />{/if}{nameOf(part.id)}</li>
    {/each}
  </ul>
</div>

<style>
  .flow-wrap { width: 100%; position: relative; display: flex; flex-direction: column; gap: var(--s2); }
  .flow { width: 100%; height: 240px; display: block; }
  .flow text { fill: var(--m-muted); font-size: 11.5px; font-family: var(--m-font); }
  .gridline { stroke: var(--m-line); }
  .gridline.zero { stroke: var(--m-line-strong); }
  .part { fill: var(--c); fill-opacity: 0.88; }
  .part.hatched { stroke: var(--c); stroke-width: 1; stroke-opacity: 0.7; }
  .part.light { fill-opacity: 0.28; stroke: var(--c); stroke-width: 1.5; }
  .hatch-bg { fill: var(--c); fill-opacity: 0.16; }
  .hatch-line { fill: var(--c); fill-opacity: 0.6; }
  .hour { outline: none; cursor: default; }
  .hour.past .part { fill-opacity: 0.45; }
  .hit { fill: transparent; }
  .hour:hover .hit, .hour:focus-visible .hit { fill: var(--m-glow); }
  .hour:focus-visible .hit { stroke: var(--m-accent); stroke-width: 1.5; }
  .hour.marked .hit { fill: var(--m-glow); stroke: var(--m-accent); stroke-width: 1; stroke-dasharray: 3 3; }
  .tip { position: absolute; top: 4px; transform: translateX(-50%); background: var(--m-surface-3); border: 1px solid var(--m-line-strong); border-radius: var(--m-radius-inner); padding: 8px 10px; font-size: 12px; pointer-events: none; min-width: 160px; z-index: 2; }
  .tip-title { font-weight: 600; margin-bottom: 4px; }
  .tip-row { display: flex; align-items: center; gap: 6px; }
  .tip-row .num { margin-left: auto; padding-left: 10px; }
  .legend { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12px; color: var(--m-muted); }
  .legend li { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 10px; height: 10px; border-radius: 3px; background: var(--c); flex: none; }
  .swatch.hatched { background: repeating-linear-gradient(135deg, var(--c) 0 2px, transparent 2px 4px); border: 1px solid var(--c); }
  .swatch.light { background: color-mix(in srgb, var(--c) 28%, transparent); border: 1.5px solid var(--c); }
  .legend li :global(svg.i) { width: 12px; height: 12px; margin-left: -2px; }
</style>

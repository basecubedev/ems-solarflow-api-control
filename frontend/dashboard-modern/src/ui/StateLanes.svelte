<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { fmt, t } from "../i18n/i18n.svelte.js";
  import { lanesCoarse, laneSpan, laneTicks, laneTime, laneTotals } from "../lib/battery.js";
  import { sampleSpacing } from "../lib/history.js";

  /**
   * On/off states over the chart's time axis, one lane each: a bar where the
   * state was on, and how long that was. A lane the device never reported in
   * the range is named as such instead of drawn off. A lane with a
   * ``source`` names it after its label: the device that reports it, or the
   * EMS that decided it. Given the ``frame`` of the chart above
   * (``TimeChart``'s ``onframe``), the bars take its window, zoomed or not,
   * its plot's left and right edges, its grid lines and its time labels, so a
   * moment sits under itself in both; the names and totals above them keep
   * the card's full width. ``cursor`` draws the moment under the chart's
   * cursor across them. Without a frame they span the loaded data.
   */
  let { time = [], lanes = [], label = "", frame = null, cursor = null } = $props();

  const f = $derived(fmt());
  const loadedStart = $derived(time.length ? time[0] : 0);
  const loadedEnd = $derived(time.length ? time[time.length - 1] + (sampleSpacing(time) || 1) : loadedStart + 1);
  const start = $derived(frame ? frame.min : loadedStart);
  const end = $derived(frame ? frame.max : loadedEnd);
  const rows = $derived(laneTotals(time, lanes));
  const coarse = $derived(lanesCoarse(time));
  const long = $derived(end - start > 36 * 3600);
  const ticks = $derived(frame ? frame.ticks : laneTicks(start, end).map((at) => ({ at, text: tickText(at) })));
  const labels = $derived(ticks.filter((tick) => tick.text));
  const cursorShare = $derived(cursor !== null && cursor !== undefined && end > start && cursor >= start && cursor <= end ? (cursor - start) / (end - start) : null);

  function share(value) {
    return `${value * 100}%`;
  }

  function at(seconds) {
    return share((seconds - start) / (end - start));
  }

  function stamp(seconds) {
    return long ? f.dateTime(seconds * 1000) : f.time(seconds * 1000);
  }

  function tickText(seconds) {
    return long ? f.date(seconds * 1000, { short: true }) : f.time(seconds * 1000);
  }

  function onText(row) {
    if (!row.segments.length) return t("lanes.never");
    const time = laneTime(row.seconds, t, f, coarse);
    return time ? t("lanes.on", { time }) : t("lanes.wasOn");
  }
</script>

<div class="lanes" class:framed={Boolean(frame)} role="list" aria-label={label} data-testid="state-lanes" style:--plot-left={`${frame?.left ?? 0}px`} style:--plot-right={`${frame?.right ?? 0}px`}>
  {#each rows as row (row.id)}
    <div class="lane" role="listitem" data-lane={row.id}>
      <div class="head">
        <span class="name">{row.label}{#if row.source}<span class="sr-only">({t(`lanes.sourceTitle.${row.source}`)})</span><span class="source" title={t(`lanes.sourceTitle.${row.source}`)} aria-hidden="true">{t(`lanes.source.${row.source}`)}</span>{/if}</span>
        <span class="total">{row.reported ? onText(row) : t("lanes.unreported")}</span>
      </div><div class="track" class:silent={!row.reported} aria-hidden="true">{#each ticks as tick, index (index)}<i class="grid" style:left={at(tick.at)}></i>{/each}{#each row.segments as segment, index (index)}{@const span = laneSpan(segment, start, end)}{#if span}<span class="on" style:left={share(span.left)} style:width={share(Math.max(0.004, span.width))} style:--c={`var(${row.token})`} title={`${stamp(segment.start)}–${stamp(segment.end)}`}></span>{/if}{/each}{#if cursorShare !== null}<i class="cursor" style:left={share(cursorShare)} data-testid="lane-cursor"></i>{/if}</div>
    </div>
  {/each}
  {#if rows.length && labels.length}
    <div class="scale" aria-hidden="true">
      {#each labels as tick, index (index)}<span style:left={at(tick.at)}>{tick.text}</span>{/each}
    </div>
  {/if}
</div>

<style>
  .lanes { display: flex; flex-direction: column; gap: 10px; }
  .track, .scale { margin: 0 var(--plot-right) 0 var(--plot-left); }
  .lane { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: var(--s3); }
  .name { color: var(--m-text); }
  .source { margin-left: 6px; color: var(--m-muted); font-size: 11px; white-space: nowrap; }
  .total { color: var(--m-muted); text-align: right; white-space: nowrap; }
  .track { position: relative; height: 14px; border-radius: var(--m-radius-pill); background: var(--m-well); overflow: hidden; }
  .track.silent { background: repeating-linear-gradient(135deg, var(--m-well), var(--m-well) 4px, transparent 4px, transparent 8px); }
  .on { position: absolute; top: 0; bottom: 0; background: var(--c); opacity: 0.85; }
  .grid, .cursor { position: absolute; top: 0; bottom: 0; width: 1px; transform: translateX(-0.5px); pointer-events: none; }
  .grid { background: var(--m-line); }
  .cursor { background: var(--m-text); opacity: 0.7; z-index: 1; }
  .scale { position: relative; height: 14px; color: var(--m-muted); font-size: 12px; }
  .scale span { position: absolute; top: 0; transform: translateX(-50%); white-space: nowrap; }
  .lanes:not(.framed) .scale span:first-child { transform: none; }
  .lanes:not(.framed) .scale span:last-child { transform: translateX(-100%); }
</style>

<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "grid-meter", data: ["live", "energy.today"], refresh: "sse", minWidth: 280, states: ["offline"] };
</script>

<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import Fact from "../../../shared/ui/Fact.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { live } from "../state/live.svelte.js";
  import { channelKwh, currentYearStats } from "../lib/energy.js";
  import { gridTargetText } from "../lib/gridTarget.js";

  const f = $derived(fmt());
  const snapshot = $derived(live.snapshot);
  const valid = $derived(snapshot?.grid_power_valid !== false);
  const today = $derived(snapshot?.energy_stats?.today);
  const year = $derived(currentYearStats(snapshot?.energy_stats, new Date(live.now)));
  const gridTarget = $derived(Number(snapshot?.controller?.grid_target_w) || 0);
</script>

<article class="card meter" data-testid="grid-meter">
  <div class="head">
    <div class="icon-tile c-grid"><Icon name="gauge" /></div>
    <h2 class="name">{t("device.meter")}</h2>
    {#if live.deviceLinks.grid}
      <a class="icon-btn" href={live.deviceLinks.grid} target="_blank" rel="noopener noreferrer" title={t("flow.opens", { address: live.deviceLinks.grid })} aria-label={t("device.meterWebPage")} data-testid="grid-meter-link"><Icon name="external-link" size="sm" /></a>
    {/if}
    {#if valid}
      <Status tone="c-ok" icon="circle-check" text={t("device.online")} />
    {:else}
      <Status tone="c-fault" icon="wifi-off" text={t("device.offline")} />
    {/if}
  </div>
  <div class="facts two">
    <Fact label={t("device.grid")} icon="utility-pole" tone="c-grid" value={valid ? f.power(snapshot?.grid_power_w, { signed: true }) : "—"} missing={!valid} />
    <Fact label={t("flow.home")} icon="house" tone="c-out" value={f.power(snapshot?.home_load_w)} />
    {#if gridTarget}<Fact label={t("device.gridTarget")} icon="crosshair" tone="c-grid" value={gridTargetText(t, f, gridTarget)} wide />{/if}
    <Fact label={t("flow.importedToday")} value={f.energy(channelKwh(today, "grid_import").kwh)} />
    <Fact label={t("flow.exportedToday")} value={f.energy(channelKwh(today, "grid_export").kwh)} />
    {#if year}
      <Fact label={t("device.importedYear", { year: year.year })} value={f.energy(channelKwh(year.stats, "grid_import").kwh)} />
      <Fact label={t("device.exportedYear", { year: year.year })} value={f.energy(channelKwh(year.stats, "grid_export").kwh)} />
    {/if}
  </div>
  {#if !valid}<p class="note"><Icon name="info" />{t("device.meterOffline")}</p>{/if}
</article>

<style>
  .meter { display: flex; flex-direction: column; gap: var(--s4); container-type: inline-size; }
  @container (max-width: 321px) { .facts.two { grid-template-columns: minmax(0, 1fr); } }
  .head { display: flex; flex-wrap: wrap; gap: var(--s3); align-items: center; }
  .name { font-weight: 640; font-size: 16px; margin: 0; flex: 1; white-space: nowrap; }
  .note { margin-top: 0; }
</style>

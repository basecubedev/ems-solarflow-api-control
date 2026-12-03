<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import StatusKpis from "../widgets/StatusKpis.svelte";
  import EnergyFlow from "../widgets/EnergyFlow.svelte";
  import Storage from "../widgets/Storage.svelte";
  import ActiveRules from "../widgets/ActiveRules.svelte";
  import TodayTiles from "../widgets/TodayTiles.svelte";
  import PowerChart from "../widgets/PowerChart.svelte";
  import ForecastTile from "../widgets/ForecastTile.svelte";
  import TimeZoneHint from "../widgets/TimeZoneHint.svelte";
  import { fetchSeries } from "../lib/historyApi.js";
  import { localDayStart } from "../lib/history.js";
  import { systemHardware } from "../state/derived.svelte.js";

  let history = $state.raw(null);
  let historyFailed = $state(false);
  let controller = null;
  const hardware = $derived(systemHardware());

  async function load() {
    controller?.abort();
    controller = new AbortController();
    const start = localDayStart(new Date(), -1);
    try {
      history = await fetchSeries({
        start,
        end: Date.now() / 1000,
        series: ["pv", "home", "battery", "grid"],
        signal: controller.signal,
      });
      historyFailed = false;
    } catch (error) {
      if (error?.name !== "AbortError") historyFailed = true;
    }
  }

  $effect(() => {
    load();
    const timer = setInterval(() => {
      if (!document.hidden) load();
    }, 60000);
    return () => {
      clearInterval(timer);
      controller?.abort();
    };
  });
</script>

<TimeZoneHint />
<StatusKpis />
<EnergyFlow span="span-8" />
<div class="stack span-4 side">
  {#if hardware.battery}<Storage />{/if}
  <ActiveRules />
</div>
<TodayTiles {history} />
<ForecastTile />
<PowerChart todayHistory={history} todayFailed={historyFailed} />

<style>
  @media (max-width: 1280px) and (min-width: 761px) {
    .side { display: grid; grid-template-columns: 1fr 1fr; }
    .side > :global(:only-child) { grid-column: 1 / -1; }
  }
</style>

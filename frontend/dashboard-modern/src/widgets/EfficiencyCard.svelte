<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { getJson, query } from "../../../shared/lib/api.js";
  import { EFFICIENCY_PATHS, EFFICIENCY_RANGES, efficiencyRows } from "../lib/forecast.js";

  /**
   * How well each device turned energy into energy over the chosen days,
   * measured by the forecast from the five-minute history: PV straight to the
   * house, PV into the battery, the battery to the house, the battery's round
   * trip and what a device draws when it rests. Shown where the forecast is
   * switched on; with ``expert`` the page also says why it is missing.
   */
  let { expert = false } = $props();

  const f = $derived(fmt());
  let enabled = $state(null);
  let range = $state("30d");
  let answer = $state.raw(null);
  let loading = $state(false);
  let controller = null;

  $effect(() => {
    getJson("/api/forecast")
      .then((status) => (enabled = Boolean(status?.enabled)))
      .catch(() => (enabled = false));
  });

  $effect(() => {
    void range;
    if (!enabled) return;
    controller?.abort();
    controller = new AbortController();
    loading = true;
    getJson(`/api/forecast/series${query({ view: "efficiency", range })}`, { signal: controller.signal })
      .then((data) => (answer = data))
      .catch((error) => {
        if (error?.name !== "AbortError") answer = { available: false };
      })
      .finally(() => (loading = false));
    return () => controller?.abort();
  });

  const rows = $derived(efficiencyRows(answer));
  const paths = $derived(EFFICIENCY_PATHS.filter((path) => rows.some((row) => row.paths[path])));
  const percent = (value) => (value === null || value === undefined ? "—" : f.percent(value, { fraction: true }));
</script>

{#if enabled}
  <Card icon="gauge" tone="c-inv" title={t("energy.efficiency.title")} subtitle={t("energy.efficiency.subtitle")} span="span-12" testid="energy-efficiency">
    <div class="head">
      <Segmented options={EFFICIENCY_RANGES.map((value) => ({ value, label: t(`forecast.range.${value}`) }))} value={range} label={t("chart.rangeLabel")} onchange={(value) => (range = value)} />
    </div>
    {#if !answer}
      <Empty icon="loader" text={t("chart.loading")} />
    {:else if !rows.length}
      <Empty icon={loading ? "loader" : "graduation-cap"} text={t(loading ? "chart.loading" : "energy.efficiency.empty")} />
    {:else}
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>{t("chart.device")}</th>
              {#each paths as path (path)}<th class="num">{t(`energy.efficiency.path.${path}`)}</th>{/each}
              <th class="num">{t("energy.efficiency.idle")}</th>
            </tr>
          </thead>
          <tbody>
            {#each rows as row (row.key)}
              <tr class:all={row.all} data-testid={`efficiency-row-${row.all ? "all" : row.key}`}>
                <td>{row.all ? t("energy.efficiency.all") : row.key}</td>
                {#each paths as path (path)}
                  {@const cell = row.paths[path]}
                  <td class="num">
                    <span class="value">{percent(cell?.value)}</span>
                    {#if cell?.loss !== null && cell?.loss !== undefined}
                      <span class="sub muted">{t("energy.efficiency.curve", { max: percent(cell.max), loss: f.number(cell.loss, 0) })}</span>
                    {/if}
                  </td>
                {/each}
                <td class="num">{row.idle === null ? "—" : f.power(row.idle)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <p class="note">{t("energy.efficiency.note")}</p>
    {/if}
  </Card>
{:else if enabled === false && expert}
  <Card icon="gauge" tone="c-inv" title={t("energy.efficiency.title")} span="span-12" testid="energy-efficiency-off">
    <Empty icon="gauge" text={t("energy.efficiency.off")} />
  </Card>
{/if}

<style>
  .head { display: flex; justify-content: flex-end; margin-bottom: var(--s3); }
  .table-wrap { overflow-x: auto; }
  .table { width: 100%; border-collapse: collapse; font-size: 13px; }
  .table th { text-align: left; font-weight: 600; color: var(--m-muted); font-size: 12px; padding: 6px 8px; border-bottom: 1px solid var(--m-line); }
  .table td { padding: 7px 8px; border-bottom: 1px solid var(--m-line); vertical-align: top; }
  .table .num { text-align: right; }
  .table tr.all td { font-weight: 600; }
  .value { display: block; }
  .sub { display: block; font-size: 11.5px; font-weight: 400; }
</style>

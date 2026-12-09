<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "frost-recorder", data: ["runtime", "auth"], refresh: "on-save", minWidth: 320, states: ["runtime-unavailable", "editing"] };
</script>

<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import RuntimeForm from "./RuntimeForm.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { auth } from "../state/auth.svelte.js";
  import { live, loadRuntime } from "../state/live.svelte.js";
  import { DIAGNOSTICS_ENDPOINT } from "../lib/runtime.js";

  /**
   * The frost recorder beside the support bundle that carries its trace: on
   * by default and kept in RAM, else on disk or at the path config.json names,
   * as the EMS's writer offers (the runtime limits' fields). A stored switch
   * the EMS cannot read shows on, as the EMS reads it.
   */
  const runtime = $derived(live.runtime || {});
  const places = $derived(runtime._limits?.fields?.sections?.diagnostics?.frost_recorder_location?.options || []);
  const fields = $derived([
    { name: "frost_recorder", type: "toggle", fallback: true, label: t("runtime.frostRecorder"), help: t("runtime.frostRecorderHelp") },
    {
      name: "frost_recorder_location",
      type: "select",
      label: t("runtime.frostRecorderLocation"),
      options: places.map((value) => ({ value, label: t(`runtime.frostRecorderLocation.${value}`) })),
      help: t("runtime.frostRecorderLocationHelp"),
    },
  ]);

  $effect(() => {
    if (auth.authenticated) loadRuntime();
  });
</script>

<Card icon="file-text" tone="c-out" title={t("diagnose.recording")} subtitle={t("diagnose.recordingSub")} span="span-12">
  {#if !live.runtime && live.runtimeUnavailable}
    <Empty text={t("runtime.unavailable")} icon="loader" />
  {:else if !live.runtime}
    <div class="skeleton"></div>
  {:else}
    <div class="grid" data-testid="frost-recorder">
      <RuntimeForm endpoint={DIAGNOSTICS_ENDPOINT} title={t("runtime.frostRecorder")} subtitle={t("runtime.frostRecorderSub")} icon="snowflake" tone="c-out" step={1} {fields} initial={runtime.diagnostics || {}} settingLabel={(key) => key} />
    </div>
  {/if}
</Card>

<style>
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--s4); align-items: start; }
  .skeleton { height: 120px; }
</style>

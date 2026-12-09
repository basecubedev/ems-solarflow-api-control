<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "frost-recorder", data: ["runtime", "auth"], refresh: "on-save", minWidth: 320, states: ["runtime-unavailable", "editing"] };
</script>

<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import WritesTo from "../../../shared/widgets/WritesTo.svelte";
  import RuntimeForm from "./RuntimeForm.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { useShell } from "../../../shared/shell/context.js";
  import { STORAGE_SETTINGS_ADDRESS } from "../../../shared/lib/storage.svelte.js";
  import { auth } from "../state/auth.svelte.js";
  import { live, loadRuntime } from "../state/live.svelte.js";
  import { DIAGNOSTICS_ENDPOINT } from "../lib/runtime.js";

  /**
   * The frost recorder beside the support bundle that carries its trace: on
   * by default. A stored switch the EMS cannot read shows on, as the EMS reads
   * it. Where it writes is a Storage setting of the Admin console; the card
   * names it and links there where this app has the settings.
   */
  const runtime = $derived(live.runtime || {});
  const shell = useShell();
  const storageHref = $derived(shell?.pageSet?.pages?.some((page) => page.id === "settings") ? `${shell.nav.href("settings")}/${STORAGE_SETTINGS_ADDRESS}` : null);
  const fields = $derived([
    { name: "frost_recorder", type: "toggle", fallback: true, label: t("runtime.frostRecorder"), help: t("runtime.frostRecorderHelp") },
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
      <div class="stack">
        <RuntimeForm endpoint={DIAGNOSTICS_ENDPOINT} title={t("runtime.frostRecorder")} subtitle={t("runtime.frostRecorderSub")} icon="snowflake" tone="c-out" step={1} {fields} initial={runtime.diagnostics || {}} settingLabel={(key) => key} />
        <WritesTo target="frost_trace_dir" href={storageHref} />
      </div>
    </div>
  {/if}
</Card>

<style>
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--s4); align-items: start; }
  .stack { display: flex; flex-direction: column; gap: var(--s2); }
  .skeleton { height: 120px; }
</style>

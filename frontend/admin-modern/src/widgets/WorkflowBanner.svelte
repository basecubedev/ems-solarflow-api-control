<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { system, ensure } from "../state/system.svelte.js";
  import { activeWorkflow, ownerKey, stateKey } from "../lib/workflow.js";
  import { quickMark } from "../lib/quickMark.js";
  import { href, router } from "../app/router.svelte.js";

  /**
   * A workflow holds the console. It is said on every page, with the page of
   * this console that continues it from the server's durable record. The page
   * that already shows the workflow needs no banner for it. A Guided Setup
   * this browser runs as the one-click setup continues on the welcome screen.
   */
  ensure("lifecycle");
  const workflow = $derived(activeWorkflow(system.lifecycle.data));
  const target = $derived(workflow?.native === "setup" && router.page && quickMark() ? "welcome" : workflow?.native);
</script>

{#if workflow && !workflow.pages.includes(router.page)}
  <div class="banner span-12" role="status" data-testid="workflow-banner">
    <span class="icon-tile sm c-warn"><Icon name="route" /></span>
    <div class="text">
      <strong>{workflow.owner === "conflict" ? t("workflow.bannerConflict") : t("workflow.banner", { owner: t(ownerKey(workflow.owner)) })}</strong>
      <span class="muted">{t(stateKey(workflow.state))}</span>
    </div>
    <div class="actions">
      {#if workflow.recoverable && workflow.native !== "system"}<a class="btn secondary small" href="#/system">{t("workflow.openRecovery")}</a>{/if}
      <a class="btn small" href={href(target)} data-testid="workflow-continue"><Icon name={workflow.native === "updates" ? "circle-arrow-up" : "arrow-right"} size="sm" />{t(workflow.label)}</a>
    </div>
  </div>
{/if}

<style>
  .banner {
    display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; padding: var(--s3) var(--s4);
    border-radius: var(--m-radius-card); border: 1px solid color-mix(in srgb, var(--m-warn) 40%, transparent);
    background: color-mix(in srgb, var(--m-warn) 7%, var(--m-surface-1));
  }
  .text { display: flex; flex-direction: column; gap: 2px; flex: 1 1 260px; min-width: 0; }
  .actions { display: flex; gap: var(--s2); flex-wrap: wrap; }
</style>

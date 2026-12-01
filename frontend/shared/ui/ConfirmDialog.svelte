<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { t } from "../i18n/i18n.svelte.js";

  /** altLabel and onalt: a second way to go on, offered beside the confirm button. */
  let { open = false, title = "", lines = [], confirmLabel = "", altLabel = "", danger = false, onconfirm, onalt = null, oncancel } = $props();
  let dialog = $state();
  const uid = $props.id();
  const titleId = `confirm-${uid}`;

  $effect(() => {
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  });
</script>

<dialog class="modal" bind:this={dialog} onclose={() => open && oncancel?.()} aria-labelledby={titleId}>
  <h2 class="card-title" id={titleId}>{title}</h2>
  {#each lines as line, index (index)}<p class="line" lang={typeof line === "object" ? line?.lang : undefined}>{typeof line === "object" ? line?.text : line}</p>{/each}
  <div class="modal-actions">
    <button class="btn secondary" type="button" onclick={() => oncancel?.()}>{t("auth.cancel")}</button>
    {#if onalt}<button class="btn secondary" type="button" onclick={() => onalt()} data-testid="confirm-alt">{altLabel}</button>{/if}
    <button class="btn" class:danger type="button" onclick={() => onconfirm?.()} data-testid="confirm">{confirmLabel || t("common.save")}</button>
  </div>
</dialog>

<style>
  .line { color: var(--m-muted); font-size: 13.5px; margin: var(--s3) 0 0; }
</style>

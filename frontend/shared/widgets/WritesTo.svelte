<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { storage, loadStorage, entryFor, placeOf } from "../lib/storage.svelte.js";

  /**
   * Where a feature writes, in one line under its settings: RAM or the SD
   * card, the path and the size, as the EMS answers it (/api/storage), and
   * where the place is chosen: ``href``, the Storage settings, where this app
   * has them, else their name in the Admin console. ``target`` is a key of
   * ems.storage.TARGETS.
   */
  let { target, href = null } = $props();

  $effect(() => {
    loadStorage();
  });

  const entry = $derived(entryFor(storage.overview, target));
  const place = $derived(placeOf(entry));
  const where = $derived.by(() => {
    if (!entry) return "";
    if (!entry.written) return t(target === "frost_trace_dir" && entry.recorder === false ? "writes.recorderOff" : "writes.notWritten");
    const parts = [place ? t(`writes.place.${place}`) : null, entry.path, entry.bytes ? fmt().bytes(entry.bytes) : null];
    return parts.filter(Boolean).join(" · ");
  });
</script>

{#if entry}
  <p class="writes-to" data-testid="writes-to" data-target={target}>
    <span class="label">{t("writes.writesTo")}</span>
    <span class="where">{where}</span>
    {#if href}<a {href}>{t("writes.change")}</a>{:else}<span class="muted">{t("writes.changeInConsole")}</span>{/if}
  </p>
{/if}

<style>
  .writes-to { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px var(--s2); margin: 0; font-size: 12.5px; color: var(--m-muted); }
  .label { font-weight: 600; color: var(--m-text); }
  .where { overflow-wrap: anywhere; }
  .muted { color: var(--m-muted-2); }
</style>

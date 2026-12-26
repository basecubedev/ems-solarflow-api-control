<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Dialog from "../../../shared/ui/Dialog.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { ADD_DEVICE_GROUPS } from "../lib/addDevice.js";

  /**
   * **Add a device**: one row per kind in three groups, each with a line on
   * what it is. ``onpick`` gets the entry's id; ``disabled`` lists ids that
   * cannot be added now.
   */
  let { open = false, onclose, onpick, disabled = [] } = $props();
</script>

<Dialog {open} title={t("devices.addDevice.title")} wide bottom {onclose}>
  <div class="groups" data-testid="add-device-dialog">
    {#each ADD_DEVICE_GROUPS as group (group.id)}
      <section class="group" aria-labelledby={`add-group-${group.id}`}>
        <h3 class="sub" id={`add-group-${group.id}`}>{t(`devices.addDevice.group.${group.id}`)}</h3>
        <ul class="entries">
          {#each group.entries as entry (entry.id)}
            <li>
              <button class="entry" type="button" onclick={() => onpick?.(entry.id)} disabled={disabled.includes(entry.id)} data-testid={`add-${entry.id}`}>
                <Icon name={entry.icon} size="sm" />
                <span class="text"><span class="name">{t(`devices.addDevice.${entry.id}`)}</span><span class="hint">{t(`devices.addDevice.${entry.id}.hint`)}</span></span>
                {#if entry.experimental}<span class="pill">{t("devices.addDevice.experimental")}</span>{/if}
              </button>
            </li>
          {/each}
        </ul>
      </section>
    {/each}
  </div>
</Dialog>

<style>
  .groups { display: flex; flex-direction: column; gap: var(--s4); }
  .group .sub { margin: 0 0 var(--s2); font-size: 12.5px; font-weight: 620; color: var(--m-muted); }
  .entries { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
  .entry { display: flex; align-items: center; gap: 10px; width: 100%; padding: 9px 12px; border-radius: var(--m-radius-inner); border: 1px solid transparent; background: var(--m-surface-3); color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .entry:hover:not(:disabled), .entry:focus-visible { border-color: var(--m-line-strong); }
  .entry:disabled { opacity: 0.55; cursor: default; }
  .entry :global(svg.i) { color: var(--m-muted); flex: none; }
  .text { display: flex; flex-direction: column; min-width: 0; flex: 1; }
  .name { font-size: 13.5px; font-weight: 600; }
  .hint { font-size: 12px; color: var(--m-muted); overflow-wrap: anywhere; }
  .pill { flex: none; height: 22px; padding: 0 8px; font-size: 11.5px; color: var(--m-warn); border-color: var(--m-warn); }
</style>

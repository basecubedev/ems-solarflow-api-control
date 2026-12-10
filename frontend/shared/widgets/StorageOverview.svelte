<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Status from "../ui/Status.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { storage, loadStorage, placeOf, STORAGE_GROUPS } from "../lib/storage.svelte.js";

  /**
   * Every file the EMS writes, as the EMS answers it (/api/storage), one card
   * each, grouped by what a reboot does to it: what it is, where it goes,
   * whether that is RAM or storage that survives a reboot, how large it is,
   * how often it is written and what a reboot loses in RAM. control renders a
   * card's setting inside it. The live files' RAM is a RAM disk mounted at
   * data/live on the host, which the hint says how to mount.
   */
  let { control = null } = $props();

  $effect(() => {
    loadStorage({ force: true });
  });

  const byKey = $derived(Object.fromEntries((storage.overview?.targets || []).map((entry) => [entry.key, entry])));
  const TONES = { ram: "c-out", disk: "c-ok" };
</script>

<div class="storage-overview" data-testid="storage-overview">
  <p class="note">{t("writes.nextStart")}</p>
  {#if storage.failed}
    <p class="note" role="status">{t("writes.unavailable")}</p>
  {:else if !storage.overview}
    <div class="skeleton" aria-busy="true"></div>
  {:else}
    {#each STORAGE_GROUPS as group (group.id)}
      {@const entries = group.targets.map((key) => byKey[key]).filter(Boolean)}
      {#if entries.length}
        <section class="group" data-group={group.id}>
          <h3 class="group-title">{t(`writes.group.${group.id}`)}</h3>
          <p class="note">{t(`writes.group.${group.id}.sub`)}</p>
          <ul class="targets">
            {#each entries as entry (entry.key)}
              {@const place = placeOf(entry)}
              <li class="target inner" data-target={entry.key}>
                <div class="head">
                  <span class="name">{t(`writes.target.${entry.key}`)}</span>
                  {#if !entry.written}
                    <Status tone="c-idle" text={t(entry.key === "frost_trace_dir" && entry.recorder === false ? "writes.recorderOff" : "writes.notWritten")} />
                  {:else if place}
                    <Status tone={TONES[place]} text={t(`writes.place.${place}`)} />
                  {/if}
                </div>
                {#if entry.path}<div class="path">{entry.path}{#if entry.written && entry.bytes}{" · "}{fmt().bytes(entry.bytes)}{/if}</div>{/if}
                <div class="facts">
                  <span>{t("writes.written")}: {t(`writes.written.${entry.key}`)}</span>
                  <span>{t("writes.loss")}: {t(`writes.loss.${entry.key}`)}</span>
                  {#if entry.key === "frost_trace_dir" && entry.kept}<span>{t("writes.kept", { path: entry.kept })}</span>{/if}
                </div>
                {#if entry.key === "live_dir" && place === "disk"}<p class="hint">{t("writes.liveHint")}</p>{/if}
                {#if control}<div class="control">{@render control(entry)}</div>{/if}
              </li>
            {/each}
          </ul>
        </section>
      {/if}
    {/each}
  {/if}
</div>

<style>
  .storage-overview { display: flex; flex-direction: column; gap: var(--s4); }
  .group { display: flex; flex-direction: column; gap: var(--s2); }
  .group-title { margin: 0; font-size: 12px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; color: var(--m-muted); }
  .targets { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s2); }
  .target { display: flex; flex-direction: column; gap: 4px; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); }
  .name { font-weight: 620; }
  .path { font-size: 12.5px; color: var(--m-text); overflow-wrap: anywhere; }
  .facts { display: flex; flex-wrap: wrap; gap: 2px var(--s3); font-size: 12px; color: var(--m-muted); }
  .hint, .note { margin: 0; font-size: 12px; color: var(--m-muted-2); }
  .control { margin-top: var(--s2); padding-top: var(--s2); border-top: 1px solid var(--m-line); }
  .skeleton { height: 96px; }
</style>

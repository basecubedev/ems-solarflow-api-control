<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { system, ensure, reload } from "../state/system.svelte.js";
  import { adminSend } from "../state/auth.svelte.js";
  import { href } from "../app/router.svelte.js";
  import { autoUpdateHref, autoUpdateView } from "../lib/autoUpdate.js";
  import { errorView } from "../lib/errors.js";

  /**
   * The automatic update's state: off with the way to its settings, on with
   * its next run, running, or paused with the way to resume it.
   * settings: shown in its own settings section, which needs no link there.
   */
  let { settings = false } = $props();

  ensure("autoUpdate");

  const f = $derived(fmt());
  const view = $derived(autoUpdateView(system.autoUpdate.data));
  const link = $derived(autoUpdateHref(href("settings")));
  let resuming = $state(false);
  let failure = $state(null);

  async function resume() {
    if (resuming) return;
    resuming = true;
    failure = null;
    try {
      await adminSend("/api/admin/maintenance/auto-update/resume", { body: { confirm: true } });
    } catch (error) {
      failure = error;
    }
    resuming = false;
    reload("autoUpdate");
  }

  const when = (value) => `${f.weekday(value)} ${f.dateTime(value)}`;
</script>

{#if view}
  <div class="auto" class:settings data-testid="auto-update" data-state={view.state}>
    <span class="icon-tile sm {view.tone}"><Icon name="calendar-clock" /></span>
    <div class="words">
      <div class="name"><strong>{t("autoUpdate.title")}</strong> <Status tone={view.tone} text={t(`autoUpdate.state.${view.state}`)} /></div>
      {#if view.state === "off"}
        <p class="muted small" data-testid="auto-update-off">{t("autoUpdate.offText")}</p>
      {:else if view.state === "running"}
        <p class="muted small">{t("autoUpdate.runningText", { tag: view.running.target })}</p>
      {:else if view.state === "paused"}
        <p class="small c-warn" data-testid="auto-update-paused">{t("autoUpdate.pausedText")}{#if view.paused.message}{" "}<span lang="en">{view.paused.message}</span>{/if}</p>
      {:else if view.nextRun}
        <p class="small" data-testid="auto-update-next">{t("autoUpdate.next", { when: when(view.nextRun), channel: t(`autoUpdate.channel.${view.channel}`) })}</p>
      {:else}
        <p class="muted small">{t("autoUpdate.noNext")}</p>
      {/if}
      {#if view.last}
        <p class="muted small last {view.last.tone}" data-testid="auto-update-last">{t(`autoUpdate.last.${view.last.outcome}`, { when: view.last.at ? f.when(view.last.at) : "—", tag: view.last.target || "" })}{#if view.last.message && view.last.outcome !== "completed"}{" "}<span lang="en">{view.last.message}</span>{/if}</p>
      {/if}
      {#if failure}{@const shown = errorView(failure, t)}<p class="form-error" lang={shown.lang}>{shown.text}</p>{/if}
    </div>
    <div class="actions">
      {#if view.state === "paused"}
        <button class="btn" type="button" onclick={resume} disabled={resuming} data-testid="auto-update-resume"><Icon name="play" size="sm" />{t("autoUpdate.resume")}</button>
      {/if}
      {#if !settings}
        <a class="btn {view.state === 'off' ? '' : 'secondary'} small" href={link} data-testid="auto-update-settings"><Icon name="settings-2" size="sm" />{view.state === "off" ? t("autoUpdate.setUp") : t("autoUpdate.change")}</a>
      {/if}
    </div>
  </div>
{:else if system.autoUpdate.error}
  <p class="muted small" data-testid="auto-update-unread">{t("autoUpdate.unavailable")}</p>
{/if}

<style>
  .auto { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; width: 100%; }
  .auto.settings { margin: 0 0 var(--s3); }
  .words { flex: 1 1 260px; min-width: 0; }
  .name { font-size: 13.5px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .words p { margin: 2px 0 0; }
  .small { font-size: 12.5px; }
  .last { color: var(--m-muted); }
  .actions { display: flex; gap: var(--s2); flex-wrap: wrap; }
</style>

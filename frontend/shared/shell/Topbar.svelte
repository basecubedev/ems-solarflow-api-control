<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../ui/Icon.svelte";
  import BrandMark from "../ui/BrandMark.svelte";
  import Help from "../widgets/Help.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { useShell } from "./context.js";
  import { build } from "../state/build.svelte.js";

  /** status: the app's own pills, between the page title and the session. */
  let { status } = $props();
  const shell = useShell();
  const { router, href } = shell.nav;
  const session = shell.session;

  let signOutFailed = $state(false);
  let helpPanel = $state();

  async function signOut() {
    signOutFailed = false;
    try {
      await session.signOut();
    } catch {
      signOutFailed = true;
    }
  }
</script>

<header class="topbar">
  <div class="topbar-title">
    <a class="topbar-mark" href={href(shell.pageSet.pages[0].id)} aria-label={t("app.name")}><BrandMark /></a>
    <div class="ellipsis">
      <h1 class="page-title">{t(`nav.${router.page}`)}</h1>
      <div class="page-sub">{t(`page.${router.page}.sub`)}</div>
    </div>
  </div>
  <div class="topbar-right">
    {#if build.newer && build.waiting}
      <button class="pill update c-out" type="button" onclick={() => globalThis.location.reload()} title={t("update.text")} data-testid="update-notice"><Icon name="refresh-cw" size="sm" />{t("update.title")}</button>
    {/if}
    {@render status?.()}
    {#if session.pill !== false}<span class="pill hide-sm" data-testid="session-state"><Icon name={session.icon} size="sm" />{session.label}</span>{/if}
    {#if session.authenticated}
      {#if signOutFailed}<span class="form-error" role="alert">{t("auth.signOutFailed")}</span>{/if}
      <button class="btn secondary small" type="button" onclick={signOut} data-testid="sign-out">{t("auth.signOut")}</button>
    {:else}
      <button class="btn small" type="button" onclick={() => session.signIn()} data-testid="sign-in">{t("auth.signIn")}</button>
    {/if}
    <button class="btn secondary small" type="button" popovertarget="help" aria-label={t("help.button")} title={t("help.title")} data-testid="help-button">
      <Icon name="life-buoy" size="sm" /><span class="hide-sm">{t("help.button")}</span>
    </button>
    <button class="icon-btn" type="button" popovertarget="appearance" aria-label={t("appearance.title")} title={t("appearance.title")} data-testid="appearance-button">
      <Icon name="settings-2" />
    </button>
  </div>
  <div class="popover help-panel" popover id="help" bind:this={helpPanel} data-testid="help-panel">
    <div class="pop-title">{t("help.title")}</div>
    <Help onleave={() => helpPanel?.hidePopover()} />
  </div>
</header>

<style>
  .update { cursor: pointer; font: inherit; font-size: 12.5px; color: var(--m-text); border-color: color-mix(in srgb, var(--c) 45%, var(--m-line)); }
  .update:hover { background: color-mix(in srgb, var(--c) 8%, var(--m-surface-1)); }
  .help-panel { width: 360px; }
  @media (max-width: 760px) {
    .help-panel { width: auto; }
  }
</style>

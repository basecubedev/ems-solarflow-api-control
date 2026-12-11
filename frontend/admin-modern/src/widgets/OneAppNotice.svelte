<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  import { writeStored } from "../../../shared/state/prefs.svelte.js";
  import { ONE_APP_SEEN_KEY, keptBefore } from "../lib/oneApp.js";

  const returning = keptBefore();
  if (!returning) writeStored(ONE_APP_SEEN_KEY, "1");
</script>

<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { DOCS_SITE } from "../../../shared/lib/about.js";
  import { readStoredText } from "../../../shared/state/prefs.svelte.js";
  import { t } from "../i18n/i18n.svelte.js";
  import { auth } from "../state/auth.svelte.js";
  import { system } from "../state/system.svelte.js";
  import { installKind } from "../lib/assistant.js";
  import { oneAppNoticeShown } from "../lib/oneApp.js";
  import { ems } from "../state/ems.svelte.js";
  import { pageShown } from "../app/pages.js";

  /**
   * Said to a browser that knew the console before the dashboard joined it,
   * until it is understood: the two are one app now, at this address, behind
   * one sign-in. A browser new to the console
   * met the one app from the start: it is marked as having seen the notice
   * as the app loads, before the sign-in or anything else can store a
   * choice, and is not told then or later. While nothing is installed nobody
   * is, signed in or not.
   */
  let seen = $state(readStoredText(ONE_APP_SEEN_KEY) === "1");
  const shown = $derived(
    oneAppNoticeShown({
      returning,
      seen,
      kind: installKind(system.overview.data),
      authenticated: auth.loaded ? auth.authenticated : null,
      emsMissing: !pageShown({ area: "ems" }, ems),
    }),
  );

  function dismiss() {
    seen = true;
    writeStored(ONE_APP_SEEN_KEY, "1");
  }
</script>

{#if shown}
  <div class="notice span-12 c-out" role="status" data-testid="one-app-notice">
    <span class="icon-tile sm c-out"><Icon name="layout-dashboard" /></span>
    <div class="text">
      <strong>{t("oneApp.title")}</strong>
      <span class="muted">{t("oneApp.text")}</span>
    </div>
    <div class="actions">
      <a class="btn secondary small" href={`${DOCS_SITE}/user/how-it-fits-together.html`} target="_blank" rel="noopener noreferrer">{t("oneApp.more")}</a>
      <button class="btn small" type="button" onclick={dismiss} data-testid="one-app-dismiss">{t("oneApp.dismiss")}</button>
    </div>
  </div>
{/if}

<style>
  .notice {
    display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; padding: var(--s3) var(--s4);
    border-radius: var(--m-radius-card); border: 1px solid color-mix(in srgb, var(--c) 40%, transparent);
    background: color-mix(in srgb, var(--c) 7%, var(--m-surface-1));
  }
  .text { display: flex; flex-direction: column; gap: 2px; flex: 1 1 260px; min-width: 0; }
  .actions { display: flex; gap: var(--s2); flex-wrap: wrap; }
</style>

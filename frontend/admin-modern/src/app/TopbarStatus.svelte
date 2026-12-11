<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { untrack } from "svelte";
  import DashboardStatus from "../../../dashboard-modern/src/app/TopbarStatus.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { auth } from "../state/auth.svelte.js";
  import { ems } from "../state/ems.svelte.js";
  import { system, ensure } from "../state/system.svelte.js";
  import { healthVerdict, topbarVerdict } from "../lib/health.js";
  import { systemStatus } from "../../../dashboard-modern/src/state/derived.svelte.js";
  import { href } from "./router.svelte.js";

  /**
   * The EMS's live state while it answers, as the dashboard shows it, and,
   * signed in, the verdict: the installation's, which leads to the status
   * page, or a worse live fault of the EMS, named as the Overview names it
   * and leading there.
   */
  $effect(() => {
    if (auth.authenticated) untrack(() => ensure("overview"));
  });
  const TONES = { ok: "ok", info: "acc", warning: "warn", error: "fault", none: "idle", unreadable: "fault", loading: "idle" };
  const verdict = $derived(healthVerdict(system.overview.data, Boolean(system.overview.error)));
  const shown = $derived(topbarVerdict(verdict, ems.state === "running" ? systemStatus() : null));
</script>

{#if ems.state === "running"}<DashboardStatus />{/if}
{#if auth.authenticated}
  <a class="pill" href={href(shown.page)} data-testid="health-state" data-source={shown.source}><span class="dot {TONES[shown.level]}"></span><strong>{t(shown.key, shown.vars)}</strong></a>
{/if}

<style>
  a.pill { text-decoration: none; }
  a.pill:hover { border-color: var(--m-line-strong); }
</style>

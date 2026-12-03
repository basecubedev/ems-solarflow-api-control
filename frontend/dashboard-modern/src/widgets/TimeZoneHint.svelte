<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "time-zone-hint", data: ["ui-config"], refresh: "on-load", minWidth: 320, states: ["known", "unknown", "next-start"] };
</script>

<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { useShell } from "../../../shared/shell/context.js";
  import { live } from "../state/live.svelte.js";
  import { browserZone, zoneHint } from "../lib/timeZone.js";

  const shell = useShell();
  const settingsHref = shell?.pageSet?.pages?.some((page) => page.id === "settings") ? `${shell.nav.href("settings")}/expert/system` : null;
  const hint = $derived(zoneHint(live.timeZone, browserZone()));
</script>

{#if hint}
  <div class="callout span-12" class:c-warn={hint.kind === "unknown"} role="status" data-testid="time-zone-hint">
    <Icon name="clock-alert" />
    <span>{hint.kind === "unknown" ? t("timeZone.unknown", { browser: hint.browser }) : t("timeZone.nextStart", { zone: hint.zone })}</span>
    {#if hint.kind === "unknown" && settingsHref}<a class="btn small" href={settingsHref} data-testid="time-zone-settings">{t("timeZone.open")}</a>{/if}
  </div>
{/if}

<style>
  .callout { align-items: center; }
  .callout span { flex: 1; }
</style>

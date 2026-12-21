<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "active-rules", data: ["live.rules", "live.ac_switches"], refresh: "sse", minWidth: 260, states: ["none-active"] };
</script>

<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { live } from "../state/live.svelte.js";
  import { acSwitchStates, ruleLink, ruleStates } from "../lib/status.js";
  import { href } from "../app/router.svelte.js";
  import { useShell } from "../../../shared/shell/context.js";

  const rules = $derived(ruleStates(live.snapshot));
  const active = $derived(rules.filter((rule) => rule.active));
  const inactive = $derived(rules.filter((rule) => !rule.active));
  const switches = $derived(acSwitchStates(live.snapshot));
  const shell = useShell();
  const settingsHref = shell?.pageSet?.pages?.some((page) => page.id === "settings") ? shell.nav.href("settings") : null;
  const linkOf = (rule) => ruleLink(rule, href, settingsHref);
</script>

{#snippet ruleRow(rule, on)}
  {@const link = linkOf(rule)}
  {#if link}
    <a class="rule linked" class:off={!on} href={link.href} title={t("acSwitch.link", { page: t(link.page) })} data-rule-key={rule.key}>
      {@render ruleBody(rule, on)}
    </a>
  {:else}
    <span class="rule" class:off={!on} data-rule-key={rule.key}>{@render ruleBody(rule, on)}</span>
  {/if}
{/snippet}

{#snippet ruleBody(rule, on)}
  <span class="dot {on ? 'ok' : 'idle'}"></span><Icon name={rule.icon} size="sm" />
  <span class="rule-text"><span class="rule-name">{t(rule.label)}</span>{#if on && rule.reason && rule.reason !== "active"}<span class="rule-reason">{rule.reasonKey ? t(rule.reasonKey) : rule.reason}</span>{:else if !on && rule.reason && rule.reason !== "inactive"}<span class="rule-reason">{t("rules.inactiveReason", { reason: rule.reasonKey ? t(rule.reasonKey) : rule.reason })}</span>{/if}</span>
{/snippet}

<Card icon="list-checks" tone="c-out" title={t("rules.title")} subtitle={t("rules.sub")} guide="dashboard.rules">
  {#if switches.length}
    <ul class="rules switches" data-testid="ac-switches">
      {#each switches as item (item.key)}
        <li>
          <a class="rule ac-switch" class:off={item.value === "off"} href={href("control")} title={t("acSwitch.link", { page: t("nav.control") })} data-switch={item.key} data-state={item.value}>
            <span class="dot {item.value === 'off' ? 'idle' : 'ok'}"></span><Icon name={item.icon} size="sm" />
            <span class="rule-text"><span class="rule-name">{t(item.label)}</span><span class="rule-reason" data-testid="switch-state">{t(`acSwitch.${item.value}`, { devices: item.devices.join(", ") })}</span></span>
          </a>
        </li>
      {/each}
    </ul>
  {/if}
  <ul class="rules" data-testid="active-rules">
    {#each active as rule (rule.key)}
      <li>{@render ruleRow(rule, true)}</li>
    {:else}
      <li class="rule off">{t("rules.none")}</li>
    {/each}
  </ul>
  {#if inactive.length}
    <details class="more">
      <summary><Icon name="chevron-right" />{t("rules.inactive", { n: inactive.length })}</summary>
      <ul class="rules body">
        {#each inactive as rule (rule.key)}
          <li>{@render ruleRow(rule, false)}</li>
        {/each}
      </ul>
    </details>
  {/if}
</Card>

<style>
  .rules { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
  .rule { display: flex; gap: 10px; align-items: center; padding: 8px 10px; border-radius: var(--m-radius-inner); background: var(--m-surface-2); font-size: 13px; min-width: 0; }
  .rule :global(svg.i) { color: var(--m-muted); }
  .rule .dot { width: 7px; height: 7px; box-shadow: none; flex: none; }
  .rule-text { display: flex; flex-direction: column; min-width: 0; }
  .rule-reason { font-size: 11.5px; color: var(--m-muted); overflow-wrap: anywhere; }
  .rule.off .rule-reason { color: var(--m-muted-2); }
  .rule.off { background: transparent; border: 1px dashed var(--m-line); color: var(--m-muted); }
  .switches { margin-bottom: 10px; }
  .ac-switch, .linked { color: inherit; text-decoration: none; }
  .ac-switch:hover, .ac-switch:focus-visible, .linked:hover, .linked:focus-visible { background: var(--m-surface-3); }
  .rule.off.linked:hover, .rule.off.linked:focus-visible { background: var(--m-surface-2); }
</style>

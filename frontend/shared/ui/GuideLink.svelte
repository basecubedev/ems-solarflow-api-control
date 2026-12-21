<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "./Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { guideUrl } from "../lib/guides.js";

  /**
   * The way to the user guide's explanation of a topic of lib/guides.js, in a
   * new tab: a book in a card's head, or with words, ``text``, at the top of a
   * section. name is what the guide explains, for the link's label.
   */
  let { topic, name = "", text = false } = $props();
  const href = $derived(guideUrl(topic));
  const label = $derived(name ? t("guide.open", { name }) : t("guide.title"));
</script>

{#if href}
  {#if text}
    <a class="guide-text" {href} target="_blank" rel="noopener" data-testid="guide-{topic}">
      <Icon name="book-open" size="sm" /><span>{t("guide.read")}</span><Icon name="arrow-up-right" size="sm" />
    </a>
  {:else}
    <a class="icon-btn guide-icon" {href} target="_blank" rel="noopener" aria-label={label} title={t("guide.title")} data-testid="guide-{topic}">
      <Icon name="book-open" size="sm" />
    </a>
  {/if}
{/if}

<style>
  .guide-icon { width: 28px; height: 28px; border-radius: var(--m-radius-inner); }
  .guide-text { align-self: flex-start; display: inline-flex; align-items: center; gap: var(--s2); font-size: 12.5px; color: var(--m-muted); text-decoration: none; }
  .guide-text:hover { color: var(--m-text); text-decoration: underline; }
</style>

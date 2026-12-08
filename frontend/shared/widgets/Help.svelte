<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../ui/Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { useShell } from "../shell/context.js";
  import chatQr from "../brand/community-chat-qr.svg";
  import { COMMUNITY_CHAT, COMMUNITY_CHAT_ELEMENT, DISCUSSIONS, DOCS_SITE, NEW_ISSUE } from "../lib/about.js";

  /**
   * Where a user who needs help turns: the community chat first, with its code
   * for a phone beside a wide screen, then the Discussions, a new issue, the
   * documentation and the app's own page that writes a support bundle, which
   * the shell's ``help.support`` names and ``support`` false leaves out.
   * ``quiet`` draws the code smaller and the chat link as a secondary button,
   * for a page whose own action stays its one primary button. ``onleave`` runs
   * when that page is opened, so a popover can close.
   */
  let { support = true, quiet = false, onleave = undefined } = $props();
  const shell = useShell();

  const bundle = $derived(supportWay());
  const ways = $derived([
    { id: "question", icon: "message-circle-question-mark", tone: "c-inv", label: t("help.question"), hint: t("about.discussions"), href: DISCUSSIONS },
    { id: "problem", icon: "bug", tone: "c-warn", label: t("help.problem"), hint: t("help.problem.hint"), href: NEW_ISSUE },
    { id: "docs", icon: "book-open", tone: "c-grid", label: t("help.docs"), hint: t("help.docs.hint"), href: DOCS_SITE },
    ...(bundle ? [bundle] : []),
  ]);

  /** The app's support page as a way, when the shell names one its menu has. */
  function supportWay() {
    const page = shell?.help?.support;
    if (!support || !page?.page || !shell.pageSet.pages.some((entry) => entry.id === page.page)) return null;
    return { id: "support", icon: "download", tone: "c-out", label: t(page.label || "help.support"), hint: t(page.hint || "help.support.hint"), href: shell.nav.href(page.page), internal: true };
  }
</script>

<div class="help" data-testid="help">
  <div class="chat">
    <img class="qr" class:small={quiet} src={chatQr} width={quiet ? 80 : 96} height={quiet ? 80 : 96} alt={t("about.chat.qr")} data-testid="help-chat-qr" />
    <div class="chat-text">
      <strong>{t("about.chat.title")}</strong>
      <span class="muted hint">{t("help.chat.text")}</span>
      <div class="row-wrap">
        <a class={quiet ? "btn secondary small" : "btn small"} href={COMMUNITY_CHAT} target="_blank" rel="noopener" data-testid="help-chat-link">
          <Icon name="messages-square" size="sm" /><span>{t("about.chat.open")}</span>
        </a>
        <a class="btn secondary small" href={COMMUNITY_CHAT_ELEMENT} target="_blank" rel="noopener" data-testid="help-chat-element">
          <span>{t("about.chat.element")}</span>
        </a>
      </div>
    </div>
  </div>
  <ul class="ways">
    {#each ways as way (way.id)}
      <li>
        <a href={way.href} target={way.internal ? undefined : "_blank"} rel={way.internal ? undefined : "noopener"} onclick={way.internal ? () => onleave?.() : undefined} data-testid="help-{way.id}">
          <span class="icon-tile sm {way.tone}" aria-hidden="true"><Icon name={way.icon} /></span>
          <span class="way-text"><span>{way.label}</span><span class="muted hint">{way.hint}</span></span>
          <Icon name={way.internal ? "chevron-right" : "arrow-up-right"} size="sm" />
        </a>
      </li>
    {/each}
  </ul>
</div>

<style>
  .help { display: flex; flex-direction: column; gap: var(--s3); }
  .chat { display: flex; align-items: center; gap: var(--s3); }
  .qr { flex: none; width: 96px; height: 96px; border-radius: var(--m-radius-control); }
  .qr.small { width: 80px; height: 80px; }
  .chat-text { display: flex; flex-direction: column; gap: var(--s2); min-width: 0; font-size: 13.5px; }
  .hint { font-size: 12px; }
  .ways { list-style: none; margin: 0; padding: var(--s2) 0 0; border-top: 1px solid var(--m-line); display: flex; flex-direction: column; gap: 2px; }
  .ways a { display: flex; align-items: center; gap: var(--s3); padding: 7px 8px; border-radius: var(--m-radius-inner); color: var(--m-text); text-decoration: none; }
  .ways a:hover { background: var(--m-surface-3); }
  .way-text { display: flex; flex-direction: column; gap: 1px; flex: 1; min-width: 0; font-size: 13.5px; }
  .ways a > :global(svg.i) { flex: none; color: var(--m-muted); }
  @media (max-width: 760px) {
    .qr { display: none; }
  }
</style>

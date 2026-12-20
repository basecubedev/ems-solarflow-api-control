<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../ui/Icon.svelte";
  import Help from "./Help.svelte";
  import { t } from "../i18n/i18n.svelte.js";

  /**
   * The foot of a sign-in card: the ways to help, quiet beneath the card's
   * own action and without the support page, which needs the sign-in. It is
   * cut into the card to its edges, so it is placed last in a card padded
   * ``var(--s6) var(--s5)``.
   */
</script>

<section class="help-band" aria-labelledby="sign-in-help-title" data-testid="sign-in-help">
  <h2 class="help-title" id="sign-in-help-title"><span class="icon-tile sm c-out" aria-hidden="true"><Icon name="life-buoy" /></span>{t("help.signInTitle")}</h2>
  <Help support={false} pageHelp={false} quiet />
</section>

<style>
  .help-band {
    margin: var(--s5) calc(-1 * var(--s5)) calc(-1 * var(--s6)); padding: var(--s6) var(--s5) var(--s5); border-top: 1px solid var(--m-line);
    border-radius: 0 0 calc(var(--m-radius-card) - 1px) calc(var(--m-radius-card) - 1px); background: var(--m-well);
    display: flex; flex-direction: column; gap: var(--s4);
  }
  .help-title { display: flex; align-items: center; gap: var(--s3); margin: 0; font-size: 15px; font-weight: 650; }
</style>

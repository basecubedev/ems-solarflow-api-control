<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { decimalsOf, problemText } from "../lib/valueRules.js";

  /**
   * What is wrong with a field's value, under the field, as the shared value
   * check (lib/valueRules.js) found it: problem is its { code, params }, or
   * null for nothing to say. id lets the input name it with
   * aria-describedby. A bound is written as the reader's number. It is a
   * block-level span, so it may stand inside a label.
   */
  let { problem = null, id = undefined } = $props();

  const text = $derived(problemText(problem, t, (number) => fmt().number(number, decimalsOf(number))));
</script>

{#if text}<span class="form-error problem" {id} role="alert" data-testid="value-problem">{text}</span>{/if}

<style>
  .problem { display: block; }
</style>

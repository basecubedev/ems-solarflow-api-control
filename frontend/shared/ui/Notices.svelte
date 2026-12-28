<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "./Icon.svelte";
  import { t } from "../i18n/i18n.svelte.js";
  import { prefs } from "../state/prefs.svelte.js";
  import { notices, dismissNotice, forgetNotice, holdNotices, releaseNotices } from "../state/notices.svelte.js";
  import { liftOver } from "../lib/notices.js";

  /**
   * The notices of state/notices.svelte.js, in a frosted card at the bottom
   * right, above the phone's bar. Each fades and rises in, and a thin line
   * runs down its time; pointing at the notices or focusing one holds every
   * countdown, and a notice taken away under the focus lets them go again. They
   * rise above a bar of actions held to the bottom of the screen
   * (`data-sticky-actions`). A failure is announced at once, the rest politely. Motion is
   * element.animate() on opacity and transform, and stays off under the
   * reader's, the server's and the system's choice.
   */

  const ICONS = { ok: "circle-check", info: "info", warn: "triangle-alert", fault: "triangle-alert" };
  const TONES = { ok: "c-ok", info: "c-acc", warn: "c-warn", fault: "c-fault" };
  const MOVE = { duration: 240, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" };
  const LEAVE = { duration: 200, easing: "cubic-bezier(0.4, 0, 1, 1)", fill: "forwards" };

  const runs = new Map();
  let region = $state();
  let pointerInside = false;

  function measure() {
    const boxes = [...document.querySelectorAll("[data-sticky-actions]")].map((bar) => bar.getBoundingClientRect());
    region?.style.setProperty("--toast-lift", `${liftOver(boxes, globalThis.innerHeight || 0)}px`);
  }

  $effect(() => {
    const shown = notices.shown;
    if (!region) return;
    if (!shown.length) {
      pointerInside = false;
      return;
    }
    measure();
    if (notices.held && !pointerInside && !region.contains(document.activeElement)) releaseNotices();
  });

  $effect(() => {
    if (!notices.shown.length) return;
    const options = { passive: true };
    globalThis.addEventListener("scroll", measure, options);
    globalThis.addEventListener("resize", measure, options);
    return () => {
      globalThis.removeEventListener("scroll", measure, options);
      globalThis.removeEventListener("resize", measure, options);
    };
  });

  $effect(() => {
    const held = notices.held;
    for (const run of runs.values()) {
      if (held) run.pause();
      else run.play();
    }
  });

  function arrive(node) {
    if (!prefs.animate || typeof node.animate !== "function") return;
    node.animate([{ opacity: 0, transform: "translateY(14px) scale(0.97)" }, { opacity: 1, transform: "none" }], MOVE);
  }

  function leaving(item) {
    return (node) => {
      if (!item.leaving) return;
      if (!prefs.animate || typeof node.animate !== "function") {
        forgetNotice(item.id);
        return;
      }
      const run = node.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(24px)" }], LEAVE);
      run.finished.then(() => forgetNotice(item.id), () => null);
    };
  }

  function timeLine(item) {
    return (node) => {
      if (!prefs.animate || typeof node.animate !== "function") return;
      const run = node.animate([{ transform: "scaleX(1)" }, { transform: "scaleX(0)" }], { duration: item.ms, fill: "forwards" });
      if (notices.held) run.pause();
      runs.set(item.id, run);
      return () => {
        runs.delete(item.id);
        run.cancel();
      };
    };
  }

  function hold(event) {
    if (event.type === "pointerenter") pointerInside = true;
    holdNotices();
  }

  function letGo(event) {
    if (event.type === "pointerleave") pointerInside = false;
    if (event.type === "focusout" && (pointerInside || event.currentTarget.contains(event.relatedTarget))) return;
    if (event.type === "pointerleave" && event.currentTarget.contains(document.activeElement)) return;
    releaseNotices();
  }
</script>

<section
  bind:this={region}
  class="toasts"
  aria-label={t("notices.region")}
  aria-live="polite"
  data-testid="notices"
  onpointerenter={hold}
  onpointerleave={letGo}
  onfocusin={hold}
  onfocusout={letGo}
>
  {#each notices.shown as item (item.id)}
    <div
      class="toast {TONES[item.tone]}"
      class:leaving={item.leaving}
      role={item.tone === "fault" ? "alert" : undefined}
      data-testid="notice"
      data-tone={item.tone}
      data-important={item.important ? "true" : "false"}
      {@attach arrive}
      {@attach leaving(item)}
    >
      <span class="toast-mark"><Icon name={ICONS[item.tone]} /></span>
      <div class="toast-text">
        <strong>{item.title}</strong>
        {#if item.detail}<span>{item.detail}</span>{/if}
      </div>
      <button type="button" class="toast-close" aria-label={t("notices.close")} onclick={() => dismissNotice(item.id)}><Icon name="x" /></button>
      <span class="toast-time" aria-hidden="true" {@attach timeLine(item)}></span>
    </div>
  {/each}
</section>

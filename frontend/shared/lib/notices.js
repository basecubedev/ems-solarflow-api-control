// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Short notices that confirm what the reader just did: which of them are
 * shown under the reader's choice, how long each stays, and the countdown a
 * pointer or the focus on the notices holds. Nothing here touches the page;
 * state/notices.svelte.js keeps the shown ones and ui/Notices.svelte draws
 * them.
 *
 * A confirmation ("ok", "info") stays the short time. An important notice,
 * and every warning or failure, stays the long time. "important" hides the
 * confirmations, "off" hides everything. No notice waits for a click.
 */

export const NOTICE_LEVELS = Object.freeze(["all", "important", "off"]);
export const SHORT_SECONDS = Object.freeze(["2", "3", "5", "8"]);
export const LONG_SECONDS = Object.freeze(["5", "8", "15", "30"]);
export const NOTICE_TONES = Object.freeze(["ok", "info", "warn", "fault"]);
export const MOST_SHOWN = 3;

const FALLBACK_SHORT = 3;
const FALLBACK_LONG = 8;

function seconds(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : fallback;
}

/**
 * The notice to show for `input` ({tone, title, detail, important}) under the
 * reader's `choices` ({level, short, long}), or null when it is not shown.
 */
export function noticeOf(input, choices) {
  const title = String(input?.title ?? "").trim();
  if (!title) return null;
  const tone = NOTICE_TONES.includes(input.tone) ? input.tone : "ok";
  const important = Boolean(input.important) || tone === "warn" || tone === "fault";
  if (choices.level === "off") return null;
  if (choices.level === "important" && !important) return null;
  const detail = input.detail ? String(input.detail).trim() : "";
  const shown = important ? seconds(choices.long, FALLBACK_LONG) : seconds(choices.short, FALLBACK_SHORT);
  return { key: `${tone}\n${title}\n${detail}`, tone, title, detail, important, ms: shown * 1000 };
}

const VIEW_TONES = Object.freeze({ ok: "ok", info: "info", partial: "warn", unknown: "warn", warn: "warn", fault: "fault" });

/** The notice tone for a result's tone as a page shows it (ok, partial, unknown, fault). */
export function noticeTone(tone) {
  return VIEW_TONES[tone] || "info";
}

/**
 * The shown notices once `notice` joins `list`: a repeat of a shown one takes
 * its place at the end, and only the newest `most` stay.
 */
export function shownWith(list, notice, most = MOST_SHOWN) {
  return [...list.filter((item) => item.key !== notice.key), notice].slice(-most);
}

/**
 * How far the notices rise to clear a bar of actions held to the bottom of
 * the screen (`data-sticky-actions`): from the screen's bottom edge to the top
 * of the highest such bar that starts in the lower half of the screen, or 0.
 */
export function liftOver(boxes, height) {
  let lift = 0;
  for (const box of boxes) {
    if (!box || !(box.height > 0) || box.top >= height || box.top < height / 2) continue;
    lift = Math.max(lift, height - box.top);
  }
  return Math.round(lift);
}

/** A notice's time, held while the reader points at or focuses the notices. */
export class Countdown {
  constructor(ms, onEnd, clock = globalThis) {
    this.left = ms;
    this.onEnd = onEnd;
    this.clock = clock;
    this.handle = null;
    this.since = 0;
    this.started = false;
    this.held = false;
    this.stopped = false;
  }

  now() {
    return typeof this.clock.now === "number" ? this.clock.now : Date.now();
  }

  run() {
    if (this.handle !== null || this.stopped || this.held || !this.started) return;
    this.since = this.now();
    this.handle = this.clock.setTimeout(() => {
      this.handle = null;
      this.stopped = true;
      this.onEnd();
    }, this.left);
  }

  pause() {
    if (this.handle === null) return;
    this.clock.clearTimeout(this.handle);
    this.handle = null;
    this.left = Math.max(0, this.left - (this.now() - this.since));
  }

  start() {
    this.started = true;
    this.run();
  }

  hold() {
    this.held = true;
    this.pause();
  }

  release() {
    if (!this.held) return;
    this.held = false;
    this.run();
  }

  stop() {
    this.pause();
    this.stopped = true;
  }
}

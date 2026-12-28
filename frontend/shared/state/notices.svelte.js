// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { prefs } from "./prefs.svelte.js";
import { Countdown, noticeOf, shownWith } from "../lib/notices.js";

export { noticeTone } from "../lib/notices.js";

/**
 * The notices on screen, in every Modern front end: notify() adds one under
 * the reader's choices in the appearance menu, its countdown takes it away,
 * and a pointer or the focus on the notices holds every countdown. A notice
 * leaving is marked `leaving` so ui/Notices.svelte can fade it out before
 * forgetNotice() drops it; without motion it is dropped at once.
 */

const LEAVE_MS = 400;

class Notices {
  shown = $state.raw([]);
  held = $state(false);
}

export const notices = new Notices();

const countdowns = new Map();
let serial = 0;

/** Show a notice ({tone, title, detail, important}); its id, or null when the reader's choice hides it. */
export function notify(input) {
  const notice = noticeOf(input, { level: prefs.notices, short: prefs.noticeShort, long: prefs.noticeLong });
  if (!notice) return null;
  serial += 1;
  const shown = { ...notice, id: serial, leaving: false };
  const kept = shownWith(notices.shown, shown);
  const keptIds = new Set(kept.map((item) => item.id));
  for (const item of notices.shown) if (!keptIds.has(item.id)) stopCountdown(item.id);
  notices.shown = kept;
  const countdown = new Countdown(shown.ms, () => dismissNotice(shown.id));
  countdowns.set(shown.id, countdown);
  if (notices.held) countdown.hold();
  countdown.start();
  return shown.id;
}

/** A confirmation of what the reader just did, shown the short time. */
export function notifyDone(title, detail = "") {
  return notify({ tone: "ok", title, detail });
}

/** A notice worth reading, shown the long time. */
export function notifyImportant(title, detail = "", tone = "ok") {
  return notify({ tone, title, detail, important: true });
}

/** A failure the reader should see, shown the long time. */
export function notifyFailed(title, detail = "") {
  return notify({ tone: "fault", title, detail });
}

function stopCountdown(id) {
  countdowns.get(id)?.stop();
  countdowns.delete(id);
}

/** Take a notice away: it fades out with motion on, else it goes at once. */
export function dismissNotice(id) {
  stopCountdown(id);
  if (!notices.shown.some((item) => item.id === id && !item.leaving)) return;
  if (!prefs.animate) {
    forgetNotice(id);
    return;
  }
  notices.shown = notices.shown.map((item) => (item.id === id ? { ...item, leaving: true } : item));
  setTimeout(() => forgetNotice(id), LEAVE_MS);
}

export function forgetNotice(id) {
  stopCountdown(id);
  if (notices.shown.some((item) => item.id === id)) notices.shown = notices.shown.filter((item) => item.id !== id);
  if (!notices.shown.length) releaseNotices();
}

export function holdNotices() {
  if (notices.held) return;
  notices.held = true;
  for (const countdown of countdowns.values()) countdown.hold();
}

export function releaseNotices() {
  if (!notices.held) return;
  notices.held = false;
  for (const countdown of countdowns.values()) countdown.release();
}

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The notice that the dashboard and the console are one app is news only to a
 * reader who knew the console before: a browser that kept something of this
 * app at this address, on an installation that is there. A browser new to the
 * console met the one app from the start, and while nothing is installed there
 * is nothing an update changed. Pure, so the node tests can walk it.
 */
export const ONE_APP_SEEN_KEY = "ems-admin.oneAppSeen";

const OWN_PREFIX = "ems-";

/**
 * Whether this browser kept anything of the app at this address, read before
 * the page writes anything of its own. A storage that cannot be read kept
 * nothing.
 */
export function keptBefore(storage = () => globalThis.localStorage) {
  try {
    const kept = storage();
    for (let index = 0; index < kept.length; index += 1) {
      if (String(kept.key(index) ?? "").startsWith(OWN_PREFIX)) return true;
    }
  } catch {
    return false;
  }
  return false;
}

/**
 * Whether the notice shows: to a returning browser that has not understood it
 * yet, unless nothing is installed. ``emsMissing`` says the EMS has no settings
 * yet, as its check answers signed out too, while the menu has no dashboard
 * pages the notice could point to. ``authenticated`` is null until the
 * sign-in's state is known, and the notice waits for it. ``kind`` is
 * ``installKind``'s answer; while it is "unknown" a signed-in reader waits for
 * the overview, a signed-out one, who does not read it, does not.
 */
export function oneAppNoticeShown({ returning, seen, kind, authenticated, emsMissing = false }) {
  if (seen || !returning || kind === "none" || emsMissing || authenticated === null) return false;
  return kind !== "unknown" || !authenticated;
}

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The build file the image wrote beside the bundle, read once per page load
 * and shared by the menu's version line and the About page, and read again
 * now and then to notice an update installed while the page stays open.
 */
import { BUILD_FILE, buildFacts, buildKey } from "../lib/about.js";
import { editOpen } from "../lib/editing.js";

export const CHECK_MS = 10_000;
export const WAIT_MS = 1_000;

class Build {
  facts = $state.raw(buildFacts(null));
  newer = $state(false);
  waiting = $state(false);
}

export const build = new Build();

let reading = null;
let loaded = "";
let appHolding = () => false;
const holds = new Set();

function readBuildFile() {
  return fetch(BUILD_FILE, { credentials: "same-origin", cache: "no-store" }).then((response) =>
    response.ok ? response.json() : Promise.reject(new Error(String(response.status))),
  );
}

/**
 * Reads the build file the first time it is asked for; a missing or unreadable
 * one names no build, and the next page that asks reads it again. The build it
 * names is the one this page runs.
 */
export function loadBuild() {
  reading ??= readBuildFile().then(
    (value) => {
      build.facts = buildFacts(value);
      loaded ||= buildKey(value);
    },
    () => {
      reading = null;
    },
  );
  return reading;
}

/**
 * Reads the build file again: a build other than the one this page runs makes
 * the page out of date. Until a read has named the page's own build, it tries
 * that read again instead.
 */
export async function checkBuild() {
  if (build.newer) return true;
  if (!loaded) {
    await loadBuild();
    return false;
  }
  try {
    const key = buildKey(await readBuildFile());
    if (key && key !== loaded) build.newer = true;
  } catch {
    return build.newer;
  }
  return build.newer;
}

/**
 * Keeps an out-of-date page from loading again by itself while ``isHeld()``
 * says it holds what a reload would lose, a draft only this page remembers.
 * Returns the function that lets go, which a page calls as it closes.
 */
export function holdReload(isHeld) {
  holds.add(isHeld);
  return () => {
    holds.delete(isHeld);
  };
}

function held() {
  if (editOpen()) return true;
  for (const isHeld of holds) if (isHeld()) return true;
  return appHolding();
}

function settle() {
  if (!build.newer) return;
  if (held()) {
    build.waiting = true;
    return;
  }
  globalThis.location.reload();
}

/**
 * Loads the page again once an update made it out of date. A page left open
 * across an update runs the code it was loaded with, while each page it opens
 * after comes from the new build, and the two need not fit together. It
 * reloads at once while nothing is being edited; while a dialog or a field is
 * open (``editOpen``), a page holds a draft (``holdReload``), or ``holding``
 * names work a reload would lose, it waits, the top bar says so
 * (``build.waiting``) and reloads on a click, and it reloads by itself once
 * that is over. The build file is read every ten seconds, and again whenever
 * the page comes back into view or gets the focus.
 */
export function watchBuild(holding = () => false) {
  appHolding = holding;
  loadBuild();
  const check = () => {
    checkBuild().then(settle);
  };
  const timers = [setInterval(check, CHECK_MS), setInterval(settle, WAIT_MS)];
  const onVisible = () => {
    if (!globalThis.document?.hidden) check();
  };
  globalThis.document?.addEventListener("visibilitychange", onVisible);
  globalThis.addEventListener?.("focus", check);
  return () => {
    timers.forEach(clearInterval);
    globalThis.document?.removeEventListener("visibilitychange", onVisible);
    globalThis.removeEventListener?.("focus", check);
  };
}

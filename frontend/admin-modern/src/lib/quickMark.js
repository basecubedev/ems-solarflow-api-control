// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

/** Where this browser keeps that a one-click setup runs, so it goes on after a reload or an Admin update. */
export const QUICK_KEY = "ems-admin-quick-setup";

/** A stored mark read back: the phase it was in, or null for none or one this console does not know. */
export function storedQuick(value) {
  try {
    const parsed = typeof value === "string" ? JSON.parse(value) : value;
    return parsed && ["finding", "review", "saving"].includes(parsed.phase) ? { phase: parsed.phase } : null;
  } catch {
    return null;
  }
}

/** Whether a mark names a run that was at work, finding or saving, rather than one showing its list. */
export const markWorking = (mark) => Boolean(mark && mark.phase !== "review");

/** This browser's mark, or null. */
export function quickMark(storage = globalThis.localStorage) {
  try {
    return storedQuick(storage?.getItem(QUICK_KEY) ?? null);
  } catch {
    return null;
  }
}

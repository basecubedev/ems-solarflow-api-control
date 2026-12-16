// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The automatic update as the Admin reports it (GET
 * /api/admin/maintenance/auto-update, admin/auto_update.py): switched off,
 * on with its next run, running, or paused after a run that failed.
 */

export const AUTO_UPDATE_SECTION = "auto_update";

export const AUTO_UPDATE_TONES = Object.freeze({ off: "c-idle", on: "c-ok", running: "c-acc", paused: "c-warn" });

const LAST_TONES = Object.freeze({ completed: "c-ok", up_to_date: "c-ok", skipped: "c-warn", failed: "c-fault" });

const record = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : null);

/** The report, read: ``null`` while there is none or the server could not give one. */
export function autoUpdateView(data) {
  if (!record(data) || data.ok === false) return null;
  const settings = record(data.settings) || {};
  const paused = record(data.paused);
  const running = record(data.running);
  const enabled = settings.enabled === true;
  const state = running ? "running" : !enabled ? "off" : paused ? "paused" : "on";
  const last = record(data.last_run);
  return {
    state,
    tone: AUTO_UPDATE_TONES[state],
    enabled,
    channel: settings.channel === "latest" ? "latest" : "stable",
    nextRun: enabled && !paused && typeof data.next_run === "string" ? data.next_run : null,
    paused,
    running,
    last: last && typeof last.outcome === "string" ? { ...last, tone: LAST_TONES[last.outcome] || "c-idle" } : null,
  };
}

/** The address of the automatic update's settings on the Features tab. */
export function autoUpdateHref(settingsHref) {
  return `${settingsHref}/features/${AUTO_UPDATE_SECTION}`;
}

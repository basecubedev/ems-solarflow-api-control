// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Where the EMS writes, as the EMS answers it at /api/storage
 * (ems.diagnostics.storage_overview): one entry per write target, in the
 * order of ems.storage.TARGETS. Read once per page and shared, so the Storage
 * settings and every "writes to" line show the same answer.
 */
import { getJson } from "./api.js";

/** The write targets this page knows the words for, keyed as ems.storage.TARGETS. */
export const STORAGE_TARGETS = Object.freeze(["live_dir", "runtime_state_path", "history_database_path", "state_database_path", "frost_trace_dir"]);

/**
 * The Storage settings' two groups, by what a reboot does to a file there:
 * what may live in RAM, and what must survive a reboot. Every write target is
 * in exactly one.
 */
export const STORAGE_GROUPS = Object.freeze([
  Object.freeze({ id: "ram", targets: Object.freeze(["frost_trace_dir", "live_dir"]) }),
  Object.freeze({ id: "keep", targets: Object.freeze(["runtime_state_path", "state_database_path", "history_database_path"]) }),
]);

/** The setting that names each write target's path, shown in its card. */
export const TARGET_SETTINGS = Object.freeze({
  live_dir: "storage.live_dir",
  runtime_state_path: "storage.runtime_state_path",
  history_database_path: "storage.history_database_path",
  state_database_path: "storage.state_database_path",
  frost_trace_dir: "storage.frost_trace_dir",
});

/** The frost trace's place, chosen in its card; its own path is asked for only when that place is chosen. */
export const FROST_PLACE_SETTING = "storage.frost_trace_location";

/** The write target a settings section's feature writes to, where it has one of its own. */
export const FEATURE_TARGETS = Object.freeze({
  dashboard: "history_database_path",
  frost_recorder: "frost_trace_dir",
  winter: "state_database_path",
  battery_full_charge_assist: "state_database_path",
});

/** The Storage settings' address in the Admin console (its section in the expert tab). */
export const STORAGE_SETTINGS_ADDRESS = "expert/storage";

export const storage = $state({ overview: null, failed: false, loading: false });

let pending = null;

/** Read where the EMS writes, once; a second call while it is read waits for the same answer. */
export function loadStorage({ force = false } = {}) {
  if (pending) return pending;
  if (storage.overview && !force) return Promise.resolve(storage.overview);
  storage.loading = true;
  pending = getJson("/api/storage")
    .then((answer) => {
      storage.overview = answer && Array.isArray(answer.targets) ? answer : { targets: [] };
      storage.failed = false;
      return storage.overview;
    })
    .catch(() => {
      storage.failed = true;
      return null;
    })
    .finally(() => {
      storage.loading = false;
      pending = null;
    });
  return pending;
}

/** The entry of ``key`` in an overview, or null. */
export function entryFor(overview, key) {
  return (overview?.targets || []).find((entry) => entry.key === key) || null;
}

/** Whether an entry is in RAM: "ram", on storage that survives a reboot: "disk", or unknown: null. */
export function placeOf(entry) {
  if (!entry?.path || !entry.filesystem) return null;
  return entry.ram ? "ram" : "disk";
}

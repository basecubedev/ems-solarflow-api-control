// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { STEP_ICONS, STEP_STATES } from "./backups.js";
import { hardwareModel } from "./devices.js";
import { observationKey } from "./discovery.js";

export { QUICK_KEY, markWorking, quickMark, storedQuick } from "./quickMark.js";

/**
 * The one-click setup's stages, in order: the first three find, the reader
 * then sees what was found, the last three save and start.
 */
export const QUICK_STAGES = Object.freeze(["release", "devices", "settings", "save", "prepare", "start"]);
export const FINDING_STAGES = Object.freeze(QUICK_STAGES.slice(0, 3));
export const SAVING_STAGES = Object.freeze(QUICK_STAGES.slice(3));

/** Where the one-click setup stands: not begun, finding, showing what it found, saving, finished, or stopped for the reader. */
export const QUICK_PHASES = Object.freeze(["idle", "finding", "review", "saving", "done", "stopped"]);

/** The Guided Setup step that takes over from a stage the one-click setup stopped at. */
export const HANDOVER_STEPS = Object.freeze({ release: "release", devices: "devices", settings: "config", save: "config", prepare: "deployment", start: "start" });

/** Why a stage stopped, as the screen says it; a stage stopped for another reason says its own words. */
export const STOP_REASONS = Object.freeze(["notStarted", "existing", "release", "adminUpdate", "save", "prepare", "start"]);

/** The Guided Setup step that takes over from the found list: the search when a device is missing, else the settings. */
export function reviewHandover(blocker) {
  return ["noBattery", "noMeter"].includes(blocker) ? "devices" : "config";
}

/** What keeps the found list from being saved, as the screen says it. */
export const QUICK_BLOCKERS = Object.freeze(["noBattery", "noMeter", "chooseMeter", "checking", "settings"]);

/**
 * The six stages as the progress list draws them: those before the stage at
 * work are done, the stage itself runs or failed, those after wait. Showing
 * what was found, the finding stages are done; finished, all are.
 */
export function quickSteps(phase, stage) {
  const at = QUICK_STAGES.indexOf(stage);
  return QUICK_STAGES.map((id, index) => {
    let state = "pending";
    if (phase === "done") state = "done";
    else if (phase === "review") state = index < FINDING_STAGES.length ? "done" : "pending";
    else if (at >= 0 && index < at) state = "done";
    else if (index === at) state = phase === "stopped" ? "failed" : ["finding", "saving"].includes(phase) ? "running" : "pending";
    return { id, label: `quick.stage.${id}`, state, tone: STEP_STATES[state], icon: STEP_ICONS[state] };
  });
}

/** The stage list of the part the reader is in: the finding stages until the list is shown, then the saving ones. */
export function shownStages(phase, stage) {
  const steps = quickSteps(phase, stage);
  const saving = phase === "saving" || phase === "done" || (phase === "stopped" && SAVING_STAGES.includes(stage));
  return saving ? steps.slice(FINDING_STAGES.length) : steps.slice(0, FINDING_STAGES.length);
}

const text = (value) => String(value ?? "").trim();
const squeezed = (value) => text(value).toLowerCase().replace(/[^a-z0-9]+/g, "");

/** The model the device reports, shown under a name that does not already say it; one too short to tell is always shown. */
function modelUnder(name, model) {
  const key = squeezed(model);
  if (!key) return "";
  return key.length >= 3 && squeezed(name).includes(key) ? "" : text(model);
}

/** What a battery row calls its device, by the class the search read from the hardware catalogue. */
const DEVICE_LABELS = Object.freeze({ pv_battery: "mqtt.wizard.kind.hybrid", battery_only: "mqtt.wizard.kind.ac_battery" });

function label(kind, device) {
  return kind === "grid_meter" ? "quick.kind.grid_meter" : DEVICE_LABELS[device?.energy_class] || "setup.devices.inverter";
}

/** One row of the compact list: what the device is, its name, model and address. */
function row(item, device, kind) {
  const name = text(item.display_name || item.name || device?.display_name || device?.model);
  return { id: text(item.draft_item_id || item.id || item.source_id), kind, label: label(kind, device), name, model: modelUnder(name, device?.model), address: text(item.ip || device?.ip) };
}

/**
 * What the one-click setup found, as the reader checks it before saving: the
 * grid meter, or the meters to choose from when the search found several and
 * none is chosen; the batteries the draft takes; whether it can be saved,
 * and what stands in the way when it cannot. A battery found over MQTT is
 * named by the class the catalogue gives its model, as one found on the local
 * network is by the class the search read.
 */
export function quickReview({ draft, meters = [], available = new Map(), preview = null, previewing = false, catalog = null }) {
  const items = Array.isArray(draft?.items) ? draft.items : [];
  const meterItem = items.find((item) => item.role === "grid_meter") || null;
  const meter = meterItem ? row(meterItem, available.get(meterItem.source_id), "grid_meter") : null;
  const choices = meterItem ? [] : meters.map((device) => {
    const name = text(device.display_name || device.model);
    return { id: observationKey(device), name, model: modelUnder(name, device.model), address: text(device.ip) };
  });
  const batteries = [
    ...items.filter((item) => item.role === "inverter" && item.enabled !== false).map((item) => row(item, available.get(item.source_id), "battery")),
    ...(Array.isArray(draft?.selections) ? draft.selections : []).filter((entry) => entry.enabled !== false).map((entry) => row(entry, { energy_class: hardwareModel(catalog, entry.config_fragment?.hardware_profile)?.energy_class }, "battery")),
  ];
  let blocker = "";
  if (!batteries.length) blocker = "noBattery";
  else if (!meter) blocker = choices.length > 1 ? "chooseMeter" : "noMeter";
  else if (previewing || !preview) blocker = "checking";
  else if (!preview.ready) blocker = "settings";
  return { meter, choices, batteries, blocker, ready: !blocker };
}

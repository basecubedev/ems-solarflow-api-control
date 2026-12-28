// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { adminSend } from "./auth.svelte.js";
import { system, reload } from "./system.svelte.js";
import { applyAndRead, changeCount, fieldIndex, installedDevices, liveEdits, withFreshOperating, operatingValue, sameAsSaved, sentDraft, storable, writeAtOnce } from "../lib/settings.js";
import { editableDraft } from "../lib/devices.js";
import { t, fmt } from "../i18n/i18n.svelte.js";
import { notify, notifyDone } from "../../../shared/state/notices.svelte.js";

const EDITS_KEY = "ems-admin.settings-edits";
const HARDWARE_KEY = "ems-admin.settings-hardware";
/** The installed hardware a held edit is checked against (hardwareOf): the devices, the active grid meter and the ones kept switched off, the broker. */
const INSTALLED = Object.freeze(["devices", "grid_meter", "grid_meter_alternatives", "zendure_mqtt"]);
/**
 * The draft's whole-value parts: the device list, the grid meter and the ones
 * kept switched off, the top-level broker, the external entries removed, and
 * the answers about consumers' values.
 */
const HARDWARE = Object.freeze([...INSTALLED, "removed_external", "consumer_history"]);

const PATHS = {
  preview: "/api/admin/maintenance/config/preview",
  apply: "/api/admin/maintenance/config/apply",
};

function mapping(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function readEdits() {
  try {
    return mapping(JSON.parse(globalThis.sessionStorage?.getItem(EDITS_KEY) || "null"));
  } catch {
    return {};
  }
}

function readHardware() {
  try {
    const stored = mapping(JSON.parse(globalThis.sessionStorage?.getItem(HARDWARE_KEY) || "null"));
    const values = Object.fromEntries(Object.entries(mapping(stored.values)).filter(([key]) => HARDWARE.includes(key)));
    return { values, base: typeof stored.base === "string" ? stored.base : "" };
  } catch {
    return { values: {}, base: "" };
  }
}

function storeHardware(hardware) {
  try {
    if (Object.keys(hardware.values).length) globalThis.sessionStorage?.setItem(HARDWARE_KEY, JSON.stringify(storable(hardware)));
    else globalThis.sessionStorage?.removeItem(HARDWARE_KEY);
  } catch {
    return;
  }
}

function freshDevices(values, editable) {
  return Array.isArray(values?.devices) ? { devices: withFreshOperating(values.devices, editable?.devices) } : {};
}

function hardwareOf(draft) {
  return JSON.stringify(INSTALLED.map((key) => (key === "devices" ? installedDevices(draft?.devices) : draft?.[key] ?? null)));
}

function storeEdits(edits) {
  try {
    if (Object.keys(edits).length) globalThis.sessionStorage?.setItem(EDITS_KEY, JSON.stringify(edits));
    else globalThis.sessionStorage?.removeItem(EDITS_KEY);
  } catch {
    return;
  }
}

/**
 * The settings the reader changed and has not applied: config paths and their
 * new values, laid over whatever config the server last answered. They are
 * held here rather than by the page, so changing pages keeps them, and in the
 * tab's session storage, so a reload keeps them too. Because they are laid
 * over the newest answer, a config another console changed meanwhile is the
 * base of the next preview rather than a conflict at apply.
 */
class SettingsEditor {
  edits = $state.raw(readEdits());
  hardware = $state.raw(readHardware());
  preview = $state.raw(null);
  previewedFor = $state("");
  previewing = $state(false);
  previewError = $state.raw(null);
  applying = $state(false);
  applied = $state.raw(null);
  applyError = $state.raw(null);

  saved = $derived(system.config.data?.status === "ok" && system.config.data.draft ? system.config.data : null);
  fields = $derived(fieldIndex(this.saved));
  live = $derived(this.saved ? liveEdits(this.edits, this.saved.draft.features, this.fields) : {});
  base = $derived(this.saved ? hardwareOf(this.saved.draft) : "");
  hardwareStale = $derived(Object.keys(this.hardware.values).length > 0 && this.hardware.base !== this.base);
  editable = $derived(this.saved ? editableDraft(this.saved.draft, this.saved.catalog) : null);
  draft = $derived(this.saved ? { ...this.editable, ...this.hardware.values, ...freshDevices(this.hardware.values, this.editable), features: { ...mapping(this.saved.draft.features), ...this.live } } : null);
  changes = $derived(this.saved ? changeCount(this.draft, this.saved.draft) : 0);
  fresh = $derived(
    Boolean(this.preview) && this.previewedFor === JSON.stringify(this.draft) && (this.preview.revision === undefined || this.preview.revision === this.saved?.revision),
  );
  reviewed = $derived(this.fresh && !this.hardwareStale && this.preview?.status === "ok" && Boolean(this.preview?.revision) && Boolean(this.preview?.validation?.ok));
}

export const settings = new SettingsEditor();

function setEdits(edits) {
  settings.edits = edits;
  storeEdits(edits);
}

/**
 * An edit a newer config made pointless is forgotten, not merely hidden: kept,
 * it would come back as an unsaved change once the config moved on again.
 */
$effect.root(() => {
  $effect(() => {
    if (settings.saved && JSON.stringify(settings.live) !== JSON.stringify(settings.edits)) setEdits(settings.live);
  });
});

/**
 * One field's new value. A value that is what the config already says is no
 * change, so typing a number back to what it was leaves nothing to apply.
 */
export function setValue(field, value) {
  const edits = { ...settings.live };
  if (sameAsSaved(field, value, settings.saved?.draft?.features)) delete edits[field.path];
  else edits[field.path] = value;
  setEdits(edits);
  settings.applied = null;
}

function setHardware(hardware) {
  settings.hardware = hardware;
  storeHardware(hardware);
}

/**
 * New whole values for the device list, the grid meter or the broker. A value
 * that is what the config says is no change. The edits remember the saved
 * hardware they were made on: when another console changes it meanwhile,
 * they no longer describe a change of what is saved, and apply waits until
 * they are discarded.
 */
export function setHardwareValues(changes) {
  const values = { ...settings.hardware.values };
  for (const [key, value] of Object.entries(changes)) {
    if (!HARDWARE.includes(key)) continue;
    const pointless =
      key === "removed_external"
        ? !Array.isArray(value) || value.length === 0
        : key === "consumer_history"
          ? !value || typeof value !== "object" || Object.keys(value).length === 0
          : JSON.stringify(value ?? null) === JSON.stringify(settings.editable?.[key] ?? null);
    if (pointless) delete values[key];
    else values[key] = value;
  }
  const base = Object.keys(settings.hardware.values).length ? settings.hardware.base : settings.base;
  setHardware({ values, base: Object.keys(values).length ? base : "" });
  settings.applied = null;
}

/** Drops the device, grid meter and broker edits only. */
export function discardHardware() {
  setHardware({ values: {}, base: "" });
}

/** Back to the saved config. Nothing on the system changes. */
export function discard() {
  setEdits({});
  setHardware({ values: {}, base: "" });
  settings.preview = null;
  settings.previewedFor = "";
  settings.previewError = null;
  settings.applyError = null;
}

/** The draft as the server receives it (``sentDraft``). */
function sent() {
  return sentDraft(settings.draft, settings.live, settings.fields, settings.editable, settings.saved?.catalog);
}

/**
 * The server's preview of the draft: what would change, and whether the
 * result is a valid config. A draft the server refuses answers with its
 * validation, which is the preview to show, not a failure to read.
 */
export async function previewDraft() {
  if (settings.previewing || !settings.draft) return;
  const draft = settings.draft;
  const body = sent();
  settings.previewing = true;
  settings.previewError = null;
  settings.applyError = null;
  const current = () => JSON.stringify(settings.draft) === JSON.stringify(draft);
  try {
    const answer = await adminSend(PATHS.preview, { body: { draft: body } });
    if (!current()) return;
    settings.preview = answer;
    settings.previewedFor = JSON.stringify(draft);
    if (answer?.revision && answer.revision !== settings.saved?.revision) reload("config");
  } catch (error) {
    if (!current()) return;
    if (error?.payload?.validation) {
      settings.preview = error.payload;
      settings.previewedFor = JSON.stringify(draft);
    } else {
      settings.preview = null;
      settings.previewError = error;
    }
  } finally {
    settings.previewing = false;
  }
}

function confirmApplied(applied) {
  if (applied?.result?.changed === false) notify({ tone: "info", title: t("settings.edit.appliedNothing") });
  else notifyDone(t("settings.edit.applied"));
}

/**
 * Writes the reviewed draft to the config, with a backup first unless the
 * reader turned it off. A draft changed after its preview is refused here:
 * what is applied is what was reviewed.
 */
export async function applyDraft({ backup = true } = {}) {
  if (settings.applying || !settings.reviewed || !settings.saved) return;
  const draft = settings.draft;
  const body = sent();
  const changes = settings.preview?.diff;
  const revision = settings.preview.revision;
  settings.applying = true;
  settings.applyError = null;
  try {
    const { applied, error } = await applyAndRead(
      () => adminSend(PATHS.apply, { body: { draft: body, revision, confirm: true, backup } }),
      () => reload("config"),
    );
    if (error) {
      settings.applyError = error;
      if (error?.payload?.validation) {
        settings.preview = error.payload;
        settings.previewedFor = JSON.stringify(draft);
      }
      return;
    }
    settings.applied = { ...applied, diff: changes };
    confirmApplied(applied);
    setEdits({});
    setHardware({ values: {}, base: "" });
    settings.preview = null;
    settings.previewedFor = "";
  } finally {
    settings.applying = false;
    reload("overview", "plan", "autoUpdate");
  }
}

/**
 * Writes one hardware change straight to the saved config, read again first
 * (``writeAtOnce``). Edits waiting in the draft take no part, so the caller
 * asks only when there are none. Answers ``{ ok, reason, error }``; ``reason``
 * is ``busy`` while another apply runs, ``changed``, or ``cancelled`` when
 * ``decide`` gave no answer about a consumer's values.
 */
export async function applyNow(build, { decide = null } = {}) {
  if (settings.applying) return { ok: false, reason: "busy" };
  settings.applying = true;
  settings.applyError = null;
  try {
    const read = async () => {
      await reload("config");
      return { saved: settings.saved, editable: settings.editable, error: system.config.error };
    };
    const send = (path, body) => adminSend(path, { body });
    const outcome = await writeAtOnce(build, { read, send, paths: PATHS, decide });
    if (outcome.applied) {
      settings.applied = outcome.applied;
      confirmApplied(outcome.applied);
    }
    return outcome;
  } finally {
    await reload("config", "overview", "plan").catch(() => null);
    settings.applying = false;
  }
}

/**
 * The line a field shows for the operating value the EMS runs below it, from
 * the config answer's ``operating``: the total below ``system.max_total_power``,
 * a device's power below its ``max_power``, and a device's control switched off
 * beside its activation (``control``). Null for any other field, or where the
 * answer names none.
 */
export function operatingLine(operating, path, device = null) {
  const value = operatingValue(operating, path, device);
  if (value === null) return null;
  if (path === "control") return value === false ? { text: t("settings.operating.controlOff"), hint: t("settings.operating.controlHint") } : null;
  if (typeof value !== "number") return null;
  return { text: t("settings.operating.power", { power: fmt().power(value) }), hint: t("settings.operating.powerHint") };
}

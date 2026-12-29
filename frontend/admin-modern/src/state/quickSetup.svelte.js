// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { system, reload } from "./system.svelte.js";
import { setup, goTo, restoreWorkflow, startSetup, loadReleases, validate, updateAdmin, confirmBuild, resumeFromTransition } from "./setup.svelte.js";
import { setupDiscovery, loadPreparation, loadBrokers, runDiscovery } from "./setupDiscovery.svelte.js";
import { setupDraft, loadCatalog, syncFromDiscovery, useGridMeter, writeConfig } from "./setupDraft.svelte.js";
import { setupDeploy, configWritten, loadConfigStatus, loadPlan, loadStatus, prepare, startEms } from "./setupDeploy.svelte.js";
import { updateAllowed } from "../lib/setup.js";
import { HANDOVER_STEPS, QUICK_KEY, quickMark, quickReview, reviewHandover } from "../lib/quickSetup.js";

const SWITCH_OWNERS = ["guided_upgrade", "align_existing_install", "unknown"];
const CHECK_LIMIT_MS = 2 * 60 * 1000;
const PREPARE_LIMIT_MS = 45 * 60 * 1000;
const START_LIMIT_MS = 20 * 60 * 1000;

function readMark() {
  return quickMark();
}

function writeMark(phase) {
  try {
    if (phase) globalThis.localStorage?.setItem(QUICK_KEY, JSON.stringify({ phase }));
    else globalThis.localStorage?.removeItem(QUICK_KEY);
  } catch {
    return;
  }
}

/**
 * The one-click setup: Guided Setup run through by itself, on the newest
 * release and with every default, without its pages. It stops where the
 * reader has to decide, shows what it found before anything is saved, and
 * hands over to Guided Setup at the step a question beyond it needs.
 */
class QuickSetup {
  phase = $state("idle");
  stage = $state("");
  stopped = $state.raw(null);
  resumed = $state(Boolean(readMark()));
  generation = $state(0);

  review = $derived(quickReview({ draft: setupDraft.draft, meters: setupDraft.meters, available: setupDraft.available, preview: setupDraft.preview, previewing: setupDraft.previewing, catalog: setupDraft.catalog }));
  busy = $derived(this.phase === "finding" || this.phase === "saving");
}

export const quickSetup = new QuickSetup();

/**
 * Resolves with the first truthy answer of ``check``, read again whenever
 * what it reads changes; null once ``limit`` passed without one. A caller's
 * check also ends the wait when its run was left (``generation`` is state).
 */
function until(check, limit) {
  return new Promise((resolve) => {
    let settled = false;
    let stop = () => {};
    const finish = (value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(value);
      queueMicrotask(() => stop());
    };
    const timer = setTimeout(() => finish(null), limit);
    stop = $effect.root(() => {
      $effect(() => {
        const value = check();
        if (value) finish(value);
      });
    });
  });
}

function current(generation) {
  return generation === quickSetup.generation;
}

function halt(generation, reason, error = null) {
  if (!current(generation)) return false;
  quickSetup.phase = "stopped";
  quickSetup.stopped = { reason, error };
  writeMark(null);
  return false;
}

/** Starts the one-click setup, or carries on with the one a reload interrupted. */
export async function beginQuick() {
  if (quickSetup.busy) return;
  quickSetup.resumed = false;
  writeMark("finding");
  await find();
}

/**
 * Picks up a one-click setup this browser was running. One interrupted while
 * saving is finished when EMS already runs, carries on saving once the server
 * says its settings are written, and shows the found list again when they are
 * not.
 */
export async function resumeQuick() {
  const mark = readMark();
  quickSetup.resumed = false;
  if (!mark || quickSetup.busy) return;
  if (mark.phase !== "saving") {
    await find();
    return;
  }
  const generation = ++quickSetup.generation;
  quickSetup.phase = "saving";
  quickSetup.stage = "start";
  await loadStatus();
  if (!current(generation)) return;
  if (setupDeploy.start.running) {
    finished();
    return;
  }
  quickSetup.stage = "release";
  if (!(await release(generation))) return;
  await loadConfigStatus();
  if (!current(generation)) return;
  if (setup.generatedReady) await saveQuick({ again: true });
  else await find();
}

/** A mark this console will not carry on: the host was set up another way meanwhile. */
export function forgetQuick() {
  quickSetup.resumed = false;
  writeMark(null);
}

async function find() {
  const generation = ++quickSetup.generation;
  quickSetup.phase = "finding";
  quickSetup.stopped = null;
  quickSetup.stage = "release";
  if (!(await release(generation))) return;
  quickSetup.stage = "devices";
  await devices(generation);
  if (!current(generation)) return;
  quickSetup.stage = "settings";
  await settings(generation);
  if (!current(generation)) return;
  quickSetup.phase = "review";
  writeMark("review");
}

/** The workflow and the newest release, verified and confirmed; an Admin console that has to follow is updated first. */
async function release(generation) {
  loadCatalog();
  await restoreWorkflow();
  const status = await system.alignment.load();
  if (!current(generation)) return false;
  const resumed = await resumeFromTransition(status?.transition);
  if (!resumed) {
    if (!setup.workflowId || !setup.intentId) {
      const lifecycle = await system.lifecycle.load();
      if (SWITCH_OWNERS.includes(lifecycle?.owner)) return halt(generation, "notStarted");
      const started = await startSetup();
      if (started === "confirm") {
        setup.confirmReplace = false;
        return halt(generation, "existing");
      }
      if (started !== "setup") return halt(generation, "notStarted", setup.startError);
      reload("lifecycle", "alignment");
    }
    await loadReleases();
  }
  if (!current(generation)) return false;
  if (setup.confirmed) return true;
  if (!setup.build.tag) return halt(generation, "release", setup.releasesError);
  if (setup.build.state === "selected") await validate();
  if (updateAllowed(setup.build, setup.intentNeeded)) {
    await updateAdmin();
    if (setup.build.state === "reconnecting") return false;
    if (setup.build.state !== "valid") return halt(generation, "adminUpdate", setup.build.error);
  }
  await confirmBuild();
  if (!current(generation)) return false;
  return setup.confirmed ? true : halt(generation, "release", setup.build.error);
}

async function devices(generation) {
  await Promise.all([loadPreparation(), loadBrokers()]);
  if (!current(generation)) return;
  setupDiscovery.started = true;
  await runDiscovery();
  if (!setupDraft.catalog) await loadCatalog();
}

/** The draft from what was found, planned and checked by the server as Guided Setup's third step does. */
async function settings(generation) {
  goTo("config");
  await syncFromDiscovery();
  if (!current(generation)) return;
  await until(() => !current(generation) || (!setupDraft.previewing && Boolean(setupDraft.preview)), CHECK_LIMIT_MS);
}

/** The search once more, from what the network holds now. */
export async function searchAgain() {
  if (quickSetup.busy) return;
  const generation = ++quickSetup.generation;
  quickSetup.phase = "finding";
  quickSetup.stopped = null;
  quickSetup.stage = "devices";
  writeMark("finding");
  await devices(generation);
  if (!current(generation)) return;
  quickSetup.stage = "settings";
  await settings(generation);
  if (!current(generation)) return;
  quickSetup.phase = "review";
  writeMark("review");
}

/** The grid meter the reader chose of those the search found; the server plans and checks again. */
export function chooseMeter(sourceId) {
  if (quickSetup.phase !== "review") return;
  useGridMeter(sourceId);
}

/**
 * Saves what the reader saw: the config written, the deployment prepared,
 * EMS started, each as Guided Setup's last three steps do it. Anything that
 * needs an answer stops it there. ``again`` carries on after a stop or a
 * reload: a config already written is not written once more.
 */
export async function saveQuick({ again = false } = {}) {
  const resumed = again && setup.generatedReady;
  if (!resumed && (quickSetup.phase !== "review" || !quickSetup.review.ready)) return;
  const generation = ++quickSetup.generation;
  quickSetup.phase = "saving";
  quickSetup.stopped = null;
  quickSetup.stage = "save";
  writeMark("saving");
  if (!resumed) {
    const data = await writeConfig();
    if (!current(generation)) return;
    if (!data) return halt(generation, "save", setupDraft.navError);
    configWritten(data);
  }
  goTo("deployment");
  quickSetup.stage = "prepare";
  await loadConfigStatus();
  await loadPlan();
  if (!current(generation)) return;
  if (!setupDeploy.ready) {
    if (setupDeploy.existing || setupDeploy.workspaceConflict || !setupDeploy.dockerReady || !setupDeploy.plan?.can_prepare) return halt(generation, "prepare", setupDeploy.error || null);
    await prepare(false);
    await until(() => !current(generation) || setupDeploy.ready || setupDeploy.status !== "running", PREPARE_LIMIT_MS);
    if (!current(generation)) return;
    if (!setupDeploy.ready) return halt(generation, "prepare", setupDeploy.error || null);
  }
  goTo("start");
  quickSetup.stage = "start";
  await loadStatus();
  if (!current(generation)) return;
  if (!setupDeploy.start.running) {
    if (setupDeploy.start.conflict) return halt(generation, "start", setupDeploy.start.error || null);
    await startEms();
    await until(() => !current(generation) || setupDeploy.start.status !== "running", START_LIMIT_MS);
    if (!current(generation)) return;
    if (!setupDeploy.start.running) return halt(generation, "start", setupDeploy.start.error || null);
  }
  finished();
}

function finished() {
  quickSetup.phase = "done";
  writeMark(null);
  reload("lifecycle", "alignment", "overview");
}

/** After a stop: the stage that stopped, tried once more. */
export async function retryQuick() {
  const stage = quickSetup.stage;
  if (quickSetup.phase !== "stopped") return;
  if (["save", "prepare", "start"].includes(stage) && setup.generatedReady) {
    await saveQuick({ again: true });
    return;
  }
  quickSetup.phase = "idle";
  await beginQuick();
}

/** Leaves the one-click setup for Guided Setup, at the step that takes over from where it stands. */
export function handOver() {
  const step = quickSetup.phase === "review" ? reviewHandover(quickSetup.review.blocker) : HANDOVER_STEPS[quickSetup.stage] || "release";
  quickSetup.generation += 1;
  quickSetup.phase = "idle";
  quickSetup.stopped = null;
  writeMark(null);
  goTo(step);
}

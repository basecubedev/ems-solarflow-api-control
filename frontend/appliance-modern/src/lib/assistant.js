// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The Appliance Manager's next steps: what is still to do on this Raspberry
 * Pi before the EMS runs on it, which the overview shows until it does. It
 * reads the host status and the backup listing the pages read and asks the
 * agent nothing of its own. Pure, so the node tests can walk it;
 * tests/assistant.test.js holds each step to the facts it names.
 */
import { adminGate, daemonState, dockerStopped, emsContainer, updatesInDoubt } from "./host.js";

export { ASSISTANT_STATES, STATE_LOOKS, assistantMark, stepProgress } from "../../../shared/assistant/assistant.js";

/** The steps in the order a fresh appliance takes them; backup access is optional and never comes first. */
export const STEP_IDS = Object.freeze(["network", "admin", "ems", "updates", "backup"]);
export const OPTIONAL_STEPS = Object.freeze(["backup"]);

/** The steps whose being left marks the menu amber: EMS Admin or the EMS is not there or not running. */
export const URGENT_STEPS = Object.freeze(["admin", "ems"]);

export const STEP_LOOKS = Object.freeze({
  network: { icon: "wifi", tone: "c-out" },
  admin: { icon: "server", tone: "c-inv" },
  ems: { icon: "zap", tone: "c-out" },
  updates: { icon: "shield-check", tone: "c-soc" },
  backup: { icon: "key-round", tone: "c-soc" },
});

/**
 * The findings (appliance/status.py) a next step already says, with its
 * button: while the step is not done, the welcome leaves them to the step.
 */
export const STEP_FINDINGS = Object.freeze({
  admin: Object.freeze(["admin_not_installed", "admin_unhealthy", "docker_not_running"]),
  ems: Object.freeze(["ems_not_running"]),
  updates: Object.freeze(["security_updates_pending"]),
});

/** The container states and health the agent sends (appliance/docker_backend.py CONTAINER_*, HEALTH_*). */
export const CONTAINER_MISSING = "missing";
export const CONTAINER_RUNNING = "running";
export const HEALTH_STARTING = "starting";

/** What the welcome can say the appliance is, each with its lead; "unknown" has none of its own. */
export const APPLIANCE_KINDS = Object.freeze(["docker", "bootstrap", "admin", "stopped", "setup", "running"]);

/** The kinds the overview greets with the next steps instead of the verdict: the EMS does not run yet, and the steps say why. */
export const SETUP_KINDS = Object.freeze(APPLIANCE_KINDS.filter((kind) => kind !== "running"));

const mapping = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});

/** A status that answered; a read in flight (null), not asked (undefined) or failed ({ error }) is none. */
export function readStatus(status) {
  const value = mapping(status);
  return status && !value.error ? value : null;
}

/** A Docker section the agent could not read, or one without the EMS container's name, cannot say there is no EMS. */
function emsUnread(status) {
  const docker = mapping(status.docker);
  return !daemonState(status) || !docker.ems_container;
}

/**
 * What the appliance is, for the welcome: "docker" (Docker does not run),
 * "bootstrap" (nothing installed yet), "running" (the EMS runs), "admin"
 * (EMS Admin is there but not healthy), "stopped" (the EMS container is there
 * but does not run), "setup" (EMS Admin is healthy, the EMS not set up), or
 * "unknown" while EMS Admin or the EMS cannot be told.
 */
export function applianceKind(status) {
  const read = readStatus(status);
  if (!read) return "unknown";
  if (dockerStopped(read)) return "docker";
  const admin = adminStep(read);
  if (admin.kind === "bootstrap") return "bootstrap";
  const ems = emsContainer(read);
  if (ems?.state === CONTAINER_RUNNING) return "running";
  if (admin.kind === "unread") return "unknown";
  if (admin.state !== "done") return "admin";
  if (emsUnread(read)) return "unknown";
  return ems && ems.state !== CONTAINER_MISSING ? "stopped" : "setup";
}

function networkStep(status) {
  const connectivity = mapping(mapping(status).network).connectivity;
  if (!status || !connectivity || connectivity === "unknown") return { state: "unknown" };
  return { state: connectivity === "full" ? "done" : "todo", connectivity, connection: mapping(status.network).active_connection || "" };
}

/** EMS Admin that is installed and not healthy: stopped, still starting, or failing its health check. */
function adminTrouble(admin) {
  if (mapping(admin.container).state !== CONTAINER_RUNNING) return { state: "todo", kind: "stopped" };
  if (admin.health === HEALTH_STARTING) return { state: "unknown", kind: "starting" };
  return { state: "todo", kind: "unhealthy" };
}

/** Docker first: without it the host cannot say what EMS Admin is, and nothing could run it anyway. */
function adminStep(status) {
  if (status && dockerStopped(status)) return { state: "todo", kind: "docker" };
  const gate = status ? adminGate(status) : "unread";
  if (gate === "unread") return { state: "unknown", kind: "unread" };
  if (gate === "live") return { state: "unknown", kind: "live" };
  if (gate !== "ready") return { state: "todo", kind: gate };
  const admin = mapping(status.admin);
  return admin.healthy ? { state: "done", kind: "healthy" } : adminTrouble(admin);
}

function emsStep(status, admin) {
  if (!status) return { state: "unknown" };
  const ems = emsContainer(status);
  if (ems?.state === CONTAINER_RUNNING) return { state: "done" };
  if (admin.kind === "unread" || emsUnread(status)) return { state: "unknown" };
  if (admin.state !== "done") return { state: "later" };
  return { state: "todo", kind: ems && ems.state !== CONTAINER_MISSING ? "stopped" : "setup" };
}

function updatesStep(status) {
  const updates = mapping(mapping(status).updates);
  if (!status || updates.security_count === undefined) return { state: "unknown" };
  if (updatesInDoubt(updates)) return { state: "todo", kind: "doubt" };
  const count = Number(updates.security_count) || 0;
  return count > 0 ? { state: "todo", kind: "security", count } : { state: "done" };
}

function backupStep(backup) {
  const listing = mapping(backup);
  if (!backup || listing.error) return { state: "unknown" };
  const keys = Number(mapping(listing.account).key_count) || 0;
  return { state: keys > 0 ? "done" : "todo", keys };
}

/**
 * The checklist. Each step: its state, and the fact that decides it. The EMS
 * waits for a healthy EMS Admin; a step whose answer has not come is
 * "unknown", never done. ``next`` marks the first step still to do, an
 * optional one only once nothing else is.
 */
export function assistantSteps({ status, backup }) {
  const read = readStatus(status);
  const admin = adminStep(read);
  const facts = {
    network: networkStep(read),
    admin,
    ems: emsStep(read, admin),
    updates: updatesStep(read),
    backup: backupStep(backup),
  };
  const steps = STEP_IDS.map((id) => ({ id, ...facts[id], optional: OPTIONAL_STEPS.includes(id), ...STEP_LOOKS[id] }));
  const next = steps.find((step) => step.state === "todo" && !step.optional) || steps.find((step) => step.state === "todo");
  return steps.map((step) => ({ ...step, next: step === next }));
}

/**
 * The steps the menu's mark weighs. A network that reaches the LAN but not
 * the internet stays a step on the page rather than a mark on every page: an
 * appliance on a LAN without internet could never clear it.
 */
export function markedSteps(steps) {
  return steps.filter((step) => !(step.id === "network" && step.connectivity === "limited"));
}

/**
 * The findings no open step already says. A step that is not done takes its
 * findings, whether it reads to do, later or unknown: its own words say what
 * is the matter (EMS Admin starting, the EMS waiting for it). A step that
 * reads done never hides one.
 */
export function uncoveredFindings(findings, steps) {
  const covered = new Set(steps.filter((step) => step.state !== "done").flatMap((step) => STEP_FINDINGS[step.id] || []));
  return (findings || []).filter((finding) => !covered.has(finding && finding.code));
}

/**
 * Where a one-click first start this page began stands: "" when there is
 * none, "wait" while its install runs or EMS Admin has no address yet,
 * "open" once the install succeeded and EMS Admin has an address, "drop"
 * when it ended any other way or the operation is no longer the one shown.
 */
export function firstStartStep(handoff, operation, adminHref) {
  if (!handoff) return "";
  if (!operation || operation.operation_id !== handoff) return "drop";
  if (!operation.settled) return "wait";
  if (operation.state !== "succeeded") return "drop";
  return adminHref ? "open" : "wait";
}

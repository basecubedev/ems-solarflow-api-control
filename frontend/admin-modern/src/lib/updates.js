// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The release catalogue the Guided Upgrade offers (admin/releases.py), as a
 * list to read. Which build may be installed is decided by the server and,
 * again, by the Guided Upgrade itself; this only shows its verdicts.
 */

import { influxNeedsAttention, influxView } from "./influxdb.js";
import { buildFacts } from "../../../shared/lib/about.js";

export const CHANNELS = Object.freeze(["stable", "rc", "latest", "development", "unknown"]);
export const UPGRADE_STATES = Object.freeze({
  upgrade_available: "c-ok",
  rollback_available: "c-acc",
  already_current: "c-idle",
  older_than_running_build: "c-idle",
  downgrade_blocked: "c-idle",
  identity_unknown: "c-idle",
});
/** Whether the running Admin and EMS are a proven pair (admin/system_alignment.py, RUNNING_PAIR_*). */
export const PAIR_STATES = Object.freeze({
  current: "c-ok",
  recorded: "c-ok",
  unverified: "c-idle",
  unpaired: "c-warn",
  transition_active: "c-acc",
});

export function pairView(pair) {
  if (!pair || typeof pair !== "object") return null;
  const state = Object.hasOwn(PAIR_STATES, pair.state) ? pair.state : "unverified";
  return { state, tone: PAIR_STATES[state] };
}

/**
 * The catalogue's notes are English sentences (admin/releases.py,
 * admin/image_identity.py). Each one an owner can meet has words in every
 * language; tests/test_admin_modern.py holds each sentence to the server's
 * source, so a reworded one fails there rather than turning English here.
 */
export const RELEASE_NOTES = Object.freeze({
  "Rolling Docker channel, not a stable release": "updates.note.latest",
  "Rolling Docker channel, not a stable release; switching from a stable release requires extra caution": "updates.note.latestFromStable",
  "Release candidate, not a stable release": "updates.note.rc",
  "This tag is not supported by Admin Setup": "updates.note.unsupportedTag",
  "Docker setup resources are missing for this release.": "updates.note.resourcesMissing",
  "Docker setup resources could not be verified.": "updates.note.resourcesUnverified",
  "Downgrades are not supported by the setup assistant. Use Backup/Restore flow instead.": "updates.note.downgrade",
  "Target is older than the running EMS build. Guided Upgrade only supports upgrades. Use Backup/Restore for recovery flows.": "updates.note.olderThanRunning",
  "Guided Upgrade cannot verify this release is newer than the running EMS build. Use Backup/Restore for recovery flows.": "updates.note.identityUnknown",
  "Guided Upgrade verifies this target's build identity (pulling the image if needed) before making any changes.": "updates.note.identityUnverified",
  "Already running this EMS build.": "updates.note.alreadyCurrent",
  "Earlier patch in the release line you are running. Selectable as a rollback; it is not an upgrade.": "updates.note.rollback",
  "Legacy image metadata missing. Upgrade check uses SemVer fallback.": "updates.note.legacySemver",
  "The current release cannot be compared safely; no downgrade claim was made.": "updates.note.uncomparable",
});

/** A catalogue note as words: a translation key where the sentence is known, else the server's English. */
export function noteView(note) {
  const text = typeof note === "string" ? note.trim() : "";
  if (!text) return null;
  return Object.hasOwn(RELEASE_NOTES, text) ? { key: RELEASE_NOTES[text], text } : { key: null, text };
}

/**
 * Each channel's tone, worn by a dot beside its name: stable green, the
 * rolling build cyan, a release candidate warm, development violet.
 */
export const CHANNEL_TONES = Object.freeze({ stable: "c-bat", rc: "c-pv", latest: "c-out", development: "c-soc", unknown: "c-idle" });

/** The list's groups in the order an owner reads them: stable releases first, then the rolling build, candidates, development, the rest. */
export const RELEASE_GROUPS = Object.freeze([
  { id: "stable", channels: ["stable"] },
  { id: "latest", channels: ["latest"] },
  { id: "rc", channels: ["rc"] },
  { id: "development", channels: ["development"] },
  { id: "other", channels: ["unknown"] },
]);

/** The releases in their groups, each in the order the server listed them; an empty group is left out. */
export function groupedReleases(releases) {
  const list = Array.isArray(releases) ? releases : [];
  return RELEASE_GROUPS.map((group) => ({
    id: group.id,
    tone: CHANNEL_TONES[group.channels[0]],
    releases: list.filter((release) => group.channels.includes(release.channel)),
  })).filter((group) => group.releases.length);
}

/** The browser's choice of channel on the Updates page, and the choices it may hold. */
export const CHANNEL_FILTER_KEY = "ems-admin.releaseChannel";
export const CHANNEL_FILTERS = Object.freeze(["all", ...RELEASE_GROUPS.map((group) => group.id)]);

const groupOf = (release) => RELEASE_GROUPS.find((group) => group.channels.includes(release?.channel))?.id;

/**
 * The channel filter's choices: all, then each group the catalogue lists,
 * with how many of the ``shown`` releases it holds. None while the catalogue
 * lists a single group, as there is nothing to choose.
 */
export function channelChoices(releases, shown) {
  const listed = groupedReleases(releases);
  if (listed.length < 2) return [];
  const count = (id) => shown.filter((release) => groupOf(release) === id).length;
  return [{ id: "all", tone: null, count: shown.length }, ...listed.map((group) => ({ id: group.id, tone: group.tone, count: count(group.id) }))];
}

/** The chosen channel while the choices offer it, else all. */
export function shownChannel(choices, channel) {
  return choices.some((choice) => choice.id === channel) ? channel : "all";
}

/** The releases in the channel; the one chosen for an update stays, whichever channel it is in. */
export function releasesInChannel(releases, channel, keepTag) {
  if (channel === "all") return releases;
  return releases.filter((release) => groupOf(release) === channel || (keepTag && release.tag === keepTag));
}

export function releaseView(release, catalogue) {
  const channel = CHANNELS.includes(release?.channel) ? release.channel : "unknown";
  const state = Object.hasOwn(UPGRADE_STATES, release?.upgrade_state) ? release.upgrade_state : null;
  return {
    tag: String(release?.tag || ""),
    channel,
    state,
    tone: state ? UPGRADE_STATES[state] : "c-idle",
    publishedAt: release?.published_at || null,
    build: buildView(release?.build),
    recommended: Boolean(release?.tag) && release.tag === catalogue?.default_release,
    running: Boolean(release?.active),
    selectable: release?.selectable !== false,
    installable: Boolean(release?.tag) && release.selectable !== false,
    note: noteView(release?.reason || release?.upgrade_warning),
  };
}

/**
 * What tells one rolling build from the next, as the menu names the running
 * one: its build number and short commit, and when it was built; null for a
 * build that names neither number nor commit.
 */
export function buildView(build) {
  if (!build || typeof build !== "object") return null;
  const facts = buildFacts({ version: "latest", revision: build.revision, build_serial: build.build_serial });
  if (!facts.serial && !facts.revision) return null;
  const builtAt = typeof build.created_at === "string" && build.created_at ? build.created_at : null;
  return { serial: facts.serial, revision: facts.revision.slice(0, 7), builtAt };
}

/** A build as one line: build number, short commit, the time ``when`` writes. */
export function buildText(view, t, when) {
  if (!view) return "";
  return [view.serial ? t("about.build", { serial: view.serial }) : "", view.revision, view.builtAt ? when(view.builtAt) : ""].filter(Boolean).join(" · ");
}

/** The build that runs, while it is the rolling build, which no version names. */
export function runningBuild(catalogue) {
  return catalogue?.running_rolling === true ? buildView(catalogue.running_build) : null;
}

/**
 * Why nothing is proposed, when nothing is: "rolling" on the rolling build,
 * which is never proposed and only chosen by hand, and "rollingCurrent" on the
 * rolling build the catalogue names as the newest, which is then not offered
 * again; "stable" on a stable
 * release with nothing newer; null when a release is proposed or neither holds.
 */
export function recommendationNote(catalogue, releases) {
  if (releases.some((release) => release.recommended)) return null;
  if (catalogue?.running_rolling === true) {
    return releases.some((release) => release.channel === "latest" && release.state === "already_current" && release.build && !release.selectable) ? "rollingCurrent" : "rolling";
  }
  return releases.some((release) => release.running && release.channel === "stable") ? "stable" : null;
}

/** The releases worth showing first: the recommended one and anything newer than what runs. */
export function releaseList(catalogue) {
  const releases = Array.isArray(catalogue?.releases) ? catalogue.releases : [];
  return releases.map((release) => releaseView(release, catalogue));
}

/**
 * Whether an update waits: the release the last listing proposed
 * (GET /api/admin/maintenance/updates, judged against what is installed) or a
 * newer InfluxDB the running release ships, also one held back for want of
 * memory. It lights the menu's Updates entry and decides nothing.
 */
export function updateWaits(known, influxPlan) {
  return known?.release?.state === "available" || Boolean(influxView(influxPlan)?.offered);
}

/** The menu's mark for Updates: a warning while an InfluxDB run needs looking at, else whether an update waits. */
export function updateMark(known, influxPlan) {
  if (influxNeedsAttention(influxView(influxPlan))) return "warning";
  return updateWaits(known, influxPlan) ? "info" : "";
}

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * What the About page says and where its links point: the project's own
 * copyright and license, the source of exactly the running version, and the
 * notices of everything the page itself was built from. Pure, so the node
 * tests can walk it.
 */

export const REPOSITORY = "https://github.com/basecubedev/ems-solarflow-api-control";
export const COPYRIGHT = "© 2026 basecubedev";
export const PROJECT_LICENSE = "AGPL-3.0-or-later";
/** The published documentation, the address zensical.toml's site_url names. */
export const DOCS_SITE = "https://basecubedev.github.io/ems-solarflow-api-control";
/** The issue form for a device that works, or does not. */
export const DEVICE_REPORT = `${REPOSITORY}/issues/new?template=device_compatibility_report.yml`;
/** The devices and setups the EMS supports, with what has been confirmed on real hardware. */
export const SUPPORTED_SETUPS = `${DOCS_SITE}/user/supported-setups.html`;
/** The community chat on Matrix: matrix.to lets any Matrix app join; tools/build_community_chat_qr.py draws its QR code. */
export const COMMUNITY_CHAT = "https://matrix.to/#/#ems-solarflow-api-control:matrix.org";
/** The same room as an Element link, which Element and Element X open directly on Android. */
export const COMMUNITY_CHAT_ELEMENT = "https://app.element.io/#/room/#ems-solarflow-api-control:matrix.org";
/** What Matrix is and how to join the chat. */
export const COMMUNITY_CHAT_GUIDE = `${DOCS_SITE}/user/community-chat.html`;
/** Questions, ideas and setups other users share: the Discussions on GitHub. */
export const DISCUSSIONS = `${REPOSITORY}/discussions`;
/** The issues on GitHub. */
export const ISSUES = `${REPOSITORY}/issues`;
/** A new issue: GitHub's choice of the bug report, the device report and the chat. */
export const NEW_ISSUE = `${REPOSITORY}/issues/new/choose`;

/**
 * The notice files every Modern build copies beside its bundle; an app adds
 * its own (the dashboard's uPlot, the Admin console's Vite preload helper).
 */
export const SHARED_NOTICES = Object.freeze([
  Object.freeze({ name: "Inter", license: "OFL-1.1", file: "/Inter.LICENSE" }),
  Object.freeze({ name: "Lucide", license: "ISC AND MIT", file: "/Lucide.LICENSE" }),
]);

/** The file the image build writes beside the bundle, naming the version and commit it was built from. */
export const BUILD_FILE = "/build.json";
/** The notices of every package Vite bundled, written by the build itself. */
export const BUNDLED_FILE = "/licenses.json";

const REVISION = /^[0-9a-f]{40}$/;
const RELEASE = /^v?\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/;
const DEVELOPMENT = /~dev\.([0-9a-f]{7,40})$/;
const NO_CHANNEL = new Set(["", "development", "local"]);

/** A full commit id that names a real commit, not the all-zero placeholder of a local build. */
export function knownRevision(value) {
  const revision = String(value || "").trim().toLowerCase();
  return REVISION.test(revision) && /[1-9a-f]/.test(revision) ? revision : "";
}

/**
 * The git ref the source links point at: the exact commit when the build named
 * one, the commit a development version carries (``0.0.0~dev.<sha>``), else
 * the release tag its version belongs to, else the main branch.
 */
export function sourceRef({ revision = "", version = "", tagPrefix = "v" } = {}) {
  const commit = knownRevision(revision);
  if (commit) return commit;
  const release = String(version || "").trim();
  const development = DEVELOPMENT.exec(release);
  if (development) return development[1];
  if (RELEASE.test(release)) return `${tagPrefix}${release.replace(/^v/, "")}`;
  return "main";
}

export function sourceLinks(ref) {
  const encoded = encodeURIComponent(ref).replaceAll("%2F", "/");
  return {
    tree: `${REPOSITORY}/tree/${encoded}`,
    license: `${REPOSITORY}/blob/${encoded}/LICENSE`,
    inventory: `${REPOSITORY}/blob/${encoded}/THIRD_PARTY_LICENSES.md`,
  };
}

/**
 * The version and commit a build file names, or nothing when the build wrote
 * none. A build of a channel rather than a release (``latest``) names the
 * channel as its version.
 */
export function buildFacts(value) {
  if (!value || typeof value !== "object") return { version: "", revision: "", serial: 0 };
  const version = String(value.version || "").trim();
  const channel = String(value.channel || "").trim();
  const serial = String(value.build_serial ?? "").trim();
  return {
    version: version && version !== "local" ? version : NO_CHANNEL.has(channel) ? "" : channel,
    revision: knownRevision(value.revision),
    serial: /^[1-9]\d*$/.test(serial) ? Number(serial) : 0,
  };
}

/**
 * What tells one build of an image from the next: everything its build file
 * names, or nothing for a file that names nothing, which no later build can
 * be told apart from.
 */
export function buildKey(value) {
  if (!value || typeof value !== "object") return "";
  const parts = ["version", "revision", "build_id", "build_serial", "channel"].map((key) => String(value[key] ?? "").trim());
  return parts.some(Boolean) ? parts.join("|") : "";
}

/**
 * The line that names the running build where the menu ends: a release by its
 * version; a build of ``latest``, which is always called latest, also by its
 * build number and short commit, so two of them can be told apart; a feature
 * build (``dev-…``) as dev and its short commit; nothing for a local build,
 * which names none.
 */
export function versionText(facts, t) {
  const version = String(facts?.version || "");
  if (!version) return "";
  if (version.startsWith("dev-")) return [t("about.dev"), facts.revision ? facts.revision.slice(0, 7) : ""].filter(Boolean).join(" · ");
  if (version !== "latest") return version;
  const parts = [t("about.latest")];
  if (facts.serial) parts.push(t("about.build", { serial: facts.serial }));
  if (facts.revision) parts.push(facts.revision.slice(0, 7));
  return parts.join(" · ");
}

/**
 * Every notice the page shows, in the order a reader looks for them: the
 * bundled packages as the build listed them, then the files beside the bundle.
 */
export function noticeEntries(bundled, files) {
  const packages = Array.isArray(bundled)
    ? bundled
        .filter((entry) => entry && typeof entry.name === "string")
        .map((entry) => ({
          name: entry.name,
          version: String(entry.version || ""),
          license: String(entry.identifier || entry.license || ""),
          text: String(entry.text || ""),
        }))
        .sort((a, b) => a.name.localeCompare(b.name))
    : [];
  const seen = new Set();
  return [...packages, ...files.map((entry) => ({ version: "", text: "", ...entry }))].filter((entry) => {
    const key = noticeKey(entry);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** One notice per package and version: the same name twice in a build is one entry, not a crash. */
export function noticeKey(entry) {
  return `${entry.name}@${entry.version}`;
}

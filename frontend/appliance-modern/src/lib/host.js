// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Readings of the host status the pages share: Docker, the Admin container,
 * the package updates and storage. Pure, derived from the backend payloads
 * alone, so the node tests can walk every state.
 */

/** The one reading of a daemon state: running, unavailable (not installed), stopped, or unknown when nothing was read. */
export function dockerCondition(daemonState) {
  if (!daemonState) return "unknown";
  if (daemonState === "running" || daemonState === "unavailable") return daemonState;
  // Asked and not answered in time: neither running nor stopped.
  if (daemonState === "unresponsive") return "unknown";
  return "stopped";
}

export function dockerTone(daemonState) {
  const condition = dockerCondition(daemonState);
  if (condition === "running") return "c-ok";
  if (condition === "unavailable") return "c-warn";
  return "c-fault";
}

export function daemonState(status) {
  return String((((status && status.docker) || {}).daemon || {}).state || "");
}

/** An unread daemon is not a stopped one. */
export function dockerStopped(status) {
  const condition = dockerCondition(daemonState(status));
  return condition === "stopped" || condition === "unavailable";
}

export function adminTransitionLive(status) {
  return ((((status && status.admin) || {}).transition || {}).state) === "live";
}

/** When a live Admin transition stops blocking by itself, in this browser's time; "" without a usable expiry. */
export function adminTransitionUntil(status) {
  const expires = String(((((status && status.admin) || {}).transition) || {}).expires_at || "");
  const parsed = new Date(expires);
  if (!expires || Number.isNaN(parsed.getTime())) return "";
  const pad = (part) => String(part).padStart(2, "0");
  return `${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

/**
 * Which Admin version actions this host can take now: unread, docker (the
 * daemon is down or absent), bootstrap (nothing deployed), missing (the
 * container is gone), live (Admin is replacing itself), ready.
 */
export function adminGate(status) {
  const admin = (status && status.admin) || {};
  if (admin.installed === undefined) return "unread";
  if (dockerStopped(status)) return "docker";
  // null: Docker answered but the container could not be inspected.
  if (admin.installed === null) return "unread";
  if (admin.bootstrap_required) return "bootstrap";
  if (!admin.installed) return "missing";
  if (adminTransitionLive(status)) return "live";
  return "ready";
}

/** The installed Admin version, or why there is none: unknown, unknownVersion, notInstalled. */
export function adminVersion(status) {
  const admin = (status && status.admin) || {};
  if (admin.installed === undefined || admin.installed === null || (!admin.installed && dockerStopped(status))) return { key: "admin.version.unknown" };
  if (admin.version) return { text: admin.version };
  return { key: admin.installed ? "admin.version.unknownVersion" : "admin.version.notInstalled" };
}

const UNKNOWN = Object.freeze({ key: "common.unknown", tone: "c-idle" });

/**
 * healthy, unhealthy or missing, and its tone; unknown while the agent could
 * not say, as when Docker does not run and cannot be asked (adminVersion).
 */
export function adminHealth(status) {
  const value = (status && status.admin) || {};
  if (value.installed === undefined || value.installed === null || (!value.installed && dockerStopped(status))) return UNKNOWN;
  if (!value.installed) return { key: "admin.health.missing", tone: "c-warn" };
  return value.healthy ? { key: "admin.health.healthy", tone: "c-ok" } : { key: "admin.health.unhealthy", tone: "c-fault" };
}

/** The EMS Admin container as inspected; nothing while Docker does not run, as its inspection then answers nothing. */
export function adminContainer(status) {
  return dockerStopped(status) ? {} : ((status && status.admin) || {}).container || {};
}

/** The configured EMS container, by the name the backend says is the EMS -- never by a name pattern. */
export function emsContainer(status) {
  const docker = (status && status.docker) || {};
  return (docker.containers || []).find((item) => item.name === docker.ems_container) || null;
}

/** The words and their order are the Admin console's, so a version reads the same on both surfaces. */
export const RELEASE_TRACKS = Object.freeze(["stable", "latest", "rc", "development"]);

/** Development builds are offered in Expert only, as the owner decided for the Manager. */
export const EXPERT_TRACKS = Object.freeze(["development"]);

/** An entry without a known track is shown with the least trusted group; Basic leaves the Expert tracks out. */
export function groupByTrack(items, expert = true) {
  return RELEASE_TRACKS.filter((track) => expert || !EXPERT_TRACKS.includes(track))
    .map((track) => ({
      track,
      items: (items || []).filter((item) => (RELEASE_TRACKS.includes(item.track) ? item.track : "development") === track),
    }))
    .filter((group) => group.items.length > 0);
}

/** Only an upgrade gets a button: an unknown direction may be the same image. */
export function latestVerdict(latest) {
  const direction = latest && latest.direction;
  if (direction === "upgrade") return { key: "updates.verdict.available", tone: "c-warn" };
  if (direction === "downgrade") return { key: "updates.verdict.newer", tone: "c-idle" };
  if (direction === "reinstall") return { key: "updates.verdict.current", tone: "c-ok" };
  return { key: "updates.verdict.uncomparable", tone: "c-idle" };
}

/** A failed check or a package manager needing recovery; a stale index is not one. */
export function updatesInDoubt(updates) {
  const value = updates || {};
  return value.error === "update_check_failed" || (value.package_manager || {}).healthy === false;
}

/**
 * Whether Basic shows the Updates page's detail sections unfolded: what the
 * owner has to see without asking for it. A Manager install still being
 * judged, judged other than confirmed or one whose verdict cannot be read; a
 * package dpkg still holds; EMS Admin missing, being replaced or without
 * Docker; a failed check, a package manager needing recovery, or updates
 * held back for a manual install.
 */
export function updateDetailsNeeded({ rights = {}, verdict = {}, recovery = null, gate = "", updates = {} } = {}) {
  if (rights.inFlight || rights.unreadable || rights.expiredUnjudged) return true;
  if (verdict.settled && verdict.verdict !== "confirmed") return true;
  if (recovery) return true;
  if (["missing", "live", "docker"].includes(gate)) return true;
  return updatesInDoubt(updates) || ((updates || {}).manual_updates || []).length > 0;
}

export function securityUpdatesOffered(updates) {
  return Number((updates || {}).security_count) > 0 && !updatesInDoubt(updates);
}

/**
 * The operating system tiles: a field the agent did not send is unknown,
 * never up to date or broken, and the counts of a check that did not finish
 * are no counts. The security pill is not certain while systemVerdict puts
 * the counts in doubt.
 */
export function osTiles(updates) {
  const value = updates || {};
  const failed = value.error === "update_check_failed";
  const count = (field) => (failed || value[field] === undefined ? null : value[field]);
  const flag = (field) => (failed || typeof value[field] !== "boolean" ? null : value[field]);
  const manager = (value.package_manager || {}).healthy;
  let security = { key: "overview.upToDate", tone: "c-ok" };
  if (value.security_count === undefined) security = UNKNOWN;
  else if (updatesInDoubt(value)) security = { key: "os.notCertain", tone: "c-warn" };
  else if (Number(value.security_count) > 0) security = { key: "os.recommended", tone: "c-warn" };
  return {
    securityCount: count("security_count"),
    normalCount: count("normal_count"),
    kernel: flag("kernel_update"),
    firmware: flag("firmware_update"),
    security,
    reboot: typeof value.reboot_required !== "boolean" ? UNKNOWN : value.reboot_required ? { key: "os.rebootRequired", tone: "c-warn" } : { key: "os.rebootNotRequired", tone: "c-ok" },
    manager: typeof manager !== "boolean" ? UNKNOWN : manager ? { key: "os.healthy", tone: "c-ok" } : { key: "os.needsRecovery", tone: "c-fault" },
  };
}

/**
 * The operating system's verdict: unknown, a finding that puts the counts in
 * doubt, security updates waiting, a stale index, or up to date.
 */
export function systemVerdict(updates, findings) {
  const value = updates || {};
  if (value.security_count === undefined) return { key: "updates.os.unknown", tone: "c-idle" };
  const ofUpdates = (findings || []).filter((item) => item.section === "updates" && item.code !== "security_updates_pending");
  const stale = ofUpdates.find((item) => item.code === "package_index_stale");
  if (updatesInDoubt(value)) {
    const doubt = ofUpdates.find((item) => item !== stale);
    return { finding: doubt || null, key: doubt ? null : "updates.os.doubt", tone: doubt && doubt.severity === "error" ? "c-fault" : "c-warn" };
  }
  if (Number(value.security_count) > 0) return { key: "updates.os.security", tone: "c-warn" };
  if (stale) return { finding: stale, tone: "c-warn" };
  if (Number(value.normal_count) > 0) return { key: "updates.os.noSecurity", tone: "c-ok" };
  return { key: "updates.os.current", tone: "c-ok" };
}

/** Days when the index is a day old or more, else hours; null when nobody knows. */
export function indexAge(updates) {
  const raw = (updates || {}).index_age_seconds;
  const seconds = raw === null || raw === undefined ? NaN : Number(raw);
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  const days = Math.floor(seconds / 86400);
  if (days >= 1) return { unit: "day", count: days };
  return { unit: "hour", count: Math.floor(seconds / 3600) };
}

/** The index age in words: unknown while the counts are known and its age is not, else nothing. */
export function indexAgeWords(updates) {
  const age = indexAge(updates);
  if (age) return { key: `unit.${age.unit}Old`, count: age.count };
  return (updates || {}).security_count === undefined ? null : { key: "common.unknown" };
}

/**
 * Megabytes are what the host reports and gigabytes are what a person reads:
 * whole gigabytes from 10 GB, one decimal below. Null for no reading.
 */
export function gigabytes(megabytes) {
  const value = Number(megabytes);
  if (!value || value < 0) return null;
  return value >= 10240 ? { value: Math.round(value / 1024), digits: 0 } : { value: value / 1024, digits: 1 };
}

/** The swap areas the host reports, in the words the memory card has for each. */
export const SWAP_KINDS = Object.freeze(["zram", "file", "partition"]);

/**
 * An amount of memory or swap as a person reads it: megabytes below one
 * gigabyte, where a tenth of a gigabyte would hide what a 1 GB board holds in
 * swap, and gigabytes from there. Zero is an amount; null for no reading.
 */
export function memoryAmount(megabytes) {
  if (megabytes === null || megabytes === undefined || megabytes === "") return null;
  const value = Number(megabytes);
  if (!Number.isFinite(value) || value < 0) return null;
  return value < 1024 ? { value: Math.round(value), digits: 0, unit: "MB" } : { ...gigabytes(value), unit: "GB" };
}

/**
 * The swap areas that are on, in the order the kernel fills them, each with
 * what it holds of its size. Null when the host could not read them; empty
 * when no swap is on.
 */
export function swapAreas(memory) {
  const areas = memory?.swap?.areas;
  if (!Array.isArray(areas)) return null;
  return areas
    .filter((area) => SWAP_KINDS.includes(area?.kind))
    .map((area) => ({ kind: area.kind, used_mb: area.used_mb, size_mb: area.size_mb }));
}

/**
 * A session limit in the largest unit it divides into exactly: 5400 seconds
 * rounded to "2 hours" would hide half an hour of a session that ends at 90
 * minutes.
 */
export function exactDuration(seconds) {
  const total = Number(seconds);
  if (!total || total < 0 || total !== Math.floor(total)) return null;
  if (total >= 86400 && total % 86400 === 0) return { unit: "day", count: total / 86400 };
  if (total >= 3600 && total % 3600 === 0) return { unit: "hour", count: total / 3600 };
  if (total >= 60 && total % 60 === 0) return { unit: "minute", count: total / 60 };
  return { unit: "second", count: total };
}

/** The WLAN radio as one word key: off by its hardware switch, off in NetworkManager, on; "" when unknown. */
export function wifiRadio(network) {
  const radio = (network && network.wifi_radio) || {};
  if (radio.hardware === "disabled") return "network.radioOffHardware";
  if (radio.software === "disabled") return "network.radioOffSoftware";
  if (radio.hardware === "enabled" && radio.software === "enabled") return "network.radioOn";
  return "";
}

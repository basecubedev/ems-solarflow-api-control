// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * What the demo answers the dashboard's requests with: the answers of the
 * local preview that scripts/build_dashboard_demo.py wrote out, looked up by
 * the same key it wrote them under. A change is never made: every write is
 * refused in words, with a status the dashboard does not read as an ended
 * session. Signing out and in again works, on the page only. Pure but for the
 * session it is handed, so the node tests can walk it.
 */

export const REFUSED = "demo_read_only";
export const NOT_IN_DEMO = "demo_not_available";

const TEXTS = Object.freeze({
  [REFUSED]: {
    en: "This is a demo: nothing is saved.",
    de: "Das ist eine Demo: Es wird nichts gespeichert.",
    nl: "Dit is een demo: er wordt niets opgeslagen.",
    fr: "Ceci est une démo : rien n’est enregistré.",
  },
  [NOT_IN_DEMO]: {
    en: "Not in the demo: this needs a running EMS.",
    de: "Nicht in der Demo: Dafür braucht es ein laufendes EMS.",
    nl: "Niet in de demo: hiervoor is een draaiend EMS nodig.",
    fr: "Pas dans la démo : il faut un EMS en marche.",
  },
});

/**
 * Reads the demo cannot answer from files, because the EMS computes them from
 * what was typed or packs them on request. Each says so where its page shows
 * the server's words; the battery calculator says the EMS does not answer, the
 * support bundle that it failed.
 */
const COMPUTED = Object.freeze(["/api/forecast/calculator", "/api/diagnose/support-bundle", "/api/schedule/preview"]);

/** Reads the dashboard sends as a POST, answered from the build's files by the backup they name. */
const READS_BY_FILE = Object.freeze(["/api/maintenance/backups/inspect", "/api/maintenance/backups/restore-plan"]);

/** The forecast views' parameters, and the range the preview takes when none is given. */
const FORECAST_PARAMS = Object.freeze({
  today: { names: [] },
  unused: { names: [] },
  weather: { names: ["range"], defaults: { range: "48h" } },
  accuracy: { names: ["range"], defaults: { range: "30d" } },
  efficiency: { names: ["range"], defaults: { range: "30d" } },
  plant: { names: ["device", "input"] },
});

/** The dashboard's default series when it names none the history knows, as the preview answers. */
const DEFAULT_SERIES = Object.freeze(["pv", "output", "battery"]);

export function text(code, lang) {
  const entry = TEXTS[code];
  return entry[lang] || entry.en;
}

/** The key the build wrote an answer under: the path, then the parameters that matter in name order. */
export function requestKey(pathname, params = {}) {
  const pairs = Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== "");
  pairs.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  const search = new URLSearchParams(pairs).toString();
  return search ? `${pathname}?${search}` : pathname;
}

function forecastKeys(params) {
  const view = params.get("view") || "today";
  const known = FORECAST_PARAMS[view];
  if (!known) return [];
  const chosen = { view };
  for (const name of known.names) chosen[name] = params.get(name) || known.defaults?.[name];
  const keys = [requestKey("/api/forecast/series", chosen)];
  if (known.defaults) keys.push(requestKey("/api/forecast/series", { view, ...known.defaults }));
  if (view === "plant") keys.push(requestKey("/api/forecast/series", { view }));
  return keys;
}

function lookupKeys(pathname, params) {
  if (pathname === "/api/forecast/series") return forecastKeys(params);
  if (pathname === "/api/diagnose") return [requestKey(pathname, { profile: params.get("profile") })];
  return [pathname];
}

/** The history's answer for the series asked for, from all of the day's series. */
export function seriesAnswer(all, params) {
  const asked = (params.get("series") || "").split(",").filter(Boolean);
  const known = asked.filter((id) => Object.hasOwn(all.series || {}, id));
  const ids = known.length ? known : DEFAULT_SERIES.filter((id) => Object.hasOwn(all.series || {}, id));
  return {
    ...all,
    range: params.get("range") || "24h",
    series: Object.fromEntries(ids.map((id) => [id, all.series[id]])),
    meta: { ...(all.meta || {}), point_count: (all.time || []).length },
  };
}

/** The log lines after the cursor a reader already has, as the preview answers. */
export function logsAnswer(logs, params) {
  const after = Number.parseInt(params.get("after") || "0", 10) || 0;
  return { ...logs, lines: (logs.lines || []).filter((line) => Number(line.seq) > after) };
}

function merged(base, change) {
  if (!change || typeof change !== "object" || Array.isArray(change) || !base || typeof base !== "object" || Array.isArray(base)) return change;
  const out = { ...base };
  for (const [key, value] of Object.entries(change)) out[key] = merged(base[key], value);
  return out;
}

/**
 * The live snapshot of the day at the demo's clock: one frame every
 * step_seconds from the start, each the base with what changed, the frames
 * played again from the first once they are through; stamped with the clock
 * so it never reads as stale.
 */
export function liveAnswer(live, nowMs) {
  const count = live.frames.length;
  const index = Math.floor((nowMs - Date.parse(live.start)) / 1000 / live.step_seconds);
  const frame = live.frames[((index % count) + count) % count];
  return { ...merged(live.base, frame), timestamp: new Date(nowMs).toISOString() };
}

/**
 * The day's file as answers looks it up: each answer under the key of its
 * path and parameters, built here, so the build and the page cannot encode a
 * parameter differently.
 */
export function indexed(file) {
  const responses = {};
  for (const entry of file.answers || []) responses[requestKey(entry.path, entry.params || {})] = entry.body;
  return { now: file.now, live: file.live, series: file.series, auth: file.auth, responses, session: { signedIn: true } };
}

function sessionAnswer(data, pathname) {
  if (pathname === "/api/auth/logout") data.session.signedIn = false;
  if (pathname === "/api/auth/login") data.session.signedIn = true;
  if (pathname === "/api/auth/login") return { status: 200, body: data.auth.signedIn };
  return { status: 200, body: { ok: true } };
}

const SESSION = Object.freeze(["/api/auth/login", "/api/auth/logout", "/api/auth/refresh"]);

/**
 * The answer to one request: ``{ status, body }``. data is the day's file
 * as indexed returns it, method, url and the parsed JSON body the request's,
 * nowMs the demo's clock, lang the page's.
 */
export function answer(data, { method = "GET", url, body = null, nowMs, lang = "en" }) {
  const { pathname, searchParams } = url;
  const verb = String(method).toUpperCase();
  if (COMPUTED.includes(pathname)) return { status: 409, body: { error: NOT_IN_DEMO, message: text(NOT_IN_DEMO, lang) } };
  if (SESSION.includes(pathname) && verb === "POST") return sessionAnswer(data, pathname);
  if (READS_BY_FILE.includes(pathname) && verb === "POST") {
    const key = requestKey(pathname, { file: body?.file });
    if (Object.hasOwn(data.responses, key)) return { status: 200, body: data.responses[key] };
    return { status: 409, body: { error: NOT_IN_DEMO, message: text(NOT_IN_DEMO, lang) } };
  }
  if (verb !== "GET" && verb !== "HEAD") return { status: 409, body: { error: REFUSED, message: text(REFUSED, lang) } };
  if (pathname === "/api/auth/status") return { status: 200, body: data.session.signedIn ? data.auth.signedIn : data.auth.signedOut };
  if (pathname === "/api/history/series") return { status: 200, body: seriesAnswer(data.series.history, searchParams) };
  if (pathname === "/api/analytics/series") return { status: 200, body: seriesAnswer(data.series.analytics, searchParams) };
  if (pathname === "/api/live") return { status: 200, body: liveAnswer(data.live, nowMs) };
  if (pathname === "/api/logs") return { status: 200, body: logsAnswer(data.responses["/api/logs"], searchParams) };
  for (const key of lookupKeys(pathname, searchParams)) {
    if (Object.hasOwn(data.responses, key)) return { status: 200, body: data.responses[key] };
  }
  return { status: 404, body: { error: "not_found" } };
}

/** Whether a request is one the demo answers itself: the EMS's API. */
export function isApi(url, origin) {
  return url.origin === origin && url.pathname.startsWith("/api/");
}

/** The root file an installed build carries and the demo does not: answered as missing on the page. */
export const NOT_SHIPPED = Object.freeze(["/build.json"]);

/**
 * A root file the page reads as /name (the licence notices), which the demo
 * serves beside its own page instead, or null for any other address.
 */
export function besidePage(url, origin, base) {
  if (url.origin !== origin || !/^\/[A-Za-z0-9._-]+$/.test(url.pathname)) return null;
  return new URL(`.${url.pathname}${url.search}`, base);
}

/**
 * A Date that reads the demo's clock: the demo's instant at the start, then
 * running on. A Date for a given time is the real one.
 */
export function heldDate(RealDate, startMs, realNow = () => RealDate.now()) {
  const offset = startMs - realNow();
  const now = () => realNow() + offset;
  function DemoDate(...args) {
    if (!new.target) return new RealDate(now()).toString();
    return args.length ? new RealDate(...args) : new RealDate(now());
  }
  DemoDate.prototype = RealDate.prototype;
  DemoDate.now = now;
  DemoDate.parse = RealDate.parse;
  DemoDate.UTC = RealDate.UTC;
  return DemoDate;
}

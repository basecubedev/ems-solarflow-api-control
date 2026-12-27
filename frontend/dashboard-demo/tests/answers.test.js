// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { NOT_IN_DEMO, NOT_SHIPPED, REFUSED, answer, besidePage, heldDate, indexed, isApi, requestKey } from "../answers.js";
import { QUIET_REFUSALS } from "../../dashboard-modern/src/lib/errors.js";

const NOW = Date.parse("2026-10-21T10:30:00Z");
const ORIGIN = "https://example.github.io";
const BASE = new URL(`${ORIGIN}/project/demo/`);

const FILE = {
  now: "2026-10-21T10:30:00Z",
  live: {
    start: "2026-10-21T10:30:00Z",
    step_seconds: 20,
    base: { timestamp: "2026-10-21T10:30:00+00:00", grid_power_w: -5, pv_total_w: 900, devices: { WR1: { soc: 99, output_w: 800 }, WR2: { soc: 18 } } },
    frames: [{}, { pv_total_w: 300, devices: { WR1: { output_w: 300 } } }, { grid_power_w: 1200 }],
  },
  auth: { signedIn: { authenticated: true, csrf_token: "demo" }, signedOut: { authenticated: false, csrf_token: null } },
  answers: [
    { path: "/api/runtime", params: {}, body: { system: { enabled: true } } },
    { path: "/api/maintenance/backups/inspect", params: { file: "config.tar.gz" }, body: { name: "config.tar.gz", manifest_available: true } },
    { path: "/api/maintenance/backups/restore-plan", params: { file: "config.tar.gz" }, body: { file: "config.tar.gz", actions: [] } },
    { path: "/api/logs", params: {}, body: { lines: [{ seq: 1 }, { seq: 2 }, { seq: 3 }], cursor: 3 } },
    { path: "/api/diagnose", params: { profile: "control" }, body: { profile: "control" } },
    { path: "/api/forecast/series", params: { view: "today" }, body: { view: "today" } },
    { path: "/api/forecast/series", params: { view: "weather", range: "48h" }, body: { view: "weather", range: "48h" } },
    { path: "/api/forecast/series", params: { view: "weather", range: "7d" }, body: { view: "weather", range: "7d" } },
    { path: "/api/forecast/series", params: { view: "plant" }, body: { view: "plant", device: "Roof East" } },
    { path: "/api/forecast/series", params: { view: "plant", device: "Roof South", input: "total" }, body: { view: "plant", device: "Roof South" } },
  ],
  series: {
    history: { source: "sqlite", time: [1, 2], series: { pv: [10, 20], output: [5, 6], battery: [1, 2], "soc@WR1": [50, 51] }, meta: { point_count: 2 } },
    analytics: { source: "influxdb", time: [1, 2], series: { pv: [10, 20], output: [5, 6], battery: [1, 2] }, meta: { point_count: 2 } },
  },
};
const fresh = () => indexed(structuredClone(FILE));
const DATA = fresh();

const ask = (path, method = "GET", lang = "en", data = DATA, body = null) => answer(data, { method, url: new URL(path, ORIGIN), body, nowMs: NOW + 5000, lang });

test("the key of a request is its path, then the parameters that are set, in name order", () => {
  assert.equal(requestKey("/api/live"), "/api/live");
  assert.equal(requestKey("/api/forecast/series", { view: "plant", input: "PV 1", device: "Roof East", empty: "" }), "/api/forecast/series?device=Roof+East&input=PV+1&view=plant");
});

test("a read the build wrote out is answered with it", () => {
  assert.deepEqual(ask("/api/runtime"), { status: 200, body: { system: { enabled: true } } });
  assert.equal(ask("/api/auth/status").body.authenticated, true);
  assert.deepEqual(ask("/api/diagnose?profile=control").body, { profile: "control" });
});

const live = (offsetMs) => answer(DATA, { url: new URL("/api/live", ORIGIN), nowMs: NOW + offsetMs }).body;

test("the live snapshot is the day's frame at the demo's clock, stamped with it so it never reads as stale", () => {
  assert.equal(live(5000).timestamp, new Date(NOW + 5000).toISOString());
  assert.equal(live(5000).pv_total_w, 900);
  assert.equal(live(25000).pv_total_w, 300);
  assert.equal(live(45000).grid_power_w, 1200);
  assert.equal(live(45000).pv_total_w, 900);
});

test("a frame changes only what it names, inside the devices too", () => {
  assert.deepEqual(live(25000).devices, { WR1: { soc: 99, output_w: 300 }, WR2: { soc: 18 } });
  assert.deepEqual(DATA.live.base.devices.WR1, { soc: 99, output_w: 800 });
});

test("the frames play again from the first once they are through, and before the start too", () => {
  assert.equal(live(60000).pv_total_w, 900);
  assert.equal(live(85000).pv_total_w, 300);
  assert.equal(live(-15000).grid_power_w, 1200);
});

test("the history answers the series asked for, and the default three when it knows none of them", () => {
  assert.deepEqual(Object.keys(ask("/api/history/series?series=soc%40WR1,pv&range=7d").body.series), ["soc@WR1", "pv"]);
  assert.equal(ask("/api/history/series?series=soc%40WR1&range=7d").body.range, "7d");
  assert.deepEqual(Object.keys(ask("/api/history/series?series=nothing").body.series), ["pv", "output", "battery"]);
  assert.equal(ask("/api/analytics/series?series=pv").body.source, "influxdb");
});

test("the logs answer only the lines after the reader's cursor", () => {
  assert.deepEqual(ask("/api/logs").body.lines.map((line) => line.seq), [1, 2, 3]);
  assert.deepEqual(ask("/api/logs?after=2&level=INFO").body.lines.map((line) => line.seq), [3]);
  assert.equal(ask("/api/logs?after=3").body.cursor, 3);
});

test("a forecast view is answered by the parameters it has, a range it does not know by its default", () => {
  assert.equal(ask("/api/forecast/series?view=today&device=Roof+East").body.view, "today");
  assert.equal(ask("/api/forecast/series?view=weather&range=7d").body.range, "7d");
  assert.equal(ask("/api/forecast/series?view=weather").body.range, "48h");
  assert.equal(ask("/api/forecast/series?view=weather&range=99y").body.range, "48h");
  assert.equal(ask("/api/forecast/series?view=plant&device=Roof+South&input=total").body.device, "Roof South");
  assert.equal(ask("/api/forecast/series?view=plant&device=Nowhere").body.device, "Roof East");
  assert.equal(ask("/api/forecast/series?view=nowhere").status, 404);
});

test("every change is refused in the page's language, with a status the dashboard does not read as an ended session", () => {
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    const { status, body } = ask("/api/runtime", method);
    assert.equal(status, 409, method);
    assert.equal(body.error, REFUSED);
  }
  assert.equal(ask("/api/schedule/rules", "POST", "de").body.message, "Das ist eine Demo: Es wird nichts gespeichert.");
  assert.equal(ask("/api/maintenance/backups/restore", "POST", "xx").body.message, "This is a demo: nothing is saved.");
});

test("the demo starts signed in; signing out and in again works on the page, and a refresh keeps the session", () => {
  const data = fresh();
  assert.equal(ask("/api/auth/status", "GET", "en", data).body.authenticated, true);
  assert.deepEqual(ask("/api/auth/refresh", "POST", "en", data), { status: 200, body: { ok: true } });
  assert.equal(ask("/api/auth/logout", "POST", "en", data).status, 200);
  assert.deepEqual(ask("/api/auth/status", "GET", "en", data).body, { authenticated: false, csrf_token: null });
  assert.deepEqual(ask("/api/auth/login", "POST", "en", data, { password: "anything" }), { status: 200, body: { authenticated: true, csrf_token: "demo" } });
  assert.equal(ask("/api/auth/status", "GET", "en", data).body.authenticated, true);
});

test("a backup's details and its restore plan are read from the build's files by the backup they name", () => {
  assert.equal(ask("/api/maintenance/backups/inspect", "POST", "en", DATA, { file: "config.tar.gz" }).body.manifest_available, true);
  assert.equal(ask("/api/maintenance/backups/restore-plan", "POST", "en", DATA, { file: "config.tar.gz", password: null }).body.file, "config.tar.gz");
  const unknown = ask("/api/maintenance/backups/inspect", "POST", "en", DATA, { file: "other.tar.gz" });
  assert.equal(unknown.status, 409);
  assert.equal(unknown.body.error, NOT_IN_DEMO);
});

test("a read the EMS computes from what was typed or packs on request says it needs a running EMS", () => {
  for (const [path, method] of [["/api/forecast/calculator?kwh=5", "GET"], ["/api/diagnose/support-bundle", "GET"], ["/api/schedule/preview", "POST"]]) {
    const { status, body } = ask(path, method, "nl");
    assert.equal(status, 409, path);
    assert.equal(body.error, NOT_IN_DEMO);
    assert.equal(body.message, "Niet in de demo: hiervoor is een draaiend EMS nodig.");
  }
});

test("the build file an installed system carries is one the demo does not ship", () => {
  assert.deepEqual(NOT_SHIPPED, ["/build.json"]);
});

test("a read the demo has no answer for is not found, as on the preview", () => {
  assert.deepEqual(ask("/api/nowhere"), { status: 404, body: { error: "not_found" } });
});

test("only the EMS's API on the page's own origin is answered by the demo", () => {
  assert.ok(isApi(new URL("/api/live", ORIGIN), ORIGIN));
  assert.ok(!isApi(new URL("/project/demo/demo-data/normal.json", ORIGIN), ORIGIN));
  assert.ok(!isApi(new URL("https://elsewhere.example/api/live"), ORIGIN));
});

test("a root file the page reads by its absolute name is read beside the demo's page", () => {
  assert.equal(besidePage(new URL("/licenses.json", ORIGIN), ORIGIN, BASE).href, `${ORIGIN}/project/demo/licenses.json`);
  assert.equal(besidePage(new URL("/Inter.LICENSE?x=1", ORIGIN), ORIGIN, BASE).href, `${ORIGIN}/project/demo/Inter.LICENSE?x=1`);
  assert.equal(besidePage(new URL("/project/demo/assets/demo.js", ORIGIN), ORIGIN, BASE), null);
  assert.equal(besidePage(new URL("https://elsewhere.example/licenses.json"), ORIGIN, BASE), null);
});

test("the demo's Date starts at its instant and runs on, while a given time stays that time", () => {
  let real = 1_000_000;
  const DemoDate = heldDate(Date, NOW, () => real);
  assert.equal(DemoDate.now(), NOW);
  assert.equal(new DemoDate().getTime(), NOW);
  real += 2500;
  assert.equal(DemoDate.now(), NOW + 2500);
  assert.equal(new DemoDate(0).getTime(), 0);
  assert.equal(new DemoDate("2020-01-01T00:00:00Z").getTime(), Date.parse("2020-01-01T00:00:00Z"));
  assert.ok(new DemoDate() instanceof Date);
  assert.ok(new Date(0) instanceof DemoDate);
  assert.equal(typeof DemoDate(), "string");
  assert.equal(DemoDate.UTC(2020, 0, 1), Date.UTC(2020, 0, 1));
});

test("every refusal the demo gives by design is one the dashboard says as information, and no other", () => {
  assert.deepEqual([...QUIET_REFUSALS].sort(), [NOT_IN_DEMO, REFUSED].sort());
});

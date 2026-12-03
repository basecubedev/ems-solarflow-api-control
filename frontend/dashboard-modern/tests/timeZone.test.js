// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { zoneHint } from "../src/lib/timeZone.js";

test("a known zone says nothing, wherever the browser is", () => {
  assert.equal(zoneHint({ zone: "Europe/Berlin", source: "setting", next_start: null }, "Asia/Bangkok"), null);
  assert.equal(zoneHint({ zone: "Europe/Berlin", source: "host", next_start: null }, "Asia/Bangkok"), null);
  assert.equal(zoneHint({ zone: "Asia/Bangkok", source: "environment", next_start: null }, "Europe/Berlin"), null);
});

test("UTC only because nothing named a zone offers the browser's", () => {
  assert.deepEqual(zoneHint({ zone: "UTC", source: "environment", next_start: null }, "Europe/Berlin"), { kind: "unknown", browser: "Europe/Berlin" });
  assert.equal(zoneHint({ zone: "UTC", source: "environment", next_start: null }, "UTC"), null);
  assert.equal(zoneHint({ zone: "UTC", source: "setting", next_start: null }, "Europe/Berlin"), null);
  assert.deepEqual(zoneHint({ zone: "Etc/UTC", source: "host", next_start: null }, "Europe/Berlin"), { kind: "unknown", browser: "Europe/Berlin" });
});

test("a zone waiting for the next start is named", () => {
  assert.deepEqual(zoneHint({ zone: "UTC", source: "environment", next_start: "Europe/Berlin" }, "Europe/Berlin"), { kind: "next", zone: "Europe/Berlin" });
});

test("no answer says nothing", () => {
  assert.equal(zoneHint(null, "Europe/Berlin"), null);
  assert.equal(zoneHint({}, "Europe/Berlin"), null);
});

test("the browser's zone is offered by the name the zone database keeps now", async () => {
  const { browserZone } = await import("../src/lib/timeZone.js");
  const real = Intl.DateTimeFormat;
  globalThis.Intl.DateTimeFormat = function () {
    return { resolvedOptions: () => ({ timeZone: "Asia/Calcutta" }) };
  };
  try {
    assert.equal(browserZone(), "Asia/Kolkata");
  } finally {
    globalThis.Intl.DateTimeFormat = real;
  }
});

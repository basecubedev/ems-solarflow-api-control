// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "../../shared/lib/api.js";
import { refusalTone } from "../src/lib/errors.js";

test("a refusal by design is said as information, every other write that did not happen as a fault", () => {
  assert.equal(refusalTone(new ApiError(409, { error: "demo_read_only", message: "This is a demo: nothing is saved." })), "info");
  assert.equal(refusalTone(new ApiError(409, { error: "demo_not_available" })), "info");
  assert.equal(refusalTone({ payload: { error: "demo_read_only" } }), "info");
  assert.equal(refusalTone(new ApiError(409, { error: "maintenance_busy" })), "fault");
  assert.equal(refusalTone(new ApiError(500, null)), "fault");
  assert.equal(refusalTone(new TypeError("Failed to fetch")), "fault");
  assert.equal(refusalTone(null), "fault");
});

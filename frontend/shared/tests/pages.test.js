// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { shownBar } from "../shell/pages.js";

test("with every page shown the bar is the chosen one", () => {
  assert.deepEqual(shownBar(["overview", "energy", "status", "updates"], ["overview", "devices", "energy", "status", "assistant", "updates"], 4), ["overview", "energy", "status", "updates"]);
});

test("a chosen page kept out of the menu leaves the bar, and shown pages fill it in menu order", () => {
  const shown = ["status", "assistant", "updates", "settings", "services"];
  assert.deepEqual(shownBar(["overview", "energy", "status", "updates"], shown, 4), ["status", "updates", "assistant", "settings"]);
  assert.deepEqual(shownBar(["overview", "devices", "energy", "status"], shown, 4), ["status", "assistant", "updates", "settings"]);
});

test("fewer shown pages than slots make a shorter bar, never an empty slot or a repeat", () => {
  assert.deepEqual(shownBar(["overview", "energy", "status", "updates"], ["status", "updates"], 4), ["status", "updates"]);
  assert.deepEqual(shownBar([], [], 4), []);
});

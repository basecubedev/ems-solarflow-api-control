// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { ADD_DEVICE_GROUPS, NOT_ADDED_HERE } from "../src/lib/addDevice.js";
import { DEVICE_KINDS } from "../src/lib/settings.js";
import { STRINGS } from "../src/i18n/strings.js";

const entries = ADD_DEVICE_GROUPS.flatMap((group) => group.entries);

test("Add a device offers every device kind the editor knows once, but the one it does not add here", () => {
  const offered = entries.map((entry) => entry.kind);
  assert.equal(new Set(offered).size, offered.length);
  assert.deepEqual([...offered, ...NOT_ADDED_HERE].sort(), [...DEVICE_KINDS].sort());
});

test("every group and entry of Add a device has its words, an entry its line on what it is", () => {
  const ids = entries.map((entry) => entry.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const group of ADD_DEVICE_GROUPS) assert.ok(STRINGS[`devices.addDevice.group.${group.id}`], group.id);
  for (const id of ids) {
    assert.ok(STRINGS[`devices.addDevice.${id}`], id);
    assert.ok(STRINGS[`devices.addDevice.${id}.hint`], `${id}.hint`);
  }
});

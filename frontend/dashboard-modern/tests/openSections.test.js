// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { OPEN_SECTIONS_KEY, forgetOpenSections, keepOpen, keptOpen, readOpenSections } from "../src/lib/openSections.js";

function memoryStorage(initial = {}) {
  const items = new Map(Object.entries(initial));
  return {
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => items.set(key, String(value)),
    removeItem: (key) => items.delete(key),
    items,
  };
}

test("a browser keeps each device's sections apart, open and closed alike", () => {
  const storage = memoryStorage();
  keepOpen("WR1", "values", true, storage);
  keepOpen("WR1", "assist", false, storage);
  keepOpen("WR2", "diagnosis", true, storage);
  const kept = readOpenSections(storage);
  assert.equal(keptOpen(kept, "WR1", "values"), true);
  assert.equal(keptOpen(kept, "WR1", "assist"), false);
  assert.equal(keptOpen(kept, "WR2", "diagnosis"), true);
  assert.equal(keptOpen(kept, "WR2", "values"), undefined);
  assert.equal(keptOpen(kept, "WR3", "values"), undefined);
  assert.deepEqual(JSON.parse(storage.items.get(OPEN_SECTIONS_KEY)), { WR1: { values: true, assist: false }, WR2: { diagnosis: true } });
});

test("the key carries the Modern prefix every browser choice of the dashboard has", () => {
  assert.match(OPEN_SECTIONS_KEY, /^ems-modern\./);
});

test("what the browser cannot read keeps nothing and is written over", () => {
  for (const stored of ["{", "[]", "null", "7", JSON.stringify({ WR1: ["values"] }), JSON.stringify({ WR1: { values: "yes" } })]) {
    const storage = memoryStorage({ [OPEN_SECTIONS_KEY]: stored });
    assert.equal(keptOpen(readOpenSections(storage), "WR1", "values"), undefined, stored);
    keepOpen("WR1", "values", true, storage);
    assert.equal(keptOpen(readOpenSections(storage), "WR1", "values"), true, stored);
  }
});

test("a device named after an object's own parts is kept like any other", () => {
  const storage = memoryStorage();
  assert.equal(keptOpen(readOpenSections(storage), "__proto__", "values"), undefined);
  assert.equal(keptOpen(readOpenSections(storage), "constructor", "values"), undefined);
  keepOpen("constructor", "values", true, storage);
  assert.equal(keptOpen(readOpenSections(storage), "constructor", "values"), true);
  assert.equal({}.constructor, Object);
});

test("forgetting removes what the browser kept, and a refusing storage neither throws nor keeps", () => {
  const storage = memoryStorage();
  keepOpen("WR1", "values", true, storage);
  assert.equal(forgetOpenSections(storage), true);
  assert.equal(storage.items.has(OPEN_SECTIONS_KEY), false);
  const refusing = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); }, removeItem: () => { throw new Error("denied"); } };
  assert.deepEqual(readOpenSections(refusing), {});
  assert.deepEqual(keepOpen("WR1", "values", true, refusing), {});
  assert.equal(forgetOpenSections(refusing), false);
});

test("a browser that blocks site data, so that even reading localStorage throws, keeps nothing and throws nothing", () => {
  const before = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", { configurable: true, get: () => { throw new Error("SecurityError: access denied"); } });
  try {
    assert.deepEqual(readOpenSections(), {});
    assert.deepEqual(keepOpen("WR1", "values", true), {});
    assert.equal(forgetOpenSections(), false);
  } finally {
    if (before) Object.defineProperty(globalThis, "localStorage", before);
    else delete globalThis.localStorage;
  }
});

test("without a storage named, the browser's own is used", () => {
  const before = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const storage = memoryStorage();
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: storage });
  try {
    keepOpen("WR1", "values", true);
    assert.equal(keptOpen(readOpenSections(), "WR1", "values"), true);
    assert.equal(forgetOpenSections(), true);
    assert.equal(storage.items.has(OPEN_SECTIONS_KEY), false);
  } finally {
    if (before) Object.defineProperty(globalThis, "localStorage", before);
    else delete globalThis.localStorage;
  }
});

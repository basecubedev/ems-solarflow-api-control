// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { CONSUMER_TOKENS, ENERGY, STATE_TOKENS, UNIT_TOKENS, paletteTokens, unitDash, unitToken } from "../src/lib/palette.js";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const FRONTEND = join(HERE, "..", "..");
const SCANNED = ["dashboard-modern/src", "admin-modern/src", "appliance-modern/src", "shared"].map((dir) => join(FRONTEND, dir));
/**
 * Where these tokens may be named: the toolbox, the shared styles that define
 * them and their tone classes, and the mark, whose ring is the four energy
 * colours, drawn by the app and copied into the browser tab's icon at build
 * time.
 */
const ALLOWED = ["dashboard-modern/src/lib/palette.js", "shared/styles/", "shared/brand/mark.js", "shared/vite/page.js", "shared/tests/"].map((path) => join(FRONTEND, path));
const TOKENS = readFileSync(join(HERE, "..", "..", "shared", "styles", "tokens.css"), "utf8");

function sources(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(js|svelte|css|html)$/.test(name) && !path.includes("node_modules") ? [path] : [];
  });
}

test("every colour the toolbox hands out is a token the shared tokens define", () => {
  const defined = new Set([...TOKENS.matchAll(/^\s*(--[a-z0-9-]+)\s*:/gm)].map((match) => match[1]));
  assert.deepEqual(paletteTokens().filter((token) => !defined.has(token)), []);
});

test("no module or stylesheet but the toolbox and the shared styles gives a quantity, a pack, a consumer or a state its colour", () => {
  const named = /--(?:(?:pv|battery|output|grid|soc|soc-ink|inverter)(?![\w-])|(?:unit|consumer|state)-)/;
  const offenders = SCANNED.filter((dir) => {
    try {
      return statSync(dir).isDirectory();
    } catch {
      return false;
    }
  })
    .flatMap(sources)
    .filter((path) => !ALLOWED.some((allowed) => path.startsWith(allowed)))
    .filter((path) => named.test(readFileSync(path, "utf8")))
    .map((path) => path.slice(FRONTEND.length + 1));
  assert.deepEqual(offenders, []);
});

test("several of a kind take their own colours, never an energy colour", () => {
  const energy = new Set(Object.values(ENERGY));
  assert.ok(UNIT_TOKENS.every((token) => !energy.has(token)));
  assert.ok(CONSUMER_TOKENS.every((token) => !energy.has(token)));
  assert.deepEqual([0, 1, 2, 3, 4, -1].map(unitToken), ["--unit-1", "--unit-2", "--unit-3", "--unit-1", "--unit-2", "--unit-3"]);
  assert.deepEqual([0, 2, 3, 5, 6, 9].map(unitDash), [undefined, undefined, [2, 3], [2, 3], [8, 3, 2, 3], undefined]);
  const styles = Array.from({ length: 9 }, (_, index) => `${unitToken(index)} ${unitDash(index)}`);
  assert.equal(new Set(styles).size, 9);
  assert.equal(STATE_TOKENS.winter_hold, ENERGY.battery);
  assert.equal(STATE_TOKENS.ac_input, ENERGY.ac_charge);
  assert.notEqual(STATE_TOKENS.heat_state, ENERGY.pv);
  assert.notEqual(STATE_TOKENS.low_temp, ENERGY.battery);
});

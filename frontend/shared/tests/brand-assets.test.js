// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { MARK_RING } from "../brand/mark.js";
import { ROOT, markColors } from "../vite/page.js";
import {
  BRAND_DIR,
  CHAT_ICONS,
  CHAT_SIZES,
  ICO_FILE,
  ICO_SIZES,
  LOGO_SIZES,
  LUCIDE,
  check,
  chatSvg,
  expectedFiles,
  filesOnDisk,
  pngFiles,
  svgFiles,
} from "../../../tools/build_brand_assets.mjs";

const PAGE = resolve(ROOT, "docs/developer/brand-assets.md");
const NO_LUCIDE = !existsSync(LUCIDE) && "node_modules not installed";

function pngSize(path) {
  const data = readFileSync(resolve(BRAND_DIR, path));
  assert.equal(data.subarray(1, 4).toString("latin1"), "PNG", `${path} is a PNG`);
  return [data.readUInt32BE(16), data.readUInt32BE(20)];
}

function spoken(sizes) {
  return `${sizes.slice(0, -1).join(", ")} and ${sizes.at(-1)} px`;
}

test("every brand SVG is what the mark draws with the colours of tokens.css", { skip: NO_LUCIDE }, () => {
  for (const [path, svg] of Object.entries(svgFiles())) {
    assert.equal(readFileSync(resolve(BRAND_DIR, path), "utf8"), svg, `${path}: run node tools/build_brand_assets.mjs`);
  }
  assert.deepEqual(check(), []);
});

test("the brand directory holds exactly the files the tool writes", () => {
  assert.deepEqual(filesOnDisk(), expectedFiles());
});

test("every PNG is as large as its name says", () => {
  for (const { path, size } of pngFiles()) assert.deepEqual(pngSize(path), [size, size], path);
});

test("the ICO carries the small logo sizes, each as its 32-bit PNG", () => {
  const data = readFileSync(resolve(BRAND_DIR, ICO_FILE));
  assert.deepEqual([data.readUInt16LE(0), data.readUInt16LE(2), data.readUInt16LE(4)], [0, 1, ICO_SIZES.length]);
  let next = 6 + 16 * ICO_SIZES.length;
  ICO_SIZES.forEach((size, index) => {
    const entry = 6 + 16 * index;
    const png = readFileSync(resolve(BRAND_DIR, `logo/logo-${size}.png`));
    assert.deepEqual(
      [data.readUInt8(entry), data.readUInt8(entry + 1), data.readUInt8(entry + 2), data.readUInt8(entry + 3)],
      [size, size, 0, 0],
      `entry ${index}: width, height, palette, reserved`,
    );
    assert.deepEqual([data.readUInt16LE(entry + 4), data.readUInt16LE(entry + 6)], [1, 32], `entry ${index}: planes, bits`);
    assert.deepEqual([data.readUInt32LE(entry + 8), data.readUInt32LE(entry + 12)], [png.length, next], `entry ${index}: length, offset`);
    assert.deepEqual(data.subarray(next, next + png.length), png);
    next += png.length;
  });
  assert.equal(data.length, next);
});

test("every chat icon keeps the mark's ring in the mark's colours", { skip: NO_LUCIDE }, () => {
  const colors = markColors();
  for (const icon of CHAT_ICONS) {
    const svg = chatSvg(icon, colors);
    for (const arc of MARK_RING) assert.ok(svg.includes(`<path d="${arc.d}" stroke="${colors[arc.token]}"`), `${icon.name} ${arc.token}`);
  }
});

test("each chat icon has its own name and the brand page shows every one", () => {
  const names = CHAT_ICONS.map((icon) => icon.name);
  assert.equal(new Set(names).size, names.length);
  const page = readFileSync(PAGE, "utf8");
  const shown = [...page.matchAll(/\]\(\.\.\/assets\/brand\/chat\/([a-z-]+)-128\.png\)/g)].map((match) => match[1]);
  assert.deepEqual([...shown].sort(), [...names].sort());
});

test("the brand page names the sizes the tool draws", () => {
  const page = readFileSync(PAGE, "utf8").replace(/\s+/g, " ");
  for (const sizes of [LOGO_SIZES, ICO_SIZES, CHAT_SIZES]) assert.ok(page.includes(spoken(sizes)), spoken(sizes));
});

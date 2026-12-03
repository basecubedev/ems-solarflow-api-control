// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-FileCopyrightText: 2003 Bitstream, Inc.
// SPDX-License-Identifier: AGPL-3.0-or-later AND Bitstream-Vera
/**
 * The logo and the chat icons in docs/assets/brand/, every one drawn from the
 * mark in frontend/shared/brand/mark.js with the colours of tokens.css. The
 * logo is the browser tab's icon in the sizes a site, a forum or a store asks
 * for; a chat icon keeps the ring and puts in its centre what its room is for.
 *
 *   node tools/build_brand_assets.mjs          writes every SVG, PNG and the ICO
 *   node tools/build_brand_assets.mjs --check  compares the files with the mark
 *
 * Playwright's Chromium renders the PNG files (npx playwright install chromium);
 * the check needs no browser.
 */
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { MARK_BOLT, MARK_VIEWBOX, markRing, markSvg } from "../frontend/shared/brand/mark.js";
import { ROOT, markColors } from "../frontend/shared/vite/page.js";

export const BRAND_DIR = resolve(ROOT, "docs/assets/brand");
export const LOGO_SIZES = Object.freeze([16, 32, 48, 64, 128, 180, 192, 256, 512]);
export const ICO_SIZES = Object.freeze([16, 32, 48]);
export const CHAT_SIZES = Object.freeze([128, 256, 512]);
export const LUCIDE = resolve(ROOT, "node_modules/lucide-static/icons");
const SHAPE = /<(?:path|circle|ellipse|line|polygon|polyline|rect)\b[^<>]*\/>/g;
const CHAT_SCALE = 1.2;
const ICON_BOX = 12.5;
const ICON_STROKE = 2.4;

/** DejaVu Sans Bold outlines (Bitstream Vera licence), so a letter icon looks the same wherever it is opened. */
const LETTERS = Object.freeze({
  DE: "m 13.573,15.822 v 4.27 h 0.647 q 1.106,0 1.688,-0.548 0.586,-0.548 0.586,-1.594 0,-1.041 -0.581,-1.584 -0.581,-0.544 -1.692,-0.544 z m -1.805,-1.364 h 1.903 q 1.594,0 2.372,0.23 0.783,0.225 1.341,0.769 0.492,0.473 0.731,1.092 0.239,0.619 0.239,1.402 0,0.792 -0.239,1.416 -0.239,0.619 -0.731,1.092 -0.562,0.544 -1.35,0.773 -0.787,0.225 -2.362,0.225 h -1.903 z m 7.669,0 h 4.87 v 1.364 h -3.066 v 1.303 h 2.883 v 1.364 h -2.883 v 1.603 h 3.169 V 21.456 h -4.973 z",
  EN: "m 11.735,14.458 h 4.87 v 1.364 h -3.066 v 1.303 h 2.883 v 1.364 h -2.883 v 1.603 h 3.169 V 21.456 h -4.973 z m 6.258,0 h 2.016 l 2.545,4.8 v -4.8 h 1.711 V 21.456 h -2.016 l -2.545,-4.8 v 4.8 h -1.711 z",
  "?": "m 18.73,19.481 h -2.292 v -0.311 q 0,-0.521 0.209,-0.92 0.209,-0.406 0.882,-1.028 l 0.406,-0.368 q 0.362,-0.33 0.527,-0.622 0.171,-0.292 0.171,-0.584 0,-0.444 -0.305,-0.692 -0.305,-0.254 -0.851,-0.254 -0.514,0 -1.111,0.216 -0.597,0.209 -1.244,0.628 v -1.993 q 0.768,-0.267 1.403,-0.394 0.635,-0.127 1.225,-0.127 1.549,0 2.361,0.635 0.812,0.628 0.812,1.841 0,0.622 -0.248,1.117 -0.248,0.489 -0.844,1.054 l -0.406,0.362 q -0.432,0.394 -0.565,0.635 -0.133,0.235 -0.133,0.521 z m -2.292,0.939 H 18.73 V 22.68 h -2.292 z",
});

/** One icon per room of the project's chat, and one for the developer's own account. */
export const CHAT_ICONS = Object.freeze([
  Object.freeze({ name: "space", bolt: true }),
  Object.freeze({ name: "welcome", lucide: "hand" }),
  Object.freeze({ name: "releases", lucide: "rocket" }),
  Object.freeze({ name: "german", letters: "DE" }),
  Object.freeze({ name: "english", letters: "EN" }),
  Object.freeze({ name: "testing", lucide: "flask-conical" }),
  Object.freeze({ name: "ideas", lucide: "lightbulb" }),
  Object.freeze({ name: "help", letters: "?" }),
  Object.freeze({ name: "devices", lucide: "plug-zap" }),
  Object.freeze({ name: "off-topic", lucide: "coffee" }),
  Object.freeze({ name: "developer", lucide: "code-xml", box: 13 }),
]);

const [, , WIDTH, HEIGHT] = MARK_VIEWBOX.split(" ").map(Number);
const CX = WIDTH / 2;
const CY = HEIGHT / 2;

function lucideGlyph(name, box, color) {
  const svg = readFileSync(resolve(LUCIDE, `${name}.svg`), "utf8");
  const size = Number(/viewBox="0 0 ([\d.]+) /.exec(svg)[1]);
  const inner = svg.slice(svg.indexOf(">", svg.indexOf("<svg")) + 1, svg.lastIndexOf("</svg>"));
  const shapes = (inner.match(SHAPE) || []).map((shape) => shape.replace(/\s+/g, " ")).join("");
  if (!shapes || inner.replace(SHAPE, "").trim()) throw new Error(`lucide icon ${name} holds more than drawing elements`);
  return (
    `<g transform="translate(${CX - box / 2} ${CY - box / 2}) scale(${box / size})" fill="none" stroke="${color}" ` +
    `stroke-width="${ICON_STROKE}" stroke-linecap="round" stroke-linejoin="round">${shapes}</g>`
  );
}

function glyph(icon, color) {
  if (icon.bolt) return `<path d="${MARK_BOLT}" fill="${color}"/>`;
  if (icon.letters) return `<path d="${LETTERS[icon.letters]}" fill="${color}"/>`;
  return lucideGlyph(icon.lucide, icon.box || ICON_BOX, color);
}

/** A chat icon: the ring a little larger on a tile that fills the square, since chats cut avatars round. */
export function chatSvg(icon, colors = markColors()) {
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${MARK_VIEWBOX}">` +
    `<rect width="${WIDTH}" height="${HEIGHT}" fill="${colors.tile}"/>` +
    `<g transform="translate(${CX} ${CY}) scale(${CHAT_SCALE}) translate(${-CX} ${-CY})">` +
    `${markRing(colors)}${glyph(icon, colors.bolt)}</g></svg>`
  );
}

export const LOGO_SVG = "logo/logo.svg";

/** The path of each chat icon's SVG file in the brand directory. */
export function chatSvgPath(icon) {
  return `chat/${icon.name}.svg`;
}

/** Every SVG file of the brand directory, by its path there, as the mark draws it now. */
export function svgFiles(colors = markColors()) {
  const files = { [LOGO_SVG]: `${markSvg(colors)}\n` };
  for (const icon of CHAT_ICONS) files[chatSvgPath(icon)] = `${chatSvg(icon, colors)}\n`;
  return files;
}

/** Every PNG file of the brand directory: its path, its size and the SVG it is rendered from. */
export function pngFiles() {
  const files = LOGO_SIZES.map((size) => ({ path: `logo/logo-${size}.png`, size, from: LOGO_SVG }));
  for (const icon of CHAT_ICONS) {
    for (const size of CHAT_SIZES) files.push({ path: `chat/${icon.name}-${size}.png`, size, from: chatSvgPath(icon) });
  }
  return files;
}

export const ICO_FILE = "logo/favicon.ico";

/** Every file the brand directory holds, the SVG, PNG and ICO files alike. */
export function expectedFiles() {
  return [LOGO_SVG, ...CHAT_ICONS.map(chatSvgPath), ...pngFiles().map((file) => file.path), ICO_FILE].sort();
}

/** An ICO file that carries each PNG as it is, the form every current browser reads. */
export function icoFile(images) {
  const header = Buffer.alloc(6);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(images.length, 4);
  let offset = header.length + 16 * images.length;
  const entries = images.map(({ size, data }) => {
    const entry = Buffer.alloc(16);
    entry.writeUInt8(size >= 256 ? 0 : size, 0);
    entry.writeUInt8(size >= 256 ? 0 : size, 1);
    entry.writeUInt16LE(1, 4);
    entry.writeUInt16LE(32, 6);
    entry.writeUInt32LE(data.length, 8);
    entry.writeUInt32LE(offset, 12);
    offset += data.length;
    return entry;
  });
  return Buffer.concat([header, ...entries, ...images.map(({ data }) => data)]);
}

/** The files of the brand directory, by their path there. */
export function filesOnDisk(dir = BRAND_DIR) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((entry) => !entry.isDirectory())
    .map((entry) => relative(dir, join(entry.parentPath, entry.name)))
    .sort();
}

/** What differs between the brand directory and the mark: SVG files drawn differently, files missing or left over, each with what to do. */
export function check(dir = BRAND_DIR) {
  const problems = [];
  for (const [path, svg] of Object.entries(svgFiles())) {
    const file = resolve(dir, path);
    if (existsSync(file) && readFileSync(file, "utf8") !== svg) problems.push(`${path} differs from the mark: draw it again`);
  }
  const expected = expectedFiles();
  const present = filesOnDisk(dir);
  for (const path of expected) if (!present.includes(path)) problems.push(`${path} is missing: draw it again`);
  for (const path of present) if (!expected.includes(path)) problems.push(`${path} is not one of the brand files: remove it`);
  return problems;
}

async function render(dir) {
  const { chromium } = await import("@playwright/test");
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const rendered = {};
    for (const { path, size, from } of pngFiles()) {
      const svg = readFileSync(resolve(dir, from), "utf8").replace("<svg ", `<svg width="${size}" height="${size}" style="display:block" `);
      await page.setViewportSize({ width: size, height: size });
      await page.setContent(`<!doctype html><html><body style="margin:0">${svg}</body></html>`);
      rendered[path] = await page.screenshot({ omitBackground: true });
      writeFileSync(resolve(dir, path), rendered[path]);
    }
    const icons = ICO_SIZES.map((size) => ({ size, data: rendered[`logo/logo-${size}.png`] }));
    writeFileSync(resolve(dir, ICO_FILE), icoFile(icons));
  } finally {
    await browser.close();
  }
}

async function main(args) {
  if (args.includes("--check")) {
    const problems = check();
    for (const problem of problems) console.error(problem);
    if (problems.length) {
      console.error("node tools/build_brand_assets.mjs draws the files again; it removes none.");
      process.exitCode = 1;
    }
    return;
  }
  for (const [path, svg] of Object.entries(svgFiles())) {
    mkdirSync(dirname(resolve(BRAND_DIR, path)), { recursive: true });
    writeFileSync(resolve(BRAND_DIR, path), svg);
  }
  await render(BRAND_DIR);
  console.log(`${expectedFiles().length} files in ${relative(ROOT, BRAND_DIR)}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await main(process.argv.slice(2));
}

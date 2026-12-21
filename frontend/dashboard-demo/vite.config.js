// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { ROOT, modernBuild, modernPage } from "../shared/vite/page.js";

const HERE = dirname(fileURLToPath(import.meta.url));

/**
 * The dashboard as the documentation website's demo: the same sources and
 * build recipe as frontend/dashboard-modern/, but every address relative, so
 * the page works under any path, and an entry that installs the demo's
 * answers first. Built to build/, never committed; scripts/build_dashboard_demo.py
 * adds uPlot and the answers beside it.
 */
const VENDORED = '<script src="./fallback.js"></script>\n    <link rel="stylesheet" href="./uPlot.min.css">\n    <script src="./uPlot.iife.min.js"></script>';

export default defineConfig({
  root: HERE,
  base: "./",
  publicDir: false,
  plugins: [svelte(), modernPage({ name: "ems-demo-page", icons: resolve(ROOT, "frontend/dashboard-modern/src/icons.json"), vendored: VENDORED, unsupported: true })],
  build: modernBuild({ outDir: resolve(ROOT, "build/dashboard-demo"), entry: "demo", split: true }),
});

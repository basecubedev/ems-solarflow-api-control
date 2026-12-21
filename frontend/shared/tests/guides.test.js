// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { DOCS_SITE } from "../lib/about.js";
import { GUIDES, guideUrl } from "../lib/guides.js";
import { PAGES as ADMIN_PAGES } from "../../admin-modern/src/app/pages.js";
import { PAGES as DASHBOARD_PAGES } from "../../dashboard-modern/src/app/pages.js";
import { PAGES as APPLIANCE_PAGES } from "../../appliance-modern/src/app/pages.js";
import { FEATURE_IDS } from "../../admin-modern/src/lib/settings.js";

const FRONTEND = join(dirname(fileURLToPath(import.meta.url)), "../..");
const ROOTS = ["admin-modern/src", "appliance-modern/src", "dashboard-modern/src", "shared"];
const APPS = { admin: ADMIN_PAGES, dashboard: DASHBOARD_PAGES, appliance: APPLIANCE_PAGES };

function sources(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (name === "node_modules" || name === "tests") return [];
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(svelte|js)$/.test(name) ? [path] : [];
  });
}

/** The topics the components name as text: a card's guide="…" and guideUrl("…"). */
function namedTopics() {
  const found = new Set();
  for (const path of ROOTS.flatMap((root) => sources(join(FRONTEND, root)))) {
    const text = readFileSync(path, "utf8");
    for (const match of text.matchAll(/\bguide="([^"]+)"/g)) found.add(match[1]);
    for (const match of text.matchAll(/\bguideUrl\("([^"]+)"\)/g)) found.add(match[1]);
  }
  return found;
}

test("a topic's address is its page on the documentation site, with the heading's anchor", () => {
  assert.equal(guideUrl("dashboard.overview"), `${DOCS_SITE}/user/dashboard/overview.html`);
  assert.equal(guideUrl("dashboard.schedule"), `${DOCS_SITE}/user/dashboard/runtime-settings.html#schedules`);
  assert.equal(guideUrl("feature.winter"), `${DOCS_SITE}/winter-mode.html`);
});

test("a topic the registry does not know has no address, nor does a name of Object's own", () => {
  for (const topic of ["", undefined, null, "dashboard.nowhere", "toString", "constructor", "__proto__"]) {
    assert.equal(guideUrl(topic), "", String(topic));
  }
});

test("every page of every app names a guide the registry knows", () => {
  for (const [app, pages] of Object.entries(APPS)) {
    for (const page of pages) {
      assert.ok(page.guide, `${app}: page ${page.id} names no guide`);
      assert.ok(Object.hasOwn(GUIDES, page.guide), `${app}: page ${page.id} names ${page.guide}, which the registry does not know`);
    }
  }
});

test("a dashboard page carries the same guide in the dashboard and in the console", () => {
  const console = new Map(ADMIN_PAGES.filter((page) => page.group === "dashboard").map((page) => [page.id, page.guide]));
  for (const page of DASHBOARD_PAGES) {
    if (console.has(page.id)) assert.equal(console.get(page.id), page.guide, page.id);
  }
});

test("every feature of the settings has its guide", () => {
  for (const id of FEATURE_IDS) assert.ok(Object.hasOwn(GUIDES, `feature.${id}`), id);
});

test("every topic a component names is in the registry", () => {
  const unknown = [...namedTopics()].filter((topic) => !Object.hasOwn(GUIDES, topic));
  assert.deepEqual(unknown, []);
});

test("every topic of the registry has a user: a page, a feature or a component", () => {
  const used = new Set([
    ...Object.values(APPS).flatMap((pages) => pages.map((page) => page.guide)),
    ...FEATURE_IDS.map((id) => `feature.${id}`),
    ...namedTopics(),
  ]);
  assert.deepEqual(Object.keys(GUIDES).filter((topic) => !used.has(topic)), []);
});

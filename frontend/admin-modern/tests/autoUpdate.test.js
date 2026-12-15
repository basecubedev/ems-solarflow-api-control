// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { AUTO_UPDATE_SECTION, AUTO_UPDATE_TONES, autoUpdateHref, autoUpdateView } from "../src/lib/autoUpdate.js";
import { FEATURE_GROUPS, FEATURE_IDS, FEATURE_LOOKS } from "../src/lib/settings.js";
import { STRINGS } from "../src/i18n/strings.js";
import { defaultChoices, upgradeOptions } from "../src/lib/upgrade.js";

const SERVER = readFileSync(new URL("../../../admin/auto_update.py", import.meta.url), "utf8");
const OUTCOMES = [...SERVER.matchAll(/^OUTCOME_[A-Z_]+ = "([a-z_]+)"$/gm)].map((match) => match[1]);

const report = (values = {}) => ({
  ok: true,
  settings: { enabled: true, channel: "stable" },
  next_run: "2026-12-22T02:30:00+01:00",
  paused: null,
  running: null,
  last_run: null,
  ...values,
});

test("switched off, the line says so and names no next run", () => {
  const view = autoUpdateView(report({ settings: { enabled: false }, next_run: null }));

  assert.equal(view.state, "off");
  assert.equal(view.tone, "c-idle");
  assert.equal(view.nextRun, null);
});

test("switched on, it names the next run and the channel", () => {
  const view = autoUpdateView(report({ settings: { enabled: true, channel: "latest" } }));

  assert.equal(view.state, "on");
  assert.equal(view.nextRun, "2026-12-22T02:30:00+01:00");
  assert.equal(view.channel, "latest");
});

test("a pause holds the next run back and wants the operator", () => {
  const view = autoUpdateView(report({ paused: { at: "2026-12-22T02:40:00+01:00", message: "failed", target: "v0.11.5" } }));

  assert.equal(view.state, "paused");
  assert.equal(view.tone, "c-warn");
  assert.equal(view.nextRun, null);
});

test("a run in progress is shown even after the switch went off", () => {
  const view = autoUpdateView(report({ settings: { enabled: false }, running: { target: "v0.11.5" } }));

  assert.equal(view.state, "running");
});

test("no report, or a refusal, shows nothing", () => {
  assert.equal(autoUpdateView(null), null);
  assert.equal(autoUpdateView({ ok: false, error: "auto_update_unavailable" }), null);
});

test("the last run carries the tone of its outcome", () => {
  const view = autoUpdateView(report({ last_run: { at: "2026-12-15T02:31:00+01:00", outcome: "failed", target: "v0.11.5" } }));

  assert.equal(view.last.tone, "c-fault");
});

test("every outcome the server records has its words in every language", () => {
  assert.deepEqual(OUTCOMES.sort(), ["completed", "failed", "skipped", "up_to_date"]);
  for (const outcome of OUTCOMES) {
    const entry = STRINGS[`autoUpdate.last.${outcome}`];
    assert.ok(entry, outcome);
    for (const lang of ["en", "de", "nl", "fr"]) assert.ok(entry[lang]?.includes("{when}"), `${outcome} ${lang}`);
  }
});

test("the automatic update starts with the options the Updates page starts with by default", () => {
  const block = SERVER.match(/^UPGRADE_OPTIONS = \{([^}]*)\}/m)[1];
  const server = Object.fromEntries([...block.matchAll(/"([a-z_]+)": (True|False)/g)].map((match) => [match[1], match[2] === "True"]));

  assert.deepEqual(server, upgradeOptions(defaultChoices()));
});

test("every state has its words", () => {
  for (const state of Object.keys(AUTO_UPDATE_TONES)) assert.ok(STRINGS[`autoUpdate.state.${state}`], state);
});

test("the link opens its section on the Features tab, where it is a system feature", () => {
  assert.equal(autoUpdateHref("#/settings"), "#/settings/features/auto_update");
  assert.ok(FEATURE_IDS.includes(AUTO_UPDATE_SECTION));
  assert.ok(FEATURE_LOOKS[AUTO_UPDATE_SECTION]);
  assert.ok(FEATURE_GROUPS.find((group) => group.id === "system").features.includes(AUTO_UPDATE_SECTION));
});

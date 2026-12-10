// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import {
  FEATURE_GROUPS,
  FEATURE_IDS,
  featureGroups,
  PUBLISH_BROKER_PATH,
  PUBLISH_ENABLED_PATH,
  REQUIRED_WHEN_ON,
  brokerChoice,
  publishNote,
  arrivalFocus,
  sectionAddress,
  switchLock,
  missingRequired,
  bridgePasswordField,
  changeCount,
  changeGroups,
  choices,
  controlFor,
  defaultHint,
  departedDefault,
  departureMatches,
  departures,
  nameableDefault,
  sentDraft,
  sentFeatures,
  fieldIndex,
  fieldMatches,
  levelled,
  liveEdits,
  barFor,
  installedDevices,
  withFreshOperating,
  operatingValue,
  restartNeeded,
  sameAsSaved,
  stepFor,
  safetyBlocks,
  sectionTab,
  sharedRisk,
  shownValue,
  spelledSwitch,
  storable,
  switchedOn,
  tabSections,
} from "../src/lib/settings.js";

const winter = {
  id: "winter",
  path: "winter",
  enabled_path: "winter.enabled",
  setup_group: "features",
  fields: [
    { path: "winter.enabled", type: "boolean", default: false },
    { path: "winter.months", type: "month_list", level: "normal", label: "Months", default: [11, 12, 1] },
    { path: "winter.ramp", type: "number", level: "advanced", label: "Ramp step", description: "Watts per step" },
    { path: "winter.old", type: "number", level: "internal" },
  ],
};
const system = {
  id: "system",
  path: "system",
  setup_group: "advanced",
  groups: [
    { id: "limits", title: "Limits", order: 3 },
    { id: "safety_gates", title: "Write gates", order: 1 },
  ],
  fields: [
    { path: "system.allow_hardware_writes", type: "boolean", default: true, group: "safety_gates", level: "advanced" },
    { path: "system.max_total_power", type: "number", group: "limits", level: "normal" },
    { path: "system.loop_interval", type: "number", level: "expert", risk: "control_stability" },
  ],
};
const editor = { catalog: { feature_sections: [system, winter] } };

test("a switch the values do not hold is the catalogue's default, not off", () => {
  assert.equal(switchedOn(winter, {}), false);
  assert.equal(switchedOn(winter, { "winter.enabled": true }), true);
  assert.equal(switchedOn({ ...winter, fields: [{ path: "winter.enabled", default: true }] }, {}), true);
  assert.equal(switchedOn(system, {}), null);
});

test("each section lands on one tab, its fields by level without the switch, safety fields and hidden levels", () => {
  assert.deepEqual([sectionTab(winter), sectionTab(system)], ["features", "expert"]);
  assert.deepEqual(tabSections(editor, "features").map((section) => section.id), ["winter"]);
  const levels = levelled(winter);
  assert.deepEqual([levels.normal, levels.advanced, levels.expert].map((list) => list.map((field) => field.path)), [["winter.months"], ["winter.ramp"], []]);
  assert.deepEqual(levelled(system).expert.map((field) => field.path), ["system.loop_interval"]);
  assert.deepEqual(levelled(system).normal, []);
});

test("the safety tab is one flat block per safety group, in the catalogue's order", () => {
  const blocks = safetyBlocks(editor);
  assert.deepEqual(blocks.map((block) => [block.id, block.fields.map((field) => field.path)]), [
    ["safety_gates", ["system.allow_hardware_writes"]],
    ["limits", ["system.max_total_power"]],
  ]);
});

test("a risk is said once for a block only when every field shares it", () => {
  const risky = { risk: "control_stability" };
  assert.equal(sharedRisk([risky, risky]), "control_stability");
  assert.equal(sharedRisk([risky, {}]), null);
  assert.equal(sharedRisk([risky]), null);
  assert.equal(sharedRisk([{ risk: "secret" }, { risk: "secret" }]), null);
});

test("an unset switch shows its default, a list shows as text, an empty input names the default", () => {
  const gate = system.fields[0];
  assert.equal(shownValue(gate, undefined), true);
  assert.equal(shownValue(gate, false), false);
  assert.equal(shownValue(winter.fields[1], [11, 12]), "11, 12");
  assert.equal(shownValue(winter.fields[2], null), "");
  assert.equal(defaultHint(winter.fields[1], undefined), "11, 12, 1");
  assert.equal(defaultHint(winter.fields[1], [1]), "");
  assert.equal(defaultHint(gate, undefined), "");
  assert.deepEqual(choices({ options: ["a", "b"] }, "c"), ["c", "a", "b"]);
  assert.deepEqual(choices({ options: ["a", "b"] }, "a"), ["a", "b"]);
});

test("a value away from its default names the default; at it, unset or without one, nothing", () => {
  const gate = system.fields[0];
  const minimum = { path: "system.min_output_limit", type: "number", default: 35 };
  assert.equal(departedDefault(minimum, 40), 35);
  assert.equal(departedDefault(minimum, "40"), 35);
  assert.equal(departedDefault(minimum, 35), undefined);
  assert.equal(departedDefault(minimum, "35.0"), undefined);
  assert.equal(departedDefault(minimum, ""), undefined);
  assert.equal(departedDefault(minimum, null), undefined);
  assert.equal(departedDefault(system.fields[1], 1600), undefined);
  assert.equal(departedDefault(gate, false), true);
  assert.equal(departedDefault(gate, true), undefined);
  assert.equal(departedDefault(gate, undefined), undefined);
  assert.deepEqual(departedDefault(winter.fields[1], [11, 12]), [11, 12, 1]);
  assert.equal(departedDefault(winter.fields[1], "11,12, 1"), undefined);
  assert.equal(departedDefault({ ...minimum, secret: true }, 40), undefined);
  assert.equal(departedDefault({ path: "grid_meter.port", type: "number" }, 8080, 80), 80);
  assert.equal(departedDefault({ path: "grid_meter.port", type: "number" }, 8080, null), undefined);
  assert.equal(departedDefault({ path: "devices[].max_power", type: "number", default: 800, installation_value: true }, 2400), undefined);
  assert.equal(departedDefault({ path: "system.tag", type: "text", default: "1" }, "01"), "1");
  assert.equal(departedDefault({ path: "system.tag", type: "text", default: "1" }, "1"), undefined);
  assert.equal(departedDefault({ ...winter.fields[1], default: [10, 11, 12, 1] }, [1, 10, 11, 12]), undefined);
  assert.deepEqual(departedDefault({ ...winter.fields[1], default: [10, 11, 12, 1] }, "1, 10, 11"), [10, 11, 12, 1]);
});

test("an installation value names no default but its fallback in grey, an example not even that", () => {
  const address = { path: "grid_meter.ip", type: "text", default: "198.51.100.50", installation_value: true, example_default: true };
  assert.equal(nameableDefault(address), undefined);
  assert.equal(defaultHint(address, ""), "");
  assert.equal(departedDefault(address, "192.168.1.50"), undefined);
  const zone = { path: "energy_savings.timezone", type: "text", default: "Europe/Berlin", installation_value: true };
  assert.equal(defaultHint(zone, ""), "Europe/Berlin");
  assert.equal(departedDefault(zone, "Europe/Vienna"), undefined);
  assert.equal(nameableDefault({ path: "system.min_output_limit", type: "number", default: 35 }), 35);
  assert.equal(nameableDefault({ path: "grid_meter.port", type: "number" }, null), undefined);
  assert.equal(defaultHint({ path: "grid_meter.port", type: "number" }, "", 502), "502");
  const total = { path: "system.max_total_power", type: "number", default: 800, installation_value: true };
  assert.equal(defaultHint(total, ""), "800");
  assert.equal(departedDefault(total, 1600), undefined);
  assert.equal(departedDefault({ path: "influxdb.org", type: "text", default: "ems" }, "e m s"), "ems");
  assert.equal(departedDefault({ path: "influxdb.org", type: "text", default: "ems" }, " ems "), undefined);
});

test("changes are counted per setting, device and block", () => {
  const saved = { features: { "a.x": 1 }, devices: [{ name: "A" }], grid_meter: { type: "shelly" } };
  assert.equal(changeCount(saved, saved), 0);
  assert.equal(changeCount({ ...saved, features: { "a.x": 2, "a.y": "" } }, saved), 2);
  assert.equal(changeCount({ ...saved, devices: [{ name: "B" }, { name: "C" }], grid_meter: { type: "mqtt" } }, saved), 3);
});

test("every previewed change is shown, grouped by whether it needs a restart", () => {
  const groups = changeGroups({
    changes: [{ path: "a", applies_live: true }],
    added: [{ path: "b" }],
    removed: [{ path: "c", applies_live: false }],
  });
  assert.deepEqual(groups.map((group) => [group.when, group.rows.map((row) => `${row.kind}:${row.path}`)]), [
    ["live", ["changed:a"]],
    ["restart", ["added:b", "removed:c"]],
  ]);
  assert.deepEqual(changeGroups(null), []);
});

test("the operating value below a limit is read from the answer, a device's by its name", () => {
  const operating = { "system.max_total_power": 900, devices: { WR1: { max_power: 500, control: false }, WR2: { max_power: null, control: true } } };
  assert.equal(operatingValue(operating, "system.max_total_power"), 900);
  assert.equal(operatingValue(operating, "system.loop_interval"), null);
  assert.equal(operatingValue(operating, "max_power", "WR1"), 500);
  assert.equal(operatingValue(operating, "control", "WR1"), false);
  assert.equal(operatingValue(operating, "max_power", "WR2"), null);
  assert.equal(operatingValue(operating, "max_power", "WR9"), null);
  assert.equal(operatingValue(null, "system.max_total_power"), null);
  assert.equal(operatingValue({ devices: { WR1: { max_power: 500 } } }, "max_power"), null);
});

test("the search finds a field by label, description or path, ignoring case", () => {
  const field = winter.fields[2];
  assert.ok(fieldMatches(field, "RAMP"));
  assert.ok(fieldMatches(field, "per step"));
  assert.ok(fieldMatches(field, "winter.ramp"));
  assert.ok(fieldMatches(field, "  "));
  assert.ok(!fieldMatches(field, "battery"));
});

test("the search finds a field by the words the page shows for it, too", () => {
  const field = winter.fields[2];
  const shown = (text) => (text === field.label ? "Schrittweite der Reserve" : text);
  assert.ok(fieldMatches(field, "schrittweite", shown));
  assert.ok(fieldMatches(field, "RAMP", shown));
  assert.ok(!fieldMatches(field, "schrittweite"));
});

test("a value is no change when it is what the config says, as saved, as shown, or as the default of an absent switch", () => {
  const number = { path: "system.max_total_power", type: "number" };
  const gate = { path: "system.allow_hardware_writes", type: "boolean", default: true };
  assert.ok(sameAsSaved(number, 800, { "system.max_total_power": 800 }));
  assert.ok(sameAsSaved(number, "800", { "system.max_total_power": 800 }));
  assert.ok(!sameAsSaved(number, "", { "system.max_total_power": 800 }));
  assert.ok(sameAsSaved(number, "", {}));
  assert.ok(!sameAsSaved(number, "900", {}));
  assert.ok(sameAsSaved(gate, true, {}));
  assert.ok(!sameAsSaved(gate, false, {}));
});

test("edits that no longer change anything, or name a field the catalogue dropped, fall away", () => {
  const fields = fieldIndex(editor);
  assert.ok(fields.has("winter.enabled") && fields.has("system.loop_interval"));
  const edits = { "winter.ramp": "", "system.loop_interval": "7", "gone.field": 1, "winter.enabled": true };
  assert.deepEqual(liveEdits(edits, { "system.loop_interval": 5 }, fields), { "system.loop_interval": "7", "winter.enabled": true });
  assert.deepEqual(liveEdits(edits, { "system.loop_interval": 7, "winter.enabled": true }, fields), {});
});

test("a restart is offered unless every change reached the running EMS", () => {
  const live = { changes: [{ path: "a", applies_live: true }] };
  assert.equal(restartNeeded(live, { runtime_sync: { applied: ["a"], skipped: [], warnings: [] } }), false);
  assert.equal(restartNeeded({ changes: [{ path: "a", applies_live: false }] }, {}), true);
  assert.equal(restartNeeded({ removed: [{ path: "a", applies_live: false }] }, {}), true);
  assert.equal(restartNeeded({ removed: [{ path: "a", applies_live: true }] }, {}), false);
  assert.equal(restartNeeded(live, { runtime_sync: { skipped: ["a"] } }), true);
  assert.equal(restartNeeded(live, { runtime_sync: { warnings: ["runtime sync skipped"] } }), true);
});

test("a typed broker or grid meter password never reaches the tab's storage", () => {
  const stored = storable({ base: "b", values: { zendure_mqtt: { host: "h", password: "secret" }, grid_meter: { type: "mqtt", mqtt: { topic: "t", password: "secret2" } }, devices: [] } });
  assert.ok(!JSON.stringify(stored).includes("secret"));
  assert.deepEqual([stored.values.zendure_mqtt.host, stored.values.grid_meter.mqtt.topic, stored.base], ["h", "t", "b"]);
});

test("a new meter pairing stays in memory, token and serial together, until it is saved; its name is no secret", () => {
  const meter = { present: true, type: "homewizard_p1", ip: "192.168.1.40", has_token: true };
  const fresh = storable({ base: "b", values: { grid_meter: { ...meter, serial: "0a1b2c3d4e5f", token: "0123456789ABCDEF0123456789ABCDEF", pairing_name: "local/ems_solarflow#3f9a1c" } } });
  assert.deepEqual(fresh.values.grid_meter, { ...meter, pairing_name: "local/ems_solarflow#3f9a1c" });
  const kept = storable({ base: "b", values: { grid_meter: { ...meter, serial: "0a1b2c3d4e5f" } } });
  assert.equal(kept.values.grid_meter.serial, "0a1b2c3d4e5f");
});

test("every feature has its mark, in a tone class", async () => {
  const { FEATURE_IDS, FEATURE_LOOKS, SECTION_LOOK } = await import("../src/lib/settings.js");
  assert.deepEqual(Object.keys(FEATURE_LOOKS).sort(), [...FEATURE_IDS].sort());
  for (const look of [...Object.values(FEATURE_LOOKS), SECTION_LOOK]) assert.match(look.tone, /^c-[a-z]+$/);
});

test("a change written at once is built on the config as it is now and applied with a backup", async () => {
  const { writeAtOnce } = await import("../src/lib/settings.js");
  const paths = { preview: "/preview", apply: "/apply" };
  const saved = { revision: "r2", draft: { features: { "winter.enabled": true } } };
  const editable = { devices: [{ name: "INV_1" }], grid_meter: { type: "shelly" } };
  const sent = [];
  const send = async (path, body) => {
    sent.push([path, body]);
    return path === "/preview" ? { revision: "r2", validation: { ok: true }, diff: { changes: [] } } : { ok: true };
  };
  const outcome = await writeAtOnce((current) => ({ devices: [...current.devices, { name: "Balkon" }] }), { read: async () => ({ saved, editable }), send, paths });

  assert.equal(outcome.ok, true);
  assert.deepEqual(sent.map(([path]) => path), ["/preview", "/apply"]);
  assert.deepEqual(sent[1][1].draft.devices.map((device) => device.name), ["INV_1", "Balkon"]);
  assert.deepEqual(sent[1][1].draft.features, { "winter.enabled": true });
  assert.deepEqual([sent[1][1].revision, sent[1][1].confirm, sent[1][1].backup], ["r2", true, true]);
});

test("a reviewed draft is saved only once the config has been read back", async () => {
  const { applyAndRead } = await import("../src/lib/settings.js");
  let release;
  const read = new Promise((resolve) => (release = resolve));
  const steps = [];
  const answer = applyAndRead(
    async () => {
      steps.push("apply");
      return { ok: true, backup: "b1" };
    },
    () => {
      steps.push("reload");
      return read;
    },
  ).then((outcome) => {
    steps.push("answer");
    return outcome;
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(steps, ["apply", "reload"]);
  release();
  const outcome = await answer;
  assert.deepEqual(steps, ["apply", "reload", "answer"]);
  assert.deepEqual(outcome.applied.result, { ok: true, backup: "b1" });
  assert.equal(typeof outcome.applied.at, "number");
  assert.equal(outcome.error, undefined);
});

test("a refused or failed apply still reads the config back, and a failed read hides no save", async () => {
  const { applyAndRead } = await import("../src/lib/settings.js");
  const reads = [];
  const reload = async () => reads.push("reload");
  const refusal = { ok: false, error: "config_changed" };
  assert.deepEqual(await applyAndRead(async () => refusal, reload), { error: refusal });
  const failure = new Error("offline");
  assert.deepEqual(await applyAndRead(async () => Promise.reject(failure), reload), { error: failure });
  assert.equal(reads.length, 2);
  const saved = await applyAndRead(async () => ({ ok: true }), async () => Promise.reject(new Error("read failed")));
  assert.deepEqual(saved.applied.result, { ok: true });
});

test("a change written at once is refused when the config moved on, and nothing is applied", async () => {
  const { writeAtOnce } = await import("../src/lib/settings.js");
  const sent = [];
  const send = async (path) => {
    sent.push(path);
    return { revision: "r3", validation: { ok: true } };
  };
  const outcome = await writeAtOnce(() => ({ devices: [] }), {
    read: async () => ({ saved: { revision: "r2", draft: {} }, editable: { devices: [] } }),
    send,
    paths: { preview: "/preview", apply: "/apply" },
  });

  assert.deepEqual([outcome.ok, outcome.reason], [false, "changed"]);
  assert.deepEqual(sent, ["/preview"]);
});

test("a change written at once that touches a consumer's values asks first, and writes the answers with it", async () => {
  const { writeAtOnce } = await import("../src/lib/settings.js");
  const paths = { preview: "/preview", apply: "/apply" };
  const read = async () => ({ saved: { revision: "r2", draft: {} }, editable: { devices: [{ name: "Washer" }] } });
  const question = { name: "Waschmaschine", kind: "renamed", answer: "keep", answered: false };
  const preview = (answers) => ({ revision: "r2", validation: { ok: true }, consumer_history: [answers ? { ...question, answer: answers.Waschmaschine, answered: true } : question] });
  const run = async (decide) => {
    const sent = [];
    const asked = [];
    const outcome = await writeAtOnce(() => ({ devices: [{ name: "Waschmaschine" }] }), {
      read,
      send: async (path, body) => {
        sent.push([path, body]);
        return path === "/preview" ? preview(body.draft.consumer_history) : { ok: true };
      },
      paths,
      decide: async (questions) => {
        asked.push(questions.map((item) => item.name));
        return decide;
      },
    });
    return { outcome, sent, asked };
  };

  const answered = await run({ Waschmaschine: "new" });
  const cancelled = await run(null);

  assert.deepEqual(answered.asked, [["Waschmaschine"]]);
  assert.deepEqual(answered.sent.map(([path]) => path), ["/preview", "/preview", "/apply"]);
  assert.deepEqual(answered.sent[2][1].draft.consumer_history, { Waschmaschine: "new" });
  assert.equal(answered.outcome.ok, true);
  assert.deepEqual([cancelled.outcome.ok, cancelled.outcome.reason], [false, "cancelled"]);
  assert.deepEqual(cancelled.sent.map(([path]) => path), ["/preview"]);
});

test("a change written at once that changes nothing sends nothing, and a refused one says why", async () => {
  const { writeAtOnce } = await import("../src/lib/settings.js");
  const paths = { preview: "/preview", apply: "/apply" };
  const read = async () => ({ saved: { revision: "r2", draft: {} }, editable: { devices: [] } });
  const sent = [];
  const unchanged = await writeAtOnce(() => null, { read, send: async (path) => sent.push(path), paths });
  const invalid = await writeAtOnce(() => ({ devices: [] }), {
    read,
    send: async () => ({ revision: "r2", validation: { ok: false, errors: [{ message: "Config names must be unique: Balkon." }] } }),
    paths,
  });
  const unreadable = await writeAtOnce(() => ({ devices: [] }), { read: async () => ({ saved: null, editable: null, error: { message: "gone" } }), send: async () => ({}), paths });

  assert.deepEqual([unchanged.ok, sent], [true, []]);
  assert.deepEqual([invalid.ok, invalid.error.message], [false, "Config names must be unique: Balkon."]);
  assert.deepEqual([unreadable.ok, unreadable.error.message], [false, "gone"]);
});

test("the bridge password is a choice of the saved ones by name, and a stored one stays shown", () => {
  const field = bridgePasswordField({ path: "grid_meter.credentials_ref", type: "text" }, [{ id: "basement", label: "Basement meter" }, { id: "garage" }]);
  assert.deepEqual(field.options, ["basement", "garage"]);
  assert.deepEqual(field.optionLabels, { basement: "Basement meter", garage: "garage" });
  assert.deepEqual(choices(field, "attic"), ["attic", "basement", "garage"]);
  assert.deepEqual(bridgePasswordField({ path: "grid_meter.credentials_ref" }, null).options, []);
});

test("an emptied value is sent as the default it named, an installation value and an untouched one as they are", () => {
  const fields = new Map([
    ["system.min_output_limit", { path: "system.min_output_limit", type: "number", default: 35 }],
    ["system.max_total_power", { path: "system.max_total_power", type: "number", default: 800, installation_value: true }],
    ["winter.months", { path: "winter.months", type: "month_list", default: [10, 11] }],
    ["system.deadband", { path: "system.deadband", type: "number", default: 2 }],
  ]);
  const features = { "system.min_output_limit": "", "system.max_total_power": "", "winter.months": " ", "system.deadband": null, "system.loop_interval": "" };
  const sent = sentFeatures(features, { "system.min_output_limit": "", "system.max_total_power": "", "winter.months": " ", "system.loop_interval": "" }, fields);
  assert.deepEqual(sent, { "system.min_output_limit": 35, "system.max_total_power": "", "winter.months": [10, 11], "system.deadband": null, "system.loop_interval": "" });
  assert.equal(features["system.min_output_limit"], "");
});

test("an emptied broker port goes out as its default port, unless the broker's address is emptied too", () => {
  const saved = { zendure_mqtt: { host: "b", port: 1884 } };
  const draft = { features: {}, grid_meter: { type: "shelly", port: "" }, zendure_mqtt: { host: "b", port: "", tls_mode: "system_ca" } };
  const sent = sentDraft(draft, {}, new Map(), saved, {});
  assert.equal(sent.grid_meter.port, "");
  assert.equal(sent.zendure_mqtt.port, 8883);
  const off = sentDraft({ features: {}, zendure_mqtt: { host: "", port: "" } }, {}, new Map(), saved, {});
  assert.equal("port" in off.zendure_mqtt, false);
  assert.equal(draft.zendure_mqtt.port, "");
});

test("a list departs from its default by its items, not by the spacing around them", () => {
  const phases = { path: "x.channels", type: "string_list", default: ["L1 total", "L2"] };
  assert.equal(departedDefault(phases, "L1 total ,L2"), undefined);
  assert.deepEqual(departedDefault(phases, "L1total, L2"), ["L1 total", "L2"]);
});

test("the departures list every saved value and live override away from its default, by section, then by device", () => {
  const care = {
    id: "battery_care",
    path: "battery_care",
    setup_group: "features",
    fields: [
      { path: "battery_care.points", type: "number", level: "normal", default: 3 },
      { path: "battery_care.old", type: "number", level: "internal", default: 1 },
      { path: "battery_care.key", type: "text", level: "normal", default: "k", secret: true },
    ],
  };
  const tuned = {
    ...system,
    fields: [...system.fields, { path: "system.deadband", type: "number", level: "expert", default: 2 }, { path: "system.min_output_limit", type: "number", group: "limits", level: "normal", default: 35 }],
  };
  const catalog = {
    feature_sections: [tuned, winter, care],
    hardware_sections: [{ id: "devices", fields: [
      { path: "devices[].name", type: "text", default: "WR1", example_default: true, installation_value: true },
      { path: "devices[].max_power", type: "number", default: 800, installation_value: true },
      { path: "devices[].min_soc", type: "number", level: "normal", default: 15 },
      { path: "devices[].winter_policy", type: "select", level: "advanced", options: ["auto", "off"], default: "auto" },
    ] }],
  };
  const config = {
    catalog,
    draft: {
      features: {
        "system.allow_hardware_writes": false,
        "system.deadband": 10,
        "system.min_output_limit": 35,
        "winter.enabled": true,
        "winter.months": [11, 12, 1],
        "battery_care.points": 5,
        "battery_care.old": 4,
        "battery_care.key": "secret",
      },
      devices: [
        { original_name: "WR1", name: "WR1", max_power: 2400, min_soc: 20, winter_policy: "auto" },
        { original_name: "WR2", name: "WR2", min_soc: 15 },
        { original_name: "WR3", name: "WR3", min_soc: 15 },
      ],
    },
  };
  const shown = departures(config).map((group) => [group.id, group.rows.map((row) => [row.field.path, row.value, row.standard, row.tab, row.search])]);
  assert.deepEqual(shown, [
    ["section:system", [
      ["system.allow_hardware_writes", false, true, "safety", "system.allow_hardware_writes"],
      ["system.deadband", 10, 2, "expert", "system.deadband"],
    ]],
    ["section:winter", [["winter.enabled", true, false, "features", ""]]],
    ["section:battery_care", [["battery_care.points", 5, 3, "features", "battery_care.points"]]],
    ["device:0", [["devices[].min_soc", 20, 15, "devices", ""]]],
  ]);
  assert.equal(departures(config)[3].device.name, "WR1");
});

test("a config at its defaults, or one that holds nothing, departs from none", () => {
  const atDefaults = { catalog: { feature_sections: [system, winter] }, draft: { features: { "system.allow_hardware_writes": true, "winter.enabled": false, "winter.months": "1, 11, 12" }, devices: [] } };
  assert.deepEqual(departures(atDefaults), []);
  assert.deepEqual(departures({ catalog: { feature_sections: [system, winter] }, draft: { features: {} } }), []);
  assert.deepEqual(departures(null), []);
});

test("a connection the catalogue marks is never a departure", () => {
  const dashboard = {
    id: "dashboard",
    path: "dashboard",
    setup_group: "features",
    fields: [
      { path: "dashboard.port", type: "number", level: "normal", default: 8080, connection: true },
      { path: "dashboard.history_hours", type: "number", level: "normal", default: 48 },
    ],
  };
  const common = { path: "devices[].min_soc", type: "number", level: "normal", default: 15 };
  const catalog = { feature_sections: [dashboard], hardware_sections: [{ id: "devices", fields: [common, { path: "devices[].port", type: "number", level: "normal", default: 80, connection: true }] }] };
  const config = {
    catalog,
    draft: { features: { "dashboard.port": 8081, "dashboard.history_hours": 72 }, devices: [{ original_name: "WR1", name: "WR1", min_soc: 15, port: 8080 }] },
  };
  const shown = departures(config).map((group) => [group.id, group.rows.map((row) => row.field.path)]);
  assert.deepEqual(shown, [["section:dashboard", ["dashboard.history_hours"]]]);
});

test("a switch the file spells as text is always a departure, listed with its text", () => {
  const gate = system.fields[0];
  assert.deepEqual(["false", "true", 0, 1, "garbage"].map((value) => spelledSwitch(gate, value)), [true, true, true, true, true]);
  assert.deepEqual([true, false, null, undefined].map((value) => spelledSwitch(gate, value)), [false, false, false, false]);
  assert.equal(spelledSwitch(system.fields[1], "40"), false);
  const config = { catalog: { feature_sections: [system] }, draft: { features: { "system.allow_hardware_writes": "true" } } };
  assert.deepEqual(departures(config).map((group) => group.rows.map((row) => [row.field.path, row.value, row.standard])), [[["system.allow_hardware_writes", "true", true]]]);
});

test("a device's departures name its card, and only a card that holds the tuning lists them", () => {
  const catalog = {
    feature_sections: [winter],
    hardware_sections: [{ id: "devices", fields: [
      { path: "devices[].min_soc", type: "number", level: "normal", default: 15 },
      { path: "devices[].legacy", type: "number", level: "internal", default: 1 },
    ] }],
  };
  const config = {
    catalog,
    draft: {
      features: { "winter.enabled": true },
      devices: [
        { original_name: "Hyper", name: "Hyper", kind: "zendure_mqtt", min_soc: 30, legacy: 4 },
        { original_name: "Piko", name: "Piko", kind: "external_mqtt", min_soc: 40 },
        { original_name: "DTU", name: "DTU", kind: "opendtu_http", min_soc: 40 },
        { original_name: "WR", name: "WR" },
      ],
    },
  };
  const groups = departures(config);
  assert.deepEqual(groups.map((group) => [group.id, group.rows.map((row) => [row.field.path, row.device, row.section, row.search])]), [
    ["section:winter", [["winter.enabled", undefined, "winter", ""]]],
    ["device:0", [["devices[].min_soc", "Hyper", undefined, ""]]],
  ]);
  assert.equal(departureMatches(groups[1], groups[1].rows[0], "hyp"), true);
  assert.equal(departureMatches(groups[1], groups[1].rows[0], "minimum"), false);
  assert.equal(departureMatches(groups[1], groups[1].rows[0], "min_soc"), true);
  assert.equal(departureMatches(groups[0], groups[0].rows[0], "hyp"), false);
  assert.equal(departureMatches(groups[0], groups[0].rows[0], ""), true);
});

test("a device's operating values are no sign that the saved config changed", () => {
  const before = [{ name: "WR1", max_power: 800, pv_priority_factor: 1.0, operating_base: { pv_priority_factor: 1.0 } }, { name: "New" }];
  const after = [{ name: "WR1", max_power: 800, pv_priority_factor: 2.0, operating_base: { pv_priority_factor: 2.0 } }, { name: "New" }];
  assert.deepEqual(installedDevices(before), installedDevices(after));
  assert.deepEqual(installedDevices(before), [{ name: "WR1", max_power: 800 }, { name: "New" }]);
  assert.notDeepEqual(installedDevices([{ ...before[0], max_power: 600 }]), installedDevices([before[0]]));
  assert.equal(installedDevices(null), null);
});

test("stored device edits show what the EMS runs now and keep what was changed here", () => {
  const stored = [{ original_name: "WR1", name: "WR1", ip: "10.0.0.9", pv_priority_factor: 1.0, ac_discharge_enabled: true, operating_base: { pv_priority_factor: 1.0, ac_discharge_enabled: false } }];
  const loaded = [{ original_name: "WR1", name: "WR1", ip: "10.0.0.5", pv_priority_factor: 2.0, ac_discharge_enabled: false, operating_base: { pv_priority_factor: 2.0, ac_discharge_enabled: false } }];
  assert.deepEqual(withFreshOperating(stored, loaded), [
    { original_name: "WR1", name: "WR1", ip: "10.0.0.9", pv_priority_factor: 2.0, ac_discharge_enabled: true, operating_base: { pv_priority_factor: 2.0, ac_discharge_enabled: false } },
  ]);
  assert.deepEqual(withFreshOperating([{ name: "New" }], loaded), [{ name: "New" }]);
  assert.equal(withFreshOperating(null, loaded), null);
});

test("a field is edited with the control its type and its choices call for", () => {
  assert.equal(controlFor({ type: "boolean" }), "switch");
  assert.equal(controlFor({ type: "select", options: ["normal", "reduced", "off"] }), "segmented");
  assert.equal(controlFor({ type: "number", options: [0, 1] }), "segmented");
  assert.equal(controlFor({ type: "select", options: ["debug", "info", "warning", "error"] }), "select");
  assert.equal(controlFor({ type: "select", options: ["a", "b", "c"] }, "legacy"), "select");
  assert.equal(controlFor({ type: "select", options: ["only"] }), "select");
  assert.equal(controlFor({ type: "text", options: ["one", "two"] }), "select");
  assert.equal(controlFor({ type: "month_list" }), "months");
  assert.equal(controlFor({ type: "number", unit: "W" }), "stepper");
  assert.equal(controlFor({ type: "integer", scale: [1, 10] }), "stepper");
  assert.equal(controlFor({ type: "number" }), "input");
  assert.equal(controlFor({ type: "integer", min: 1, max: 65535 }), "input");
  assert.equal(controlFor({ type: "number" }, "", "password"), "input");
  assert.equal(controlFor({ type: "text" }), "input");
  assert.equal(controlFor({ type: "string_list" }), "input");
});

test("a stepper's press moves by the unit's natural step", () => {
  assert.equal(stepFor({ type: "integer", unit: "W", min: 0, default: 30 }), 10);
  assert.equal(stepFor({ type: "integer", min: 0, max: 1 }), 1);
  assert.equal(stepFor({ type: "number", min: 0, max: 1 }), 0.1);
  assert.equal(stepFor({ type: "integer", min: 1, max: 65535 }), 1);
  assert.equal(stepFor({ type: "number", unit: "W", min: 0, default: 30 }), 10);
  assert.equal(stepFor({ type: "number", unit: "W/cycle", min: 0 }), 10);
  assert.equal(stepFor({ type: "number", unit: "%", min: 0, max: 100, default: 15 }), 1);
  assert.equal(stepFor({ type: "number", unit: "kWh", min: 0, default: 2 }), 0.1);
  assert.equal(stepFor({ type: "number", unit: "currency/kWh", min: 0, default: 0 }), 0.01);
  assert.equal(stepFor({ type: "number", min: 0, default: 0.7 }), 0.1);
  assert.equal(stepFor({ type: "number", min: 0.01, max: 100, default: 1 }), 0.1);
  assert.equal(stepFor({ type: "number", min: 0, max: 1, default: 1 }), 0.1);
  assert.equal(stepFor({ type: "number", unit: "s", min: 1, default: 2 }), 1);
});

test("months the operator picked again in another order are no change", () => {
  const months = { path: "winter.months", type: "month_list" };
  const saved = { "winter.months": [10, 11, 12, 1, 2, 3] };
  assert.ok(sameAsSaved(months, [1, 2, 3, 10, 11, 12], saved));
  assert.ok(sameAsSaved(months, [10, 11, 12, 1, 2, 3], saved));
  assert.ok(!sameAsSaved(months, [10, 11, 12, 1, 2], saved));
  assert.ok(sameAsSaved(months, "10, 11, 12, 1, 2, 3", saved));
});

test("a number is drawn as a bar over the range the catalogue gives it, and only then", () => {
  assert.deepEqual(barFor({ type: "number", unit: "%", min: 0, max: 100, scale: [0, 100] }), [0, 100]);
  assert.deepEqual(barFor({ type: "integer", scale: [1, 3] }), [1, 3]);
  assert.equal(barFor({ type: "number", unit: "%", min: 0, max: 100 }), null);
  assert.equal(barFor({ type: "integer", min: 1, max: 65535 }), null);
  assert.equal(barFor({ type: "number", scale: [5, 5] }), null);
  assert.equal(barFor({ type: "text", scale: [0, 100] }), null);
});

test("a wide bar is stepped in round hundredths of it", () => {
  assert.equal(stepFor({ type: "number", unit: "s", min: 0, scale: [0, 7200] }), 100);
  assert.equal(stepFor({ type: "number", unit: "s", min: 0, scale: [0, 86400] }), 1000);
  assert.equal(stepFor({ type: "number", unit: "W", min: 0, scale: [0, 2400] }), 10);
  assert.equal(stepFor({ type: "number", unit: "W", min: 0, scale: [0, 200] }), 1);
  assert.equal(stepFor({ type: "number", unit: "W", min: 0, scale: [0, 50], default: 2 }), 1);
  assert.equal(stepFor({ type: "number", min: 0, scale: [0, 2], default: 1 }), 0.1);
  assert.equal(stepFor({ type: "number", unit: "%", min: 1, max: 3, scale: [1, 3] }), 1);
  assert.equal(stepFor({ type: "number", unit: "%", min: 0, max: 100, scale: [0, 100] }), 1);
  assert.equal(stepFor({ type: "number", unit: "days", min: 0, scale: [0, 3650] }), 50);
  assert.equal(stepFor({ type: "number", min: 0, scale: [0, 1], default: 0.5 }), 0.1);
});


test("a grid meter kept switched off, removed or switched on, counts as a change", () => {
  const saved = { features: {}, devices: [], grid_meter: { type: "shelly" }, grid_meter_alternatives: [{ type: "mqtt" }] };
  assert.equal(changeCount({ ...saved, grid_meter_alternatives: [] }, saved), 1);
  assert.equal(changeCount(saved, saved), 0);
  assert.equal(changeCount({ ...saved, grid_meter_alternatives: undefined }, { ...saved, grid_meter_alternatives: undefined }), 0);
});

test("the forecast misses its place while latitude or longitude is empty, a default standing in for an unheld value", () => {
  const section = { id: "forecast", fields: [{ path: "forecast.latitude", default: null }, { path: "forecast.longitude", default: null }] };
  assert.deepEqual(missingRequired(section, {}), ["forecast.latitude", "forecast.longitude"]);
  assert.deepEqual(missingRequired(section, { "forecast.latitude": 52.4, "forecast.longitude": "" }), ["forecast.longitude"]);
  assert.deepEqual(missingRequired(section, { "forecast.latitude": 0, "forecast.longitude": 0 }), []);
  assert.deepEqual(missingRequired({ ...section, fields: [{ path: "forecast.latitude", default: 52.4 }, { path: "forecast.longitude", default: 13.1 }] }, {}), []);
  assert.deepEqual(missingRequired({ id: "influxdb", fields: [] }, {}), []);
  assert.deepEqual(Object.keys(REQUIRED_WHEN_ON), ["forecast"]);
});

test("a section opened by its address hands the focus to its switch while off, else to what it lacks, else to its heading", () => {
  const forecast = { id: "forecast", enabled_path: "forecast.enabled", fields: [{ path: "forecast.enabled", type: "boolean", default: false }, { path: "forecast.latitude", default: null }, { path: "forecast.longitude", default: null }] };
  assert.equal(arrivalFocus(forecast, {}), '.head input[role="switch"]');
  assert.equal(arrivalFocus(forecast, { "forecast.enabled": true }), ".place input");
  assert.equal(arrivalFocus(forecast, { "forecast.enabled": true, "forecast.latitude": 52.4, "forecast.longitude": 13.1 }), ".summary");
  const influx = { id: "influxdb", enabled_path: "influxdb.enabled", fields: [{ path: "influxdb.enabled", type: "boolean", default: true }] };
  assert.equal(arrivalFocus(influx, {}), ".summary");
  assert.equal(arrivalFocus({ id: "control", fields: [] }, {}), ".summary");
});

const LOCKED_FORECAST = { id: "forecast", enabled_path: "forecast.enabled", requires: { section: "influxdb", path: "influxdb.enabled" }, fields: [{ path: "forecast.enabled", type: "boolean", default: false }, { path: "forecast.latitude", default: null }, { path: "forecast.longitude", default: null }] };
const LOCKED_INFLUX = { id: "influxdb", enabled_path: "influxdb.enabled", required_by: [{ section: "forecast", path: "forecast.enabled" }], fields: [{ path: "influxdb.enabled", type: "boolean", default: true }] };

test("the forecast's switch is held off while InfluxDB is off, and InfluxDB's on while the forecast is on", () => {
  assert.deepEqual(switchLock(LOCKED_FORECAST, { "influxdb.enabled": false }), { section: "influxdb", kind: "needs" });
  assert.equal(switchLock(LOCKED_FORECAST, { "influxdb.enabled": true }), null);
  assert.equal(switchLock(LOCKED_FORECAST, {}), null);
  assert.deepEqual(switchLock(LOCKED_INFLUX, { "forecast.enabled": true }), { section: "forecast", kind: "needed" });
  assert.equal(switchLock(LOCKED_INFLUX, { "forecast.enabled": false }), null);
  assert.equal(switchLock(LOCKED_INFLUX, {}), null);
  assert.equal(switchLock({ id: "winter", enabled_path: "winter.enabled", fields: [] }, { "influxdb.enabled": false }), null);
});

test("a pair already apart is never held, so it can be switched back together", () => {
  const apart = { "forecast.enabled": true, "influxdb.enabled": false };
  assert.equal(switchLock(LOCKED_FORECAST, apart), null);
  assert.equal(switchLock(LOCKED_INFLUX, apart), null);
});

test("a section held off hands the focus to the way to what it needs", () => {
  assert.equal(arrivalFocus(LOCKED_FORECAST, { "influxdb.enabled": false }), ".lock a");
  assert.equal(arrivalFocus(LOCKED_FORECAST, { "influxdb.enabled": true }), '.head input[role="switch"]');
});

test("another section's address names the tab it lives on", () => {
  const config = { status: "ok", catalog: { feature_sections: [LOCKED_INFLUX, LOCKED_FORECAST, { id: "logs", setup_group: "advanced", fields: [] }] } };
  assert.equal(sectionAddress(config, "influxdb"), "features/influxdb");
  assert.equal(sectionAddress(config, "logs"), "expert/logs");
});

test("the forecast's broker is a choice of the brokers it can publish to", () => {
  const field = { path: PUBLISH_BROKER_PATH, type: "text" };
  const brokers = [{ ref: "ems-mqtt", address: "ems-mqtt:1883", builtin: true }, { ref: "garage", address: "192.168.1.10:1883", builtin: false }];
  const labels = { builtin: "Built-in MQTT broker", unavailable: "not available" };
  const chosen = brokerChoice(field, brokers, labels);
  assert.deepEqual(chosen.options, ["ems-mqtt", "garage"]);
  assert.deepEqual(chosen.optionLabels, { "ems-mqtt": "Built-in MQTT broker", garage: "garage (192.168.1.10:1883)" });
  assert.equal(chosen.held, false);
  assert.equal(controlFor(chosen, "garage"), "select");
  const twice = brokerChoice(field, [...brokers, { ref: "local-bridge", address: "ems-mqtt:1883", builtin: true }], labels);
  assert.deepEqual(Object.values(twice.optionLabels), ["Built-in MQTT broker (ems-mqtt)", "garage (192.168.1.10:1883)", "Built-in MQTT broker (local-bridge)"]);
  assert.equal(brokerChoice(field, [], labels).held, true);
  assert.equal(brokerChoice(field, null, labels), field);
  const gone = brokerChoice(field, brokers, labels, "elsewhere");
  assert.deepEqual(gone.options, ["elsewhere", "ems-mqtt", "garage"]);
  assert.equal(gone.optionLabels.elsewhere, "elsewhere (not available)");
  const held = brokerChoice(field, [], labels, "garage");
  assert.deepEqual([held.held, held.options, held.optionLabels.garage, controlFor(held, "garage")], [true, ["garage"], "garage (not available)", "select"]);
  assert.equal(brokerChoice(field, brokers, labels, "garage").optionLabels.garage, "garage (192.168.1.10:1883)");
  const other = { path: PUBLISH_ENABLED_PATH, type: "boolean" };
  assert.equal(brokerChoice(other, brokers, labels), other);
});

test("the publishing group says what its broker lacks, and the way to a built-in broker switched off", () => {
  const brokers = [{ ref: "garage", address: "192.168.1.10:1883", builtin: false }];
  const values = (on, broker) => ({ [PUBLISH_ENABLED_PATH]: on, [PUBLISH_BROKER_PATH]: broker });
  const note = (key, warn, addons) => ({ key: `forecast.publish.${key}`, warn, addons });
  assert.equal(publishNote(values(true, "garage"), brokers), null);
  assert.equal(publishNote(values(false, null), brokers), null);
  assert.deepEqual(publishNote(values(true, null), brokers), note("choose", true, false));
  assert.deepEqual(publishNote(values(false, "elsewhere"), brokers), note("unknown", true, false));
  assert.deepEqual(publishNote(values(true, null), []), note("none", true, false));
  assert.equal(publishNote(values(false, null), []), null);
  assert.equal(publishNote(values(true, null), null), null);

  const off = { on: false, refs: ["ems-mqtt", "local-bridge"] };
  assert.deepEqual(publishNote(values(true, "ems-mqtt"), brokers, off), note("builtinOff", true, true));
  assert.deepEqual(publishNote(values(false, "local-bridge"), brokers, off), note("builtinOffChosen", false, true));
  assert.deepEqual(publishNote(values(true, "local-bridge"), brokers, off), note("builtinOff", true, true));
  assert.deepEqual(publishNote(values(true, "garage"), brokers, off), note("builtinOffHint", false, true));
  assert.deepEqual(publishNote(values(false, null), [], off), note("none", false, true));
  assert.deepEqual(publishNote(values(true, null), [], off), note("none", true, true));
  assert.deepEqual(publishNote(values(true, null), brokers, off), note("choose", true, true));
  assert.equal(publishNote(values(true, "garage"), brokers, { on: true, refs: ["ems-mqtt"] }), null);
  assert.deepEqual(publishNote(values(true, "elsewhere"), brokers, off), note("unknown", true, false));
});

test("every feature is in exactly one group of the Features tab, and a group keeps the catalogue's order and drops out when empty", () => {
  const grouped = FEATURE_GROUPS.flatMap((group) => group.features);
  assert.deepEqual([...grouped].sort(), [...FEATURE_IDS].sort());
  assert.equal(new Set(grouped).size, grouped.length);
  const list = ["zendure_mqtt", "winter", "dashboard", "frost_recorder", "ac_charge_control"].map((id) => ({ id }));
  assert.deepEqual(featureGroups(list).map((group) => [group.id, group.sections.map((section) => section.id)]), [
    ["control", ["winter", "ac_charge_control"]],
    ["system", ["zendure_mqtt", "dashboard", "frost_recorder"]],
  ]);
  assert.deepEqual(featureGroups([{ id: "dashboard" }]).map((group) => group.id), ["system"]);
});

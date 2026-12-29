// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { FINDING_STAGES, HANDOVER_STEPS, QUICK_BLOCKERS, QUICK_KEY, QUICK_STAGES, SAVING_STAGES, markWorking, quickMark, quickReview, quickSteps, reviewHandover, shownStages, storedQuick } from "../src/lib/quickSetup.js";
import { SETUP_STEPS } from "../src/lib/setup.js";

const states = (steps) => steps.map((step) => step.state);

test("the stages before the one at work are done, it runs, those after wait, and a stop marks it failed", () => {
  assert.deepEqual(states(quickSteps("finding", "devices")), ["done", "running", "pending", "pending", "pending", "pending"]);
  assert.deepEqual(states(quickSteps("saving", "prepare")), ["done", "done", "done", "done", "running", "pending"]);
  assert.deepEqual(states(quickSteps("stopped", "start")), ["done", "done", "done", "done", "done", "failed"]);
  assert.deepEqual(states(quickSteps("review", "settings")), ["done", "done", "done", "pending", "pending", "pending"]);
  assert.deepEqual(states(quickSteps("done", "start")), Array(6).fill("done"));
  const step = quickSteps("finding", "release")[0];
  assert.deepEqual([step.label, step.tone, step.icon], ["quick.stage.release", "c-acc", "loader"]);
});

test("the list shows the finding stages until the found devices are saved, then the saving ones", () => {
  assert.deepEqual(shownStages("finding", "devices").map((step) => step.id), FINDING_STAGES);
  assert.deepEqual(shownStages("stopped", "release").map((step) => step.id), FINDING_STAGES);
  assert.deepEqual(shownStages("saving", "save").map((step) => step.id), SAVING_STAGES);
  assert.deepEqual(shownStages("stopped", "prepare").map((step) => step.id), SAVING_STAGES);
  assert.deepEqual(shownStages("done", "start").map((step) => step.id), SAVING_STAGES);
});

test("every stage hands over to a Guided Setup step that exists", () => {
  assert.deepEqual(Object.keys(HANDOVER_STEPS), QUICK_STAGES);
  for (const step of Object.values(HANDOVER_STEPS)) assert.ok(SETUP_STEPS.includes(step), step);
  assert.equal(HANDOVER_STEPS.settings, "config");
  assert.equal(HANDOVER_STEPS.prepare, "deployment");
});

test("the found list hands over to the search when a device is missing, and to the settings otherwise", () => {
  assert.deepEqual(QUICK_BLOCKERS.map((blocker) => [blocker, reviewHandover(blocker)]), [["noBattery", "devices"], ["noMeter", "devices"], ["chooseMeter", "config"], ["checking", "config"], ["settings", "config"]]);
  assert.equal(reviewHandover(""), "config");
});

const meter = { observation_id: "obs:v1:meter-1", role_suggestion: "grid_meter", display_name: "Shelly Pro 3EM", model: "Shelly Pro 3EM", ip: "192.168.1.52" };
const otherMeter = { observation_id: "obs:v1:meter-2", role_suggestion: "grid_meter", display_name: "EcoTracker", model: "EcoTracker", ip: "192.168.1.53" };
const inverter = { observation_id: "obs:v1:inv-1", role_suggestion: "inverter", display_name: "SolarFlow 800 Pro", model: "SolarFlow 800 Pro", ip: "192.168.1.50" };
const available = new Map([[meter.observation_id, meter], [inverter.observation_id, inverter]]);
const meterItem = { role: "grid_meter", source_id: "obs:v1:meter-1", draft_item_id: "item-m", display_name: "Shelly Pro 3EM", ip: "192.168.1.52" };
const inverterItem = { role: "inverter", source_id: "obs:v1:inv-1", draft_item_id: "item-i", display_name: "INV 1", ip: "192.168.1.50", enabled: true };

test("the found list is the draft's grid meter and batteries, and saves once the server's check is ready", () => {
  const review = quickReview({ draft: { items: [meterItem, inverterItem], selections: [] }, meters: [meter], available, preview: { ready: true } });
  assert.deepEqual(review.meter, { id: "item-m", kind: "grid_meter", label: "quick.kind.grid_meter", name: "Shelly Pro 3EM", model: "", address: "192.168.1.52" });
  assert.deepEqual(review.batteries, [{ id: "item-i", kind: "battery", label: "setup.devices.inverter", name: "INV 1", model: "SolarFlow 800 Pro", address: "192.168.1.50" }]);
  assert.deepEqual([review.blocker, review.ready, review.choices], ["", true, []]);
});

test("a row names the model only where its name does not, and never a type id", () => {
  const shelly = { observation_id: "obs:v1:shelly", role_suggestion: "grid_meter", display_name: "Shelly Pro / Gen2 meter", device_type: "shelly_pro_em", ip: "192.168.100.93" };
  const flow = { observation_id: "obs:v1:flow-2", role_suggestion: "inverter", display_name: "Zendure SolarFlow 800 Pro 2", model: "solarFlow800Pro2", ip: "192.168.100.77" };
  const seen = new Map([[shelly.observation_id, shelly], [flow.observation_id, flow], [inverter.observation_id, inverter]]);
  const items = [
    { role: "grid_meter", source_id: shelly.observation_id, draft_item_id: "item-s", display_name: "Shelly Pro / Gen2 meter", device_type: "shelly_pro_em", ip: shelly.ip },
    { role: "inverter", source_id: flow.observation_id, draft_item_id: "item-f", display_name: "Zendure SolarFlow 800 Pro 2 #2", device_type: "zendure_solarflow800pro2", ip: flow.ip, enabled: true },
    inverterItem,
  ];
  const review = quickReview({ draft: { items, selections: [{ device_id: "mqtt-1", display_name: "Balcony", device_type: "solarflow_800_pro_2" }] }, meters: [shelly], available: seen, preview: { ready: true } });
  assert.deepEqual([review.meter.name, review.meter.model], ["Shelly Pro / Gen2 meter", ""]);
  assert.deepEqual(review.batteries.map((battery) => [battery.name, battery.model]), [["Zendure SolarFlow 800 Pro 2 #2", ""], ["INV 1", "SolarFlow 800 Pro"], ["Balcony", ""]]);
  const catalog = { zendure_mqtt_hardware_models: [{ id: "solarflow_800_pro_2", energy_class: "pv_battery" }, { id: "solarflow_2400_ac", energy_class: "battery_only" }] };
  const mqtt = (id, profile) => ({ id, display_name: id, config_fragment: { hardware_profile: profile } });
  const labelled = quickReview({ draft: { items: [], selections: [mqtt("A", "solarflow_800_pro_2"), mqtt("B", "solarflow_2400_ac"), mqtt("C", "unknown_model"), mqtt("D", "")] }, catalog }).batteries;
  assert.deepEqual(labelled.map((battery) => battery.label), ["mqtt.wizard.kind.hybrid", "mqtt.wizard.kind.ac_battery", "setup.devices.inverter", "setup.devices.inverter"]);
  assert.equal(quickReview({ draft: { items: [], selections: [mqtt("A", "solarflow_800_pro_2")] } }).batteries[0].label, "setup.devices.inverter");
  const choices = quickReview({ draft: { items: [inverterItem], selections: [] }, meters: [meter, { ...otherMeter, display_name: "Kitchen meter" }], available, preview: null }).choices;
  assert.deepEqual(choices.map((choice) => [choice.name, choice.model]), [["Shelly Pro 3EM", ""], ["Kitchen meter", "EcoTracker"]]);
  const short = quickReview({ draft: { items: [{ ...inverterItem, display_name: "Zendure SolarFlow 800 Pro 2" }], selections: [] }, meters: [], available: new Map([[inverter.observation_id, { ...inverter, model: "2" }]]), preview: null });
  assert.equal(short.batteries[0].model, "2");
});

test("a battery row says what the device is: an inverter with battery, an AC-coupled battery, or an inverter", () => {
  const classed = (id, energy_class) => ({ ...inverter, observation_id: `obs:v1:${id}`, energy_class });
  const devices = [classed("pv", "pv_battery"), classed("ac", "battery_only"), classed("unknown", undefined), classed("odd", "pv_only")];
  const items = devices.map((device, index) => ({ ...inverterItem, source_id: device.observation_id, draft_item_id: `item-${index}` }));
  const review = quickReview({ draft: { items, selections: [{ device_id: "mqtt-1", display_name: "Balcony" }] }, meters: [], available: new Map(devices.map((device) => [device.observation_id, device])), preview: null });
  assert.deepEqual(review.batteries.map((battery) => battery.label), ["mqtt.wizard.kind.hybrid", "mqtt.wizard.kind.ac_battery", "setup.devices.inverter", "setup.devices.inverter", "setup.devices.inverter"]);
  assert.deepEqual(review.batteries.map((battery) => battery.kind), ["battery", "battery", "battery", "battery", "battery"]);
});

test("what stands in the way of saving: no battery, no meter, a meter to choose, the check running or refused", () => {
  const draft = (items) => ({ items, selections: [] });
  assert.equal(quickReview({ draft: draft([meterItem]), meters: [meter], available, preview: { ready: false } }).blocker, "noBattery");
  assert.equal(quickReview({ draft: draft([meterItem, { ...inverterItem, enabled: false }]), meters: [meter], available, preview: { ready: true } }).blocker, "noBattery");
  assert.equal(quickReview({ draft: draft([inverterItem]), meters: [], available, preview: { ready: true } }).blocker, "noMeter");
  const choosing = quickReview({ draft: draft([inverterItem]), meters: [meter, otherMeter], available, preview: { ready: false } });
  assert.equal(choosing.blocker, "chooseMeter");
  assert.deepEqual(choosing.choices.map((choice) => [choice.id, choice.name, choice.address]), [["obs:v1:meter-1", "Shelly Pro 3EM", "192.168.1.52"], ["obs:v1:meter-2", "EcoTracker", "192.168.1.53"]]);
  assert.equal(quickReview({ draft: draft([meterItem, inverterItem]), meters: [meter], available, preview: null }).blocker, "checking");
  assert.equal(quickReview({ draft: draft([meterItem, inverterItem]), meters: [meter], available, preview: { ready: true }, previewing: true }).blocker, "checking");
  const refused = quickReview({ draft: draft([meterItem, inverterItem]), meters: [meter], available, preview: { ready: false } });
  assert.deepEqual([refused.blocker, refused.ready], ["settings", false]);
});

test("a device found over MQTT counts as a battery of the list", () => {
  const review = quickReview({ draft: { items: [meterItem], selections: [{ id: "sel-1", name: "Hyper 2000" }] }, meters: [meter], available, preview: { ready: true } });
  assert.deepEqual(review.batteries.map((battery) => [battery.id, battery.name]), [["sel-1", "Hyper 2000"]]);
  assert.equal(review.ready, true);
});

test("the stored mark names a phase this console knows, or nothing", () => {
  assert.deepEqual(storedQuick('{"phase":"saving"}'), { phase: "saving" });
  assert.equal(storedQuick('{"phase":"done"}'), null);
  assert.equal(storedQuick("{oops"), null);
  assert.equal(storedQuick(null), null);
  const storage = new Map([[QUICK_KEY, '{"phase":"review"}']]);
  assert.deepEqual(quickMark({ getItem: (key) => storage.get(key) ?? null }), { phase: "review" });
  assert.equal(quickMark({ getItem: () => { throw new Error("blocked"); } }), null);
  assert.deepEqual([{ phase: "finding" }, { phase: "saving" }, { phase: "review" }, null].map(markWorking), [true, true, false, false]);
});

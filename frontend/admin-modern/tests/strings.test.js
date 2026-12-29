// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import { ADD_DEVICE_GROUPS } from "../src/lib/addDevice.js";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { STRINGS } from "../src/i18n/strings.js";
import { STRINGS as DASHBOARD_STRINGS } from "../../dashboard-modern/src/i18n/strings.js";
import { APP_KEYS, SHARED_STRINGS } from "../../shared/i18n/strings.js";
import { PAGES } from "../src/app/pages.js";
import { EMS_REFUSALS } from "../src/lib/ems.js";
import { KNOWN_ERRORS, KNOWN_SENTENCES } from "../src/lib/errors.js";
import { FINDINGS, INSTALL_STATES, CONTAINER_STATUSES } from "../src/lib/health.js";
import { CONTROL_STATUSES, CONTROL_TRANSPORTS } from "../src/lib/control.js";
import { DISPLAY_STATES, SERVICES, SYNC_ACTIONS, CONFIG_STATES, PLAN_MESSAGES, SERVICE_REFUSALS } from "../src/lib/services.js";
import { BACKUP_PURPOSES, BACKUP_TYPES, CREATE_SCOPES, CREATE_STEPS, RESTORE_STEPS, FILE_ACTIONS, INFLUX_REASONS, LIST_WARNINGS, STEP_STATES } from "../src/lib/backups.js";
import { ALIGNMENT_STAGES, WORKFLOW_OWNERS, WORKFLOW_STATES, STALE_REASONS } from "../src/lib/workflow.js";
import { CHECK_IDS, CHECK_STATUSES, RUN_MODES, UNAVAILABLE_MESSAGES } from "../src/lib/diagnostics.js";
import { CHANNELS, UPGRADE_STATES, PAIR_STATES, RELEASE_NOTES, RELEASE_GROUPS } from "../src/lib/updates.js";
import { PHASES, OPTION_GROUPS, UPGRADE_STAGES } from "../src/lib/upgrade.js";
import { RUNTIME_STATES, STATUS_SOURCES, BROKER_ISSUES, DEVICE_STATES } from "../src/lib/telemetry.js";
import { REASON_WORDS } from "../src/lib/devices.js";
import { SAID_REASONS } from "../src/lib/homewizard.js";
import { SETUP_STEPS, DOCKER_MODES, DOCKER_STATES, RECOVERY_REASONS } from "../src/lib/setup.js";
import { BUSY_OPERATIONS, CONFIG_CONFLICTS, CONTINUITY, SWITCH_REASONS } from "../src/lib/setupDraft.js";
import { AUTOMATIC_FEATURES, DEVICE_KINDS, EDIT_TABS, FEATURE_IDS, HISTORY_KINDS, MQTT_SOURCES, RISKS } from "../src/lib/settings.js";
import { ASSISTANT_STATES, STEP_IDS, TASKS } from "../src/lib/assistant.js";
import { QUICK_BLOCKERS, QUICK_STAGES, STOP_REASONS } from "../src/lib/quickSetup.js";
import { BROKER_ACCESS, BROKER_CHOICE_ERRORS, BROKER_ISSUES as MQTT_BROKER_ISSUES, MAPPING_EDITOR_ISSUES, BROKER_STATES, CONNECT_TYPES, DEVICE_KINDS as MQTT_DEVICE_KINDS, ADOPT_REFUSALS, EMS_CHANGES, EMS_UNKNOWN_REASONS, SAVED_KINDS, LIVE_LABELS, MAPPING_ISSUES, MAPPING_STEPS, SILENCE_REASONS, TARGETS, UNITS, VALUE_REASONS, connectSteps } from "../src/lib/mqtt.js";

const LANGS = ["en", "de", "nl", "fr"];
const SRC = join(dirname(fileURLToPath(import.meta.url)), "../src");

function sources(dir = SRC) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(svelte|js)$/.test(name) && name !== "strings.js" ? [readFileSync(path, "utf8")] : [];
  });
}

const placeholders = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
const exists = (key) => Boolean(STRINGS[key] || SHARED_STRINGS[key] || DASHBOARD_STRINGS[key]);

/**
 * Keys both tables name with different words. The console carries the
 * dashboard's pages and its words win there (``useStrings`` rank); each entry
 * is a sentence about the same thing, said once for the whole app.
 */
const OWN_WORDS = ["app.pageFailed", "error.auth_not_configured", "error.csrf_failed", "error.login_rate_limited", "error.not_authenticated"];

test("a key both apps name has the same words, or the console's are meant to win", () => {
  const differing = Object.keys(STRINGS).filter((key) => key in DASHBOARD_STRINGS && JSON.stringify(STRINGS[key]) !== JSON.stringify(DASHBOARD_STRINGS[key]));
  assert.deepEqual(differing.sort(), [...OWN_WORDS].sort());
});

test("every key carries all four languages", () => {
  for (const [key, entry] of Object.entries(STRINGS)) {
    for (const lang of LANGS) {
      assert.equal(typeof entry[lang], "string", `${key} has no ${lang}`);
      assert.ok(entry[lang].trim().length, `${key} is empty in ${lang}`);
    }
  }
});

test("placeholders are the same in every language", () => {
  for (const [key, entry] of Object.entries(STRINGS)) {
    const expected = placeholders(entry.en);
    for (const lang of LANGS) assert.deepEqual(placeholders(entry[lang]), expected, `${key} (${lang})`);
  }
});

test("a key lives in one table only, and the app defines the keys the shell reads", () => {
  assert.deepEqual(Object.keys(STRINGS).filter((key) => key in SHARED_STRINGS), []);
  assert.deepEqual(APP_KEYS.filter((key) => !STRINGS[key]), []);
});

test("every literal key the components ask for exists, and every counted one has its plural forms", () => {
  const used = new Set();
  const counted = new Set();
  for (const text of sources()) {
    for (const match of text.matchAll(/\bt\(\s*"([a-zA-Z0-9_.\-:]+)"/g)) used.add(match[1]);
    for (const match of text.matchAll(/\b(?:label|key|messageKey|nameKey)\s*[:=]\s*"([a-z][a-zA-Z0-9_\-:]*\.[a-zA-Z0-9_.\-:]+)"/g)) used.add(match[1]);
    for (const match of text.matchAll(/\btn\(\s*"([a-zA-Z0-9_.\-:]+)"/g)) counted.add(match[1]);
  }
  assert.deepEqual([...used].filter((key) => !exists(key)), []);
  assert.deepEqual([...counted].filter((key) => !exists(`${key}.one`) || !exists(`${key}.other`)), []);
});

test("every generated key family is complete", () => {
  const required = [
    ...PAGES.flatMap((page) => [`nav.${page.id}`, `page.${page.id}.sub`, ...(page.shortLabel ? [page.shortLabel] : [])]),
    ...EMS_REFUSALS.flatMap((code) => [`ems.${code}`, `ems.${code}.next`]),
    ...KNOWN_ERRORS.map((code) => `error.${code}`),
    ...Object.values(KNOWN_SENTENCES),
    ...Object.values(RELEASE_NOTES),
    ...Object.values(LIST_WARNINGS),
    ...Object.values(PLAN_MESSAGES),
    ...Object.values(UNAVAILABLE_MESSAGES),
    ...BACKUP_PURPOSES.map((purpose) => `backup.purpose.${purpose}`),
    ...Object.keys(STEP_STATES).map((state) => `step.state.${state}`),
    ...INFLUX_REASONS.map((reason) => `backups.scope.influxdb.${reason}`),
    ...AUTOMATIC_FEATURES.map((id) => `feature.${id}`),
    ...ASSISTANT_STATES.map((state) => `assistant.state.${state}`),
    ...QUICK_STAGES.map((stage) => `quick.stage.${stage}`),
    ...QUICK_BLOCKERS.map((blocker) => `quick.blocker.${blocker}`),
    ...STOP_REASONS.map((reason) => `quick.stop.${reason}`),
    ...RELEASE_GROUPS.map((group) => `updates.group.${group.id}`),
    ...[...STEP_IDS, "dashboard"].map((id) => `assistant.step.${id}.title`),
    ...["off", "stopped", "docker", "noAddress"].map((reason) => `assistant.step.dashboard.${reason}`),
    ...["none", "partial", "legacy", "missing", "installed"].map((kind) => `assistant.lead.${kind}`),
    ...TASKS.flatMap((task) => [`assistant.task.${task.id}.title`, `assistant.task.${task.id}.text`]),
    ...Object.keys(FINDINGS).filter((code) => code !== "installation_incomplete").flatMap((code) => [`finding.${code}.title`, `finding.${code}.next`]),
    ...Object.keys(FINDINGS).filter((code) => !["installation_incomplete", "installation_warning"].includes(code)).map((code) => `finding.${code}.message`),
    ...Object.values(FINDINGS).flat().map((action) => action.label),
    ...INSTALL_STATES.flatMap((state) => [`install.state.${state}`, `install.message.${state}`]),
    ...CONTAINER_STATUSES.map((status) => `container.status.${status}`),
    ...SAID_REASONS.map((reason) => `devices.homewizard.reason.${reason}`),
    ...["config", "compose", "data"].map((name) => `health.path.${name}`),
    ...["loading", "ok", "info", "warning", "error", "none", "unreadable"].map((level) => `health.pill.${level}`),
    ...["loading", "ok", "none", "unreadable"].map((level) => `overview.verdict.${level}`),
    ...Object.keys(CONTROL_STATUSES).flatMap((status) => [`control.status.${status}`, `control.short.${status}`]),
    ...CONTROL_TRANSPORTS.map((gate) => `control.transport.${gate}`),
    ...["blocked", "idle"].map((state) => `control.gate.${state}`),
    ...[...DISPLAY_STATES, "unknown"].flatMap((state) => [`service.state.${state}`, `service.detail.${state}`]),
    ...SERVICES.map((service) => `service.name.${service}`),
    ...SYNC_ACTIONS.filter((id) => id !== "ems:recreate").map((id) => `services.change.${id}`),
    ...CONFIG_STATES.map((state) => `services.change.ems:recreate.${state}`),
    ...CONFIG_STATES.map((state) => `services.config.${state}`),
    ...SYNC_ACTIONS.map((id) => `services.step.${id}`),
    ...["running", "stopped", "unavailable"].map((state) => `services.desired.${state}`),
    ...SERVICE_REFUSALS.map((status) => `services.status.${status}`),
    ...BACKUP_TYPES.map((type) => `backup.type.${type}`),
    ...CREATE_SCOPES.flatMap((scope) => [`backups.scope.${scope}`, `backups.scope.${scope}.desc`]),
    ...CREATE_STEPS.map((step) => `backup.step.${step}`),
    ...RESTORE_STEPS.map((step) => `backup.step.${step}`),
    ...["rollback", "apply", "postcheck"].map((step) => `backup.step.${step}.typed`),
    ...FILE_ACTIONS.map((action) => `backup.file.${action}`),
    ...WORKFLOW_OWNERS.map((owner) => `workflow.owner.${owner}`),
    ...[...WORKFLOW_STATES, "unknown"].map((state) => `workflow.state.${state}`),
    ...STALE_REASONS.map((reason) => `workflow.stale.${reason}`),
    ...CHECK_IDS.map((id) => `diagnostics.check.${id}`),
    ...Object.keys(CHECK_STATUSES).map((status) => `diagnostics.status.${status}`),
    ...RUN_MODES.map((mode) => `diagnostics.mode.${mode}`),
    ...["ok", "warning", "failed", "unavailable"].map((status) => `diagnostics.overall.${status}`),
    ...["ok", "disabled", "warning", "failed", "unavailable"].flatMap((key) => [`diagnostics.count.${key}.one`, `diagnostics.count.${key}.other`]),
    ...CHANNELS.map((channel) => `updates.channel.${channel}`),
    ...Object.keys(UPGRADE_STATES).map((state) => `updates.state.${state}`),
    ...Object.keys(PAIR_STATES).map((state) => `updates.pair.${state}`),
    ...["backup", "config", "admin", "deploy", "check"].map((step) => `updates.step.${step}`),
    ...["completed", "cancelled"].map((outcome) => `updates.last.${outcome}`),
    ...UPGRADE_STAGES.map((stage) => `upgrade.sub.${stage}`),
    ...["failed", "refused", "cancelled"].map((end) => `upgrade.end.${end}`),
    ...PHASES.flatMap((phase) => [`upgrade.phase.${phase.id}`, `upgrade.phase.${phase.id}.doing`]),
    ...Object.keys(OPTION_GROUPS).flatMap((group) => [`upgrade.choice.${group}`, `upgrade.choice.${group}.desc`]),
    ...Object.keys(RUNTIME_STATES).map((state) => `system.runtime.${state}`),
    ...STATUS_SOURCES.map((source) => `system.source.${source}`),
    ...BROKER_ISSUES.map((issue) => `system.issue.${issue}`),
    ...Object.keys(DEVICE_STATES).map((state) => `system.deviceState.${state}`),
    ...["connected", "running", "configured", "disabled"].map((state) => `system.broker.${state}`),
    ...DEVICE_KINDS.map((kind) => `settings.kind.${kind}`),
    ...MQTT_SOURCES.map((source) => `settings.source.${source}`),
    ...["missing", "invalid"].map((state) => `settings.config.${state}`),
    ...["operation", "workflow"].map((kind) => `recovery.reference.${kind}`),
    ...FEATURE_IDS.flatMap((id) => [`feature.${id}`, `feature.${id}.sub`]),
    ...[...EDIT_TABS, "addons", "devices"].map((tab) => `settings.tab.${tab}`),
    ...BROKER_STATES.map((state) => `mqtt.state.${state}`),
    ...BROKER_ACCESS.map((access) => `mqtt.brokers.access.${access}`),
    ...[...MQTT_BROKER_ISSUES, ...MAPPING_ISSUES, ...BROKER_CHOICE_ERRORS, ...MAPPING_EDITOR_ISSUES].map((code) => `mqtt.code.${code}`),
    ...LIVE_LABELS.map((label) => `mqtt.label.${label}`),
    ...SILENCE_REASONS.map((reason) => `mqtt.reason.${reason}`),
    ...VALUE_REASONS.map((reason) => `mqtt.value.${reason}`),
    ...TARGETS.map((target) => `mqtt.target.${target}`),
    ...MAPPING_STEPS.map((step) => `mqtt.step.${step}`),
    ...ADOPT_REFUSALS.map((reason) => `mqtt.mapping.adopt.${reason}`),
    ...SAVED_KINDS.flatMap((kind) => ["head", "until", "read"].map((part) => `mqtt.saved.${part}.${kind}`)),
    ...EMS_CHANGES.map((change) => `mqtt.restart.item.${change}`),
    ...EMS_UNKNOWN_REASONS.map((reason) => `mqtt.saved.silent.${reason}`),
    ...HISTORY_KINDS.map((kind) => `history.question.${kind}`),
    ...MQTT_DEVICE_KINDS.flatMap((kind) => [`mqtt.wizard.kind.${kind}`, `mqtt.wizard.kind.${kind}.hint`]),
    ...Object.keys(UNITS).map((unit) => `mqtt.unit.${unit}`),
    ...CONNECT_TYPES.flatMap((type) => [`mqtt.connect.type.${type}`, ...connectSteps(type)]),
    ...EDIT_TABS.map((tab) => `settings.tab.${tab}.sub`),
    ...ALIGNMENT_STAGES.map((stage) => `alignment.stage.${stage}`),
    ...REASON_WORDS.map((word) => `devices.reason.${word}`),
    ...["live", "restart"].map((when) => `settings.edit.when.${when}`),
    ...["advanced", "expert"].map((level) => `settings.edit.level.${level}`),
    ...RISKS.flatMap((risk) => [`settings.risk.${risk}`, `settings.risk.${risk}.hint`]),
    ...["control_stability", "data_loss"].map((risk) => `settings.risk.${risk}.shared`),
    ...SETUP_STEPS.map((step) => `setup.title.${step}`),
    ...RECOVERY_REASONS.map((reason) => `setup.recovery.${reason}`),
    ...["local_api", "local_mqtt", "zendure_mqtt"].map((source) => `setup.source.${source}`),
    ...["checking", "enabled", "disabled", "unavailable", "noAnswer"].map((state) => `setup.mdns.${state}`),
    ...["idle", "probing", "added", "none", "unavailable"].map((state) => `setup.gateway.${state}`),
    ...["unavailable", "refreshed", "failed", "probeFailed", "probed"].map((kind) => `setup.brokers.${kind}`),
    ...["tcp_open", "mqtt_connected", "mqtt_listened_no_topics", "topics_seen", "auth_failed", "tls_failed", "connection_failed", "timeout"].map((status) => `setup.attempt.${status}`),
    ...["ready", "failed", "working", "loading", "notStarted"].map((state) => `setup.chip.release.${state}`),
    ...["empty", "draft", "needsAttention", "valid"].map((state) => `setup.chip.config.${state}`),
    ...["starting", "failed", "running", "ready"].map((state) => `setup.chip.start.${state}`),
    ...["emptyName", "duplicateName", "noInverter", "chooseGridMeter", "noGridMeter", "twoGridMeters", "gridMeterStale", "waiting", "selected", "planChanged"].map((key) => `setup.hint.${key}`),
    ...["superseded", "unavailable", "ready", "checking", "attention"].map((verdict) => `setup.config.verdict.${verdict}`),
    ...["downloadShort", "downloadDiffer", "preparing", "downloaded", "applying", "created", "applied", "stale", "planChanged", "fixFirst"].map((key) => `setup.config.status.${key}`),
    ...CONFIG_CONFLICTS.map((code) => `setup.config.status.conflict.${code}`),
    ...[...BUSY_OPERATIONS, "other"].map((operation) => `setup.operation.${operation}`),
    ...[...CONTINUITY, "unresolved"].map((key) => `setup.continuity.${key}`),
    ...[...SWITCH_REASONS, "other"].map((reason) => `setup.switchReason.${reason}`),
    ...["serialRequired", "generationRequired", "serialTaken", "hostRequired", "hostTaken", "typeRequired"].map((error) => `setup.manualError.${error}`),
    ...["unknown", "unavailable", "source_unavailable", "not_ready", "available"].map((status) => `setup.manualControl.${status}`),
    ...["productKey", "mqttId"].map((part) => `setup.manualControl.missing.${part}`),
    ...["preparing", "ready", "failed", "noRelease", "noConfig", "noDocker", "auto"].map((key) => `setup.deploy.status.${key}`),
    ...DOCKER_STATES.map((state) => `setup.docker.${state}`),
    ...DOCKER_MODES.map((mode) => `setup.dockerMode.${mode}`),
    ...["starting", "conflict", "failed", "running", "notPrepared", "noDocker", "ready"].map((key) => `setup.run.status.${key}`),
    ...["ems", "influxdb"].map((service) => `setup.run.conflict.existing.${service}`),
    ...["ems", "influxdb", "admin"].map((service) => `setup.service.${service}`),
    ...["controlOn", "controlOff", "writesOn", "writesSome", "writesOff", "dryRun", "simulation", "max", "device", "min"].map((part) => `setup.config.safetySummary.${part}`),
    ...["networkCount", "routerCount", "credentialCount", "bridgePasswordCount", "mappingCount"].flatMap((key) => ["one", "other"].map((form) => `setup.devices.${key}.${form}`)),
    ...["one", "other"].map((form) => `setup.config.advancedChanged.${form}`),
  ];
  assert.deepEqual([...new Set(required)].filter((key) => !exists(key)), []);
});

test("no orphan keys: each key is used literally or belongs to a generated family", () => {
  const text = sources().join("\n");
  const families = [
    "mqtt.state.", "mqtt.brokers.access.", "mqtt.code.", "mqtt.label.", "mqtt.reason.", "mqtt.value.", "mqtt.target.", "mqtt.wizard.kind.", "mqtt.step.", "mqtt.mapping.adopt.", "mqtt.unit.", "mqtt.connect.type.", "mqtt.connect.shelly_gen2.", "mqtt.connect.shelly_gen1.", "mqtt.connect.tasmota.", "mqtt.connect.dtu.", "mqtt.connect.other.", "mqtt.topics.count.", "mqtt.saved.silent.", "mqtt.saved.head.", "mqtt.saved.until.", "mqtt.saved.read.", "mqtt.restart.item.",
    "nav.", "page.", "error.", "finding.", "install.", "container.status.", "health.path.", "health.pill.", "overview.verdict.",
    "overview.attention.", "overview.notes.", "backup.purpose.", "backups.scope.influxdb.", "step.state.", "control.status.", "control.short.", "control.transport.", "control.gate.", "control.writing.",
    "service.", "settings.featureGroup.", "services.change.", "services.config.", "services.step.", "services.desired.", "services.status.",
    "influx.state.", "influx.last.", "influx.progress.", "influx.outcome.", "influx.step.", "influx.working.",
    "backup.type.", "backup.step.", "backup.file.", "backups.scope.", "workflow.owner.", "workflow.state.", "workflow.stale.",
    "diagnostics.check.", "diagnostics.status.", "diagnostics.mode.", "diagnostics.overall.", "diagnostics.count.",
    "autoUpdate.state.", "autoUpdate.last.", "autoUpdate.channel.",
    "updates.channel.", "updates.group.", "updates.state.", "updates.pair.", "updates.step.", "updates.showAll.", "updates.last.", "system.runtime.", "system.source.",
    "upgrade.sub.", "upgrade.phase.", "upgrade.choice.", "upgrade.migration.", "upgrade.migrationLoses.", "upgrade.end.",
    "system.issue.", "system.deviceState.", "system.broker.", "system.brokerDevices.", "system.metrics.", "system.migrationNeeded.",
    "system.migrationLosesControl.", "settings.kind.", "settings.source.", "settings.config.", "settings.devicesSub.", "recovery.reference.",
    "settings.tab.", "settings.edit.when.", "settings.edit.level.", "settings.risk.", "settings.edit.unsaved.",
    "settings.edit.invalid.", "system.migrationConfirmDevices.", "alignment.stage.",
    "devices.field.", "devices.homewizard.reason.", "devices.enabledHint.", "devices.maturity.", "devices.operation.", "devices.mqtt.state.", "devices.reason.", "devices.mqtt.note.", "devices.external.model.",
    "devices.external.state.", "devices.external.note.", "discovery.target.", "discovery.outcome.", "discovery.title.", "discovery.status.", "discovery.note.", "discovery.action.", "sources.message.", "devices.mqttForm.error.", "setup.step.", "setup.build.", "setup.action.", "setup.check.", "setup.pipeline.",
    "setup.title.", "setup.chip.", "setup.source.", "setup.mdns.", "setup.gateway.", "setup.attempt.", "setup.brokers.", "setup.hint.",
    "setup.config.verdict.", "setup.config.status.", "setup.operation.", "setup.continuity.", "setup.switchReason.", "setup.manualError.",
    "setup.manualControl.", "setup.deploy.status.", "setup.docker.", "setup.dockerMode.", "setup.run.status.", "setup.run.conflict.existing.", "setup.service.",
    "setup.devices.sourcesEnabled.", "setup.devices.found.", "setup.devices.brokerCount.", "setup.devices.deviceCount.", "setup.devices.ignored.",
    "setup.devices.proposalCount.", "setup.hardware.metersFound.", "setup.hardware.ready.", "setup.recovery.",
    "setup.devices.networkCount.", "setup.devices.routerCount.", "setup.devices.credentialCount.", "setup.devices.bridgePasswordCount.",
    "setup.devices.mappingCount.", "setup.config.safetySummary.", "setup.config.advancedChanged.",
    "quick.stage.", "quick.blocker.", "quick.stop.", "quick.devicesFound.",
    "feature.", "ems.", "assistant.state.", "assistant.lead.", "assistant.task.", "assistant.step.devices.done.", "history.question.",
    ...STEP_IDS.map((id) => `assistant.step.${id}.title`),
    ...["off", "stopped", "docker", "noAddress"].map((reason) => `assistant.step.dashboard.${reason}`),
    ...ADD_DEVICE_GROUPS.flatMap((group) => [`devices.addDevice.group.${group.id}`, ...group.entries.map((entry) => `devices.addDevice.${entry.id}`)]),
  ];
  const orphans = Object.keys(STRINGS).filter((key) => !APP_KEYS.includes(key) && !text.includes(`"${key}"`) && !families.some((prefix) => key.startsWith(prefix)));
  assert.deepEqual(orphans, []);
});

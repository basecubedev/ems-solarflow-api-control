// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Devices, the grid meter and the top-level Zendure MQTT broker in the
 * settings draft: the draft keys, their defaults and the derived control
 * capability the server's preview and apply read. Everything here is pure: it returns a
 * new value and never changes the one it was given.
 */

export const E3DC_DEFAULTS = Object.freeze({ port: 502, unit_id: 1 });
export const SUNSPEC_DEFAULTS = Object.freeze({ port: 502, unit_id: 1 });
export const OPENDTU_DEFAULTS = Object.freeze({ port: 80, max_age_seconds: 60 });
export const AHOYDTU_DEFAULTS = Object.freeze({ port: 80, max_age_seconds: 60 });
export const EZ1_DEFAULTS = Object.freeze({ port: 8050 });
/** Where an inverter read over its maker's Modbus register map answers by default (ems/modbus_inverters.py KINDS). */
export const MODBUS_INVERTER_DEFAULTS = Object.freeze({
  huawei_sun2000_modbus: Object.freeze({ port: 502, unit_id: 1, name: "Huawei" }),
  sungrow_modbus: Object.freeze({ port: 502, unit_id: 1, name: "Sungrow" }),
  victron_gx_modbus: Object.freeze({ port: 502, unit_id: 100, name: "Victron" }),
});
/** An Anker SOLIX battery's Modbus TCP port and unit and the values its entry takes when it names none (``ems/config.py`` anker_device_settings). */
export const ANKER_DEFAULTS = Object.freeze({ port: 502, unit_id: 1, poll_seconds: 5, max_power: 800, rated_charge_power_w: 1200, battery_kwh: 5, min_soc: 10, max_soc: 100 });
/** A Marstek Venus's Local API port and the values its entry takes when it names none (``ems/config.py`` marstek_device_settings). */
export const MARSTEK_DEFAULTS = Object.freeze({ port: 30000, poll_seconds: 60, max_power: 800, rated_charge_power_w: 2500, battery_kwh: 5.12, min_soc: 10, max_soc: 100 });
/** The device kinds the EMS only reads and never controls (``ems.read_only_devices``). */
export const READ_ONLY_KINDS = Object.freeze(["e3dc_modbus", "opendtu_http", "sunspec_modbus", "ahoydtu_http", "apsystems_ez1", "huawei_sun2000_modbus", "sungrow_modbus", "victron_gx_modbus"]);

/** The port an MQTT broker listens on when none is set: 8883 with TLS, else 1883. */
export function mqttDefaultPort(tls) {
  return tls ? 8883 : 1883;
}

/** A typed broker port as a number, left for the server to judge, or the default port when none is typed. */
export function portOrDefault(value, tls) {
  return held(value) ? Number(String(value).trim()) : mqttDefaultPort(tls);
}

/** Whether a value is set: neither missing nor only blanks. */
export function held(value) {
  return value !== null && value !== undefined && String(value).trim() !== "";
}

/** The TLS modes the EMS reads as plain MQTT (``ems.config``); an empty mode leaves it to the tls flag. */
export const PLAIN_TLS_MODES = Object.freeze(["plaintext", "plain", "disabled", "none", "tcp"]);

/** Whether MQTT settings mean TLS the way the EMS reads them: a TLS mode wins over the tls flag. */
export function mqttUsesTls(settings) {
  const mode = String(settings?.tls_mode ?? "").trim().toLowerCase();
  return mode ? !PLAIN_TLS_MODES.includes(mode) : settings?.tls === true;
}
export const D0_TOPIC_PREFIX = "Zendure/sensor/";
export const D0_TOPIC_SUFFIX = "/totalPower";
const METER_BOUND_KEYS = Object.freeze(["token", "has_token", "serial", "pairing_name", "unit_id"]);
const GRID_MQTT_PREFIX = "grid_meter.mqtt.";
/** Connection values a named broker profile owns; never edited beside the reference. */
const GRID_MQTT_CONNECTION = new Set(["grid_meter.mqtt.host", "grid_meter.mqtt.port", "grid_meter.mqtt.username", "grid_meter.mqtt.password"]);
/** name, ip and sn always write, a cleared IP included; other emptied device values are settled when sent (``sentDevices``). */
export const IDENTITY_KEYS = Object.freeze(["name", "ip", "sn"]);

const mapping = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));

export function deviceKind(device) {
  if (device?.kind === "external_mqtt") return "external_mqtt";
  if (READ_ONLY_KINDS.includes(device?.kind)) return device.kind;
  if (device?.kind === "marstek_venus" || device?.type === "marstek_venus") return "marstek_venus";
  if (device?.kind === "anker_solix" || device?.type === "anker_solix") return "anker_solix";
  if (device?.kind === "zendure_mqtt" || device?.type === "zendure_mqtt") return "zendure_mqtt";
  return "local_api";
}

/** The device kinds whose card in the Devices tab holds the tuning every inverter shares (``deviceFields(catalog).common``). */
export const TUNED_KINDS = Object.freeze(["local_api", "zendure_mqtt"]);

/** How many PV inputs a device reports one by one, numbered from 1 (``ems.pv_inputs``). */
export const PV_INPUT_COUNT = 4;
/** The device kinds whose editor offers to mark a PV input empty: those that read their inputs one by one. */
export const PV_INPUT_KINDS = Object.freeze(["local_api", "zendure_mqtt", "external_mqtt", "opendtu_http", "e3dc_modbus", "sunspec_modbus", "ahoydtu_http", "apsystems_ez1", "huawei_sun2000_modbus", "sungrow_modbus", "victron_gx_modbus"]);
export const UNUSED_PV_INPUTS = "unused_pv_inputs";

/** The input numbers a device marks empty, in order, leaving out any that names no input. */
export function emptyInputs(device) {
  const values = Array.isArray(device?.[UNUSED_PV_INPUTS]) ? device[UNUSED_PV_INPUTS] : [];
  return [...new Set(values.filter((value) => Number.isInteger(value) && value >= 1 && value <= PV_INPUT_COUNT))].sort((a, b) => a - b);
}

/**
 * The device with input ``number`` marked empty or in use. A device toggled
 * back sends nothing new: the saved entry's (``original``) list as it was
 * written when it names the same inputs, and no key when it holds none.
 */
export function setInputEmpty(device, number, empty, original = null) {
  const next = clone(device);
  const inputs = new Set(emptyInputs(device));
  if (empty) inputs.add(number);
  else inputs.delete(number);
  const list = [...inputs].sort((a, b) => a - b);
  const saved = original?.[UNUSED_PV_INPUTS] ?? null;
  const readable = Array.isArray(saved) && saved.every((value) => Number.isInteger(value) && value >= 1 && value <= PV_INPUT_COUNT);
  if (readable && String(emptyInputs(original)) === String(list)) next[UNUSED_PV_INPUTS] = clone(saved);
  else if (list.length || saved !== null) next[UNUSED_PV_INPUTS] = list;
  else delete next[UNUSED_PV_INPUTS];
  return next;
}

/**
 * The running EMS's hints for one device (``admin/ems_device_states.py``),
 * as far as the draft has not settled them: a dark input is settled once it
 * is marked empty, a delivering one once it is no longer marked.
 */
export function pvHints(hints, device) {
  const empty = new Set(emptyInputs(device));
  return (Array.isArray(hints) ? hints : []).filter(
    (hint) => hint?.device === device?.original_name && (hint.kind === "dark" ? !empty.has(hint.input) : hint.kind === "delivers" && empty.has(hint.input)),
  );
}

/** The draft key a catalogue device path names: devices[].max_power is max_power. */
export function fieldKey(path) {
  return String(path).replace(/^devices\[\]\./, "");
}

function hardwareSection(catalog, id) {
  return (mapping(catalog).hardware_sections || []).find((section) => section?.id === id) || null;
}

/** The web page keys every kind of device holds (ems/config_catalog.py ``DEVICE_LINK_FIELD_KEYS``). */
export const LINK_KEYS = Object.freeze(["link", "link_scope", "battery_link"]);

/** The kinds without a battery: their card offers the web page alone, which belongs to the inverter. */
export const PV_ONLY_KINDS = Object.freeze(["opendtu_http", "ahoydtu_http", "apsystems_ez1", "sunspec_modbus"]);

/**
 * The catalogue's device fields, split into the identity a Local API device
 * shows, the tuning every inverter shares, and the web page fields every kind
 * of device shows (``LINK_KEYS``).
 */
export function deviceFields(catalog) {
  const fields = hardwareSection(catalog, "devices")?.fields || [];
  const keyOf = (field) => fieldKey(field.path);
  return {
    identity: fields.filter((field) => IDENTITY_KEYS.includes(keyOf(field))),
    common: fields.filter((field) => !IDENTITY_KEYS.includes(keyOf(field)) && !LINK_KEYS.includes(keyOf(field))),
    links: fields.filter((field) => LINK_KEYS.includes(keyOf(field))),
  };
}

/** The web page fields a device's card shows: a device without a battery, a consumer above all, shows the web page alone. */
export function linkFields(fields, device, { consumer = false } = {}) {
  return consumer || PV_ONLY_KINDS.includes(deviceKind(device)) ? fields.filter((field) => fieldKey(field.path) === "link") : fields;
}

export function commonDefaults(catalog) {
  return mapping(mapping(mapping(catalog).default_device).common);
}

/**
 * What each device value falls back to when emptied: its default, and for
 * the power ceiling the system's per-device ceiling, which the EMS takes for
 * a device without one of its own.
 */
export function deviceFallbacks(defaults, features, fields) {
  const typed = String(mapping(features)["system.max_device_power"] ?? "").trim();
  const ceiling = typed === "" ? NaN : Number(typed);
  return { ...mapping(defaults), max_power: Number.isFinite(ceiling) ? ceiling : fields?.get?.("system.max_device_power")?.default ?? mapping(defaults).max_power };
}

/**
 * One device value changed. An emptied value other than the identity is held
 * as "", so its input names the value it falls back to grey until
 * ``sentDevices`` writes that value; where the saved entry (``original``) held
 * nothing, it is unset again, so nothing changes.
 */
export function setDeviceValue(device, key, value, original = null) {
  const next = clone(device);
  if (IDENTITY_KEYS.includes(key)) next[key] = value;
  else putEmptied(next, key, value, !original || held(original[key]));
  return next;
}

/** A typed value, or for an emptied one "" where the saved config held a value (``kept``) and nothing where it did not. */
function putEmptied(target, key, value, kept) {
  if (held(value)) target[key] = value;
  else if (kept) target[key] = "";
  else delete target[key];
}

/**
 * The device list as the server receives it: a value emptied in the editor is
 * written as the value its input named (``deviceFallbacks``), so a device
 * keeps every common value and runs what its card showed. A value the saved
 * entry (in ``saved``, by original name) already held empty is left alone.
 */
export function sentDevices(devices, catalog, fallbacks, saved = []) {
  const keys = new Set(deviceFields(catalog).common.map((field) => fieldKey(field.path)));
  const before = savedByOriginalName(saved);
  return (Array.isArray(devices) ? devices : []).map((device) => {
    const original = before.get(device?.original_name) ?? null;
    return withFallbacks(device, fallbacks, (key) => !keys.has(key) || original?.[key] === "");
  });
}

/** The saved devices by the name a draft device keeps as ``original_name``. */
export function savedByOriginalName(saved) {
  return new Map((Array.isArray(saved) ? saved : []).filter((device) => device?.original_name).map((device) => [device.original_name, device]));
}

/** ``values`` with each value emptied in an editor ("") written as its fallback, except the keys ``kept`` names. */
export function withFallbacks(values, fallbacks, kept = () => false) {
  const next = { ...values };
  for (const [key, value] of Object.entries(mapping(values))) {
    if (value === "" && !kept(key) && held(fallbacks?.[key])) next[key] = clone(fallbacks[key]);
  }
  return next;
}

/** The next free INV_<n> name, as Guided Setup names a new inverter. */
export function nextInverterName(devices) {
  const names = (Array.isArray(devices) ? devices : []).map((device) => String(device?.name ?? "").trim());
  const used = new Set(names.map((name) => name.toLowerCase()));
  let highest = 0;
  for (const name of names) {
    const match = /^INV_([1-9][0-9]*)$/i.exec(name);
    if (match) highest = Math.max(highest, Number(match[1]));
  }
  let number = Math.max(1, highest + 1, names.length + 1);
  while (used.has(`inv_${number}`)) number += 1;
  return `INV_${number}`;
}

function withDefaults(device, catalog) {
  const defaults = commonDefaults(catalog);
  for (const key of Object.keys(defaults)) if (device[key] == null) device[key] = clone(defaults[key]);
  return device;
}

/** A new Local API inverter: the central defaults, never another device's values. */
export function newLocalInverter(devices, catalog) {
  return withDefaults({ original_name: null, name: nextInverterName(devices), ip: "", sn: "", enabled: true }, catalog);
}

/** ``base``, or the first of base2, base3 and so on that no device is named yet. */
function freeName(devices, base) {
  const taken = new Set((devices || []).map((device) => String(device?.name || "")));
  let name = base;
  for (let suffix = 2; taken.has(name); suffix += 1) name = `${base}${suffix}`;
  return name;
}

/** A new read-only E3/DC, named E3DC, E3DC2 and so on. */
export function newE3dc(devices, endpoint = {}) {
  return { kind: "e3dc_modbus", original_name: null, name: freeName(devices, "E3DC"), ip: endpoint.ip || "", port: endpoint.port || E3DC_DEFAULTS.port, unit_id: E3DC_DEFAULTS.unit_id, enabled: true, has_enabled_key: true };
}

/**
 * A new PV inverter read through its SunSpec models, named SunSpec, SunSpec2
 * and so on. A search that found it gives its address, port and unit ID; one
 * that is the default stays unset, so the EMS's defaults apply.
 */
export function newSunSpec(devices, found = {}) {
  const device = { kind: "sunspec_modbus", original_name: null, name: freeName(devices, String(found.name || "").trim() || "SunSpec"), ip: String(found.ip || ""), enabled: true, has_enabled_key: true };
  const port = Number(found.port);
  if (Number.isInteger(port) && port !== SUNSPEC_DEFAULTS.port) device.port = port;
  const unit = Number(found.unit_id);
  if (Number.isInteger(unit) && unit !== SUNSPEC_DEFAULTS.unit_id) device.unit_id = unit;
  return device;
}

/**
 * A new inverter read from an OpenDTU, named OpenDTU, OpenDTU2 and so on. A
 * search that found it gives its address and serial; what it does not give,
 * and a port that is the default, stays unset, so the EMS's defaults apply
 * until one is typed.
 */
export function newOpenDtu(devices, found = {}) {
  return newHttpInverter(devices, found, "opendtu_http", "OpenDTU", OPENDTU_DEFAULTS);
}

/** A new inverter read from an AhoyDTU, named AhoyDTU, AhoyDTU2 and so on, as an OpenDTU's is. */
export function newAhoyDtu(devices, found = {}) {
  return newHttpInverter(devices, found, "ahoydtu_http", "AhoyDTU", AHOYDTU_DEFAULTS);
}

/** A new APsystems EZ1, named EZ1, EZ12 and so on; it has no serial to choose by, its address is the device. */
export function newEz1(devices, found = {}) {
  return newHttpInverter(devices, { ip: found.ip, port: found.port }, "apsystems_ez1", "EZ1", EZ1_DEFAULTS);
}

/**
 * A new inverter read over its maker's Modbus register map, named by its
 * maker (Huawei, Huawei2 and so on); a port and a unit ID that are the kind's
 * defaults stay unset.
 */
export function newModbusInverter(devices, kind, found = {}) {
  const defaults = MODBUS_INVERTER_DEFAULTS[kind];
  const device = { kind, original_name: null, name: freeName(devices, defaults.name), ip: String(found.ip || "") };
  const port = Number(found.port);
  if (Number.isInteger(port) && port > 0 && port <= 65535 && port !== defaults.port) device.port = port;
  const unit = Number(found.unit_id);
  if (Number.isInteger(unit) && unit >= 0 && unit <= 255 && unit !== defaults.unit_id) device.unit_id = unit;
  return { ...device, enabled: true, has_enabled_key: true };
}

/** A new Anker SOLIX entry, read only until its control switch is set; ``found`` is a network-search find. */
export function newAnker(devices, found = {}) {
  const device = { kind: "anker_solix", original_name: null, name: freeName(devices, "Anker"), ip: String(found.ip || ""), control: false };
  const port = Number(found.port);
  if (Number.isInteger(port) && port > 0 && port <= 65535 && port !== ANKER_DEFAULTS.port) device.port = port;
  return { ...device, enabled: true, has_enabled_key: true };
}

/** A new Marstek Venus entry, read only until its control switch is set; ``found`` is a network-search find. */
export function newMarstek(devices, found = {}) {
  const device = { kind: "marstek_venus", original_name: null, name: freeName(devices, "Marstek"), ip: String(found.ip || ""), control: false };
  const port = Number(found.port);
  if (Number.isInteger(port) && port > 0 && port <= 65535 && port !== MARSTEK_DEFAULTS.port) device.port = port;
  return { ...device, enabled: true, has_enabled_key: true };
}

function newHttpInverter(devices, found, kind, name, defaults) {
  const device = { kind, original_name: null, name: freeName(devices, name), ip: String(found.ip || "") };
  if (String(found.serial || "").trim()) device.serial = String(found.serial).trim();
  const port = Number(found.port);
  if (Number.isInteger(port) && port > 0 && port <= 65535 && port !== defaults.port) device.port = port;
  return { ...device, enabled: true, has_enabled_key: true };
}

export function generations(catalog) {
  const list = mapping(catalog).zendure_mqtt_generations;
  return Array.isArray(list) ? list : [];
}

export function hardwareModels(catalog) {
  const list = mapping(catalog).zendure_mqtt_hardware_models;
  return Array.isArray(list) ? list : [];
}

export function hardwareModel(catalog, id) {
  return hardwareModels(catalog).find((model) => model?.id === id) || null;
}

/** The models a generation can be: those that name it as compatible, and the unknown one. */
export function modelsForGeneration(catalog, generation) {
  return hardwareModels(catalog).filter((model) => {
    if (!model?.id) return true;
    const compatible = Array.isArray(model.compatible_generations) ? model.compatible_generations : [model.generation];
    return compatible.includes(generation);
  });
}

/** A new Zendure MQTT inverter, telemetry only until its model and write route are known. */
export function newMqttInverter(devices, catalog) {
  const list = generations(catalog);
  const preferred = list.find((generation) => generation?.default) || list[0];
  return withDefaults(
    {
      kind: "zendure_mqtt",
      original_name: null,
      name: nextInverterName(devices),
      enabled: true,
      has_enabled_key: true,
      serial_number: "",
      device_id: "",
      product_key: "",
      hardware_generation: preferred ? preferred.id : "",
      hardware_model: "",
      power_write_profile: null,
      alternative_layout: false,
      output_control: false,
      supports_output_control: false,
      control_readiness: { ready: false, reason: "hardware_profile_missing" },
      capabilities: { read_power: true, read_soc: true, write_output_limit: false },
    },
    catalog,
  );
}

/**
 * Whether output control can be offered: the device's own backend verdict for
 * its pinned model wins, otherwise the model decides. A generation never
 * authorizes a write.
 */
export function mqttControlSupported(device, model) {
  if (device?.mqtt?.write_protocol === "custom_properties_write" && device.control_readiness?.ready) return true;
  if (!model?.id || !model.control_supported) return false;
  if (device.control_readiness && device.hardware_model === model.id) {
    if (typeof device.supports_output_control === "boolean") return device.supports_output_control;
    return device.control_readiness.ready === true;
  }
  return true;
}

/** What the card says about an MQTT device's control; reads only. */
export function mqttControl(device, catalog) {
  const model = hardwareModel(catalog, device?.hardware_model);
  const supported = mqttControlSupported(device, model);
  const explicitWriteTopic = Boolean(device?.mqtt?.write_topic);
  const trustedWriteTarget = device?.trusted_write_target === true;
  const routeDeviceId = typeof device?.mqtt?.device_id === "string" ? device.mqtt.device_id.trim() : "";
  const proposalRouted = typeof device?.proposal_id === "string" && device.proposal_id.trim() !== "";
  const hasWriteTarget = Boolean(device?.product_key) || explicitWriteTopic || trustedWriteTarget;
  const routeComplete = (Boolean(routeDeviceId) || proposalRouted) && hasWriteTarget;
  const readiness = mapping(device?.control_readiness);
  let state;
  if (!supported) state = model?.id ? "telemetryOnly" : "modelRequired";
  else if (!routeDeviceId && !proposalRouted) state = "routeMissing";
  else if (readiness.reason === "write_target_missing" && !hasWriteTarget) state = "writeTargetMissing";
  else if (readiness.ready && device.hardware_model === model.id) state = "ready";
  else state = "readyAfterCheck";
  return {
    model,
    supported,
    shouldControl: supported && routeComplete,
    showProductKey: Boolean(device?.product_key) || (supported && !explicitWriteTopic && !trustedWriteTarget),
    state,
    blockReason: supported ? "write_target_missing" : String(device?.control_block_reason || (readiness.ready === true ? "" : readiness.reason) || "hardware_profile_missing"),
  };
}

/** Writes the derived capability onto the device, after an explicit change only. */
export function normalizeMqttControl(device, catalog) {
  const next = clone(device);
  const shouldControl = mqttControl(next, catalog).shouldControl;
  next.capabilities = { ...(next.capabilities || { read_power: true, read_soc: true }), write_output_limit: shouldControl };
  next.output_control = shouldControl;
  return next;
}

/** An MQTT device field changed, with what changes along with it. */
export function setMqttValue(device, key, value, catalog) {
  let next = clone(device);
  if (key === "device_id") {
    next.mqtt = { ...(next.mqtt || {}), device_id: String(value).trim() };
  } else if (key === "product_key") {
    next.product_key = value;
    next.mqtt = { ...(next.mqtt || {}), product_key: value };
  } else if (key === "hardware_generation") {
    next.hardware_generation = value;
    next.alternative_layout = false;
    if (!modelsForGeneration(catalog, value).some((model) => model.id === next.hardware_model)) {
      next.hardware_model = "";
      next.power_write_profile = null;
    }
  } else if (key === "hardware_model") {
    next.hardware_model = value;
    next.power_write_profile = hardwareModel(catalog, value)?.power_write_profile ?? null;
  } else {
    next[key] = value;
    return next;
  }
  next = normalizeMqttControl(next, catalog);
  return next;
}

/** Where a configured MQTT device's broker is: its own source, else the one its broker profile resolves to. */
export function connectionSource(device) {
  if (deviceKind(device) === "e3dc_modbus") return "modbus_tcp";
  if (deviceKind(device) === "opendtu_http") return "opendtu_http";
  if (deviceKind(device) === "sunspec_modbus") return "sunspec_modbus";
  if (deviceKind(device) === "ahoydtu_http") return "ahoydtu_http";
  if (deviceKind(device) === "apsystems_ez1") return "apsystems_ez1";
  if (MODBUS_INVERTER_DEFAULTS[deviceKind(device)]) return deviceKind(device);
  if (deviceKind(device) === "marstek_venus") return "marstek_venus";
  if (deviceKind(device) === "anker_solix") return "anker_solix";
  if (deviceKind(device) !== "zendure_mqtt") return deviceKind(device) === "local_api" ? "local_api" : "";
  const source = String(device?.mqtt?.source || device?.broker?.source || device?.mqtt?.effective_source || "").trim();
  if (!source) return "";
  return source === "zendure_cloud_mqtt" ? "zendure_mqtt" : "local_mqtt";
}

/** Removing a device: an installed external entry leaves only by the reference the server issued for it. */
export function removeDevice(draft, index) {
  const devices = [...(draft.devices || [])];
  const [gone] = devices.splice(index, 1);
  const removed = [...(draft.removed_external || [])];
  if (deviceKind(gone) === "external_mqtt" && gone?.entry && gone.entry_ref) removed.push(gone.entry_ref);
  return { devices, removed_external: removed };
}

export function gridVariant(catalog, type) {
  return mapping(mapping(catalog).grid_meter_variants)[type] || null;
}

export function gridIsMqtt(catalog, type) {
  return (gridVariant(catalog, type)?.fields || []).some((path) => path.startsWith(GRID_MQTT_PREFIX));
}

/** The grid meter's web page, which every type of meter holds. */
export const GRID_LINK_FIELD = "grid_meter.link";

/** The grid meter's fields for its type, without what a named broker profile owns, and its web page; a D0 topic is advanced. */
export function gridFields(catalog, meter) {
  const type = String(meter?.type || "");
  const variant = gridVariant(catalog, type);
  const section = hardwareSection(catalog, "grid_meter");
  if (!variant || !section) return [];
  const allowed = new Set(variant.fields || []);
  let fields = (section.fields || []).filter((field) => allowed.has(field.path));
  if (gridIsMqtt(catalog, type) && meter?.mqtt?.broker_ref) fields = fields.filter((field) => !GRID_MQTT_CONNECTION.has(field.path));
  if (type === "zendure_smartmeter_d0") fields = fields.map((field) => (field.path === "grid_meter.mqtt.topic" ? { ...field, level: "advanced" } : field));
  return [...fields, ...(section.fields || []).filter((field) => field.path === GRID_LINK_FIELD)];
}

export function gridValue(meter, path) {
  if (path.startsWith(GRID_MQTT_PREFIX)) return meter?.mqtt?.[path.slice(GRID_MQTT_PREFIX.length)];
  const key = path.replace("grid_meter.", "");
  if (key === "channels" && Array.isArray(meter?.channels)) return meter.channels.join(", ");
  return meter?.[key];
}

/** The operator's answer travels as given; what an emptied field means is the server's to decide. */
export function setGridValue(meter, path, value) {
  const next = clone(meter) || {};
  if (path.startsWith(GRID_MQTT_PREFIX)) next.mqtt = { ...(next.mqtt || {}), [path.slice(GRID_MQTT_PREFIX.length)]: value };
  else next[path.replace("grid_meter.", "")] = value;
  if (next.type === "zendure_smartmeter_d0" && path === "grid_meter.mqtt.topic") next.d0_topic_mode = "manual";
  return next;
}

/**
 * The meter's port. Emptied it goes out empty, which removes it, so the meter
 * type's default applies; where the saved meter (``saved``) held no port, it
 * is unset again, so nothing changes.
 */
export function setGridPort(meter, value, saved = null) {
  const next = clone(meter) || {};
  putEmptied(next, "port", value, held(saved?.port));
  return next;
}

/**
 * Another meter type. The port follows the type unless both share a default
 * port; a port the reader set for a type comes back with it (``ports``, held
 * by the page). A pairing, an API key or a Modbus unit ID belongs to its
 * meter and stays behind.
 * A D0 meter reads plain numbers unless told otherwise.
 */
export function switchGridType(meter, type, catalog, ports = {}) {
  const next = clone(meter) || {};
  const from = String(next.type || "");
  const remembered = { ...ports };
  if (next.port != null && from) remembered[from] = next.port;
  let port;
  if (Object.hasOwn(remembered, type)) port = remembered[type];
  else {
    const before = gridVariant(catalog, from)?.default_port ?? null;
    const after = gridVariant(catalog, type)?.default_port ?? null;
    port = before != null && before === after ? next.port : after;
  }
  if (port == null) delete next.port;
  else next.port = port;
  if (from !== type) for (const key of METER_BOUND_KEYS) delete next[key];
  next.type = type;
  next.present = Boolean(type);
  if (type === "zendure_smartmeter_d0") next.mqtt = { payload_format: "number", ...(next.mqtt || {}) };
  return { meter: next, ports: remembered };
}

export function d0Serial(topic) {
  const text = String(topic || "").trim();
  return text.startsWith(D0_TOPIC_PREFIX) && text.endsWith(D0_TOPIC_SUFFIX) ? text.slice(D0_TOPIC_PREFIX.length, text.length - D0_TOPIC_SUFFIX.length) : "";
}

/** The D0 topic follows the serial typed for it. */
export function setD0Serial(meter, serial) {
  const next = clone(meter) || {};
  const value = String(serial || "").trim();
  const mqtt = { ...(next.mqtt || {}) };
  if (value) mqtt.topic = `${D0_TOPIC_PREFIX}${value}${D0_TOPIC_SUFFIX}`;
  else delete mqtt.topic;
  next.mqtt = mqtt;
  next.d0_topic_mode = "auto";
  return next;
}

/** A stored MQTT password is never shown: an empty field keeps it, the clear box removes it. */
export function setGridPassword(meter, { password, clear }) {
  const next = clone(meter) || {};
  const mqtt = { ...(next.mqtt || {}) };
  if (clear !== undefined) {
    mqtt.clear_password = clear;
    if (clear) mqtt.password = "";
  }
  if (password !== undefined) mqtt.password = password;
  next.mqtt = mqtt;
  return next;
}

export const NO_GRID_METER = Object.freeze({ present: false, type: "", ip: "" });

/** A grid meter about to be set up: present, no type yet, no stored meter behind it. */
export const NEW_GRID_METER = Object.freeze({ present: true, type: "", ip: "" });

/** The grid meters kept switched off beside the active one (``grid_meter_alternatives`` in config.json, #430). */
export function gridAlternatives(draft) {
  return Array.isArray(draft?.grid_meter_alternatives) ? draft.grid_meter_alternatives : [];
}

/** Whether a meter is worth keeping switched off: one the settings hold (a source), even without a type the EMS reads as a Shelly, or one that names a type. */
export function meterSetUp(meter) {
  return Boolean(meter && meter.present !== false && (String(meter.type || "") || String(meter.source || "")));
}

/** Another meter in the active one's place; the active one, where it is set up, is kept switched off. */
export function parkGridMeter(draft, next = NEW_GRID_METER) {
  const current = draft?.grid_meter;
  const kept = gridAlternatives(draft);
  return { grid_meter: { ...next }, grid_meter_alternatives: meterSetUp(current) ? [current, ...kept] : [...kept] };
}

/** A switched-off meter switched on: only one meter is active, so the active one goes off in its place. */
export function activateGridMeter(draft, index) {
  const kept = gridAlternatives(draft);
  if (!kept[index]) return null;
  const rest = kept.filter((_, position) => position !== index);
  const current = draft?.grid_meter;
  return { grid_meter: kept[index], grid_meter_alternatives: meterSetUp(current) ? [current, ...rest] : rest };
}

/** A switched-off meter removed from the settings. */
export function removeGridAlternative(draft, index) {
  return { grid_meter_alternatives: gridAlternatives(draft).filter((_, position) => position !== index) };
}

/** The legacy top-level broker form; a named-profile setup is read-only here. */
export function setBroker(broker, key, value, saved = null) {
  const next = clone(broker) || {};
  if (key === "host") next.host = String(value).trim();
  else if (key === "port") putEmptied(next, "port", String(value ?? "").trim(), held(saved?.port));
  else if (key === "username") next.username = String(value).trim();
  else if (key === "security") {
    next.tls = value === "tls";
    next.tls_explicit = true;
  } else if (key === "password") next.password = value;
  else if (key === "clear") {
    next.clear_password = value;
    if (value) next.password = "";
  }
  if (["host", "port", "username"].includes(key)) next.present = Boolean(next.host);
  return next;
}

/**
 * The saved draft as the editor starts from it: every MQTT device's output
 * control derived once from its model and write route when the draft loads,
 * so an apply sends what the cards say.
 */
export function editableDraft(draft, catalog) {
  if (!draft || !Array.isArray(draft.devices)) return draft;
  return { ...draft, devices: draft.devices.map((device) => (deviceKind(device) === "zendure_mqtt" ? normalizeMqttControl(device, catalog) : device)) };
}

const REASONS = Object.freeze({
  hardware_profile_missing: "model",
  write_method_missing: "model",
  hardware_profile_ambiguous: "model",
  hardware_profile_conflict: "model",
  hardware_generation_unknown: "generation",
  hardware_profile_unknown: "unsupported",
  hardware_profile_deferred: "unvalidated",
  transport_write_not_implemented: "unsupported",
  write_target_missing: "route",
  missing_product_key: "productKey",
  missing_device_id: "deviceId",
  mqtt_device_id_missing: "deviceId",
  missing_write_topic: "route",
  invalid_write_topic: "route",
  identity_route_product_conflict: "identity",
  identity_route_serial_conflict: "identity",
  identity_conflict: "identity",
  broker_source_write_unverified: "brokerUnverified",
  broker_source_unknown: "brokerUnknown",
  output_control_not_observed: "notObserved",
  external_device_read_only: "readOnlyDevice",
});

/** The words for why output control is not available, by the server's reason code. */
export const REASON_WORDS = Object.freeze([...new Set([...Object.values(REASONS), "other"])]);

export function reasonKey(code) {
  return `devices.reason.${REASONS[String(code || "")] || "other"}`;
}

/** The broker reference a typed broker name becomes: local_mqtt, or local_mqtt_<name>. */
export function brokerRef(name) {
  const slug = String(name ?? "").trim().toLowerCase().replace(/[^a-z0-9_-]/g, "").replace(/^[_-]+/, "").replace(/[_-]+$/, "");
  if (!slug || slug === "local_mqtt") return "local_mqtt";
  const suffix = (slug.startsWith("local_mqtt_") ? slug.slice("local_mqtt_".length) : slug).replace(/^[_-]+/, "").replace(/[_-]+$/, "");
  return suffix ? `local_mqtt_${suffix}` : "local_mqtt";
}

/**
 * The local broker typed beside a new MQTT inverter, or null when no host was
 * typed. A username without a password, or the other way round, is refused.
 */
export function manualBroker({ name = "", host = "", port = "", security = "plain", username = "", password = "" } = {}) {
  const address = String(host).trim();
  if (!address) return null;
  const tls = security === "tls";
  const user = String(username).trim();
  return { ref: brokerRef(name), host: address, port: portOrDefault(port, tls), tls, username: user, password, hasAuth: Boolean(user && password), authPartial: Boolean(user) !== Boolean(password) };
}

/** A new MQTT inverter bound to a typed local broker; its password travels only as the saved credential's reference. */
export function onLocalBroker(device, broker, credentialsRef = "") {
  const next = clone(device);
  next.mqtt = { broker_ref: broker.ref, topic_family: "", base_topic: null, device_id: "" };
  next.broker = { ref: broker.ref, host: broker.host, port: broker.port, tls: broker.tls, tls_insecure: false, tls_mode: "", source: "local_mqtt" };
  if (credentialsRef) next.broker.credentials_ref = credentialsRef;
  return next;
}

/** A model's validation levels, as the hardware catalogue names them (ems/mqtt_control/zendure_profiles.py VALIDATION_*). */
export const VALIDATION_MATURITIES = Object.freeze(["existing_support", "community_hardware_validation_required", "deferred", "telemetry_only"]);

/** The per-device operations (ems/power_direction.py OPERATION_*). */
export const DEVICE_OPERATIONS = Object.freeze(["discharge", "idle", "charge"]);

/** A model's validation level in words this console has, else the catalogue's own word. */
export function maturityWords(value) {
  return VALIDATION_MATURITIES.includes(value) ? { key: `devices.maturity.${value}` } : { text: String(value || ""), lang: "en" };
}

/** The operations a model supports, each in words this console has where it has them. */
export function operationWords(values) {
  return (Array.isArray(values) ? values : []).map((value) => (DEVICE_OPERATIONS.includes(value) ? { key: `devices.operation.${value}` } : { text: String(value), lang: "en" }));
}

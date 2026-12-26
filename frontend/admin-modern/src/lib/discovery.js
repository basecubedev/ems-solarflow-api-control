// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The network search for devices from the settings editor: what was found, how it relates to the draft, and the draft change each
 * action makes. Whether two observations are one device is always the
 * server's answer, carried as issued ids and tokens; nothing here compares
 * displayed serials, hosts or names to reach it. Only whether a device the
 * server matched still answers at its saved address is read from the
 * addresses themselves, and a read-only device, which the server issues no
 * identity for, is matched by the endpoint its saved entry names. Everything
 * is pure.
 */

import { commonDefaults, connectionSource, deviceKind, fieldKey, nextInverterName, newE3dc, newOpenDtu, newAhoyDtu, newEz1, newModbusInverter, newMarstek, newAnker, newSunSpec, mqttDefaultPort, mqttUsesTls, E3DC_DEFAULTS, IDENTITY_KEYS, OPENDTU_DEFAULTS, AHOYDTU_DEFAULTS, EZ1_DEFAULTS, MARSTEK_DEFAULTS, ANKER_DEFAULTS, MODBUS_INVERTER_DEFAULTS, READ_ONLY_KINDS, SUNSPEC_DEFAULTS } from "./devices.js";

const OPAQUE = /^opaque:v1:[A-Za-z0-9_-]+$/;
const CONNECTION = /^conn:v1:[A-Za-z0-9_-]+$/;
const OBSERVATION = /^obs:v1:[A-Za-z0-9_-]+$/;
const CATALOG = /^catalog:v1:[A-Za-z0-9_-]+$/;

export const REVIEW_STATES = Object.freeze(["found", "new", "missing", "conflict", "transport", "added", "identity_conflict", "unavailable", "kept"]);

/** The badge each review state shows (``discovery.status.<word>``); every state of REVIEW_STATES has one. */
export const REVIEW_STATUS = Object.freeze({ found: "found", new: "new", missing: "missing", conflict: "moved", transport: "alternative", added: "added", identity_conflict: "identityConflict", unavailable: "unavailable", kept: "kept" });

const text = (value) => String(value ?? "").trim();
const clone = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));

export function issuedPhysicalIdentity(entry) {
  for (const value of [entry?.physical_device_id, entry?.physical_identity_token]) {
    if (OPAQUE.test(text(value))) return text(value);
  }
  return "";
}

export function issuedConnectionId(entry) {
  return CONNECTION.test(text(entry?.connection_id)) ? text(entry.connection_id) : "";
}

function catalogId(entry, field) {
  return CATALOG.test(text(entry?.[field])) ? text(entry[field]) : "";
}

function identityTokens(entry) {
  const tokens = new Set();
  const add = (value) => {
    if (OPAQUE.test(text(value))) tokens.add(text(value));
  };
  add(entry?.physical_device_id);
  add(entry?.physical_identity_token);
  if (Array.isArray(entry?.physical_identity_alias_tokens)) entry.physical_identity_alias_tokens.forEach(add);
  return tokens;
}

export function hasIdentity(entry) {
  return identityTokens(entry).size > 0;
}

/** Two confirmed, different physical identities that share an alias: one route claimed by two inverters. */
export function identityConflict(a, b) {
  if (a?.identity_status !== "confirmed" || b?.identity_status !== "confirmed") return false;
  const left = issuedPhysicalIdentity(a);
  const right = issuedPhysicalIdentity(b);
  if (!left || !right || left === right) return false;
  const tokens = identityTokens(a);
  return [...identityTokens(b)].some((token) => tokens.has(token));
}

export function identitiesMatch(a, b) {
  if (identityConflict(a, b)) return false;
  const tokens = identityTokens(a);
  return [...identityTokens(b)].some((token) => tokens.has(token));
}

function sameIssued(left, right) {
  return Boolean(left && right && left === right);
}

export function aliasTokens(value) {
  if (!Array.isArray(value)) return undefined;
  const tokens = [...new Set(value.map(text).filter((token) => OPAQUE.test(token)))];
  return tokens.length ? tokens : undefined;
}

/** The server's observation id, or a stable handle from where the device was reached when it issued none. */
export function observationKey(device) {
  if (!device || typeof device !== "object") return "unresolved:invalid";
  if (OBSERVATION.test(text(device.observation_id))) return text(device.observation_id);
  return `unresolved:${[
    String(device.device_type || device.api_family || device.role_suggestion || "device").toLowerCase(),
    String(device.id || ""),
    String(device.ip || device.host || device.hostname || "").toLowerCase(),
    String(device.port || ""),
    String(device.mqtt?.device_id || device.device_id || ""),
  ].join("|")}`;
}

export function normalizeSource(source) {
  const value = String(source || "network_scan").toLowerCase();
  if (value === "manual") return "manual_scan";
  if (value === "http_probe" || value === "network_scan") return "active_scan";
  return value;
}

export function sourcesOf(device) {
  return Array.isArray(device?.sources) && device.sources.length ? device.sources : [device?.source || "network_scan"];
}

/**
 * One observation merged into those found so far, keyed by the server's id.
 * A scan that reached the device sets its address; a port outside 1-65535 is
 * not kept.
 */
export function mergeObservation(found, device, source) {
  if (!device || typeof device !== "object") return found;
  const incoming = { ...device };
  const incomingSources = source ? [normalizeSource(source)] : sourcesOf(incoming).map(normalizeSource);
  const key = observationKey(incoming);
  const existing = found[key] || null;
  const merged = { ...(existing || {}), ...incoming, sources: [...new Set([...(existing ? sourcesOf(existing) : []).map(normalizeSource), ...incomingSources])] };
  for (const field of ["model", "device_type", "api_family", "role_suggestion", "host", "hostname"]) {
    if (!incoming[field] && existing?.[field]) merged[field] = existing[field];
  }
  merged.serial_number = incoming.serial_number || existing?.serial_number || null;
  merged.display_name = incoming.display_name || incoming.model || existing?.display_name || existing?.model || "";
  const reached = incomingSources.some((value) => value === "active_scan" || value === "manual_scan");
  if (incoming.ip && (reached || !existing?.ip)) merged.ip = incoming.ip;
  const validPort = (port) => Number(port) > 0 && Number(port) <= 65535;
  if (!validPort(incoming.port)) {
    if (existing && validPort(existing.port)) merged.port = existing.port;
    else delete merged.port;
  }
  return { ...found, [key]: merged };
}

/**
 * A typed address or range to scan: a private, link-local or loopback IPv4
 * address or a range of /24 or smaller, as the network address. ``error``
 * names why it is refused.
 */
export function scanTarget(raw) {
  const input = text(raw);
  if (!input) return { error: "empty" };
  const parts = input.split("/");
  if (parts.length > 2) return { error: "invalid" };
  const octets = parts[0].split(".");
  if (octets.length !== 4 || octets.some((part) => !/^\d{1,3}$/.test(part) || Number(part) > 255)) return { error: "invalid" };
  let prefix = 32;
  if (parts.length === 2) {
    if (!/^\d{1,2}$/.test(parts[1])) return { error: "prefix" };
    prefix = Number(parts[1]);
    if (prefix < 24 || prefix > 32) return { error: "tooLarge" };
  }
  const n = octets.map(Number);
  const allowed = n[0] === 10 || (n[0] === 172 && n[1] >= 16 && n[1] <= 31) || (n[0] === 192 && n[1] === 168) || (n[0] === 169 && n[1] === 254) || n[0] === 127;
  if (!allowed) return { error: "private" };
  if (prefix === 32) return { cidr: `${n.join(".")}/32` };
  const value = (((n[0] << 24) >>> 0) | (n[1] << 16) | (n[2] << 8) | n[3]) >>> 0;
  const network = (value & ((0xffffffff << (32 - prefix)) >>> 0)) >>> 0;
  return { cidr: `${[network >>> 24, (network >>> 16) & 255, (network >>> 8) & 255, network & 255].join(".")}/${prefix}` };
}

/** The /24 networks the draft's devices and grid meter live in. */
export function configuredNetworks(draft) {
  const addresses = (draft?.devices || []).map((device) => device?.ip);
  if (draft?.grid_meter?.present) addresses.push(draft.grid_meter.ip);
  return [...new Set(addresses.map((address) => scanTarget(`${address || ""}/24`)).filter((result) => !result.error).map((result) => result.cidr))];
}

const FAMILY_TYPES = {
  shelly_gen2: "shelly",
  shelly_3em_gen1: "shelly_3em_gen1",
  ecotracker: "ecotracker",
  homewizard_p1: "homewizard_p1",
  powerfox_poweropti: "powerfox_poweropti",
  zendure_grid_meter_http: "zendure_grid_meter_http",
  zendure_smartmeter_3ct_http: "zendure_grid_meter_http",
  tasmota_http: "tasmota_http",
  e3dc_modbus: "e3dc_modbus",
  sunspec_modbus: "sunspec_modbus",
  tibber_pulse_bridge: "tibber_pulse_bridge",
};
const METER_TYPES = new Set(["shelly", "shelly_3em_gen1", "ecotracker", "homewizard_p1", "powerfox_poweropti", "dsmr_p1_tcp", "zendure_grid_meter_http", "zendure_smartmeter_3ct_http", "zendure_smartmeter_d0_http", "tasmota_http", "e3dc_modbus", "sunspec_modbus", "huawei_sun2000_modbus", "sungrow_sh_modbus", "carlo_gavazzi_em24_modbus", "victron_gx_modbus", "smart_me_modbus", "iammeter_wem3080t_modbus", "wibeee_modbus", "tibber_pulse_bridge", "zendure_smartmeter_d0", "mqtt"]);

/** The unit ID a found Modbus meter answered at. */
export function unitValues(found) {
  const unit = Number(text(found?.unit_id) || NaN);
  return Number.isInteger(unit) ? { unit_id: unit } : {};
}

/** What a found Tibber bridge brings beyond its address: the saved password that opened it and its reading head. */
export function bridgeValues(found) {
  const values = {};
  if (text(found?.credentials_ref)) values.credentials_ref = text(found.credentials_ref);
  const node = Number(text(found?.node_id) || NaN);
  if (Number.isInteger(node)) values.node_id = node;
  return values;
}

/** The meter type a found grid meter is: chosen, then by its API family, then by its description. */
export function meterTypeOf(found) {
  const explicit = text(found?.grid_meter_type).toLowerCase();
  if (METER_TYPES.has(explicit)) return explicit;
  const family = text(found?.api_family).toLowerCase();
  if (FAMILY_TYPES[family]) return FAMILY_TYPES[family];
  const description = `${found?.device_type || ""} ${found?.api_family || ""}`.toLowerCase();
  if (description.includes("ecotracker")) return "ecotracker";
  if (description.includes("3em") && description.includes("gen1")) return "shelly_3em_gen1";
  return "shelly";
}

const display = (value) => text(value).toLowerCase();
const isCandidate = (device) => ["inverter", "grid_meter"].includes(String(device?.role_suggestion || "unknown"));
const role = (device) => String(device?.role_suggestion || "unknown");
const family = (device) => text(device?.api_family).toLowerCase();
const e3dcSetting = (value, key) => (value == null || text(value) === "" ? E3DC_DEFAULTS[key] : Number(value));
const sameE3dc = (configured, found) => display(configured?.ip) === display(found?.ip) && e3dcSetting(configured?.port, "port") === e3dcSetting(found?.port, "port");
const e3dcReachable = (configured) => !scanTarget(`${configured?.ip || ""}/24`).error && e3dcSetting(configured?.port, "port") === E3DC_DEFAULTS.port && e3dcSetting(configured?.unit_id, "unit_id") === E3DC_DEFAULTS.unit_id;
const sunspecSetting = (value, key) => (value == null || text(value) === "" ? SUNSPEC_DEFAULTS[key] : Number(value));
const sameSunSpec = (configured, found) => display(configured?.ip) === display(found?.ip) && sunspecSetting(configured?.port, "port") === sunspecSetting(found?.port, "port") && sunspecSetting(configured?.unit_id, "unit_id") === sunspecSetting(found?.unit_id, "unit_id");

/**
 * Where the search asks every host it scans for SunSpec models first: port 502
 * at unit ID 1 (admin/discovery.py SUNSPEC_SCAN_PORT, SUNSPEC_SCAN_UNIT_IDS).
 * Port 1502 is asked only where 502 finds nothing, and the other unit IDs only
 * after unit 1 answered, so only this endpoint is asked for certain.
 */
export const SUNSPEC_FIRST_ASKED = Object.freeze({ port: 502, unit_id: 1 });

/** Whether the search asks a saved SunSpec inverter's endpoint for certain. */
const sunspecReachable = (configured) => !scanTarget(`${configured?.ip || ""}/24`).error && sunspecSetting(configured?.port, "port") === SUNSPEC_FIRST_ASKED.port && sunspecSetting(configured?.unit_id, "unit_id") === SUNSPEC_FIRST_ASKED.unit_id;

/** The name a found SunSpec inverter's entry starts with: its maker, as its common model names it. */
const sunspecName = (found) => {
  const maker = text(found?.display_name).split(/\s+/)[0];
  return maker && maker.toLowerCase() !== "sunspec" ? maker : "";
};
/** A DTU entry's port, or its kind's default when it names none. */
const dtuPort = (value, defaults) => (value == null || text(value) === "" ? defaults.port : Number(value));
const dtuEndpoint = (configured, found, defaults) => display(configured?.ip) === display(found?.ip) && dtuPort(configured?.port, defaults) === dtuPort(found?.port, defaults);
const dtuReachable = (configured, defaults) => !scanTarget(`${configured?.ip || ""}/24`).error && dtuPort(configured?.port, defaults) === defaults.port;
/**
 * Whether a saved OpenDTU or AhoyDTU entry names a found inverter. With a
 * serial, by the serial wherever the find answered, which is a move when the
 * address or port the entry names is not the find's. Without one, by its IPv4
 * address and port while the DTU there reads this inverter alone, as the EMS
 * then needs it to. A host name cannot be held against the address a find
 * answered at, so an entry that names its DTU by one and has no serial names
 * no find.
 */
function dtuMatch(defaults) {
  return (configured, found, { alone = false } = {}) => {
    if (text(configured?.serial)) {
      if (display(configured.serial) !== display(found?.serial_number)) return null;
      return { moved: !sameAddress(configured, found) || dtuPort(configured?.port, defaults) !== dtuPort(found?.port, defaults) };
    }
    return IP_LITERAL.test(display(configured?.ip)) && alone && dtuEndpoint(configured, found, defaults) ? { moved: false } : null;
  };
}

/** The names of a DTU kind's entries no find can name: no serial, the DTU named by host name. */
function dtuDoubts(kind) {
  return (devices) =>
    (devices || [])
      .filter((device) => deviceKind(device) === kind && !text(device?.serial) && text(device?.ip) && !IP_LITERAL.test(display(device.ip)))
      .map((device) => text(device.name) || text(device.ip));
}

/** The finds of one DTU kind: each inverter it reads, by its serial. */
function dtuFinds(kind, defaults, newEntry, note) {
  return {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === kind,
    match: dtuMatch(defaults),
    unmatched: (configured, taken) => {
      if (!dtuReachable(configured, defaults)) return null;
      return !text(configured?.serial) && taken.some((found) => dtuEndpoint(configured, found, defaults)) ? "unavailable" : "missing";
    },
    doubts: dtuDoubts(kind),
    entry: (devices, found) => newEntry(devices, { ip: found.ip, port: found.port, serial: found.serial_number }),
    note,
  };
}

/** A saved Modbus inverter entry's port or unit ID, or its kind's default when it names none. */
const modbusSetting = (value, kind, key) => (value == null || text(value) === "" ? MODBUS_INVERTER_DEFAULTS[kind][key] : Number(value));

/** The finds of one Modbus inverter kind: the device at an address, port and unit ID. */
function modbusFinds(kind, note) {
  const same = (configured, found) => ["port", "unit_id"].every((key) => modbusSetting(configured?.[key], kind, key) === modbusSetting(found?.[key], kind, key));
  return {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === kind,
    match: (configured, found) => (display(configured?.ip) === display(found?.ip) && same(configured, found) ? { moved: false } : null),
    unmatched: () => null,
    doubts: () => [],
    entry: (devices, found) => newModbusInverter(devices, kind, { ip: found.ip, port: found.port, unit_id: found.unit_id }),
    note,
  };
}

const marstekPort = (value) => (value == null || text(value) === "" ? MARSTEK_DEFAULTS.port : Number(value));
const ankerPort = (value) => (value == null || text(value) === "" ? ANKER_DEFAULTS.port : Number(value));

const ez1Port = (value) => (value == null || text(value) === "" ? EZ1_DEFAULTS.port : Number(value));

/** The role a find the EMS only reads carries, as the server names it. */
export const READ_ONLY_ROLE = "read_only_device";

/**
 * The read-only devices a search finds, by the device kind each becomes:
 * which finds it takes; whether a saved entry names a find, given whether the
 * find is the only one at its endpoint, and whether it moved; what a saved
 * entry no find names is (``missing`` when the search would have reached it,
 * ``unavailable`` when what answered there cannot tell which device it is,
 * else nothing); the entries a new find may still be, which the search cannot
 * tell; the entry a find adds; and the note its card shows.
 */
const READ_ONLY_FINDS = Object.freeze({
  e3dc_modbus: {
    takes: (device) => isCandidate(device) && family(device) === "e3dc_modbus",
    match: (configured, found) => (sameE3dc(configured, found) ? { moved: false } : null),
    unmatched: (configured) => (e3dcReachable(configured) ? "missing" : null),
    doubts: () => [],
    entry: (devices, found) => newE3dc(devices, { ip: found.ip, port: found.port }),
    note: "discovery.note.e3dc",
  },
  opendtu_http: dtuFinds("opendtu_http", OPENDTU_DEFAULTS, newOpenDtu, "discovery.note.opendtu"),
  ahoydtu_http: dtuFinds("ahoydtu_http", AHOYDTU_DEFAULTS, newAhoyDtu, "discovery.note.ahoydtu"),
  sunspec_modbus: {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === "sunspec_modbus",
    match: (configured, found) => (sameSunSpec(configured, found) ? { moved: false } : null),
    unmatched: (configured) => (sunspecReachable(configured) ? "missing" : null),
    doubts: () => [],
    entry: (devices, found) => newSunSpec(devices, { name: sunspecName(found), ip: found.ip, port: found.port, unit_id: found.unit_id }),
    note: "discovery.note.sunspec",
  },
  huawei_sun2000_modbus: modbusFinds("huawei_sun2000_modbus", "discovery.note.huawei"),
  sungrow_modbus: modbusFinds("sungrow_modbus", "discovery.note.sungrow"),
  victron_gx_modbus: modbusFinds("victron_gx_modbus", "discovery.note.victron"),
  marstek_venus: {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === "marstek_venus",
    match: (configured, found) => (display(configured?.ip) === display(found?.ip) && marstekPort(configured?.port) === marstekPort(found?.port) ? { moved: false } : null),
    unmatched: () => null,
    doubts: () => [],
    entry: (devices, found) => newMarstek(devices, { ip: found.ip, port: found.port }),
    note: "discovery.note.marstek",
  },
  anker_solix: {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === "anker_solix",
    match: (configured, found) => (display(configured?.ip) === display(found?.ip) && ankerPort(configured?.port) === ankerPort(found?.port) ? { moved: false } : null),
    unmatched: () => null,
    doubts: () => [],
    entry: (devices, found) => newAnker(devices, { ip: found.ip, port: found.port }),
    note: "discovery.note.anker",
  },
  apsystems_ez1: {
    takes: (device) => role(device) === READ_ONLY_ROLE && family(device) === "apsystems_ez1",
    match: (configured, found) => (display(configured?.ip) === display(found?.ip) && ez1Port(configured?.port) === ez1Port(found?.port) ? { moved: false } : null),
    unmatched: () => null,
    doubts: () => [],
    entry: (devices, found) => newEz1(devices, { ip: found.ip, port: found.port }),
    note: "discovery.note.ez1",
  },
});

/** The device kinds a search finds as read-only devices. */
export const READ_ONLY_FIND_KINDS = Object.freeze(Object.keys(READ_ONLY_FINDS));

/** The note a read-only review item's card shows about its kind. */
export function readOnlyNote(item) {
  return READ_ONLY_FINDS[readOnlyKind(item)]?.note || "discovery.note.e3dc";
}

/** The read-only device kind a review item is about, from its find or its saved entry; "" for any other item. */
export function readOnlyKind(item) {
  if (item?.role !== READ_ONLY_ROLE) return "";
  if (item.discovered) return READ_ONLY_FIND_KINDS.find((kind) => READ_ONLY_FINDS[kind].takes(item.discovered)) || "";
  const kind = deviceKind(item.configured);
  return READ_ONLY_FINDS[kind] ? kind : "";
}

export function isGridMeterProposal(proposal) {
  return Boolean(proposal) && String(proposal.target || "device").toLowerCase() === "grid_meter" && Boolean(proposal.grid_meter_fragment);
}

export function isExternalProposal(proposal) {
  return proposal?.config_fragment?.type === "external_mqtt";
}

/** An MQTT proposal's hardware role, from the server's target and role hint only. */
export function proposalRole(proposal) {
  if (!proposal) return "unknown";
  if (isExternalProposal(proposal)) return isConsumerProposal(proposal) ? "consumer" : "inverter";
  const hint = String(proposal.role_hint || "").toLowerCase();
  if (isGridMeterProposal(proposal) || String(proposal.target || "").toLowerCase() === "grid_meter" || hint === "grid_meter_candidate") return "grid_meter";
  return hint === "battery_inverter_candidate" ? "inverter" : "unknown";
}

export function proposalTopic(proposal) {
  const topic = proposal?.grid_meter_fragment?.mqtt?.topic;
  return typeof topic === "string" ? topic : "";
}

function brokerRef(proposal, mqtt) {
  return text(mqtt?.broker_ref || proposal?.broker_ref);
}

/** The broker a proposal names, without secrets, so the server can keep its profile. */
export function brokerProfile(proposal, mqtt) {
  return {
    ref: brokerRef(proposal, mqtt),
    host: proposal.broker_host || "",
    port: proposal.broker_port == null ? null : proposal.broker_port,
    tls: proposal.broker_tls === true,
    tls_insecure: proposal.broker_tls_insecure === true,
    tls_mode: proposal.broker_tls_mode || "",
    credentials_ref: proposal.credentials_ref || "",
    source: proposal.connection_source || proposal.source || "",
  };
}

/** The grid meter a proposal's server-made fragment describes, or null: a topic is never invented here. */
export function meterFromProposal(proposal) {
  const fragment = proposal?.grid_meter_fragment || null;
  const type = fragment ? text(fragment.type) : "";
  if (!type || !proposalTopic(proposal)) return null;
  const mqtt = { ...fragment.mqtt };
  const ref = brokerRef(proposal, mqtt);
  if (ref) mqtt.broker_ref = ref;
  return { present: true, type, mqtt };
}

function sameMeter(meter, mapping) {
  if (!meter || !mapping || meter.present === false) return false;
  return String(meter.type || "") === mapping.type && String(meter.mqtt?.topic || "") === String(mapping.mqtt.topic || "") && String(meter.mqtt?.broker_ref || "") === String(mapping.mqtt.broker_ref || "");
}

function identityView(proposal) {
  const fragment = proposal?.config_fragment || {};
  const aliases = (Array.isArray(proposal.physical_identity_alias_tokens) && proposal.physical_identity_alias_tokens.length && proposal.physical_identity_alias_tokens) || fragment.physical_identity_alias_tokens || [];
  return {
    physical_device_id: proposal.physical_device_id || fragment.physical_device_id,
    physical_identity_token: proposal.physical_identity_token || fragment.physical_identity_token,
    physical_identity_alias_tokens: aliases,
    connection_id: proposal.connection_id || fragment.connection_id,
    identity_status: proposal.identity_status || fragment.identity_status,
  };
}

export function proposalIdentity(proposal) {
  return issuedPhysicalIdentity(proposal) || issuedPhysicalIdentity(proposal?.config_fragment);
}

function sameConnection(device, proposal) {
  const configured = issuedConnectionId(device);
  const offered = issuedConnectionId(proposal) || issuedConnectionId(proposal?.config_fragment);
  if (configured && offered) return configured === offered;
  const configuredRef = text(device?.proposal_id);
  const offeredRef = text(proposal?.id);
  if (configuredRef && offeredRef) return configuredRef === offeredRef;
  return true;
}

function draftHasProposal(draft, proposal) {
  const offered = text(proposal?.id);
  return Boolean(offered) && (draft?.devices || []).some((device) => text(device?.proposal_id) === offered);
}

function matchingDevices(draft, view) {
  return (draft?.devices || []).filter((device) => identitiesMatch(device, view));
}

/** The index of a switched-off path to the proposal's inverter on the proposal's own connection (#430), or -1. */
function keptAt(draft, proposal, view) {
  return (draft?.devices || []).findIndex((device) => device.enabled === false && deviceKind(device) === "zendure_mqtt" && identitiesMatch(device, view) && sameConnection(device, proposal));
}

/** Whether an entry is a path kept switched off beside another path to the same inverter, in use or switched off as well (#430). */
function keptPath(devices, index) {
  return devices[index]?.enabled === false && samePaths(devices, index).length > 1;
}

/** A kept path the search reached switched on (#430); a Local API path the search found at another address takes that address as well. */
export function switchOnKept(devices, item, draft, catalog) {
  const index = keptIndex(item, draft);
  const result = activateConnection(devices, index, catalog);
  if (!result || !item.discovered || deviceKind(result.devices[index]) !== "local_api" || atFind(item, result.devices[index])) return result;
  return { ...updateAddress(result.devices, { ...item, index }), index };
}

/**
 * The entry a kept path the search reached is: a discovered item's index,
 * else the switched-off MQTT path on the proposal's connection; -1 when none.
 */
export function keptIndex(item, draft) {
  if (Number.isInteger(item?.index)) return item.index;
  return item?.proposal ? keptAt(draft, item.proposal, identityView(item.proposal)) : -1;
}

function externalState(proposal, draft, saved) {
  const issued = catalogId(proposal, "catalog_device_id");
  const connection = catalogId(proposal, "catalog_connection_id");
  const sameDevice = (device) => deviceKind(device) === "external_mqtt" && Boolean(issued) && catalogId(device, "catalog_device_id") === issued;
  const sameRoute = (device) => sameDevice(device) && Boolean(connection) && catalogId(device, "catalog_connection_id") === connection;
  const devices = draft?.devices || [];
  if (!devices.some(sameDevice)) return draftHasProposal(draft, proposal) ? "added" : "new";
  if (!devices.some(sameRoute)) return "transport";
  return (saved?.devices || []).some(sameRoute) ? "found" : "added";
}

/** What an MQTT proposal offers against the draft: new, added, found, an alternative connection, or a conflict. */
export function proposalState(proposal, draft, saved) {
  if (proposalRole(proposal) === "grid_meter") {
    const mapping = meterFromProposal(proposal);
    if (!mapping) return "unavailable";
    if (!sameMeter(draft?.grid_meter, mapping)) return "new";
    return sameMeter(saved?.grid_meter, mapping) ? "found" : "added";
  }
  if (isExternalProposal(proposal)) return externalState(proposal, draft, saved);
  const view = identityView(proposal);
  if (!hasIdentity(view)) return draftHasProposal(draft, proposal) ? "added" : "new";
  const devices = draft?.devices || [];
  if (devices.some((device) => identityConflict(device, view))) return "identity_conflict";
  const matched = matchingDevices(draft, view);
  if (!matched.length) return "new";
  const active = matched.filter((device) => device.enabled !== false);
  if (active.length > 1) return "identity_conflict";
  const current = active[0] || matched[0];
  const here = (active.length === 1 || matched.length === 1) && deviceKind(current) === "zendure_mqtt" && sameConnection(current, proposal);
  if (!here && keptAt(draft, proposal, view) >= 0) return "kept";
  if (!here) return "transport";
  const before = (saved?.devices || []).some((device) => deviceKind(device) === "zendure_mqtt" && identitiesMatch(device, view) && sameConnection(device, proposal));
  return before ? "found" : "added";
}

const IP_LITERAL = /^(\d{1,3}\.){3}\d{1,3}$|:/;

/**
 * Whether an inverter the server matched answers at an entry's address. The
 * search's finds carry no connection id, and one issued elsewhere counts the
 * port the device answered on, which a saved address never names, so the
 * addresses are compared. A host name cannot be held against the address a
 * find answered at, so an entry that names its inverter by one is never
 * called moved.
 */
function sameAddress(entry, discovered) {
  const saved = display(entry?.ip);
  if (!saved) return false;
  return !IP_LITERAL.test(saved) || saved === display(discovered?.ip);
}

function findInverter(configured, discovered, used) {
  const identity = issuedPhysicalIdentity(configured);
  if (identity) {
    const byIdentity = discovered.find((device) => !used.has(observationKey(device)) && role(device) === "inverter" && sameIssued(issuedPhysicalIdentity(device), identity));
    if (byIdentity) return { device: byIdentity, match: "identity" };
  }
  if (deviceKind(configured) === "zendure_mqtt") return null;
  const connection = issuedConnectionId(configured);
  if (!connection) return null;
  const byConnection = discovered.find((device) => !used.has(observationKey(device)) && role(device) === "inverter" && issuedConnectionId(device) === connection);
  return byConnection ? { device: byConnection, match: "connection" } : null;
}

/**
 * The review of a search against the draft, item by item: each configured device found, missing, moved or reachable another way,
 * the grid meter, new devices, read-only devices, then every MQTT proposal.
 */
export function buildReview(discovered, proposals, draft, saved) {
  const supported = (discovered || []).filter(isCandidate);
  const used = new Set();
  const results = [];
  const devices = draft?.devices || [];
  const inUseFirst = devices.map((_, index) => index).sort((a, b) => Number(keptPath(devices, a)) - Number(keptPath(devices, b)));
  inUseFirst.forEach((index) => {
    const configured = devices[index];
    const kind = deviceKind(configured);
    if (kind === "external_mqtt" || READ_ONLY_KINDS.includes(kind)) return;
    const kept = keptPath(devices, index);
    if (kept && kind === "zendure_mqtt") return;
    if (!kept && kind === "zendure_mqtt" && samePaths(devices, index).some((position) => keptPath(devices, position) && deviceKind(devices[position]) === "local_api")) return;
    const match = findInverter(configured, supported, used);
    if (!match) {
      if (!kept && kind !== "zendure_mqtt" && configured.original_name != null) results.push({ role: "inverter", state: "missing", configured, index });
      return;
    }
    used.add(observationKey(match.device));
    if (kept) {
      results.push({ role: "inverter", state: "kept", configured, discovered: match.device, index });
      return;
    }
    if (kind === "zendure_mqtt") {
      results.push({ role: "inverter", state: "transport", configured, discovered: match.device, index, targetSource: "local_api" });
      return;
    }
    const before = configured.original_name != null ? (saved?.devices || []).find((device) => device.name === configured.original_name && deviceKind(device) === "local_api") : null;
    const here = sameAddress(configured, match.device);
    if (!before && here) {
      results.push({ role: "inverter", state: "added", configured, discovered: match.device, index });
      return;
    }
    const moved = match.match === "identity" && (!here || !sameAddress(before, match.device));
    results.push({ role: "inverter", state: moved ? "conflict" : "found", configured, discovered: match.device, index });
  });
  const meter = draft?.grid_meter?.present ? draft.grid_meter : null;
  if (meter) {
    const found = supported.find((device) => !used.has(observationKey(device)) && role(device) === "grid_meter" && display(device.ip) === display(meter.ip));
    if (found) used.add(observationKey(found));
    results.push({ role: "grid_meter", state: found ? "found" : "missing", configured: meter, discovered: found || null });
  }
  supported.forEach((device) => {
    if (!used.has(observationKey(device))) results.push({ role: role(device), state: "new", discovered: device });
  });
  for (const [kind, finds] of Object.entries(READ_ONLY_FINDS)) {
    const taken = (discovered || []).filter(finds.takes);
    const context = (device) => ({
      alone: taken.filter((other) => display(other.ip) === display(device.ip) && String(other.port ?? "") === String(device.port ?? "")).length === 1,
    });
    const doubts = finds.doubts(devices);
    const chosen = new Set();
    const rows = taken.map((device) => {
      const found = context(device);
      const named = devices
        .map((item, index) => ({ index, match: deviceKind(item) === kind && item.original_name != null ? finds.match(item, device, found) : null }))
        .filter((candidate) => candidate.match);
      return { device, found, named };
    });
    const settled = new Set(rows.flatMap((row) => row.named.filter((candidate) => !candidate.match.moved).map((candidate) => candidate.index)));
    rows.forEach(({ device, found, named }) => {
      const unmoved = named.find((candidate) => !candidate.match.moved);
      const free = named.find((candidate) => !settled.has(candidate.index));
      const pick = unmoved || free || named[0];
      if (!pick) {
        results.push({ role: READ_ONLY_ROLE, state: "new", discovered: device, ...found, ...(doubts.length ? { doubts } : {}) });
        return;
      }
      chosen.add(pick.index);
      const configured = devices[pick.index];
      const before = (saved?.devices || []).find((entry) => entry?.name === configured.original_name && deviceKind(entry) === kind);
      const movedSinceSaved = Boolean(before && finds.match(before, device, found)?.moved);
      const foundElsewhere = !unmoved && !free;
      const state = !foundElsewhere && (pick.match.moved || movedSinceSaved) ? "conflict" : "found";
      results.push({ role: READ_ONLY_ROLE, state, configured, discovered: device, index: pick.index, ...found });
    });
    devices.forEach((configured, index) => {
      if (deviceKind(configured) !== kind || configured.original_name == null) return;
      if (chosen.has(index) || taken.some((device) => finds.match(configured, device, context(device))?.moved === false)) return;
      const state = finds.unmatched(configured, taken);
      if (state) results.push({ role: READ_ONLY_ROLE, state, configured, index });
    });
  }
  (proposals || []).forEach((proposal) => {
    results.push({ role: String(proposal?.connection_source || "") === "zendure_cloud_mqtt" ? "zendure_mqtt" : "local_mqtt", state: proposalState(proposal, draft, saved), proposal });
  });
  return results;
}

/** Whether an entry already names a moved find where it answered. */
function atFind(item, entry) {
  const kind = readOnlyKind(item);
  if (!kind) return sameAddress(entry, item.discovered);
  const match = READ_ONLY_FINDS[kind].match(entry, item.discovered, item);
  return Boolean(match) && !match.moved;
}

/**
 * The draft with the entry a moved find names at the find's address: its IP,
 * unless a read-only entry names its device by host name, and for an OpenDTU
 * inverter its port, left unset at the default; null when the item names no
 * entry.
 */
export function updateAddress(devices, item) {
  const entry = (devices || [])[item?.index];
  if (!entry) return null;
  const byName = readOnlyKind(item) && !IP_LITERAL.test(display(entry.ip));
  const moved = { ...entry, ip: byName ? entry.ip : item.discovered?.ip || entry.ip };
  const dtu = { opendtu_http: OPENDTU_DEFAULTS, ahoydtu_http: AHOYDTU_DEFAULTS }[readOnlyKind(item)];
  if (dtu) {
    const port = dtuPort(item.discovered?.port, dtu);
    if (port === dtu.port) delete moved.port;
    else moved.port = port;
  }
  const next = [...devices];
  next[item.index] = moved;
  return { devices: next };
}

/** The key a review item keeps across rebuilds, for an ignore that outlives draft changes. */
export function itemKey(item) {
  if (item.proposal) return `proposal:${item.proposal.id || observationKey(item.proposal)}`;
  const found = item.discovered;
  const base = found ? String(found.id || observationKey(found)) : `configured-${item.index != null ? item.index : item.configured?.name || item.role}`;
  return `candidate:${base}${item.role === READ_ONLY_ROLE ? "-read-only" : ""}`;
}

/**
 * Whether a found device is in the draft already: by the identity the server
 * issued for the find, which an inverter added from the search carries, or,
 * for a find without one, by the address it was added with; that only keeps
 * it from being added twice.
 */
export function alreadyInDraft(item, draft) {
  const found = item?.discovered;
  if (!found || !draft) return false;
  if (item.role === READ_ONLY_ROLE) {
    const kind = readOnlyKind(item);
    return Boolean(kind) && (draft.devices || []).some((device) => deviceKind(device) === kind && Boolean(READ_ONLY_FINDS[kind].match(device, found, item)));
  }
  if ((item.role || role(found)) === "grid_meter") {
    const meter = draft.grid_meter || {};
    return Boolean(meter.present && found.ip && display(meter.ip) === display(found.ip));
  }
  const identity = issuedPhysicalIdentity(found);
  const connection = issuedConnectionId(found);
  const addedHere = (device) => device?.original_name == null && deviceKind(device) === "local_api" && Boolean(found.ip) && display(device.ip) === display(found.ip);
  return (draft.devices || []).some((device) => sameIssued(issuedPhysicalIdentity(device), identity) || (!identity && connection && issuedConnectionId(device) === connection) || addedHere(device));
}

function canControl(proposal) {
  return proposal?.output_control_supported === true || proposal?.config_fragment?.capabilities?.write_output_limit === true;
}

/** The configured inverter a review item names, when exactly one. */
export function configuredFor(item, draft) {
  if (item?.configured) return item.configured;
  if (!item?.proposal) return null;
  if (isExternalProposal(item.proposal)) {
    const issued = catalogId(item.proposal, "catalog_device_id");
    return (draft?.devices || []).find((device) => deviceKind(device) === "external_mqtt" && Boolean(issued) && catalogId(device, "catalog_device_id") === issued) || null;
  }
  const matched = matchingDevices(draft, identityView(item.proposal));
  return matched.length === 1 ? matched[0] : null;
}

/** ``host:port`` of the Local MQTT broker an entry reads through, from the draft's broker profiles; "" when not known. */
export function entryBroker(entry, draft) {
  const profile = draft?.zendure_mqtt?.brokers?.[entry?.mqtt?.broker_ref];
  return profile?.host ? `${profile.host}:${profile.port || mqttDefaultPort(mqttUsesTls(profile))}` : "";
}

/** ``host:port`` a proposal was found on; "" for one without a broker address. */
export function proposalBroker(proposal) {
  return proposal?.broker_host ? `${proposal.broker_host}:${proposal.broker_port || mqttDefaultPort(mqttUsesTls({ tls: proposal.broker_tls, tls_mode: proposal.broker_tls_mode }))}` : "";
}

/** Taking a read-only connection for an inverter EMS regulates today gives up its regulation. */
export function isControlDowngrade(item, draft) {
  if (item?.state !== "transport" || !item.proposal || isGridMeterProposal(item.proposal) || isExternalProposal(item.proposal) || canControl(item.proposal)) return false;
  const configured = configuredFor(item, draft);
  return Boolean(configured) && configured.enabled !== false;
}

/**
 * The action a review item offers: ``kind`` names what the button does,
 * ``label`` its words, and disabled items only say where they stand.
 */
export function itemAction(item, draft, ignored) {
  if (item.state === "kept") return { label: "switchOnKept", kind: "kept", disabled: false };
  if (item.proposal) {
    const isMeter = proposalRole(item.proposal) === "grid_meter";
    if (isMeter) {
      if (item.state === "found") return { label: "inConfig", disabled: true };
      if (item.state === "added") return { label: "added", disabled: true };
      return { label: "useAsGridMeter", kind: "meter", disabled: item.state !== "new" };
    }
    if (item.state === "found") return { label: "inConfig", disabled: true };
    if (item.state === "added") return { label: "added", disabled: true };
    if (item.state === "identity_conflict") return { label: "identityConflict", disabled: true };
    if (item.state === "transport") {
      if (isExternalProposal(item.proposal)) return { label: "useConnection", kind: "externalConnection", disabled: false };
      return { label: isControlDowngrade(item, draft) ? "replaceControl" : "useConnection", kind: "switch", disabled: false };
    }
    return { label: isConsumerProposal(item.proposal) ? "addConsumer" : "addInverter", kind: isExternalProposal(item.proposal) ? "addExternal" : "addProposal", disabled: false };
  }
  if (ignored) return { label: "ignored", disabled: true };
  if (item.state === "found") return { label: "inConfig", disabled: true };
  if (item.state === "missing" || item.state === "unavailable") return { label: "configured", disabled: true };
  if (item.state === "transport") return { label: "useConnection", kind: "switch", disabled: false };
  if (item.state === "identity_conflict") return { label: "identityConflict", disabled: true };
  if (item.state === "conflict") {
    const current = (draft?.devices || [])[item.index];
    if (current && atFind(item, current)) return { label: "added", disabled: true };
    return { label: "updateDraft", kind: "updateAddress", disabled: false };
  }
  if (alreadyInDraft(item, draft)) return { label: "added", disabled: true };
  const which = item.role || role(item.discovered || {});
  return { label: which === "grid_meter" ? "addGridMeter" : which === READ_ONLY_ROLE ? "addReadOnly" : "addInverter", kind: "add", disabled: false };
}

function withDefaults(device, catalog) {
  const defaults = commonDefaults(catalog);
  for (const key of Object.keys(defaults)) if (device[key] == null) device[key] = clone(defaults[key]);
  return device;
}

/** A draft entry for a trusted Zendure MQTT proposal; the same shape for adding it and for switching to it. */
export function mqttDeviceFromProposal(proposal, devices, catalog) {
  const fragment = proposal.config_fragment || {};
  const mqtt = fragment.mqtt || {};
  const caps = fragment.capabilities || {};
  const outputControl = caps.write_output_limit === true;
  const supportsControl = proposal.output_control_supported === true || outputControl;
  const routeDeviceId = mqtt.device_id || "";
  return withDefaults(
    {
      kind: "zendure_mqtt",
      original_name: null,
      proposal_id: proposal.id || "",
      proposal_broker_ref: proposal.broker_ref || mqtt.broker_ref || "",
      physical_identity_token: issuedPhysicalIdentity(proposal),
      physical_identity_alias_tokens: aliasTokens(proposal.physical_identity_alias_tokens),
      identity_status: proposal.identity_status || "",
      connection_id: issuedConnectionId(proposal) || issuedConnectionId(fragment) || "",
      name: nextInverterName(devices),
      enabled: true,
      has_enabled_key: true,
      serial_number: proposal.serial_number || fragment.serial_number || "",
      device_id: routeDeviceId || proposal.device_id || "",
      product_key: mqtt.product_key || "",
      hardware_generation: proposal.hardware_generation || "",
      hardware_model: proposal.hardware_model || fragment.hardware_profile || "",
      power_write_profile: fragment.power_write_profile || "",
      alternative_layout: Boolean(proposal.alternative_layout),
      output_control: outputControl,
      supports_output_control: supportsControl,
      control_readiness: { ready: supportsControl, reason: proposal.output_control_reason || proposal.control_block_reason || "" },
      trusted_write_target: outputControl && proposal.control_block_reason !== "write_target_missing",
      mqtt: {
        broker_ref: mqtt.broker_ref || "",
        source: mqtt.source || "",
        topic_family: mqtt.topic_family || "",
        base_topic: mqtt.base_topic == null ? null : mqtt.base_topic,
        device_id: routeDeviceId,
        product_key: mqtt.product_key || "",
        write_protocol: mqtt.write_protocol || "",
      },
      capabilities: { read_power: caps.read_power !== false, read_soc: caps.read_soc !== false, write_output_limit: outputControl },
      broker: brokerProfile(proposal, mqtt),
    },
    catalog,
  );
}

/** Whether a proposal offers a consumer: it keeps the name it is offered under rather than an INV_ name. */
export function isConsumerProposal(proposal) {
  return isExternalProposal(proposal) && proposal.config_fragment?.mqtt?.topic_family === "ems_consumer";
}

/** A draft entry for an external catalogue device a proposal offers; the server rebuilds it from the proposal. */
export function externalDeviceFromProposal(proposal, devices) {
  const mqtt = proposal.config_fragment?.mqtt || {};
  return {
    kind: "external_mqtt",
    original_name: null,
    proposal_id: proposal.id || "",
    proposal_broker_ref: proposal.broker_ref || mqtt.broker_ref || "",
    catalog_device_id: catalogId(proposal, "catalog_device_id"),
    catalog_connection_id: catalogId(proposal, "catalog_connection_id"),
    catalog_label: proposal.catalog_label || "",
    display_name: proposal.display_name || "",
    name: (isConsumerProposal(proposal) && proposal.config_fragment?.name) || nextInverterName(devices),
    enabled: true,
    mqtt: { broker_ref: mqtt.broker_ref || "", topic_family: mqtt.topic_family || "", device_id: mqtt.device_id || "" },
  };
}

/** A configured external device moved to the connection a proposal offers; null when no device is that one. */
export function useExternalConnection(devices, proposal) {
  const issued = catalogId(proposal, "catalog_device_id");
  const index = (devices || []).findIndex((device) => deviceKind(device) === "external_mqtt" && Boolean(issued) && catalogId(device, "catalog_device_id") === issued);
  if (index < 0) return null;
  const mqtt = proposal.config_fragment?.mqtt || {};
  const next = [...devices];
  next[index] = {
    ...devices[index],
    proposal_id: proposal.id || "",
    proposal_broker_ref: proposal.broker_ref || mqtt.broker_ref || "",
    catalog_connection_id: catalogId(proposal, "catalog_connection_id"),
    mqtt: { broker_ref: mqtt.broker_ref || "", topic_family: mqtt.topic_family || "", device_id: mqtt.device_id || "" },
  };
  return { devices: next, index };
}

/** A switched inverter's flag asking the server to keep the connection it leaves, switched off (#430); the server names that entry. */
export const KEEP_PREVIOUS = "keep_previous";

const CONNECTION_LABELS = Object.freeze({ local_api: "Local API", local_mqtt: "MQTT", zendure_mqtt: "Cloud MQTT" });

/** The values that belong to the inverter, not to its connection: they go with it from one path to another. */
function deviceValues(current, catalog) {
  const values = { original_name: current.original_name || null, has_enabled_key: true };
  if (current.name) values.name = current.name;
  const commonFields = (catalog?.hardware_sections || []).find((section) => section?.id === "devices")?.fields || [];
  for (const field of commonFields) {
    const key = fieldKey(field.path);
    if (!IDENTITY_KEYS.includes(key) && current[key] != null) values[key] = current[key];
  }
  if (current.operating_base && typeof current.operating_base === "object") values.operating_base = { ...current.operating_base };
  return values;
}

/** The name a connection an inverter leaves is kept under, switched off: the inverter's name and the connection, free among the devices. */
export function keptConnectionName(device, devices) {
  const label = CONNECTION_LABELS[connectionSource(device)] || "previous";
  const base = `${text(device?.name) || "Inverter"} (${label})`;
  const taken = new Set((devices || []).map((item) => text(item?.name)));
  let name = base;
  for (let number = 2; taken.has(name); number += 1) name = `${base} ${number}`;
  return name;
}

/** The entries of one inverter, one per path (#430), in draft order: the indexes of every entry that names the same inverter, ``index`` among them. */
export function samePaths(devices, index) {
  const device = devices?.[index];
  if (!device || !hasIdentity(device)) return [];
  return (devices || []).map((item, position) => (position === index || identitiesMatch(item, device) ? position : -1)).filter((position) => position >= 0);
}

/**
 * A path kept switched off switched on (#430). Only one path to an inverter is
 * active: the one in use goes off under the kept one's name, and the kept one
 * takes the inverter's name and its own values, so its history, schedules and
 * runtime state stay with it.
 */
export function activateConnection(devices, index, catalog) {
  const chosen = devices?.[index];
  if (!chosen) return null;
  const next = [...devices];
  const active = samePaths(devices, index).filter((position) => position !== index && devices[position]?.enabled !== false);
  if (active.length !== 1) {
    next[index] = { ...chosen, enabled: true, has_enabled_key: true };
    return { devices: next, index };
  }
  const current = devices[active[0]];
  const values = deviceValues(current, catalog);
  next[index] = { ...chosen, ...values, original_name: chosen.original_name || null, enabled: true, has_enabled_key: true };
  next[active[0]] = { ...current, name: keptConnectionName(current, next.filter((_, position) => position !== active[0])), enabled: false, has_enabled_key: true };
  return { devices: next, index };
}

/** The entry a connection switch moves: the one match, else the one path in use among several, else the first of several switched off; -1 for none or two in use. */
export function transportTarget(devices, matched) {
  if (matched.length === 1) return matched[0];
  const inUse = matched.filter((index) => devices[index]?.enabled !== false);
  if (inUse.length === 1) return inUse[0];
  return inUse.length === 0 && matched.length ? matched[0] : -1;
}

/**
 * One inverter moved to another connection in place: same name, same common
 * values, same original entry; new connection fields only. Refused (null)
 * when the identity is missing or contradicted, or two paths to it are in use
 * (transportTarget). ``keep`` asks the server to keep the connection it
 * leaves, switched off, for an entry the settings hold.
 */
export function switchTransport(devices, identity, target, context, catalog, { keep = false } = {}) {
  const raw = text(identity);
  if (!raw) return null;
  const probe = { physical_device_id: raw };
  if (!hasIdentity(probe)) return null;
  if ((devices || []).some((device) => identityConflict(device, probe))) return null;
  const matched = (devices || []).map((device, index) => (identitiesMatch(device, probe) ? index : -1)).filter((index) => index >= 0);
  const index = transportTarget(devices, matched);
  if (index < 0) return null;
  const current = devices[index];
  const kept = deviceValues(current, catalog);
  let replacement;
  if (target === "local_api") {
    const found = context?.discovered || {};
    replacement = {
      kind: "local_api",
      ip: found.ip || "",
      sn: found.serial_number || current.serial_number || current.sn || "",
      physical_device_id: issuedPhysicalIdentity(found) || issuedPhysicalIdentity(current),
      identity_status: found.identity_status || current.identity_status || "",
      connection_id: issuedConnectionId(found),
      ...kept,
    };
  } else {
    if (!context?.proposal) return null;
    replacement = { ...mqttDeviceFromProposal(context.proposal, devices, catalog), ...kept };
  }
  replacement = withDefaults(replacement, catalog);
  replacement.transport_switched = true;
  replacement.enabled = current.enabled !== false;
  replacement.has_enabled_key = true;
  if (keep && current.original_name) replacement[KEEP_PREVIOUS] = true;
  if (deviceKind(replacement) === "zendure_mqtt" && replacement.supports_output_control === true) {
    replacement.output_control = true;
    replacement.capabilities = { ...(replacement.capabilities || { read_power: true, read_soc: true }), write_output_limit: true };
  }
  const next = [...devices];
  next[index] = replacement;
  return { devices: next, index };
}

/** A found device added to the draft: an inverter, the grid meter or a read-only E3/DC or OpenDTU inverter; null when it is there already. */
export function addFound(draft, item, catalog) {
  const found = item.discovered;
  if (!found || alreadyInDraft(item, draft)) return null;
  const devices = draft.devices || [];
  if (item.role === READ_ONLY_ROLE) {
    const kind = readOnlyKind(item);
    return kind ? { devices: [...devices, READ_ONLY_FINDS[kind].entry(devices, found)], index: devices.length } : null;
  }
  if (item.role === "grid_meter") {
    const meter = { present: true, type: meterTypeOf({ device_type: found.device_type || "", api_family: found.api_family || "" }), ip: found.ip || "" };
    if (found.port != null && found.port !== "") meter.port = found.port;
    return { grid_meter: { ...meter, ...bridgeValues(found), ...unitValues(found) } };
  }
  const device = withDefaults({ original_name: null, name: nextInverterName(devices), ip: found.ip || "", sn: found.serial_number || "", enabled: true }, catalog);
  const identity = issuedPhysicalIdentity(found);
  if (identity) Object.assign(device, { physical_device_id: identity, identity_status: found.identity_status || "" });
  return { devices: [...devices, device], index: devices.length };
}

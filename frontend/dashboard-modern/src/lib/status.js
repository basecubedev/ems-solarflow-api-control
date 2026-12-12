// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The one place the overall system status is decided.
 *
 * The order matters: missing or stale data outranks everything, because a
 * status derived from old figures would claim "all normal" about a system
 * nobody is currently looking at. ``controlOff`` says beside any level whether
 * the control is switched off, so a fault never reads as regulating.
 */

import { fleetSummary, normalizedDevices } from "./devices.js";

export const STALE_FLOOR_SECONDS = 30;

/** When the feed goes stale, timed by the browser clock so a skewed EMS clock cannot keep a dead feed live. */
export function staleAfterMs(loopIntervalSeconds) {
  const loop = Number(loopIntervalSeconds) || 5;
  return Math.max(STALE_FLOOR_SECONDS, loop * 3) * 1000;
}

export function deriveSystemStatus({ snapshot, changedAt, now, staleAfter }) {
  if (!snapshot) return { level: "waiting", key: "status.waiting", fleet: null };

  const devices = normalizedDevices(snapshot);
  const fleet = fleetSummary(devices);
  const age = changedAt ? now - changedAt : 0;
  const controlOff = Boolean(snapshot.controller && snapshot.controller.enabled === false);

  if (changedAt && age > staleAfter) {
    return { level: "stale", key: "status.stale", ageSeconds: Math.round(age / 1000), fleet, controlOff };
  }
  if (snapshot.grid_power_valid === false) {
    return { level: "fault", key: "status.meterOffline", fleet, controlOff };
  }
  if (fleet.total > 0 && fleet.online === 0) {
    return { level: "fault", key: "status.allOffline", fleet, controlOff };
  }
  if (snapshot.device_power_valid === false) {
    return { level: "attention", key: "status.devicePowerInvalid", fleet, controlOff };
  }
  if (fleet.offline.length) {
    return { level: "attention", key: "status.devicesOffline", vars: { n: fleet.offline.length }, fleet, controlOff };
  }
  if (controlOff) {
    return { level: "paused", key: "status.paused", fleet, controlOff };
  }
  return { level: "ok", key: "status.ok", fleet, controlOff };
}

/**
 * The rules the Overview lists, each with where it is changed: a dashboard
 * ``page``, or the Admin console's ``settings`` address (tab, then section),
 * which only a console that shows its settings here can open.
 */
export const RULES = Object.freeze([
  { key: "ems_enabled", label: "rule.ems_enabled", icon: "circle-check", page: "control" },
  { key: "soc_limit_active", label: "rule.soc_limit_active", icon: "gauge", settings: "devices" },
  { key: "output_limit_active", label: "rule.output_limit_active", icon: "sliders-horizontal", page: "control" },
  { key: "winter_soc_mode", label: "rule.winter_soc_mode", icon: "snowflake", page: "control" },
  { key: "battery_care_active", label: "rule.battery_care_active", icon: "battery-low", page: "control" },
  { key: "full_charge_assist_active", label: "rule.full_charge_assist_active", icon: "battery-full", settings: "features/battery_full_charge_assist" },
  { key: "pv_priority_balancing", label: "rule.pv_priority_balancing", icon: "sun", page: "control" },
  { key: "battery_balancing", label: "rule.battery_balancing", icon: "battery-medium", settings: "expert/system" },
  { key: "night_min_soc_idle", label: "rule.night_min_soc_idle", icon: "moon", page: "control" },
  { key: "offline_devices", label: "rule.offline_devices", icon: "wifi-off", page: "devices" },
]);

/**
 * Where a rule's row leads, ``{href, page}``: its dashboard page, or the Admin
 * console's settings where ``settingsHref`` says this shell shows them; null
 * where it shows none, so the row stays text for a viewer without the console.
 */
export function ruleLink(rule, pageHref, settingsHref) {
  if (rule?.page) return { href: pageHref(rule.page), page: `nav.${rule.page}` };
  if (rule?.settings && settingsHref) return { href: `${settingsHref}/${rule.settings}`, page: "rules.settingsPage" };
  return null;
}

/**
 * A rule's reason in the dashboard's own words (dashboard/telemetry.py
 * RULE_REASONS), which has a translation here; a list of device names or any
 * other reason is shown as the dashboard gives it.
 */
export const RULE_REASONS = Object.freeze({
  soc_limit_active: "one or more devices report a SOC limit",
  output_limit_active: "device outputLimit is present",
  winter_soc_mode: "configured winter month and runtime winter toggle",
  battery_care_active: "no battery close to its minSoc is held back",
  full_charge_assist_active: "no device currently in full-charge assist",
  pv_priority_balancing: "per-device PV priority factor differs from 1.0",
  battery_balancing: "effective device target differs from allocated target",
  night_min_soc_idle: "all controllable devices are parked at the minimum output floor",
  offline_devices: "all devices online",
});

export function ruleStates(snapshot) {
  const rules = snapshot?.rules || {};
  return RULES.map((rule) => {
    const state = rules[rule.key] || {};
    const reason = typeof state.reason === "string" ? state.reason : "";
    return { ...rule, active: state.active === true, reason, reasonKey: reason && reason === RULE_REASONS[rule.key] ? `rule.reason.${rule.key}` : null };
  });
}

/** The built-in MQTT broker's states as the EMS reads them; paired with ems/zendure_mqtt/builtin_broker.py. */
export const MQTT_BROKER_STATES = Object.freeze(["off", "on", "connected", "not_connected", "unknown"]);

/** The AC switches the Overview shows at once (#429), named as on the Control page. */
export const AC_SWITCHES = Object.freeze([
  { key: "charge", label: "runtime.acCharging", icon: "plug-zap" },
  { key: "discharge", label: "runtime.acDischarging", icon: "zap" },
]);

/** A switch is on for every counted device, for some of them, or off. */
export const AC_SWITCH_VALUES = Object.freeze(["on", "some", "off"]);

/**
 * The AC charging and AC discharging switches as the EMS obeys them
 * (dashboard/telemetry.py ``_ac_switches``): ``on`` while they let every
 * device with control switched on charge or supply the house, ``some`` with the
 * devices they let, ``off`` for none. Empty while the snapshot carries none.
 */
export function acSwitchStates(snapshot) {
  const switches = snapshot?.ac_switches;
  if (!switches || !Array.isArray(switches.devices)) return [];
  const counted = new Set(switches.devices);
  return AC_SWITCHES.map((item) => {
    const entry = switches[item.key] || {};
    const permitted = item.key === "charge" && entry.enabled !== true ? [] : (Array.isArray(entry.devices) ? entry.devices : []).filter((name) => counted.has(name));
    const value = !permitted.length ? "off" : permitted.length < counted.size ? "some" : "on";
    return { ...item, value, devices: permitted };
  });
}

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * What **Add a device** offers, in its three groups: the Zendure devices the
 * EMS controls, the batteries of other makers it controls experimentally, and
 * what it only reads. Each entry names the device kind it adds
 * (``DEVICE_KINDS``), its icon, and the words ``devices.addDevice.<id>`` and
 * ``devices.addDevice.<id>.hint``.
 */
export const ADD_DEVICE_GROUPS = Object.freeze([
  Object.freeze({
    id: "zendure",
    entries: Object.freeze([
      Object.freeze({ id: "local", kind: "local_api", icon: "package-plus" }),
      Object.freeze({ id: "mqtt", kind: "zendure_mqtt", icon: "radio-tower" }),
    ]),
  }),
  Object.freeze({
    id: "batteries",
    entries: Object.freeze([
      Object.freeze({ id: "marstek", kind: "marstek_venus", icon: "battery", experimental: true }),
      Object.freeze({ id: "anker", kind: "anker_solix", icon: "battery", experimental: true }),
    ]),
  }),
  Object.freeze({
    id: "readOnly",
    entries: Object.freeze([
      Object.freeze({ id: "sunspec", kind: "sunspec_modbus", icon: "solar-panel" }),
      Object.freeze({ id: "opendtu", kind: "opendtu_http", icon: "solar-panel" }),
      Object.freeze({ id: "ahoydtu", kind: "ahoydtu_http", icon: "solar-panel" }),
      Object.freeze({ id: "ez1", kind: "apsystems_ez1", icon: "solar-panel" }),
      Object.freeze({ id: "huawei", kind: "huawei_sun2000_modbus", icon: "solar-panel" }),
      Object.freeze({ id: "sungrow", kind: "sungrow_modbus", icon: "solar-panel" }),
      Object.freeze({ id: "victron", kind: "victron_gx_modbus", icon: "solar-panel" }),
      Object.freeze({ id: "e3dc", kind: "e3dc_modbus", icon: "solar-panel" }),
    ]),
  }),
]);

/** Device kinds the editor shows but **Add a device** does not add: an external MQTT device comes from the search's MQTT mapping. */
export const NOT_ADDED_HERE = Object.freeze(["external_mqtt"]);

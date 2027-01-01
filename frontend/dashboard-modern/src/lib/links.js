// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The web pages the dashboard links for everyone who opens it: each device's
 * and the grid meter's, as /api/ui-config sends them (ems/config.py
 * ``device_links``). Each address is read again as the EMS reads it
 * (frontend/shared/lib/valueRules.js ``webAddress``), so nothing but an
 * ``http`` or ``https`` page becomes a link here, even if one arrives.
 */

import { webAddress } from "../../../shared/lib/valueRules.js";

/** ``{ devices: { [name]: { inverter, battery } }, grid }``, each address a web page or "". */
export function deviceLinks(value) {
  const devices = Object.create(null);
  const given = value?.devices && typeof value.devices === "object" && !Array.isArray(value.devices) ? value.devices : {};
  for (const [name, links] of Object.entries(given)) {
    const inverter = webAddress(links?.inverter) ?? "";
    const battery = webAddress(links?.battery) ?? "";
    if (inverter || battery) devices[name] = { inverter, battery };
  }
  return { devices, grid: webAddress(value?.grid) ?? "" };
}

/**
 * Where a device's card opens its pages: its head opens the inverter's, its
 * battery part the battery's where that is another page. A card without a
 * battery part (``withBattery`` false) opens the battery's page from its head
 * when the inverter has none.
 */
export function cardLinks(links, withBattery) {
  const inverter = links?.inverter || "";
  const battery = links?.battery || "";
  if (!withBattery) return { head: inverter || battery, battery: "" };
  return { head: inverter, battery: battery !== inverter ? battery : "" };
}

/**
 * The links behind the System view's nodes. The operator's flow links come
 * first; a node without one takes the page of the device that stands behind
 * it alone: solar the inverter's page of the one device the flow draws with
 * solar, battery the battery's page of the one it draws with a battery. Grid
 * falls back to the grid meter's page, home use to nothing.
 */
export function flowNodeLinks(flowLinks, pages, devices) {
  const only = (list) => (list.length === 1 ? pages?.devices?.[list[0].name] : null);
  const solar = only(devices.filter((device) => device.hasPv))?.inverter;
  const battery = only(devices.filter((device) => device.hasBattery))?.battery;
  const links = { ...flowLinks };
  if (!links.solar && solar) links.solar = solar;
  if (!links.battery && battery) links.battery = battery;
  if (!links.grid && pages?.grid) links.grid = pages.grid;
  return links;
}

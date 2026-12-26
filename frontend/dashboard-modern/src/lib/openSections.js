// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

/** Where a browser keeps the device cards' open sections while dashboard.remember_open_sections is on. */
export const OPEN_SECTIONS_KEY = "ems-modern.openSections";

const record = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : null);

/** The storage asked for, else the browser's own; reading ``localStorage`` itself throws where the browser blocks site data. */
const storageOf = (storage) => (storage === undefined ? globalThis.localStorage : storage);

/** The sections this browser left open or closed, ``{device: {section: open}}``; empty when it kept none or cannot read them. */
export function readOpenSections(storage) {
  try {
    return record(JSON.parse(storageOf(storage)?.getItem(OPEN_SECTIONS_KEY) ?? "null")) || {};
  } catch {
    return {};
  }
}

/** Whether the browser kept one device's section open (true) or closed (false); undefined when it kept nothing for it. */
export function keptOpen(kept, device, section) {
  const entry = Object.hasOwn(kept || {}, device) ? record(kept[device]) : null;
  const open = entry && Object.hasOwn(entry, section) ? entry[section] : undefined;
  return typeof open === "boolean" ? open : undefined;
}

/** Keeps one device's section open or closed beside what the browser kept already. */
export function keepOpen(device, section, open, storage) {
  const kept = readOpenSections(storage);
  const entry = (Object.hasOwn(kept, device) && record(kept[device])) || {};
  const next = { ...kept, [device]: { ...entry, [section]: Boolean(open) } };
  try {
    storageOf(storage)?.setItem(OPEN_SECTIONS_KEY, JSON.stringify(next));
  } catch {
    return kept;
  }
  return next;
}

/** Forgets every kept section, as the browser does once the setting is off; false where the browser refuses its storage. */
export function forgetOpenSections(storage) {
  try {
    storageOf(storage)?.removeItem(OPEN_SECTIONS_KEY);
    return true;
  } catch {
    return false;
  }
}

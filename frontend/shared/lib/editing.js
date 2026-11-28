// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

const NOT_TYPED = new Set(["button", "submit", "reset", "checkbox", "radio", "range", "color", "file", "image", "hidden"]);

/**
 * Whether the reader is in the middle of something a reload would lose: a
 * dialog open, or a field that takes typing, a choice list or editable text
 * holding the focus. A button, a switch or a slider in focus is no edit of
 * its own; a page whose changes wait to be saved says so itself (the
 * ``holding`` of ``watchBuild``).
 */
export function editOpen(doc = globalThis.document) {
  if (!doc) return false;
  if (doc.querySelector?.("dialog[open]")) return true;
  const element = doc.activeElement;
  if (!element) return false;
  if (element.isContentEditable) return true;
  const tag = String(element.tagName || "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  return tag === "INPUT" && !NOT_TYPED.has(String(element.type || "text").toLowerCase());
}

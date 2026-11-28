// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { editOpen } from "../lib/editing.js";

function page({ dialog = false, focus = null } = {}) {
  return {
    querySelector: (selector) => (dialog && selector.includes("dialog[open]") ? {} : null),
    activeElement: focus,
  };
}

test("an open dialog is an edit a reload would lose", () => {
  assert.equal(editOpen(page({ dialog: true })), true);
  assert.equal(editOpen(page()), false);
});

test("a field that takes typing, a choice list or editable text in focus is an edit", () => {
  for (const type of ["text", "number", "password", "datetime-local", "email", "search", "time", ""]) {
    assert.equal(editOpen(page({ focus: { tagName: "INPUT", type } })), true, type);
  }
  assert.equal(editOpen(page({ focus: { tagName: "textarea" } })), true);
  assert.equal(editOpen(page({ focus: { tagName: "SELECT" } })), true);
  assert.equal(editOpen(page({ focus: { tagName: "DIV", isContentEditable: true } })), true);
});

test("a button, a switch, a slider or the page itself in focus is no edit", () => {
  for (const type of ["button", "submit", "reset", "checkbox", "radio", "range", "color", "file", "image", "hidden"]) {
    assert.equal(editOpen(page({ focus: { tagName: "INPUT", type } })), false, type);
  }
  for (const tagName of ["BUTTON", "A", "BODY", "MAIN"]) assert.equal(editOpen(page({ focus: { tagName } })), false, tagName);
  assert.equal(editOpen(null), false);
});

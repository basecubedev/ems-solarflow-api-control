// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { keptBefore, oneAppNoticeShown } from "../src/lib/oneApp.js";

function storage(keys) {
  return () => ({ length: keys.length, key: (index) => keys[index] ?? null });
}

test("a browser that kept something of the app at this address returns; one that kept nothing of it, or cannot be read, is new", () => {
  assert.equal(keptBefore(storage(["ems-modern.lang"])), true);
  assert.equal(keptBefore(storage(["other-app", "ems-admin-config-draft"])), true);
  assert.equal(keptBefore(storage([])), false);
  assert.equal(keptBefore(storage(["other-app", "theme"])), false);
  assert.equal(keptBefore(() => { throw new Error("blocked"); }), false);
  assert.equal(keptBefore(() => null), false);
});

test("the notice shows to a returning browser on an installation until it is understood", () => {
  const returning = { returning: true, seen: false, authenticated: true };
  for (const kind of ["installed", "missing", "legacy", "partial"]) {
    assert.equal(oneAppNoticeShown({ ...returning, kind }), true, kind);
  }
  assert.equal(oneAppNoticeShown({ ...returning, kind: "installed", seen: true }), false);
});

test("a new browser and an installation with nothing on it never see the notice", () => {
  assert.equal(oneAppNoticeShown({ returning: false, seen: false, kind: "installed", authenticated: true }), false);
  assert.equal(oneAppNoticeShown({ returning: false, seen: false, kind: "unknown", authenticated: false }), false);
  assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind: "none", authenticated: true }), false);
  assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind: "none", authenticated: false }), false);
});

test("until the sign-in's state is known the notice waits, whatever the installation", () => {
  for (const kind of ["installed", "unknown", "none"]) {
    assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind, authenticated: null }), false, kind);
  }
});

test("while the overview has not answered, a signed-in reader waits for it and a signed-out one does not", () => {
  assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind: "unknown", authenticated: true }), false);
  assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind: "unknown", authenticated: false }), true);
});

test("while the EMS has no settings, a returning reader is not told either, signed out as signed in", () => {
  for (const authenticated of [false, true]) {
    for (const kind of ["unknown", "installed"]) {
      assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind, authenticated, emsMissing: true }), false, `${kind} ${authenticated}`);
    }
  }
  assert.equal(oneAppNoticeShown({ returning: true, seen: false, kind: "unknown", authenticated: false, emsMissing: false }), true);
});

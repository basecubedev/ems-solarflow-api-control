// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { notify } from "../../../shared/state/notices.svelte.js";
import { refusalTone } from "../lib/errors.js";

/** A write that did not happen, as a notice in the tone its reason earns (lib/errors.js refusalTone), shown the long time. */
export function notifyNotDone(error, title, detail = "") {
  return notify({ tone: refusalTone(error), title, detail, important: true });
}

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

import { currentZoneName } from "../../../shared/lib/valueRules.js";

/** Names that read as UTC itself rather than as a place. */
export const UTC_NAMES = Object.freeze(["UTC", "Etc/UTC", "Etc/GMT", "GMT", "Etc/Universal", "Universal", "Etc/Zulu", "Zulu"]);

/**
 * What the Overview says about the zone the EMS keeps its hours in
 * (/api/ui-config ``time_zone``): nothing while it is known, the zone the next
 * start takes where one is waiting, and the browser's zone as the one to set
 * while the EMS runs on UTC only because no zone was set -- the host's zone
 * may be UTC itself, as on a cloud image or Docker Desktop's VM. A browser
 * away from home says nothing once a zone is set or the host's is a place.
 */
export function zoneHint(status, browserZone) {
  if (!status || typeof status.zone !== "string") return null;
  if (typeof status.next_start === "string" && status.next_start && status.next_start !== status.zone) return { kind: "next", zone: status.next_start };
  if (status.source === "setting" || !UTC_NAMES.includes(status.zone)) return null;
  if (typeof browserZone !== "string" || !browserZone || UTC_NAMES.includes(browserZone)) return null;
  return { kind: "unknown", browser: browserZone };
}

/** The zone this browser keeps its hours in, or null. */
export function browserZone() {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return zone ? currentZoneName(zone) : null;
  } catch {
    return null;
  }
}

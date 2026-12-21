// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The release channels' groups in the order an owner reads them: stable
 * releases first, then the rolling build, candidates, development, the rest.
 * The Updates page lists its versions under them and the guided setup offers
 * its builds under the same ones, so a channel has one name and one place.
 */
export const RELEASE_GROUPS = Object.freeze([
  { id: "stable", channels: ["stable"] },
  { id: "latest", channels: ["latest"] },
  { id: "rc", channels: ["rc"] },
  { id: "development", channels: ["development"] },
  { id: "other", channels: ["unknown"] },
]);

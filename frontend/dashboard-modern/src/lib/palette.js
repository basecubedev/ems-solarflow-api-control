// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The dashboard's colour toolbox: which colour token each quantity, each
 * battery pack or device, each consumer and each state takes, and the chart's
 * own lines. It is the one place that maps meaning to colour; the colours
 * themselves are the tokens of shared/styles/tokens.css, and no other module
 * names one of these tokens.
 *
 * An energy colour keeps its meaning on every page -- solar yellow, the
 * battery green, the grid violet -- so several of a kind take colours of their
 * own, in turn: packs and devices the unit colours, three hues the energy
 * colours leave free, the fourth and later dotted and then dash-dotted rather
 * than a repeat; consumers the consumer colours. A state under a chart takes
 * the colour of what it means: warm for heating, cool for too cold, grey for
 * a limit, red for a fault, the battery's for battery first, the AC
 * charging's for the AC charging role.
 *
 * A component that colours in its stylesheet takes the same meanings from the
 * tone classes of shared/styles/base.css (``c-pv``, ``c-bat``, ``c-out``,
 * ``c-grid``, ``c-inv``, …) and reads ``var(--c)``; no stylesheet outside the
 * shared styles names one of these tokens either, the mark's ring of the four
 * energy colours (shared/brand) aside.
 */

export const ENERGY = Object.freeze({
  pv: "--pv",
  output: "--output",
  home: "--output",
  battery: "--battery",
  grid: "--grid",
  ac_charge: "--grid",
  soc: "--soc",
  socInk: "--soc-ink",
  target: "--m-accent",
  inverter: "--inverter",
});

export const CHART = Object.freeze({
  axis: "--m-muted",
  grid: "--m-line",
  muted: "--m-muted",
  other: "--m-muted-2",
});

export const UNIT_TOKENS = Object.freeze(["--unit-1", "--unit-2", "--unit-3"]);
const UNIT_DASHES = Object.freeze([undefined, [2, 3], [8, 3, 2, 3]]);

export const CONSUMER_TOKENS = Object.freeze(["--consumer-1", "--consumer-2", "--consumer-3", "--consumer-4", "--consumer-5", "--consumer-6"]);

export const STATE_TOKENS = Object.freeze({
  heat_state: "--state-heat",
  low_temp: "--state-cold",
  ac_input: ENERGY.ac_charge,
  winter_hold: ENERGY.battery,
  derate: "--state-limit",
  error_flag: "--state-fault",
});

/** The colour of the ``index``-th pack or device in a chart (0 for the first), the unit colours in turn. */
export function unitToken(index) {
  const size = UNIT_TOKENS.length;
  const at = Number.isInteger(index) ? ((index % size) + size) % size : 0;
  return UNIT_TOKENS[at];
}

/** The line of the ``index``-th pack or device: solid for the first round of colours, then dotted, then dash-dotted, so none repeats another. */
export function unitDash(index) {
  const round = Number.isInteger(index) && index > 0 ? Math.floor(index / UNIT_TOKENS.length) : 0;
  return UNIT_DASHES[round % UNIT_DASHES.length];
}

/** Every token the toolbox hands out, for the check that each is defined once in the shared tokens. */
export function paletteTokens() {
  return [...new Set([...Object.values(ENERGY), ...Object.values(CHART), ...UNIT_TOKENS, ...CONSUMER_TOKENS, ...Object.values(STATE_TOKENS)])];
}

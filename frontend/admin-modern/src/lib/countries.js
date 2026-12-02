// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The countries the forecast's place search can be narrowed to: the ISO
 * 3166-1 alpha-2 codes, named in the console's language by the browser
 * (``Intl.DisplayNames``), and the country a language starts from.
 */

export const COUNTRY_CODES = Object.freeze(
  (
    "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ " +
    "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR " +
    "GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP " +
    "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT " +
    "MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW " +
    "SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG " +
    "UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW"
  ).split(" "),
);

/** ``[{code, name}]`` sorted by the name the browser gives each code in ``lang``. */
export function countryOptions(lang) {
  let names = null;
  try {
    names = new Intl.DisplayNames([lang || "en"], { type: "region" });
  } catch {
    names = null;
  }
  let collator;
  try {
    collator = new Intl.Collator(lang || "en");
  } catch {
    collator = new Intl.Collator("en");
  }
  return COUNTRY_CODES.map((code) => {
    let name = code;
    try {
      name = names?.of(code) || code;
    } catch {
      name = code;
    }
    return { code, name };
  }).sort((a, b) => collator.compare(a.name, b.name));
}

/** The country the search starts in: the one chosen last if it is a code, else all countries. */
export function startCountry(stored) {
  return COUNTRY_CODES.includes(stored) ? stored : "";
}

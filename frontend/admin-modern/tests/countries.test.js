// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { COUNTRY_CODES, countryOptions, startCountry } from "../src/lib/countries.js";

test("every country code is two capitals and listed once", () => {
  assert.ok(COUNTRY_CODES.length > 240);
  assert.ok(COUNTRY_CODES.every((code) => /^[A-Z]{2}$/.test(code)));
  assert.equal(new Set(COUNTRY_CODES).size, COUNTRY_CODES.length);
});

test("the countries are named in the console's language and sorted by that name", () => {
  const german = countryOptions("de");
  const names = german.map((option) => option.name);

  assert.equal(german.find((option) => option.code === "DE").name, "Deutschland");
  assert.deepEqual(names, [...names].sort(new Intl.Collator("de").compare));
});

test("the search starts in the country chosen last, else in all countries", () => {
  assert.equal(startCountry("AT"), "AT");
  assert.equal(startCountry(""), "");
  assert.equal(startCountry(null), "");
  assert.equal(startCountry("XX"), "");
});

test("a language the browser cannot name countries in still lists every country", () => {
  assert.equal(countryOptions("not a language tag!").length, COUNTRY_CODES.length);
});

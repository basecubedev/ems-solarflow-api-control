// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The check the server runs on a value an operator enters (ems/value_rules.py),
 * run while it is typed, so a field says what is wrong before a save is
 * refused for it. The server stays the authority: it checks every save again.
 * tests/test_value_rules.py walks one table of cases through both.
 *
 * A rule is a settings-catalogue field or a runtime field spec as it stands:
 * type, and where they apply min, max, nonzero, options, accepted,
 * open_choices and required. The
 * runtime tables' words for a type (bool, int, float, enum) and the
 * catalogue's select name the same kinds; a type the check does not know is
 * text. An empty value (null, undefined or blank text) checks clean unless
 * the rule is required; a list of nothing is a value.
 *
 * checkValue answers { value, problem }: the value as its rule reads it, and
 * null or { code, params }. problemMessage turns a problem into the i18n key
 * and variables of its text (value.* in the shared strings), problemText into
 * the text itself.
 */

export const TRUE_WORDS = Object.freeze(["on", "true", "1", "yes", "enabled"]);
export const FALSE_WORDS = Object.freeze(["off", "false", "0", "no", "disabled"]);
export const KIND_ALIASES = Object.freeze({ bool: "boolean", toggle: "boolean", int: "integer", float: "number", enum: "choice", select: "choice", url_or_none: "web_address" });
export const KINDS = Object.freeze(["boolean", "integer", "number", "choice", "time", "month_list", "integer_list", "string_list", "web_address", "time_zone", "text"]);
/** A time zone's name as the server reads it (ems.time_zone.zone_name): no path, no POSIX rule, at most this long. */
export const LONGEST_ZONE_NAME = 64;
const ZONE_NAME = /^[A-Za-z][A-Za-z0-9_+\-]*(\/[A-Za-z0-9_+\-]+)*$/;
/** Older names a browser's time zone data still gives, by the name the zone database keeps now (ems.time_zone.LEGACY_NAMES). */
export const LEGACY_ZONE_NAMES = Object.freeze({ "America/Buenos_Aires": "America/Argentina/Buenos_Aires", "America/Catamarca": "America/Argentina/Catamarca", "America/Cordoba": "America/Argentina/Cordoba", "America/Godthab": "America/Nuuk", "America/Indianapolis": "America/Indiana/Indianapolis", "America/Jujuy": "America/Argentina/Jujuy", "America/Louisville": "America/Kentucky/Louisville", "America/Mendoza": "America/Argentina/Mendoza", "Africa/Asmera": "Africa/Asmara", "Asia/Calcutta": "Asia/Kolkata", "Asia/Katmandu": "Asia/Kathmandu", "Asia/Rangoon": "Asia/Yangon", "Asia/Saigon": "Asia/Ho_Chi_Minh", "Atlantic/Faeroe": "Atlantic/Faroe", "Europe/Kiev": "Europe/Kyiv", "Pacific/Enderbury": "Pacific/Kanton", "Pacific/Ponape": "Pacific/Pohnpei", "Pacific/Truk": "Pacific/Chuuk" });

/** A zone name as the zone database keeps it now, for an older one a browser gives. */
export function currentZoneName(name) {
  return LEGACY_ZONE_NAMES[name] ?? name;
}
export const LONGEST_WEB_ADDRESS = 256;
const WEB_SCHEME = /^https?:\/\//i;
const UNSAFE_IN_ADDRESS = /[\u0000-\u0020\u007f]/;
const AUTHORITY_END = /[/\\?#]/;
const AUTHORITY = /^(?:\[[0-9A-Fa-f:.]+\]|[^:[\]@]+)(?::([0-9]{1,5}))?$/;
export const LARGEST_PORT = 65535;
export const MONTH_RANGE = Object.freeze([1, 12]);
/** How a device is reached, as the server's config loading bounds it (CONNECTION_RULES there). */
export const CONNECTION_RULES = Object.freeze({
  port: Object.freeze({ type: "integer", min: 1, max: 65535 }),
  modbus_unit_id: Object.freeze({ type: "integer", min: 0, max: 255 }),
  pulse_node_id: Object.freeze({ type: "integer", min: 1, max: 255 }),
  opendtu_max_age_seconds: Object.freeze({ type: "integer", min: 5, max: 3600 }),
});

const INTEGER_TEXT = /^[+-]?[0-9]+$/;
const NUMBER_TEXT = /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;
const TIME_TEXT = /^([0-9]{1,2}):([0-9]{2})$/;
/** The blanks a value is trimmed of and a list is split at: the server's BLANKS, no more. */
export const BLANKS = " \t\n\r\v\f\u00a0";
/** The most characters a number's text may have; a longer one is no number, as on the server. */
export const LONGEST_NUMBER_TEXT = 32;
const LIST_SEPARATORS = /[,; \t\n\r\v\f\u00a0]+/;
const EDGE_BLANKS = /^[ \t\n\r\v\f\u00a0]+|[ \t\n\r\v\f\u00a0]+$/g;

const problem = (code, params = {}) => ({ code, params });
const checked = (value, found = null) => ({ value, problem: found });

export function kindOf(rule) {
  const type = String(rule?.type || "text");
  const kind = KIND_ALIASES[type] ?? type;
  return KINDS.includes(kind) ? kind : "text";
}

export function isEmpty(raw) {
  return raw === null || raw === undefined || (typeof raw === "string" && trimmed(raw) === "");
}

export function checkValue(rule, raw) {
  const own = rule || {};
  if (isEmpty(raw)) return checked(null, own.required ? problem("required") : null);
  const result = READERS[kindOf(own)](own, raw);
  if (!result.problem && Array.isArray(result.value) && !result.value.length && own.required) return checked(result.value, problem("required"));
  return result;
}

export function problemOf(rule, raw) {
  return checkValue(rule, raw).problem;
}

/**
 * The problem of an input element: a number the browser could not read
 * (validity.badInput, which reads as empty) is no number; any other text is
 * checked by the rule.
 */
export function inputProblem(rule, input) {
  if (input?.validity?.badInput) return problem(kindOf(rule) === "integer" ? "integer" : "number");
  return problemOf(rule, input?.value ?? "");
}

/** The i18n key and variables of a problem's text; format turns a bound into the reader's number. */
export function problemMessage(found, format = String) {
  if (!found) return null;
  const params = found.params || {};
  if (found.code === "range") {
    const low = params.min ?? null;
    const high = params.max ?? null;
    if (low !== null && high !== null) return { key: "value.between", vars: { min: format(low), max: format(high) } };
    if (low !== null) return { key: "value.atLeast", vars: { min: format(low) } };
    return { key: "value.atMost", vars: { max: format(high) } };
  }
  if (found.code === "choice") return { key: "value.choice", vars: { options: (params.options || []).join(", ") } };
  if (found.code === "month_list") return { key: "value.months", vars: { min: format(params.min ?? MONTH_RANGE[0]), max: format(params.max ?? MONTH_RANGE[1]) } };
  return { key: `value.${CODE_KEYS[found.code] ?? found.code}`, vars: {} };
}

/** A problem's text in the reader's words: translate is the app's t, format writes a bound as a number. */
export function problemText(found, translate, format = String) {
  const message = problemMessage(found, format);
  return message ? translate(message.key, message.vars) : "";
}

/** The decimals a bound is written with, so 0.01 does not read as 0. */
export function decimalsOf(number) {
  return (String(number).split(".")[1] || "").length;
}

const CODE_KEYS = { too_large: "tooLarge", integer_list: "integerList", string_list: "stringList", web_address: "webAddress", time_zone: "timeZone" };

function isNumber(value) {
  return typeof value === "number";
}

function bounds(rule) {
  const low = isNumber(rule.min) ? rule.min : null;
  const high = isNumber(rule.max) ? rule.max : null;
  return [low, high];
}

function rangeProblem(rule, number) {
  const [low, high] = bounds(rule);
  if ((low !== null && number < low) || (high !== null && number > high)) return problem("range", { min: low, max: high });
  return null;
}

function readNumber(raw) {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  if (typeof raw !== "string") return null;
  const text = trimmed(raw);
  if (text.length > LONGEST_NUMBER_TEXT || !NUMBER_TEXT.test(text)) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

function readInteger(raw) {
  if (typeof raw === "string" && !INTEGER_TEXT.test(trimmed(raw))) return null;
  const number = readNumber(raw);
  return number !== null && Number.isInteger(number) ? number : null;
}

function readBoolean(rule, raw) {
  if (typeof raw === "boolean") return checked(raw);
  if (isNumber(raw) && (raw === 0 || raw === 1)) return checked(raw === 1);
  if (typeof raw === "string") {
    const word = trimmed(raw).toLowerCase();
    if (TRUE_WORDS.includes(word)) return checked(true);
    if (FALSE_WORDS.includes(word)) return checked(false);
  }
  return checked(raw, problem("boolean"));
}

function readWhole(rule, raw) {
  const number = readInteger(raw);
  if (number === null) return checked(raw, problem("integer"));
  return bounded(rule, raw, number);
}

function readAnyNumber(rule, raw) {
  const number = readNumber(raw);
  if (number === null) return checked(raw, problem("number"));
  return bounded(rule, raw, number);
}

function bounded(rule, raw, number) {
  const outside = rangeProblem(rule, number);
  if (outside) return checked(number, outside);
  if (rule.nonzero && number === 0) return checked(number, problem("nonzero"));
  if (Number.isInteger(number) && !Number.isSafeInteger(number)) return checked(raw, problem("too_large"));
  return checked(number);
}

function readChoice(rule, raw) {
  if (rule.open_choices) return checked(typeof raw === "string" ? trimmed(raw) : raw);
  const options = (rule.options || []).map(String);
  const accepted = [...options, ...(rule.accepted || []).map(String).filter((option) => !options.includes(option))];
  if (!accepted.length) return checked(typeof raw === "string" ? trimmed(raw) : raw);
  const text = typeof raw === "string" ? trimmed(raw).toLowerCase() : null;
  const found = text === null ? undefined : accepted.find((option) => option.toLowerCase() === text);
  return found === undefined ? checked(raw, problem("choice", { options })) : checked(found);
}

function readTime(rule, raw) {
  const match = typeof raw === "string" ? TIME_TEXT.exec(trimmed(raw)) : null;
  if (match && Number(match[1]) <= 23 && Number(match[2]) <= 59) return checked(`${match[1].padStart(2, "0")}:${match[2]}`);
  return checked(raw, problem("time"));
}

function items(raw) {
  if (typeof raw === "string") return trimmed(raw).split(LIST_SEPARATORS).filter(Boolean);
  if (Array.isArray(raw)) return [...raw];
  return null;
}

function readMonths(rule, raw) {
  const [ownLow, ownHigh] = bounds(rule);
  const low = ownLow ?? MONTH_RANGE[0];
  const high = ownHigh ?? MONTH_RANGE[1];
  const found = problem("month_list", { min: low, max: high });
  const list = items(raw);
  if (list === null) return checked(raw, found);
  const months = [];
  for (const item of list) {
    const month = readInteger(item);
    if (month === null || !Number.isSafeInteger(month) || month < low || month > high) return checked(raw, found);
    if (!months.includes(month)) months.push(month);
  }
  return checked(months);
}

function readIntegerList(rule, raw) {
  const list = items(raw);
  if (list === null) return checked(raw, problem("integer_list"));
  const numbers = [];
  for (const item of list) {
    const number = readInteger(item);
    if (number === null || !Number.isSafeInteger(number)) return checked(raw, problem("integer_list"));
    const outside = rangeProblem(rule, number);
    if (outside) return checked(raw, outside);
    numbers.push(number);
  }
  return checked(numbers);
}

function readStringList(rule, raw) {
  if (typeof raw === "string") return checked(raw.split(",").map((part) => trimmed(part)).filter(Boolean));
  if (Array.isArray(raw) && raw.every((item) => typeof item === "string")) return checked(raw.map((item) => trimmed(item)).filter(Boolean));
  return checked(raw, problem("string_list"));
}

/**
 * ``raw`` trimmed when it is a web address a page may open, else ``null``:
 * ems/value_rules.py ``web_address``, character for character.
 */
export function webAddress(raw) {
  if (typeof raw !== "string") return null;
  const text = trimmed(raw);
  const scheme = WEB_SCHEME.exec(text);
  if (!scheme || text.length > LONGEST_WEB_ADDRESS || UNSAFE_IN_ADDRESS.test(text)) return null;
  const authority = AUTHORITY.exec(text.slice(scheme[0].length).split(AUTHORITY_END, 1)[0]);
  return authority && Number(authority[1] ?? 0) <= LARGEST_PORT ? text : null;
}

function readWebAddress(rule, raw) {
  const text = webAddress(raw);
  return text === null ? checked(raw, problem("web_address")) : checked(text);
}

function readTimeZone(rule, raw) {
  const typed = typeof raw === "string" ? trimmed(raw) : "";
  if (!typed || typed.length > LONGEST_ZONE_NAME || !ZONE_NAME.test(typed)) return checked(raw, problem("time_zone"));
  const name = currentZoneName(typed);
  if (Array.isArray(rule?.zones)) return rule.zones.includes(name) ? checked(name) : checked(raw, problem("time_zone"));
  let resolved;
  try {
    resolved = new Intl.DateTimeFormat("en", { timeZone: name }).resolvedOptions().timeZone;
  } catch {
    return checked(raw, problem("time_zone"));
  }
  return currentZoneName(resolved) === name || resolved === name ? checked(name) : checked(raw, problem("time_zone"));
}

function readText(rule, raw) {
  return checked(typeof raw === "string" ? trimmed(raw) : raw);
}

function trimmed(text) {
  return text.replace(EDGE_BLANKS, "");
}

const READERS = {
  boolean: readBoolean,
  integer: readWhole,
  number: readAnyNumber,
  choice: readChoice,
  time: readTime,
  month_list: readMonths,
  integer_list: readIntegerList,
  string_list: readStringList,
  web_address: readWebAddress,
  time_zone: readTimeZone,
  text: readText,
};

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import {
  CALCULATOR_FIELDS,
  FLOW_PARTS,
  INTRO_FEATURES,
  UNUSED_PARTS,
  ACCURACY_TILES,
  SCORED_FORECASTS,
  CAUSE_KWH,
  CAUSE_PERCENT,
  accuracyCause,
  accuracyCell,
  accuracyKwh,
  biasWords,
  missingPositions,
  temperatureBandLabel,
  accuracyRows,
  signedPercent,
  binPath,
  calculatorQuery,
  calculatorStart,
  capacityBars,
  curveKey,
  efficiencyRows,
  exampleSnapshot,
  hourlyFlows,
  levelView,
  niceMax,
  polarPoint,
  powerChart,
  skyIcon,
  socChart,
  stepsOf,
  sunCells,
  unusedMonths,
  viewDay,
  weekBars,
  windowTimes,
} from "../src/lib/forecast.js";
import { readFileSync } from "node:fs";
import { FORECAST_VIEWS } from "../src/lib/forecast.js";

const DAY = 86400;
const START = 1781474400;

function snapshot() {
  const times = Array.from({ length: 8 }, (_, index) => START + index * 900);
  times.push(START + DAY, START + DAY + 900);
  const n = times.length;
  return {
    days: [
      { date: "2026-06-15", start: START, end: START + DAY, pv_kwh: { p10: 7, p50: 8, p90: 9 }, load_kwh: { p50: 6 }, level: 3, sky: "clear", battery_full_probability: 0.9 },
      { date: "2026-06-16", start: START + DAY, end: START + 2 * DAY, pv_kwh: { p50: 2 }, level: 0, sky: "overcast", coarse: false },
      { date: "2026-06-17", start: START + 2 * DAY, end: START + 3 * DAY, coarse: true, level: 1, sky: "mixed" },
    ],
    curve: {
      step_seconds: 900,
      times,
      pv_w: { p10: Array(n).fill(80), p50: Array(n).fill(100), p90: Array(n).fill(120) },
      load_w: { p50: Array(n).fill(50) },
      soc: { p10: Array(n).fill(40), p50: Array(n).fill(50), p90: Array(n).fill(60) },
      flows_w: { home_from_pv: Array(n).fill(50), battery_charge: Array(n).fill(40), surplus: Array(n).fill(10), battery_discharge: Array(n).fill(0), import: Array(n).fill(0) },
      devices: { a: { pv_w: Array(n).fill(70), soc: Array(n).fill(55) } },
    },
  };
}

test("today is the first day of the forecast and tomorrow the second", () => {
  assert.equal(viewDay(snapshot(), "today").date, "2026-06-15");
  assert.equal(viewDay(snapshot(), "tomorrow").date, "2026-06-16");
  assert.equal(viewDay(snapshot(), "week"), null);
  assert.equal(viewDay(null, "today"), null);
});

test("a day keeps only the curve's steps inside it", () => {
  const data = snapshot();
  assert.deepEqual(stepsOf(data.curve, data.days[1]), [8, 9]);
});

test("today's power chart lays forecast, range, actual and the morning's forecast on one axis", () => {
  const series = { time: [START - 900, START], actual: { pv: [0, 90], load: [40, 45] }, issued: { intraday: { pv: [null, 95] } } };
  const chart = powerChart(snapshot(), "today", series);
  assert.deepEqual(chart.ids, ["pv", "pv_p10", "pv_p90", "pv_actual", "pv_morning", "load", "load_actual"]);
  assert.equal(chart.time[0], START - 900);
  assert.equal(chart.values.pv[0], null);
  assert.equal(chart.values.pv_actual[1], 90);
  assert.equal(chart.values.pv[1], 100);
  assert.deepEqual(chart.range, [START, START + DAY]);
  const fromMidnight = powerChart(snapshot(), "today", { ...series, start: START - 9 * 3600, end: START + DAY - 9 * 3600 });
  assert.deepEqual(fromMidnight.range, [START - 9 * 3600, START + DAY - 9 * 3600]);
});

test("one device's chart shows that device's PV and no range", () => {
  const chart = powerChart(snapshot(), "tomorrow", null, "a");
  assert.deepEqual(chart.ids, ["pv"]);
  assert.deepEqual(chart.values.pv, [70, 70]);
});

test("the charge chart carries the middle, the range and today's actual charge", () => {
  const chart = socChart(snapshot(), "today", { time: [START], actual: { soc: [48] } });
  assert.deepEqual(chart.ids, ["soc", "soc_p10", "soc_p90", "soc_actual"]);
  assert.equal(chart.values.soc_actual[0], 48);
});

test("quarter-hour flows add up to hourly energy", () => {
  const hours = hourlyFlows(snapshot(), "today");
  assert.equal(hours.length, 2);
  assert.equal(hours[0].start, START);
  assert.ok(Math.abs(hours[0].values.home_from_pv - 0.05) < 1e-9);
  assert.ok(Math.abs(hours[0].values.battery_charge - 0.04) < 1e-9);
});

test("levels map to a word and a filled meter, an unknown level to none", () => {
  assert.deepEqual(levelView(3), { key: "forecast.level.3", filled: 4 });
  assert.deepEqual(levelView(0), { key: "forecast.level.0", filled: 1 });
  assert.deepEqual(levelView(null), { key: "forecast.level.none", filled: 0 });
});

test("a publishing that does not run says why, in words where it has them", async () => {
  const { publishProblem } = await import("../src/lib/forecast.js");
  const status = (error) => ({ publish: { broker: "garage", connected: false, last_publish_at: null, error } });
  assert.deepEqual(publishProblem(status("forecast_publish_broker_unknown")), { broker: "garage", reason: "unknown", code: "forecast_publish_broker_unknown" });
  assert.equal(publishProblem(status("refused_5")).reason, "refused");
  assert.deepEqual(publishProblem(status("TimeoutError")), { broker: "garage", reason: null, code: "TimeoutError" });
  assert.equal(publishProblem(status(null)), null);
  assert.equal(publishProblem({ publish: null }), null);
  assert.equal(publishProblem(null), null);
});

test("the sky picks its icon", () => {
  assert.equal(skyIcon("clear"), "sun");
  assert.equal(skyIcon("mixed"), "cloud-sun");
  assert.equal(skyIcon(undefined), "cloud");
});

test("the week lists every day with its range, level and whether it is rough", () => {
  const bars = weekBars(snapshot());
  assert.equal(bars.length, 3);
  assert.deepEqual(bars[0].pv, { p10: 7, p50: 8, p90: 9 });
  assert.equal(bars[2].coarse, true);
});

test("a clean maximum is the next 1, 2, 2.5 or 5 step", () => {
  assert.equal(niceMax([7.3, 2]), 10);
  assert.equal(niceMax([1.6]), 2);
  assert.equal(niceMax([22]), 25);
  assert.equal(niceMax([], 1), 1);
});

test("a window is two times or nothing", () => {
  assert.deepEqual(windowTimes({ start: 1, end: 2 }), [1, 2]);
  assert.equal(windowTimes(null), null);
});

test("the polar map puts the zenith in the middle, the horizon on the rim and north up", () => {
  assert.deepEqual(polarPoint(0, 90, 100), { x: 0, y: -0 });
  const south = polarPoint(180, 0, 100);
  assert.ok(Math.abs(south.x) < 1e-9 && Math.abs(south.y - 100) < 1e-9);
  const east = polarPoint(90, 45, 100);
  assert.ok(Math.abs(east.x - 50) < 1e-9 && Math.abs(east.y) < 1e-9);
  assert.match(binPath(100, 30, 100), /^M .* A .* L .* A .* Z$/);
});

test("the learned cells of one sky are shared out against the strong end, so one cell at the horizon pales none", () => {
  const clear = Array.from({ length: 10 }, (_, index) => ({ az: 60 + index * 10, el: 20, sky: "clear", k: 0.1 * (index + 1) }));
  const cells = sunCells({ cells: [...clear, { az: 280, el: 0, sky: "clear", k: 5 }, { az: 90, el: 20, sky: "mixed", k: 9 }] }, "clear");
  assert.equal(cells.length, 11);
  assert.equal(cells.at(-1).share, 1);
  assert.equal(cells[9].share, 1);
  assert.ok(Math.abs(cells[4].share - 0.5) < 1e-9);
  assert.ok(Math.abs(cells[0].share - 0.1) < 1e-9);
});

test("accuracy rows list the newest day first", () => {
  assert.deepEqual(accuracyRows({ days: [{ date: "a" }, { date: "b" }] }).map((row) => row.date), ["b", "a"]);
});

test("the example the page draws while the forecast is off is one sunny day and a week, ordered and in range", () => {
  const midnight = new Date(2026, 5, 18).getTime() / 1000;
  const example = exampleSnapshot(midnight);
  const { times, pv_w: pv, load_w: load } = example.curve;
  assert.equal(times.length, 96);
  assert.equal(times[0], midnight);
  assert.equal(times[95], midnight + 95 * 900);
  times.forEach((_, index) => {
    assert.ok(pv.p10[index] <= pv.p50[index] && pv.p50[index] <= pv.p90[index], index);
    assert.ok(load.p50[index] > 0, index);
  });
  assert.equal(pv.p50[0], 0);
  assert.equal(pv.p50[95], 0);
  assert.ok(Math.max(...pv.p50) > 3000);
  assert.equal(example.days.length, 7);
  example.days.forEach((day, index) => {
    if (index) assert.equal(day.start, example.days[index - 1].end);
    assert.ok(day.pv_kwh.p10 <= day.pv_kwh.p50 && day.pv_kwh.p50 <= day.pv_kwh.p90, index);
    assert.ok(day.load_kwh.p10 <= day.load_kwh.p50 && day.load_kwh.p50 <= day.load_kwh.p90, index);
    assert.equal(day.coarse, index > 1);
  });
  const energy = pv.p50.reduce((total, value) => total + value, 0) / 4000;
  assert.ok(Math.abs(example.days[0].pv_kwh.p50 - energy) < 0.1);
  const chart = powerChart(example, "today", null);
  assert.deepEqual(chart.ids, ["pv", "pv_p10", "pv_p90", "load"]);
  assert.deepEqual(chart.range, [midnight, midnight + 86400]);
  assert.equal(weekBars(example).length, 7);
  assert.deepEqual(exampleSnapshot(midnight), example);
});

test("the intro names four features, each in its own colour", () => {
  assert.equal(INTRO_FEATURES.length, 4);
  assert.equal(new Set(INTRO_FEATURES.map((feature) => feature.tone)).size, 4);
});

test("the example week counts calendar days, so a clock change neither repeats nor skips a date", () => {
  const zone = process.env.TZ;
  try {
    for (const [name, year, month, day] of [["Europe/Berlin", 2026, 9, 22], ["Europe/Berlin", 2026, 2, 26], ["America/Chicago", 2026, 9, 29], ["Australia/Sydney", 2026, 3, 2]]) {
      process.env.TZ = name;
      const midnight = new Date(year, month, day).getTime() / 1000;
      const days = exampleSnapshot(midnight).days;
      const dates = days.map((entry) => entry.date);
      assert.equal(new Set(dates).size, 7, `${name} ${dates}`);
      days.forEach((entry, index) => {
        const local = new Date(entry.start * 1000);
        assert.deepEqual([local.getHours(), local.getMinutes()], [0, 0], `${name} ${entry.date}`);
        assert.equal(local.getDate(), new Date(year, month, day + index).getDate(), `${name} ${index}`);
        assert.equal(entry.end, index < 6 ? days[index + 1].start : new Date(year, month, day + 7).getTime() / 1000);
      });
      assert.ok(days.some((entry) => entry.end - entry.start !== 86400), `${name} has a clock change in this week`);
    }
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});


test("the views the page offers are the ones a remembered choice may name", () => {
  const prefs = readFileSync(new URL("../src/state/prefs.svelte.js", import.meta.url), "utf8");
  const remembered = [...prefs.match(/FORECAST_VIEW_IDS = Object\.freeze\(\[([^\]]*)\]/)[1].matchAll(/"([a-z]+)"/g)].map((match) => match[1]);

  assert.deepEqual(FORECAST_VIEWS.map((view) => view.id), remembered);
});

test("a month bar splits the modelled import from the measured one and keys the month by its first day", () => {
  const [bar] = unusedMonths({ months: [{ month: "2026-03", unused_full_kwh: 4, unused_limit_kwh: 1, export_kwh: 2, surplus_kwh: 3, import_kwh: 10, import_modelled_kwh: 6, half_hours: 100, modelled: 60 }] });

  assert.equal(bar.start, Date.UTC(2026, 2, 1) / 1000);
  assert.deepEqual(bar.values, { unused_full: 4, unused_limit: 1, export: 2, surplus: 3, import: 4, import_modelled: 6 });
  assert.equal(bar.modelled, 0.6);
  assert.deepEqual(Object.keys(bar.values), UNUSED_PARTS.map((part) => part.id));
});

test("the calculator starts from the scenario's defaults and the Energy page's price, the measured efficiency only when asked", () => {
  const defaults = { scenarios: { pack: { capacity_kwh: 1.92, efficiency: 0.92, running_loss_w: 18 } }, measured: { pack: { efficiency: 0.88, running_loss_w: 17, standby_w: 0 } }, price_per_kwh: 0.31 };

  const start = calculatorStart(defaults, "pack");
  const measured = calculatorStart(defaults, "pack", true);

  assert.equal(start.efficiency, 0.92);
  assert.equal(start.price_per_kwh, 0.31);
  assert.equal(start.feed_in_per_kwh, 0);
  assert.equal(measured.efficiency, 0.88);
  assert.equal(measured.running_loss_w, 17);
});

test("a calculation asks for finite inputs only, and for the curve only when more than the size changed", () => {
  const values = { capacity_kwh: 2, efficiency: 0.9, battery_price: Number.NaN, standby_w: "4" };

  assert.deepEqual(calculatorQuery("device", values), { scenario: "device", capacity_kwh: 2, efficiency: 0.9, standby_w: 4 });
  assert.equal(calculatorQuery("device", values, false).curve, 0);
  assert.equal(curveKey("device", values), curveKey("device", { ...values, capacity_kwh: 5 }));
  assert.notEqual(curveKey("device", values), curveKey("device", { ...values, efficiency: 0.8 }));
  assert.ok(CALCULATOR_FIELDS.every((field) => field.id in calculatorQuery("pack", Object.fromEntries(CALCULATOR_FIELDS.map((item) => [item.id, 1])))));
});

test("the capacity bars mark the size nearest the chosen one and find the knee", () => {
  const answer = { curve: [{ capacity_kwh: 0.5, net_kwh: 90 }, { capacity_kwh: 1, net_kwh: 160 }, { capacity_kwh: 1.5, net_kwh: -1 }], knee_kwh: 1 };

  const { bars, marked, knee } = capacityBars(answer, 1.3);

  assert.equal(marked, 2);
  assert.equal(knee, 1);
  assert.deepEqual(bars.map((bar) => bar.values.net), [90, 160, 0]);
  assert.equal(capacityBars({ curve: [] }, 2).marked, null);
});

test("the efficiency table has a row per device with something measured, and one for all only with several", () => {
  const line = { typical: 0.85, efficiency: 0.95, running_loss_w: 18 };
  const answer = { available: true, devices: { a: { direct: line, discharge: null, pv_charge: { efficiency: 0.96 }, battery_path: 0.8, idle_w: 3 }, b: { direct: null, discharge: null, idle_w: null } }, all: { direct: line } };

  const rows = efficiencyRows(answer);

  assert.deepEqual(rows.map((row) => row.key), ["a"]);
  assert.deepEqual(rows[0].paths.direct, { value: 0.85, max: 0.95, loss: 18 });
  assert.deepEqual(rows[0].paths.pv_charge, { value: 0.96 });
  assert.equal(rows[0].paths.discharge, null);
  assert.equal(rows[0].idle, 3);
  assert.deepEqual(efficiencyRows({ available: true, devices: { a: answer.devices.a, c: answer.devices.a }, all: answer.all }).map((row) => row.key), ["a", "c", "all"]);
  assert.deepEqual(efficiencyRows({ available: false }), []);
});

test("no two parts of a bar chart look alike, so what lies above the line reads apart from what lies below", () => {
  for (const parts of [FLOW_PARTS, UNUSED_PARTS]) {
    const looks = parts.map((part) => `${part.token}|${Boolean(part.hatch)}|${Boolean(part.light)}`);
    assert.equal(new Set(looks).size, looks.length, looks.join(" "));
  }
  assert.deepEqual(UNUSED_PARTS.filter((part) => part.token === UNUSED_PARTS.find((item) => item.id === "export").token).map((part) => [part.id, part.side]), [["export", "up"], ["import", "down"], ["import_modelled", "down"]]);
});

test("an accuracy cell says what was forecast and how far what came was from it", () => {
  const row = { pv_actual_kwh: 6, pv_dayahead_kwh: 5, pv_dayahead_error_percent: 20, pv_intraday_kwh: 6.5 };

  assert.deepEqual(accuracyCell(row, "pv", "dayahead"), { forecast: 5, deviation: 1, percent: 20 });
  assert.deepEqual(accuracyCell(row, "pv", "intraday"), { forecast: 6.5, deviation: -0.5, percent: null });
  assert.equal(accuracyCell(row, "load", "dayahead"), null);
  assert.deepEqual(accuracyCell({ pv_dayahead_kwh: 5 }, "pv", "dayahead"), { forecast: 5, deviation: null, percent: null });
});

test("the accuracy tiles are each scored forecast of PV and of consumption, a row per quantity wide and a row per forecast narrow", () => {
  assert.deepEqual(SCORED_FORECASTS, ["dayahead", "intraday", "latest"]);
  assert.deepEqual(ACCURACY_TILES.map((tile) => tile.key), ["pv_dayahead", "pv_intraday", "pv_latest", "load_dayahead", "load_intraday", "load_latest"]);
  for (const tile of ACCURACY_TILES) assert.equal(tile.key, `${tile.kind}_${tile.issued}`);
  const narrow = [...ACCURACY_TILES].sort((left, right) => left.narrow - right.narrow);
  assert.deepEqual(narrow.map((tile) => tile.key), ["pv_dayahead", "load_dayahead", "pv_intraday", "load_intraday", "pv_latest", "load_latest"]);
});

test("an accuracy figure keeps two decimals, carries its sign when asked, none where it rounds to nothing, and its unit when asked", () => {
  const format = { number: (value, digits) => (typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : "—") };

  assert.equal(accuracyKwh(format, 8.444), "8.44");
  assert.equal(accuracyKwh(format, 0.31), "0.31");
  assert.equal(accuracyKwh(format, 0.36), "0.36");
  assert.equal(accuracyKwh(format, 0.3, { signed: true }), "+0.30");
  assert.equal(accuracyKwh(format, -1.056, { signed: true }), "−1.06");
  assert.equal(accuracyKwh(format, -0.004, { signed: true }), "0.00");
  assert.equal(accuracyKwh(format, 0.59, { unit: true }), "0.59\u00a0kWh");
  assert.equal(accuracyKwh(format, -0.06, { signed: true, unit: true }), "−0.06\u00a0kWh");
  assert.equal(accuracyKwh(format, null), "—");
  assert.equal(accuracyKwh(format, null, { signed: true, unit: true }), "—");
});

test("a signed percent carries its sign, and none where it rounds to nothing", () => {
  const percent = (value) => `${Math.round(value)} %`;
  const format = { percent };

  assert.equal(signedPercent(format, 5.4), "+5 %");
  assert.equal(signedPercent(format, -3.2), "−3 %");
  assert.equal(signedPercent(format, -0.4), "0 %");
  assert.equal(signedPercent(format, 0.3), "0 %");
  assert.equal(signedPercent({ percent: (value) => new Intl.NumberFormat("en", { style: "percent" }).format(value / 100) }, -0.4), "0%");
});

test("a day's cause: on target, the weather forecast, the model, or a model still learning", () => {
  const row = (dayahead, live, learned, actual = 10) => ({
    pv_actual_kwh: actual,
    pv_dayahead_kwh: actual / (1 + dayahead / 100),
    pv_dayahead_error_percent: dayahead,
    pv_latest_kwh: live === null ? null : actual / (1 + live / 100),
    pv_latest_error_percent: live,
    pv_latest_learned: learned,
  });

  assert.equal(CAUSE_PERCENT, 20);
  assert.equal(CAUSE_KWH, 0.2);
  assert.equal(accuracyCause(row(-19, 4, 1), 0.95), "fine");
  assert.equal(accuracyCause(row(-20, 20, 1), 0.95), "fine");
  assert.equal(accuracyCause(row(-25, 3, 1), 0.95), "weather");
  assert.equal(accuracyCause(row(-25, 3, 0.5), 0.95), "weather");
  assert.equal(accuracyCause(row(2, -21, 0.95), 0.95), "model");
  assert.equal(accuracyCause(row(2, 30, 0.94), 0.95), "learning");
  assert.equal(accuracyCause(row(2, 30, null), 0.95), "model");
  assert.equal(accuracyCause(row(2, 30, 0.5), undefined), "model");
  assert.equal(accuracyCause(row(null, 4, 1), 0.95), "fine");
  assert.equal(accuracyCause(row(-30, null, 1), 0.95), null);
  assert.equal(accuracyCause({ ...row(-30, 40, 0.2), excluded: true }, 0.95), "excluded");
  assert.equal(accuracyCause(row(60, 60, 0.5, 0.3), 0.95), "fine", "0.3 kWh against 0.19 kWh is 60 % but only 0.11 kWh");
  assert.equal(accuracyCause(row(60, 3, 1, 0.3), 0.95), "fine");
  assert.equal(accuracyCause(row(-30, 3, 1, 1.0), 0.95), "weather", "1 kWh against 1.43 kWh is 0.43 kWh off");
  const edge = { pv_actual_kwh: 0.55, pv_latest_kwh: 0.35, pv_latest_error_percent: 57.1, pv_latest_learned: 1, pv_dayahead_kwh: 0.55, pv_dayahead_error_percent: 0 };
  assert.equal(accuracyCause(edge, 0.95), "fine", "0.55 against 0.35 kWh is 0.20 kWh, as the table shows it, and no miss");
});

test("the year's positions not learned under a sky are those without a learned cell under it", () => {
  const plant = {
    cells: [{ az: 100, el: 30, sky: "clear" }, { az: 110, el: 30, sky: "mixed" }],
    learning: { positions: [[100, 30], [110, 30], [120, 35]] },
  };

  assert.deepEqual(missingPositions(plant, "clear"), [{ az: 110, el: 30 }, { az: 120, el: 35 }]);
  assert.deepEqual(missingPositions(plant, "mixed"), [{ az: 100, el: 30 }, { az: 120, el: 35 }]);
  assert.deepEqual(missingPositions({ cells: [] }, "clear"), []);
});

test("a forecast's lean in words: more came, less came, or right on average", () => {
  const format = { percent: (value) => (typeof value === "number" && Number.isFinite(value) ? `${Math.round(value)} %` : "—") };

  assert.deepEqual(biasWords(format, 50), { key: "forecast.accuracy.biasMore", vars: { value: "100 %" } }, "20 kWh came against 10 forecast: 100 % more");
  assert.deepEqual(biasWords(format, -100), { key: "forecast.accuracy.biasLess", vars: { value: "50 %" } }, "10 kWh came against 20 forecast: 50 % less");
  assert.deepEqual(biasWords(format, 10), { key: "forecast.accuracy.biasMore", vars: { value: "11 %" } });
  assert.deepEqual(biasWords(format, -12.4), { key: "forecast.accuracy.biasLess", vars: { value: "11 %" } });
  assert.deepEqual(biasWords(format, 0.4), { key: "forecast.accuracy.biasNone", vars: {} });
  assert.deepEqual(biasWords(format, -0.4), { key: "forecast.accuracy.biasNone", vars: {} });
  assert.equal(biasWords(format, null), null);
  assert.equal(biasWords(format, 100), null, "a forecast of nothing has no percent");
});

test("a temperature band in words: below the lowest, from-to between, and warmer from the highest", () => {
  const temperature = { band_deg: 5, lowest: -10, highest: 40 };

  assert.deepEqual(temperatureBandLabel({ band: -10 }, temperature), { key: "forecast.temperature.below", vars: { high: -5 } });
  assert.deepEqual(temperatureBandLabel({ band: 20 }, temperature), { key: "forecast.temperature.band", vars: { low: 20, high: 25 } });
  assert.deepEqual(temperatureBandLabel({ band: 40 }, temperature), { key: "forecast.temperature.above", vars: { low: 40 } });
});

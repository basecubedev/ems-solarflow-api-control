// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { INTRO_FEATURES, accuracyRows, binPath, exampleSnapshot, hourlyFlows, levelView, niceMax, polarPoint, powerChart, skyIcon, socChart, stepsOf, sunCells, viewDay, weekBars, windowTimes } from "../src/lib/forecast.js";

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

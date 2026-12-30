// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The Forecast page as a reader moves through it, against the preview server,
// whose forecast is the real forecast code run over invented history and
// weather: the day's figures and charts, the week, the weather, the accuracy
// table and the learned map of the sky, and the Overview's tile that leads
// there. Where the preview's forecast is switched on, a test that needs it off
// shapes the answer itself.
//
// Never `waitUntil: "networkidle"`: /api/events stays open.
import { expect, test } from "@playwright/test";
import { DOCS_ZONE } from "./pin-the-day";

async function openForecast(page) {
  await page.goto("/#/forecast", { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("forecast-controls")).toBeVisible();
}

test("today shows the day's figures, the power with its range, where the energy goes and the charge", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();

  await expect(page.getByTestId("forecast-kpi-pv")).toContainText("kWh");
  for (const id of ["pv", "load", "import"]) await expect(page.getByTestId(`forecast-kpi-${id}`)).toContainText("so far");
  await expect(page.getByTestId("forecast-kpi-surplus")).toContainText("exported so far");
  await expect(page.getByTestId("forecast-kpi-full")).toContainText("likelihood");
  await expect(page.getByTestId("forecast-kpi-level")).toContainText(/Poor|Fair|Good|Excellent/);
  await expect(page.getByTestId("forecast-power").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("forecast-power")).toContainText("Time with PV surplus");
  await expect(page.getByTestId("forecast-flows").locator("svg g.hour").first()).toBeVisible();
  await expect(page.getByTestId("forecast-soc").locator("canvas").first()).toBeVisible();
  await expect(page.getByText("Weather data by")).toBeVisible();
  await expect(page.getByTestId("forecast-weather-models")).toHaveText(/Weather model: DWD ICON-D2 \(2\.2 km\) until .+, then Open-Meteo best match$/);
  await expect(page.getByTestId("forecast-privacy")).toHaveText("For the weather only the place goes to Open-Meteo, rounded to about 2 km: no name, serial number or measured value.");
});

test.describe("in the preview's own zone, where this morning comes before now", () => {
  test.use({ timezoneId: DOCS_ZONE });

  test("the charts name forecast, range, measured and this morning's forecast once each, with the time each forecast was made, told apart by their line", async ({ page }) => {
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();

    const power = page.getByTestId("forecast-power").locator(".legend .legend-item");
    await expect(power).toHaveText([/^PV forecast, newest \(\d{1,2}:\d\d\)/, /^PV range/, /^PV measured/, /^PV forecast, this morning \(\d{1,2}:\d\d\)/, /^Consumption forecast/, /^Consumption measured/]);
    await expect(power.nth(0).locator("i")).toHaveClass(/\bdash\b/);
    await expect(power.nth(1).locator("i")).toHaveClass(/\bband\b/);
    await expect(power.nth(1)).toContainText(" – ");
    await expect(power.nth(2).locator("i")).not.toHaveClass(/\b(dash|dot|band)\b/);
    await expect(power.nth(3).locator("i")).toHaveClass(/\bdot\b/);
    await expect(power.nth(4).locator("i")).toHaveClass(/\bdash\b/);
    await expect(power.nth(5).locator("i")).not.toHaveClass(/\b(dash|dot|band)\b/);
    const minutes = async (item) => {
      const [hours, mins] = ((await item.textContent()) || "").match(/(?:newest|this morning) \((\d{1,2}):(\d\d)\)/).slice(1).map(Number);
      return hours * 60 + mins;
    };
    expect(await minutes(power.nth(3))).toBeLessThan(await minutes(power.nth(0)));

    const charge = page.getByTestId("forecast-soc").locator(".legend .legend-item");
    await expect(charge).toHaveText([/^Charge forecast/, /^Charge range/, /^Charge measured/]);
    await expect(charge.nth(0).locator("i")).toHaveClass(/\bdash\b/);
    await expect(charge.nth(1).locator("i")).toHaveClass(/\bband\b/);
    await expect(charge.nth(1).locator("b")).toHaveText(/^\d+% – \d+%$/);
    const [low, high] = ((await charge.nth(1).locator("b").textContent()) || "").match(/\d+/g).map(Number);
    expect(low).toBeLessThan(high);
  });
});

test("an hour of the bars names where its energy goes, by pointer and by keyboard", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();
  const hour = page.getByTestId("forecast-flows").locator("svg g.hour").nth(2);

  await hour.hover();
  await expect(page.getByTestId("forecast-flows").getByRole("status")).toContainText("kWh");

  await hour.focus();
  await expect(page.getByTestId("forecast-flows").getByRole("status")).toBeVisible();
});

test("one device narrows the power chart to that device", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Tomorrow" }).click();
  await page.getByTestId("forecast-device").selectOption({ index: 1 });

  await expect(page.getByTestId("forecast-flows")).toHaveCount(0);
  await expect(page.getByTestId("forecast-soc")).toBeVisible();
});

test("the week lists seven days, less certain after tomorrow, and a click on tomorrow opens it", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Week" }).click();

  const days = page.getByTestId("forecast-week-day");
  await expect(days).toHaveCount(7);
  await expect(page.getByTestId("forecast-week")).toContainText("less certain");
  await days.nth(1).getByRole("button").click();

  await expect(page.getByTestId("forecast-controls").getByRole("button", { name: "Tomorrow" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("forecast-kpi-pv")).toBeVisible();
});

test("the weather view draws irradiance, temperature and cloud cover for the chosen range", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Weather" }).click();
  const answer = page.waitForResponse((response) => response.url().includes("/api/forecast/series") && response.url().includes("range=7d"));
  await page.getByRole("group", { name: "Time range" }).getByRole("button", { name: "7 days" }).click();
  await answer;

  await expect(page.getByTestId("forecast-irradiance").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("forecast-temperature").locator("canvas").first()).toBeVisible();
  await expect(page.getByTestId("forecast-cloud")).toContainText("Rain, next 24 h");
});

test("the three weather charts zoom together, and Reset zoom in one returns all three", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Weather" }).click();
  const cards = ["forecast-irradiance", "forecast-temperature", "forecast-cloud"].map((id) => page.getByTestId(id));
  for (const card of cards) await expect(card.locator(".chart .u-over")).toBeVisible();

  await cards[0].getByTestId("chart-zoom-in").click();
  for (const card of cards) await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
  const windows = await Promise.all(cards.map((card) => card.locator(".legend-time").textContent()));
  expect(new Set(windows).size).toBe(1);

  await cards[2].getByTestId("chart-zoom-reset").click();
  for (const card of cards) await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);

  await cards[1].getByTestId("chart-zoom-in").click();
  for (const card of cards) await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Weather" }).click();
  for (const card of cards) await expect(card.locator(".chart .u-over")).toBeVisible();
  for (const card of cards) await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);

  await cards[0].getByTestId("chart-zoom-in").click();
  await expect(cards[2].getByTestId("chart-zoom-reset")).toBeVisible();
  await page.getByRole("group", { name: "Time range" }).getByRole("button", { name: "7 days" }).click();
  for (const card of cards) await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);
});

test.describe("in the preview's time zone", () => {
  test.use({ timezoneId: "Europe/Berlin" });

  test("while nothing points at it, the power chart reads now rather than the evening its forecast runs to", async ({ page }) => {
    await page.clock.setFixedTime(new Date("2026-05-18T07:40:00Z"));
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();
    const card = page.getByTestId("forecast-power");
    const time = card.locator(".legend-time");
    await expect(card.locator("canvas").first()).toBeVisible();
    const now = /^09:(2[5-9]|3\d|40)$/;
    await expect(time).toHaveText(now);

    await card.locator(".u-over").scrollIntoViewIfNeeded();
    const plot = (await card.locator(".u-over").boundingBox())!;
    await page.mouse.move(plot.x + plot.width * 0.85, plot.y + plot.height / 2, { steps: 4 });
    await expect(time).not.toHaveText(now);
    await page.mouse.move(plot.x + plot.width / 2, plot.y - 60);
    await expect(time).toHaveText(now);
  });

  test("the power chart's resting figures follow the clock", async ({ page }) => {
    await page.clock.install({ time: new Date("2026-05-18T07:40:00Z") });
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();
    const time = page.getByTestId("forecast-power").locator(".legend-time");
    await expect(time).toHaveText("09:30");

    await page.clock.runFor(25 * 60 * 1000);

    await expect(time).toHaveText("10:00");
  });
});

test("the status the page asks for every minute keeps a weather chart's zoom: the series are read again for what the reader changes and for a new forecast run", async ({ page }) => {
  await page.clock.install();
  let refreshed = false;
  let newRun = false;
  await page.route("**/api/forecast", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (refreshed) body.status = { ...body.status, publish: { error: "unreachable", broker: "Home" } };
    if (newRun) body.status.snapshot = { ...body.status.snapshot, issued_at: body.status.snapshot.issued_at + 900 };
    await route.fulfill({ response, json: body });
  });
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Weather" }).click();
  const card = page.getByTestId("forecast-irradiance");
  await expect(card.locator(".chart .u-over")).toBeVisible();
  await card.getByTestId("chart-zoom-in").click();
  await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
  const reads: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/forecast/series") reads.push(request.url());
  });
  refreshed = true;
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId("forecast-publish-problem")).toBeVisible();
  await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
  await Promise.all([
    page.waitForRequest((request) => new URL(request.url()).pathname === "/api/forecast/series"),
    page.getByRole("group", { name: "Time range" }).getByRole("button", { name: "7 days" }).click(),
  ]);
  expect(reads).toHaveLength(1);

  newRun = true;
  await Promise.all([
    page.waitForRequest((request) => new URL(request.url()).pathname === "/api/forecast/series"),
    page.clock.fastForward(61_000),
  ]);
  expect(reads).toHaveLength(2);
});

test("the accuracy view lists the scored days and marks a left-out day", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();

  const tiles = page.getByTestId("forecast-accuracy-kpis").locator("[data-tile]");
  await expect(tiles).toHaveCount(6);
  await expect(tiles.locator(".kpi-label")).toHaveText(["PV, evening before", "PV, morning", "PV, 15 minutes before", "Consumption, evening before", "Consumption, morning", "Consumption, 15 minutes before"]);
  const tomorrow = tiles.first();
  await expect(tomorrow).toContainText("made the evening before for the next day");
  const top = async (key: string) => (await page.getByTestId("forecast-accuracy-kpis").locator(`[data-tile="${key}"]`).boundingBox())!.y;
  expect(await top("pv_dayahead")).toBe(await top("pv_latest"));
  expect(await top("load_dayahead")).toBe(await top("load_latest"));
  expect(await top("pv_latest")).toBeLessThan(await top("load_dayahead"));
  const live = page.getByTestId("forecast-accuracy-kpis").locator('[data-tile="pv_latest"]');
  await expect(live).toContainText("each quarter hour as the forecast last saw it before");
  await expect(live.locator(".kpi-value")).toHaveText(/^± \d+(\.\d+)?\s?%$/);
  await expect(live.getByTestId("accuracy-energy")).toHaveText(/^in 29 days [\d.]+\s?kWh of [\d.]+\s?kWh off$/);
  await expect(tomorrow.locator(".kpi-value")).toHaveText(/^± \d+(\.\d+)?\s?%$/);
  await expect(tomorrow.getByTestId("accuracy-energy")).toHaveText(/^in 29 days [\d.]+\s?kWh of [\d.]+\s?kWh off$/);
  await expect(tomorrow.getByTestId("accuracy-hourly")).toHaveText(/^hour by hour ± \d+\s?% · (\d+\s?% (more|less) came than forecast|right on average)$/);
  await expect(page.getByTestId("forecast-accuracy-note")).toContainText("Sunny days count more than dull ones");

  const table = page.getByTestId("forecast-accuracy");
  await expect(table.locator("thead th")).toHaveText(["Day", "Measured", "Evening before", "Morning", "15 min before"], { useInnerText: true });
  const newest = table.locator("tbody tr").first();
  await expect(newest.locator("td").nth(1)).toHaveText(/^\d+\.\d{2}\s?kWh$/, { useInnerText: true });
  await expect(newest.locator('[data-issued="latest"]')).toHaveText(/^\d+\.\d{2}\s?kWh\s+[+−]?\d+\.\d{2}\s?kWh · [+−]?\d+\s?%$/, { useInnerText: true });
  await expect(table.locator("tbody tr")).toHaveCount(30);
  await expect(newest.locator('[data-issued="dayahead"] .cell-note')).toHaveText(/^[+−]?\d+\.\d{2}\s?kWh · [+−]?\d+\s?%$/, { useInnerText: true });
  await expect(newest.locator("td.date .sky")).toHaveAttribute("title", /^(Clear|Mixed|Overcast)$/);
  await expect(newest.locator("td.date .sr-only")).toHaveText(/^, (Clear|Mixed|Overcast)$/);
  await expect(table).toContainText("not counted");
  await expect(table.locator("tr.excluded .cell-note")).toHaveText(["not counted"]);

  for (const issued of ["dayahead", "intraday", "latest"]) {
    await expect(page.getByTestId("forecast-accuracy-kpis").locator(`[data-tile="pv_${issued}"]`).getByTestId("accuracy-learning")).toHaveText(/^days the model knew: ± \d+(\.\d+)?\s?% · others: ± \d+(\.\d+)?\s?%$/);
    await expect(page.getByTestId("forecast-accuracy-kpis").locator(`[data-tile="load_${issued}"]`).getByTestId("accuracy-learning")).toHaveCount(0);
  }
});

test("each view opens a closed guide that explains it in plain words", async ({ page }) => {
  await openForecast(page);
  for (const [view, first] of [["Today", "The tiles cover the whole day"], ["Accuracy", "Every morning the forecast compares"], ["Plant", "The sky map shows the sky from above"]]) {
    await page.getByTestId("forecast-controls").getByRole("button", { name: view }).click();
    const guide = page.getByTestId("forecast-guide");
    await expect(guide).not.toHaveAttribute("open", "");
    await expect(guide.locator("summary")).toHaveText("How to read this view");
    await expect(guide.locator("li").first()).toBeHidden();
    await guide.locator("summary").click();
    await expect(guide.locator("li").first()).toContainText(first);
  }
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Today" }).click();
  await expect(page.getByTestId("forecast-guide")).toHaveAttribute("open", "");
});

test("with the dashboard remembering, a guide the reader opened is open on the next visit; without, it starts closed", async ({ page }) => {
  let remember = true;
  await page.route("**/api/ui-config", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), remember_open_sections: remember } });
  });
  const visit = async () => {
    await page.goto("about:blank");
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
    return page.getByTestId("forecast-guide");
  };
  let guide = await visit();
  await expect(guide).not.toHaveAttribute("open", "");
  await guide.locator("summary").click();
  await expect(guide).toHaveAttribute("open", "");
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("ems-modern.openSections") ?? "null"))).toEqual({ "@forecast": { "guide-accuracy": true } });

  guide = await visit();
  await expect(guide).toHaveAttribute("open", "");
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();
  await expect(page.getByTestId("forecast-guide")).not.toHaveAttribute("open", "");

  remember = false;
  guide = await visit();
  await expect(guide).not.toHaveAttribute("open", "");
});

test("the learning card says how much each band of air temperature leaves of an ordinary day", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();
  const card = page.getByTestId("forecast-learned");
  await expect(card.getByTestId("temperature-total")).toHaveText(/^\d+ of \d+ temperature bands learned$/);
  const bands = card.getByTestId("temperature-bands").locator("li");
  await expect(bands.first()).toContainText(/^\d+ to \d+ °C/);
  const hot = bands.last();
  await expect(hot).toHaveText(/^30 to 35 °C\s*\d+\s?%\s*\d+ half-hours$/);
  const factor = async (band: string) => Number((await card.getByTestId("temperature-bands").locator(`li[data-band="${band}"] span`).nth(1).innerText()).replace(/[^\d]/g, ""));
  expect(await factor("30")).toBeLessThan(await factor("15"));
  expect(await factor("15")).toBe(100);
});

test("model or weather: each day's learned share, the live forecast's deviation and its cause", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
  const card = page.getByTestId("forecast-cause");
  await expect(card.locator("thead th")).toHaveText(["Day", "Learned", "15 min before", "Cause"], { useInnerText: true });
  await expect(card.locator("tbody tr")).toHaveCount(30);

  const rows = await card.locator("tbody tr").evaluateAll((trs) =>
    trs.map((tr) => {
      const cells = [...tr.querySelectorAll("td")].map((td) => (td as HTMLElement).innerText.trim());
      return { learned: cells[1], live: cells[2], cause: (tr.querySelector("td[data-cause]") as HTMLElement).dataset.cause, text: cells[3] };
    }),
  );
  expect(new Set(rows.map((row) => row.cause))).toEqual(new Set(["fine", "weather", "model", "learning", "excluded"]));
  const share = (text: string) => Number(text.replace(/[^\d]/g, ""));
  const off = (text: string) => Math.abs(Number(text.replace("−", "-").replace(/[^\d-]/g, "")));
  for (const row of rows) {
    if (row.cause === "learning") expect(row.learned !== "—" && share(row.learned) < 95 && off(row.live) > 20).toBe(true);
    if (row.cause === "model") expect((row.learned === "—" || share(row.learned) >= 95) && off(row.live) > 20).toBe(true);
    if (row.cause === "excluded") expect(row.text).toBe("not counted");
  }
  expect(rows.find((row) => row.cause === "learning")!.text).toBe("still learning");
  await expect(card.getByTestId("forecast-cause-note")).toContainText(/more than 20\s?% and more than 0\.20\s?kWh at once/);
  await expect(card.getByTestId("forecast-cause-note")).toContainText(/less than 95\s?%/);
});

async function dropNewestPercent(page) {
  await page.route(/\/api\/forecast\/series\?.*view=accuracy/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.days[body.days.length - 1].pv_latest_error_percent = null;
    await route.fulfill({ response, json: body });
  });
}

test("a forecast without a percent shows only its deviation in kWh beneath it", async ({ page }) => {
  await dropNewestPercent(page);
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
  const newest = page.getByTestId("forecast-accuracy").locator("tbody tr").first();
  await expect(newest.locator('[data-issued="latest"] .cell-note')).toHaveText(/^[+−]?\d+\.\d{2}\s?kWh$/, { useInnerText: true });
  await expect(newest.locator('[data-issued="dayahead"] .cell-note')).toHaveText(/^[+−]?\d+\.\d{2}\s?kWh · [+−]?\d+\s?%$/, { useInnerText: true });
});

test("the plant view maps the learned sky and flags an input below its curve", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();

  const cells = page.getByTestId("forecast-plant").locator("path.cell");
  await expect(cells.first()).toBeVisible();
  await cells.first().focus();
  await expect(page.getByTestId("forecast-plant").getByRole("status")).toContainText("W per W/m²");
  await expect(page.getByTestId("forecast-strings")).toContainText("Delivers less than usual");
});

test("the plant view says how much of the sun's year the model has learned, by sky and by month, and when the rest likely follows", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();

  const card = page.getByTestId("forecast-learned");
  await expect(card.getByTestId("learning-total")).toHaveText(/^\d+ of \d+ fields learned$/);
  const [learned, total] = (await card.getByTestId("learning-total").innerText()).match(/\d+/g)!.map(Number);
  expect(learned).toBeGreaterThan(0);
  expect(learned).toBeLessThan(total);
  const skies = card.getByTestId("learning-skies").locator("li");
  await expect(skies).toHaveCount(3);
  await expect(skies.first()).toContainText("Clear");
  const perSky = await skies.evaluateAll((rows) => rows.map((row) => (row.textContent || "").match(/(\d+) \/ (\d+)/)!.slice(1).map(Number)));
  expect(perSky.reduce((sum, [part]) => sum + part, 0)).toBe(learned);
  expect(perSky.every(([, whole]) => whole * 3 === total)).toBe(true);
  await expect(card.getByTestId("learning-months").locator("li")).toHaveCount(12);
  await expect(card.getByTestId("learning-months").locator("li").first()).toHaveText(/^Jan\s*\d+\s?%$/);
  await expect(card.getByTestId("learning-finish")).toHaveText(/^All likely learned by \w+ \d{4}$/);

  const map = page.getByTestId("forecast-plant");
  await expect(map.getByTestId("sunmap-missing")).toHaveText("Not learned yet");
  const missing = await map.locator("path.missing").count();
  expect(missing).toBe(total / 3 - perSky[0][0]);
});

test("the view chosen last opens again", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();
  await page.reload({ waitUntil: "domcontentloaded" });

  await expect(page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" })).toHaveAttribute("aria-pressed", "true");
});

test("a publishing that does not run says why, beside the forecast and while it learns", async ({ page }) => {
  let publish = { broker: "garage", connected: false, last_publish_at: null, error: "forecast_publish_broker_unknown" };
  let learning = false;
  await page.route("**/api/forecast", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const status = learning ? { state: "learning", problems: {}, publish } : { ...body.status, publish };
    await route.fulfill({ response, json: { ...body, status } });
  });
  await openForecast(page);
  await expect(page.getByTestId("forecast-controls").getByTestId("forecast-publish-problem")).toHaveText(
    "MQTT publishing to “garage” does not run: the EMS knows no such broker. Check the broker in the forecast's settings.",
  );

  publish = { ...publish, broker: "ems-mqtt", error: "refused_5" };
  learning = true;
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("forecast-learning").getByTestId("forecast-publish-problem")).toHaveText(
    "MQTT publishing to “ems-mqtt” does not run: the broker refused the connection. Check the broker in the forecast's settings.",
  );

  publish = { broker: null, connected: false, last_publish_at: null, error: "forecast_publish_broker_missing" };
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("forecast-publish-problem")).toHaveText(
    "MQTT publishing does not run: no broker is chosen. Check the broker in the forecast's settings.",
  );
});

test("a forecast that is switched off says so first, then what it does, that it goes online and an example, and the Overview shows no tile", async ({ page }) => {
  await page.route("**/api/forecast", (route) => route.fulfill({ json: { enabled: false, placed: false, status: null } }));
  await page.goto("/#/forecast", { waitUntil: "domcontentloaded" });

  const gate = page.getByTestId("forecast-off");
  await expect(gate.getByRole("heading", { name: "The forecast is switched off" })).toBeVisible();
  await expect(page.locator("section.card").first()).toHaveAttribute("data-testid", "forecast-off");
  await expect(page.getByTestId("forecast-gate-path")).toContainText(/Admin\s*Settings\s*Features\s*Forecast/);
  await expect(page.getByTestId("forecast-gate-open")).toHaveCount(0);

  const intro = page.getByTestId("forecast-intro");
  await expect(intro.getByRole("heading", { name: "Know in the morning what the day will bring" })).toBeVisible();
  for (const [id, title] of [["pv", "PV ahead"], ["full", "Full battery"], ["window", "The right moment"], ["learns", "Learns your roof"]]) {
    await expect(page.getByTestId(`forecast-intro-${id}`)).toContainText(title);
  }
  await expect(page.getByTestId("forecast-intro-online")).toContainText("Open-Meteo");
  await expect(page.getByTestId("forecast-intro-online")).toContainText("about 2 km");
  await expect(page.getByTestId("forecast-intro-influx")).toContainText("InfluxDB");
  await expect(page.getByTestId("forecast-intro-display")).toContainText("never changes how the EMS controls");
  const help = page.getByTestId("forecast-intro-help");
  await expect(help).toHaveAttribute("href", /\/user\/dashboard\/forecast\.html$/);
  await expect(help).toHaveAttribute("target", "_blank");

  const preview = page.getByTestId("forecast-preview");
  await expect(preview).toHaveAttribute("aria-hidden", "true");
  await expect(preview).toHaveAttribute("inert", "");
  await expect(preview.locator("canvas").first()).toBeVisible();
  await expect(preview).toContainText("Example");
  await expect(preview.locator(".preview-body")).toHaveCSS("filter", /blur/);
  await expect(page.getByTestId("forecast-controls")).toHaveCount(0);

  await page.goto("/#/overview", { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("ems-state")).toBeVisible();
  await expect(page.getByTestId("forecast-tile")).toHaveCount(0);
});

test("a forecast switched on without its place says that first, above the same introduction", async ({ page }) => {
  await page.route("**/api/forecast", (route) => route.fulfill({ json: { enabled: true, placed: false, status: { state: "location_missing" } } }));
  await page.goto("/#/forecast", { waitUntil: "domcontentloaded" });

  await expect(page.getByTestId("forecast-unplaced").getByRole("heading", { name: "The forecast has no place yet" })).toBeVisible();
  await expect(page.getByTestId("forecast-unplaced")).toContainText("switched on, but forecasts nothing");
  await expect(page.locator("section.card").first()).toHaveAttribute("data-testid", "forecast-unplaced");
  await expect(page.getByTestId("forecast-off")).toHaveCount(0);
  await expect(page.getByTestId("forecast-intro")).toBeVisible();
  await expect(page.getByTestId("forecast-controls")).toHaveCount(0);
});

test.describe("in a week with a clock change", () => {
  test.use({ timezoneId: "Europe/Berlin" });

  test("the switched-off page still draws its example week", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date("2026-10-22T10:00:00+02:00"));
    await page.route("**/api/forecast", (route) => route.fulfill({ json: { enabled: false, placed: false, status: null } }));
    await page.goto("/#/forecast", { waitUntil: "domcontentloaded" });

    await expect(page.getByTestId("forecast-off")).toBeVisible();
    await expect(page.getByTestId("forecast-preview").locator("canvas").first()).toBeVisible();
    expect(errors).toEqual([]);
  });
});

test("the Overview's tile shows today and tomorrow and leads to the Forecast page", async ({ page }) => {
  await page.goto("/#/overview", { waitUntil: "domcontentloaded" });
  const tile = page.getByTestId("forecast-tile");

  await expect(tile).toContainText("Today");
  await expect(tile).toContainText("Tomorrow");
  await tile.getByRole("link", { name: /Forecast/ }).click();

  await expect(page).toHaveURL(/#\/forecast/);
  await expect(page.getByTestId("forecast-controls")).toBeVisible();
});

test("the unused view shows the year's unused sun by month and a calculator that answers a size, a price and a second device", async ({ page }) => {
  await openForecast(page);
  await page.getByTestId("forecast-controls").getByRole("button", { name: "Unused solar" }).click();

  await expect(page.getByTestId("unused-kpi-offered")).toContainText("kWh");
  await expect(page.getByTestId("unused-months").locator("svg g.hour")).toHaveCount(13);
  await expect(page.getByTestId("unused-months").locator(".legend")).toContainText("Unused, modelled");
  const legend = page.getByTestId("unused-months").locator(".legend li");
  await expect(legend.filter({ hasText: "Sent to the grid" })).toHaveAttribute("data-side", "up");
  await expect(legend.filter({ hasText: "Sent to the grid" }).locator(".swatch")).toHaveClass(/\blight\b/);
  await expect(legend.filter({ hasText: /^Bought from the grid$/ })).toHaveAttribute("data-side", "down");
  await expect(legend.filter({ hasText: /^Bought from the grid$/ }).locator(".swatch")).not.toHaveClass(/\blight\b/);
  await expect(legend.filter({ hasText: "Sent to the grid" }).locator("svg use")).toHaveAttribute("href", "#i-arrow-up");
  await expect(page.getByTestId("unused-kpi-export").locator("svg use")).toHaveAttribute("href", "#i-arrow-up-from-line");
  await expect(page.getByTestId("unused-kpi-import").locator("svg use")).toHaveAttribute("href", "#i-arrow-down-to-line");
  await expect(page.getByTestId("unused-months").locator("rect.part.hatched").first()).toHaveAttribute("style", /fill: url\("?#flow-hatch-[^)"]*-(surplus|import_modelled)"?\)/);
  await expect(page.getByTestId("unused-months").locator("pattern").first()).toHaveAttribute("style", /--c: var\(--(pv|grid)\)/);
  await expect(page.getByTestId("unused-coverage")).toContainText(/\d+ days measured, \d+ days modelled/);

  const calculator = page.getByTestId("battery-calculator");
  const net = calculator.getByTestId("calc-result-net");
  await expect(net).toContainText("kWh");
  await expect(calculator.getByTestId("calc-measured")).toContainText("Measured on your devices");
  await expect(calculator.getByTestId("calc-curve").locator("svg g.hour")).toHaveCount(12);
  await expect(calculator.getByTestId("calc-curve").locator(".legend svg")).toHaveCount(0);
  await expect(calculator.getByTestId("calc-knee")).toContainText("kWh");
  await expect(calculator.getByTestId("calc-months").locator("li")).toHaveCount(13);
  await expect(calculator.getByTestId("calc-result-payback")).toContainText("enter the battery's price");

  const before = await net.textContent();
  await calculator.getByTestId("calc-capacity_kwh").fill("0.5");
  await calculator.getByTestId("calc-capacity_kwh").press("Tab");
  await expect(net).not.toHaveText(before || "");

  await calculator.getByTestId("calc-battery_price").fill("900");
  await calculator.getByTestId("calc-battery_price").press("Tab");
  await expect(calculator.getByTestId("calc-result-payback")).toContainText("years");
  await expect(calculator.getByTestId("calc-verdict")).toContainText("over the battery's life");

  await calculator.getByRole("button", { name: "Second device (AC)" }).click();
  await expect(net).toContainText(/after [\d.,]+\s?(k?Wh) standby/);

  await calculator.getByTestId("calc-efficiency").fill("");
  await calculator.getByTestId("calc-efficiency").press("Tab");
  await expect(calculator.getByTestId("calc-efficiency")).toHaveValue("90");
  await calculator.getByTestId("calc-capacity_kwh").fill("80");
  await calculator.getByTestId("calc-capacity_kwh").press("Tab");
  await expect(calculator.getByTestId("calc-capacity_kwh")).toHaveValue("50");
  await calculator.getByTestId("calc-capacity_kwh").fill("0.5");
  await calculator.getByTestId("calc-capacity_kwh").press("Tab");

  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("battery-calculator").getByTestId("calc-capacity_kwh")).toHaveValue("0.5");
  await expect(page.getByTestId("battery-calculator").getByRole("button", { name: "Second device (AC)" })).toHaveAttribute("aria-pressed", "true");
});

test("the Energy page lists each device's measured efficiencies and switches the range", async ({ page }) => {
  await page.goto("/#/energy", { waitUntil: "domcontentloaded" });
  const card = page.getByTestId("energy-efficiency");

  await expect(card.getByTestId("efficiency-row-Roof East")).toContainText("%");
  await expect(card.getByTestId("efficiency-row-all")).toContainText("All devices");
  await expect(card.locator("thead")).toContainText("PV → house");
  await expect(card.locator("thead")).not.toContainText("Grid via battery");
  const answer = page.waitForResponse((response) => response.url().includes("view=efficiency") && response.url().includes("range=90d"));
  await card.getByRole("button", { name: "90 days" }).click();
  await answer;
  await expect(card.getByTestId("efficiency-row-all")).toContainText("W while running");
});


test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the unused view and its calculator fit the width", async ({ page }) => {
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Unused solar" }).click();
    await expect(page.getByTestId("calc-months").locator("li").first()).toBeVisible();

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    const months = await page.getByTestId("calc-months").evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(months).toBeLessThanOrEqual(0);
  });

  test("the accuracy table fits the width, its sky named for a screen reader only", async ({ page }) => {
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
    const table = page.getByTestId("forecast-accuracy");
    await expect(table.locator("tbody tr")).toHaveCount(30);

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    const scroll = await table.locator(".table-wrap").evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(scroll).toBeLessThanOrEqual(0);
    const first = table.locator("tbody tr").first();
    await expect(first.locator("td.date .sky")).toHaveText("");
    expect((await first.locator("td.date .sky").boundingBox())!.y).toBeGreaterThan((await first.locator("td.date .day > span").first().boundingBox())!.y);
    await expect(first.locator("td.date .sr-only")).toHaveText(/^, \w+$/);
    await expect(first.locator("td")).toHaveCount(5);
    await expect(table.locator("thead th .unit")).toHaveText(["kWh", "kWh", "kWh", "kWh"]);
    await expect(first.locator('[data-issued="latest"]')).toHaveText(/^\d+\.\d{2}\s+[+−]?\d+\s?%$/, { useInnerText: true });
    await expect(first.locator("td").nth(1)).toHaveText(/^\d+\.\d{2}$/, { useInnerText: true });
  });

  test("a forecast without a percent shows its deviation in kWh beneath it", async ({ page }) => {
    await dropNewestPercent(page);
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
    const newest = page.getByTestId("forecast-accuracy").locator("tbody tr").first();
    await expect(newest.locator('[data-issued="latest"] .cell-note')).toHaveText(/^[+−]?\d+\.\d{2}$/, { useInnerText: true });
    await expect(newest.locator('[data-issued="dayahead"] .cell-note')).toHaveText(/^[+−]?\d+\s?%$/, { useInnerText: true });
  });

  const LANGUAGES = [["en", "Accuracy", [360]], ["de", "Trefferquote", [360, 320]], ["nl", "Nauwkeurigheid", [360, 320]], ["fr", "Précision", [360, 320]]] as const;
  for (const [lang, view, widths] of LANGUAGES) for (const width of widths) {
    test(`at ${width} px the accuracy table fits in ${lang}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 780 });
      await page.addInitScript((stored) => localStorage.setItem("ems-modern.lang", stored), lang);
      await openForecast(page);
      await page.getByTestId("forecast-controls").getByRole("button", { name: view }).click();
      const table = page.getByTestId("forecast-accuracy");
      await expect(table.locator("tbody tr")).toHaveCount(30);
      await expect(table.locator("tr.excluded")).toHaveCount(1);

      for (const card of [table, page.getByTestId("forecast-cause")]) {
        const scroll = await card.locator(".table-wrap").evaluate((element) => element.scrollWidth - element.clientWidth);
        expect(scroll).toBeLessThanOrEqual(0);
        const clipped = await card.locator("th, td").evaluateAll((cells) => cells.filter((cell) => cell.scrollWidth > cell.clientWidth + 1).length);
        expect(clipped).toBe(0);
      }
    });
  }

  for (const width of [360, 320]) test(`at ${width} px the learning card fits the width and stacks the months beneath the year`, async ({ page }) => {
    await page.setViewportSize({ width, height: 780 });
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Plant" }).click();
    const card = page.getByTestId("forecast-learned");
    await expect(card.getByTestId("learning-months").locator("li")).toHaveCount(12);

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    const clipped = await card.locator("li > span").evaluateAll((spans) => spans.filter((span) => span.scrollWidth > span.clientWidth + 1).length);
    expect(clipped).toBe(0);
    const outside = await card.evaluate((element) => {
      const edge = element.getBoundingClientRect().right;
      return [...element.querySelectorAll("li, li > span")].filter((item) => item.getBoundingClientRect().right > edge + 1).length;
    });
    expect(outside).toBe(0);
    const year = await card.getByTestId("learning-total").boundingBox();
    const months = await card.getByTestId("learning-months").boundingBox();
    expect(months!.y).toBeGreaterThan(year!.y + year!.height);
  });

  test("the accuracy tiles pair PV with consumption, a row for each forecast", async ({ page }) => {
    await openForecast(page);
    await page.getByTestId("forecast-controls").getByRole("button", { name: "Accuracy" }).click();
    const kpis = page.getByTestId("forecast-accuracy-kpis");
    await expect(kpis.locator("[data-tile]")).toHaveCount(6);
    const top = async (key: string) => (await kpis.locator(`[data-tile="${key}"]`).boundingBox())!.y;
    const left = async (key: string) => (await kpis.locator(`[data-tile="${key}"]`).boundingBox())!.x;
    const rows = [];
    for (const issued of ["dayahead", "intraday", "latest"]) {
      expect(await top(`pv_${issued}`)).toBe(await top(`load_${issued}`));
      expect(await left(`pv_${issued}`)).toBeLessThan(await left(`load_${issued}`));
      rows.push(await top(`pv_${issued}`));
    }
    expect(rows[0]).toBeLessThan(rows[1]);
    expect(rows[1]).toBeLessThan(rows[2]);
  });
});

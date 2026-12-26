// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The Modern dashboard at the root, against the preview server.
// Never `waitUntil: "networkidle"`: /api/events stays open.
import { expect, test } from "@playwright/test";
import { DOCS_SHOT_TIME, pinTheDay } from "./pin-the-day";

const SIGNED_IN = {
  auth_configured: true,
  authenticated: true,
  csrf_token: "preview-csrf-token",
  write_mode_available: true,
  write_mode_active: true,
};

async function clearScheduleRules(request) {
  const overview = await (await request.get("/api/schedule")).json();
  for (const rule of overview.rules || []) {
    const revision = rule.revision ? `?revision=${encodeURIComponent(rule.revision)}` : "";
    await request.delete(`/api/schedule/rules/${encodeURIComponent(rule.id)}${revision}`, {
      headers: { "X-CSRF-Token": SIGNED_IN.csrf_token },
    });
  }
}

async function settled(locator) {
  await locator.evaluate((node) => Promise.all(node.getAnimations().map((animation) => animation.finished)));
}

async function openModern(page, hash = "#/overview") {
  await page.goto(`/${hash}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("ems-state")).toBeVisible();
}

test.describe("Modern dashboard @smoke", () => {
  test("a browser too old for the dashboard is told so, and the removed old addresses answer nothing", async ({ page, request }) => {
    expect((await request.get("/classic/")).status()).toBe(404);
    expect((await request.get("/modern/")).status()).toBe(404);
    await page.addInitScript(() => {
      delete HTMLElement.prototype.popover;
    });
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await expect(page).toHaveURL(/\/unsupported\.html$/);
    await expect(page.getByTestId("browser-too-old")).toContainText("Firefox 125");
  });

  test("a session is kept alive by the reader's activity, at most once a minute, only signed in, with its CSRF token", async ({ page }) => {
    await page.clock.install();
    let signedIn = true;
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: signedIn ? SIGNED_IN : { ...SIGNED_IN, authenticated: false, csrf_token: null } }));
    const refreshes: (string | undefined)[] = [];
    await page.route("**/api/auth/refresh", (route) => {
      refreshes.push(route.request().headers()["x-csrf-token"]);
      return route.fulfill({ json: SIGNED_IN });
    });
    await openModern(page);
    await page.locator("main").click({ position: { x: 5, y: 5 } });
    await page.locator("main").click({ position: { x: 6, y: 6 } });
    await expect.poll(() => refreshes.length).toBe(1);
    expect(refreshes[0]).toBe(SIGNED_IN.csrf_token);
    await page.clock.fastForward(61_000);
    await page.locator("main").click({ position: { x: 7, y: 7 } });
    await expect.poll(() => refreshes.length).toBe(2);

    signedIn = false;
    await page.clock.fastForward(61_000);
    await expect(page.getByTestId("sign-in")).toBeVisible();
    await page.clock.fastForward(61_000);
    await page.locator("main").click({ position: { x: 8, y: 8 } });
    expect(refreshes).toHaveLength(2);
  });

  test("the menu leads to the Admin console's documentation", async ({ page }) => {
    await openModern(page);
    await expect(page.getByTestId("install-console")).toHaveAttribute("href", /\/user\/admin-console\.html$/);
  });

  test("the overview shows the status, the energy flow and the live values", async ({ page }) => {
    await openModern(page);
    await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", "ok");
    const flow = page.getByTestId("energy-flow");
    await expect(flow).toHaveAttribute("data-mode", "system");
    await expect(flow).toContainText("1.85 kW");
    await expect(page.getByTestId("active-rules")).toContainText("PV priority");
  });

  test("the flow switches to one row per device and keeps that choice", async ({ page }) => {
    await openModern(page);
    await page.getByRole("button", { name: "Per device" }).click();
    const flow = page.getByTestId("energy-flow");
    await expect(flow).toHaveAttribute("data-mode", "devices");
    await expect(flow).toContainText("WR1");
    await expect(flow).toContainText("WR2");
    await expect(flow.locator('[data-node="bat0"] .soc-value')).toHaveText("62%");
    await expect(flow.locator('[data-node="bat1"] .soc-value')).toHaveText("57%");
    await expect(flow).toHaveAttribute("aria-label", /; WR1 state of charge 62%; WR2 state of charge 57%$/);
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("energy-flow")).toHaveAttribute("data-mode", "devices");
  });

  test("language, numbers and colour scheme change together and survive a reload", async ({ page }) => {
    await openModern(page);
    await page.getByTestId("appearance-button").click();
    const appearance = page.getByTestId("appearance");
    await appearance.getByRole("button", { name: "DE" }).click();
    await appearance.getByRole("button", { name: "Midnight" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "de");
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Übersicht");
    await expect(page.getByTestId("energy-flow")).toContainText("1,85 kW");
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Übersicht");
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");
  });

  test("devices, energy and analytics render from the same API", async ({ page }) => {
    await openModern(page, "#/devices");
    await expect(page.getByTestId("device-card")).toHaveCount(2);
    await expect(page.getByTestId("grid-meter")).toBeVisible();
    await expect(page.locator(".device-grid > *").first()).toHaveAttribute("data-testid", "grid-meter");

    await page.goto("/#/energy", { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("energy-periods")).toContainText(/Last 7 days\s*18\.4\d?\skWh/);
    await page.getByRole("button", { name: "Table" }).click();
    await expect(page.locator("table.data tbody tr")).toHaveCount(12);
    await expect(page.locator("table.data")).toContainText(/\d\skWh/);

    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".kpi").filter({ hasText: "Current state of charge" })).toContainText("60%");
  });

  test("a month opens with its figures, and the channels beyond solar and home use in Expert", async ({ page }) => {
    await pinTheDay(page, DOCS_SHOT_TIME);
    await openModern(page, "#/energy");
    await page.getByRole("button", { name: /^Sept: / }).click();
    const detail = page.getByTestId("month-detail");
    await expect(detail).toContainText(/Solar\s*48\.6\skWh/);
    await expect(detail).toContainText(/Home use\s*70\.2\skWh/);
    await expect(detail).not.toContainText("Grid import");
    await page.getByRole("button", { name: "Expert" }).click();
    await expect(detail).toContainText("September");
    await expect(detail).toContainText("66.9 kWh");
    await expect(detail).toContainText(/Grid import\s*28\.9\skWh/);
    await expect(detail).toContainText("Energy flows since");
    await expect(page.locator("dl.context")).toContainText("Energy flows since");
  });

  test("the month table carries the same figures as the month detail, the channels beyond solar and home use in Expert", async ({ page }) => {
    await pinTheDay(page, DOCS_SHOT_TIME);
    await openModern(page, "#/energy");
    await page.getByRole("button", { name: "Table" }).click();
    const table = page.locator("table.data");
    await expect(table.locator("thead")).not.toContainText("Grid import");
    await expect(table.locator("caption")).toHaveCount(0);
    await page.getByRole("button", { name: "Expert" }).click();
    await expect(table.locator("thead")).toContainText("Grid import");
    await expect(table.locator("thead th").filter({ hasText: /^Solar$/ })).toHaveCount(1);
    await expect(table.locator("thead")).toContainText("Battery charged");
    const september = table.locator("tbody tr", { hasText: "Sept" });
    await expect(september).toContainText("28.9 kWh");
    await expect(table.locator("caption")).toContainText("Energy flows since");
  });

  test("a rule's row leads to the page that changes it, and one the console sets stays text without it", async ({ page }) => {
    await openModern(page);
    const rules = page.getByTestId("active-rules");
    const ems = rules.locator('[data-rule-key="ems_enabled"]');
    await expect(ems).toHaveAttribute("href", /#\/control$/);
    await expect(ems).toHaveAttribute("title", "Change on the Control page");
    const inactive = page.locator("details.more").filter({ hasText: /rules inactive/ });
    await inactive.locator("summary").click();
    const assist = page.locator('[data-rule-key="full_charge_assist_active"]');
    await expect(assist).toHaveCount(1);
    await expect(assist).not.toHaveAttribute("href", /./);
    await ems.click();
    await expect(page).toHaveURL(/#\/control$/);
  });

  test("the rules say why they are on, and a chart zooms and resets", async ({ page }) => {
    await openModern(page);
    await expect(page.getByTestId("active-rules")).toContainText("preview control loop active");
    const inactive = page.locator("details.more").filter({ hasText: /rules inactive/ });
    await inactive.locator("summary").click();
    await expect(inactive.locator(".rule").filter({ hasText: "Battery care" }).locator("use")).toHaveAttribute("href", "#i-battery-low");
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const plot = page.locator(".chart .u-over").first();
    await expect(plot).toBeVisible();
    const box = await plot.boundingBox();
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2, { steps: 6 });
    await page.mouse.up();
    await page.getByTestId("chart-zoom-reset").click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);

    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2, { steps: 6 });
    await page.mouse.up();
    await expect(page.getByTestId("chart-zoom-reset")).toBeVisible();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a zoom on Analytics reads the window from the server, the wheel and buttons zoom, and Escape goes back", async ({ page }) => {
    const requests: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/analytics/series")) requests.push(request.url());
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const plot = page.locator(".chart .u-over").first();
    await expect(plot).toBeVisible();
    await expect.poll(() => requests.length).toBeGreaterThan(0);
    const before = requests.length;
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("chart-zoom-reset").first()).toBeVisible();
    await expect.poll(() => requests.slice(before).some((url) => url.includes("start=") && url.includes("end="))).toBe(true);
    await expect.poll(() => requests.length).toBeGreaterThan(before);
    const zoomed = requests.at(-1);
    await expect(page.locator(".kpi-label").first()).not.toContainText("24 h");
    const box = await plot.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -200);
    await expect.poll(() => requests.at(-1)).not.toBe(zoomed);
    expect(requests.at(-1)).toContain("start=");
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
    await expect.poll(() => requests.at(-1)).toContain("range=");
  });

  /**
   * #384. Playwright has no multi-touch in every browser, so the fingers are
   * touch pointer events on the plot, as a phone's browser sends them.
   */
  test("a zoomed chart moves by the earlier and later buttons, a sideways scroll and a swipe, and a pinch zooms it; a tap or an unzoomed swipe moves nothing", async ({ page }) => {
    const windows: { start: number; end: number }[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.endsWith("/api/analytics/series") && url.searchParams.has("start")) {
        windows.push({ start: Number(url.searchParams.get("start")), end: Number(url.searchParams.get("end")) });
      }
    });
    const next = async (previous) => {
      await expect.poll(() => windows.at(-1)).not.toEqual(previous);
      return windows.at(-1);
    };
    const span = (window) => window.end - window.start;
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card", { has: page.getByTestId("chart-zoom-in") }).first();
    const plot = card.locator(".chart .u-over");
    await expect(plot).toBeVisible();
    await expect(plot).toHaveCSS("touch-action", "pan-y");
    await expect(card.getByTestId("chart-pan-earlier")).toHaveCount(0);
    const box = await plot.boundingBox();
    const middle = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    const finger = (type, pointerId, x, y = middle.y) =>
      plot.dispatchEvent(type, { pointerId, pointerType: "touch", isPrimary: pointerId === 1, clientX: x, clientY: y, bubbles: true });

    await finger("pointerdown", 1, middle.x);
    await finger("pointermove", 1, middle.x + 120);
    await finger("pointerup", 1, middle.x + 120);
    await card.getByTestId("chart-zoom-in").click();
    const zoomed = await next(undefined);
    await finger("pointerdown", 1, middle.x);
    await finger("pointermove", 1, middle.x + 5, middle.y + 2);
    await finger("pointermove", 1, middle.x + 6, middle.y + 40);
    await finger("pointerup", 1, middle.x + 6, middle.y + 40);
    await card.getByTestId("chart-pan-earlier").click();
    const earlier = await next(zoomed);
    expect(windows).toHaveLength(2);
    expect(Math.abs(earlier.start - (zoomed.start - span(zoomed) / 4))).toBeLessThanOrEqual(2);
    expect(Math.abs(span(earlier) - span(zoomed))).toBeLessThanOrEqual(2);
    await card.getByTestId("chart-pan-later").click();
    const later = await next(earlier);
    expect(later.start).toBeGreaterThan(earlier.start);
    expect(Math.abs(span(later) - span(zoomed))).toBeLessThanOrEqual(2);

    await page.mouse.move(middle.x, middle.y);
    await page.mouse.wheel(-150, 0);
    const scrolled = await next(later);
    expect(scrolled.start).toBeLessThan(later.start);
    expect(Math.abs(span(scrolled) - span(zoomed))).toBeLessThanOrEqual(2);
    await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();

    await finger("pointerdown", 1, middle.x);
    await finger("pointermove", 1, middle.x + 60);
    await finger("pointermove", 1, middle.x + 120);
    await finger("pointerup", 1, middle.x + 120);
    const swiped = await next(scrolled);
    expect(swiped.start).toBeLessThan(scrolled.start);
    expect(Math.abs(span(swiped) - span(zoomed))).toBeLessThanOrEqual(2);

    await finger("pointerdown", 1, middle.x - 20);
    await finger("pointerdown", 2, middle.x + 20);
    await finger("pointermove", 1, middle.x - 80);
    await finger("pointermove", 2, middle.x + 80);
    await finger("pointerup", 1, middle.x - 80);
    await finger("pointerup", 2, middle.x + 80);
    const pinched = await next(swiped);
    expect(span(pinched)).toBeLessThan(span(swiped) / 2);
    expect(pinched.start).toBeGreaterThan(swiped.start);
    expect(pinched.end).toBeLessThan(swiped.end);
  });

  test("analytics that are not set up say so", async ({ page }) => {
    await page.route("**/api/analytics/status", (route) => route.fulfill({ json: { available: false, reason: "not_configured" } }));
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("analytics-unavailable")).toContainText("InfluxDB analytics is not configured");
  });

  test("an analytics schema that is incomplete says so with the server's fix", async ({ page }) => {
    await page.route("**/api/analytics/series**", (route) => route.fulfill({ json: { available: false, reason: "schema_incomplete", hint: "Run:\nems-admin repair analytics" } }));
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const info = page.getByTestId("analytics-unavailable");
    await expect(info).toContainText("The InfluxDB analytics schema is incomplete");
    await expect(info).toContainText("ems-admin repair analytics");
    await expect(page.getByRole("button", { name: "7 d", exact: true })).toBeVisible();
  });

  test("the view and its overlays form one block, the time range the next, the chart right under it, the tiles below", async ({ page }) => {
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const chart = page.locator(".chart .u-over").first();
    await expect(chart).toBeVisible();
    const viewBlock = page.getByTestId("analytics-view-block");
    const rangeBlock = page.getByTestId("analytics-range-block");
    await expect(viewBlock.getByRole("button", { name: "Overview", exact: true })).toBeVisible();
    await expect(viewBlock.getByRole("button", { name: "State of charge", exact: true })).toBeVisible();
    await expect(rangeBlock.getByRole("button", { name: "24 h", exact: true })).toBeVisible();
    await expect(rangeBlock.getByRole("button", { name: "Apply" })).toBeVisible();
    const view = (await viewBlock.boundingBox())!;
    const range = (await rangeBlock.boundingBox())!;
    const chartCard = (await page.locator(".card", { has: chart }).first().boundingBox())!;
    expect(range.y).toBeGreaterThan(view.y + view.height - 1);
    expect(chartCard.y).toBeGreaterThan(range.y + range.height - 1);
    const tileBox = (await page.locator(".kpi").first().boundingBox())!;
    expect(tileBox.y).toBeGreaterThan(chartCard.y + chartCard.height - 1);
  });

  test("the state of charge joins the main analytics chart on its own percent scale on the right", async ({ page }) => {
    const requests: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/analytics/series")) requests.push(request.url());
    });
    const asksForSoc = (url: string) => (new URL(url).searchParams.get("series") || "").split(",").includes("soc");
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const chart = page.locator(".chart").first();
    await expect(chart.locator(".u-over")).toBeVisible();
    const rightGap = () => chart.evaluate((host) => host.getBoundingClientRect().right - host.querySelector(".u-over")!.getBoundingClientRect().right);
    const before = await rightGap();
    await page.getByRole("button", { name: "State of charge", exact: true }).click();
    await expect(page.locator(".legend-item").filter({ hasText: "State of charge" })).toContainText("%");
    await expect(page.locator(".chart .u-over")).toHaveCount(1);
    await expect.poll(rightGap).toBeGreaterThan(before + 20);
    await page.getByTestId("chart-zoom-in").click();
    await expect.poll(() => requests.some((url) => asksForSoc(url) && url.includes("start="))).toBe(true);
  });

  test("samples less than a minute apart are named with their seconds", async ({ page }) => {
    let step = 10;
    await page.route("**/api/analytics/series**", (route) => {
      const start = Date.UTC(2026, 9, 8, 10, 0, 0) / 1000;
      const time = Array.from({ length: 18 }, (_, i) => start + i * step);
      const values = time.map((_, i) => 100 + i);
      return route.fulfill({ json: { available: true, time, series: { pv: values, output: values, battery: values } } });
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".legend-time")).toHaveText(/\d:\d\d:\d\d/);
    step = 300;
    await page.getByRole("button", { name: "6 h", exact: true }).click();
    await expect(page.locator(".legend-time")).not.toHaveText(/\d:\d\d:\d\d/);
    await expect(page.locator(".legend-time")).toHaveText(/\d:\d\d/);
  });

  test("Escape that closes the appearance menu or the sign-in keeps the zoom", async ({ page }) => {
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(1);
    await page.getByTestId("appearance-button").first().click();
    await expect(page.getByTestId("appearance")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("appearance")).toBeHidden();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(1);
    await page.getByTestId("sign-in").first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("an unavailable range hides the chart with the state of charge on", async ({ page }) => {
    await page.route("**/api/analytics/series**", (route) => (route.request().url().includes("range=7d") ? route.fulfill({ json: { available: false, reason: "unreachable" } }) : route.continue()));
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: "State of charge", exact: true }).click();
    await expect(page.locator(".legend-item").filter({ hasText: "State of charge" })).toBeVisible();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByTestId("analytics-unavailable")).toBeVisible();
    await expect(page.locator(".chart .u-over")).toHaveCount(0);
    await expect(page.getByText("No history in this range yet.")).toHaveCount(0);
  });

  test("the range sets only the window's width: it moves back across all the history InfluxDB holds and reads each stretch it reaches", async ({ page }) => {
    const day = 86400;
    const earliest = Math.floor(Date.now() / 1000) - 2 * day;
    await page.route("**/api/analytics/series**", async (route) => {
      const response = await route.fetch();
      const answer = await response.json();
      const asked = new URL(route.request().url()).searchParams;
      const now = Date.now() / 1000;
      const [from, to] = asked.has("start") ? [Number(asked.get("start")), Number(asked.get("end"))] : [now - day, now];
      Object.assign(answer, { start: new Date(from * 1000).toISOString(), end: new Date(to * 1000).toISOString() });
      answer.meta = { ...(answer.meta || {}), earliest };
      await route.fulfill({ response, json: answer });
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card", { has: page.locator(".chart .u-over") }).first();
    await expect(card.locator(".chart .u-over")).toBeVisible();
    const earlier = card.getByTestId("chart-pan-earlier");
    const later = card.getByTestId("chart-pan-later");
    await expect(earlier).toBeEnabled();
    await expect(later).toBeDisabled();
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);

    const windows = [];
    page.on("request", (sent) => {
      const url = new URL(sent.url());
      if (url.pathname === "/api/analytics/series" && url.searchParams.has("start")) windows.push([Number(url.searchParams.get("start")), Number(url.searchParams.get("end"))]);
    });
    await earlier.click();
    await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
    await expect(later).toBeEnabled();
    await expect.poll(() => windows.length).toBeGreaterThan(0);
    const [start, end] = windows[windows.length - 1];
    expect(end - start).toBeGreaterThan(day - 120);
    expect(end - start).toBeLessThan(day + 120);
    expect(end).toBeLessThan(Date.now() / 1000 - 5 * 3600);

    for (let step = 0; step < 8 && (await earlier.isEnabled()); step += 1) await earlier.click();
    await expect(earlier).toBeDisabled();
    await expect.poll(() => windows[windows.length - 1][0]).toBeLessThanOrEqual(earliest + day * 0.005);
    expect(windows[windows.length - 1][0]).toBeGreaterThanOrEqual(earliest - 1);

    await card.getByTestId("chart-zoom-reset").click();
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);
    await expect(later).toBeDisabled();
    await earlier.click();
    await later.click();
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a moved window keeps moving through stretches without data, names its day, asks for nothing twice and goes by touch too", async ({ page }) => {
    const day = 86400;
    const now = Math.floor(Date.now() / 1000);
    const earliest = now - 3 * day;
    const windows = [];
    await page.route("**/api/analytics/series**", async (route) => {
      const asked = new URL(route.request().url()).searchParams;
      const [from, to] = asked.has("start") ? [Number(asked.get("start")), Number(asked.get("end"))] : [now - day, now];
      if (asked.has("start")) windows.push([from, to]);
      const response = await route.fetch();
      const answer = await response.json();
      if (asked.has("start") && answer.time?.length) {
        const shift = to - answer.time[answer.time.length - 1];
        const kept = answer.time.map((stamp, index) => [stamp + shift, index]).filter(([stamp]) => stamp >= from && stamp <= to);
        answer.time = kept.map(([stamp]) => stamp);
        for (const id of Object.keys(answer.series || {})) answer.series[id] = kept.map(([, index]) => answer.series[id][index]);
      }
      if (from < now - 31 * 3600 && from > now - 40 * 3600) for (const id of Object.keys(answer.series || {})) answer.series[id] = answer.series[id].map(() => null);
      Object.assign(answer, { start: new Date(from * 1000).toISOString(), end: new Date(to * 1000).toISOString() });
      answer.meta = { ...(answer.meta || {}), earliest };
      await route.fulfill({ response, json: answer });
    });
    await page.clock.install();
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card", { has: page.getByTestId("chart-zoom-in") }).first();
    const plot = card.locator(".chart .u-over");
    await expect(plot).toBeVisible();
    const earlier = card.getByTestId("chart-pan-earlier");
    const box = await plot.boundingBox();
    const middle = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    const finger = (type, x) => plot.dispatchEvent(type, { pointerId: 1, pointerType: "touch", isPrimary: true, clientX: x, clientY: middle.y, bubbles: true });

    await finger("pointerdown", middle.x);
    await finger("pointermove", middle.x + 20);
    await finger("pointermove", middle.x + 160);
    await finger("pointerup", middle.x + 160);
    await expect.poll(() => windows.length).toBe(1);
    expect(windows[0][1]).toBeLessThan(now - 600);
    await expect(card.locator(".legend-time")).toHaveText(/\d{1,2} [A-Z][a-z]{2}/);
    await expect(page.locator(".kpi").first()).toContainText("–");
    await expect(card.locator(".chart")).toHaveAttribute("data-gaps", "0");

    await card.getByTestId("chart-zoom-reset").click();
    await expect.poll(() => card.getByTestId("chart-zoom-reset").count()).toBe(0);
    await earlier.click();
    await expect.poll(() => windows.length).toBe(2);
    await earlier.click();
    await expect(card.getByTestId("chart-nothing")).toBeVisible();
    await expect(earlier).toBeEnabled();
    const before = windows.length;
    await earlier.click();
    await expect.poll(() => windows.length).toBe(before + 1);

    const zoomOut = card.getByTestId("chart-zoom-out");
    for (let step = 0; step < 6; step += 1) await zoomOut.click();
    await expect(earlier).toBeDisabled();
    await page.clock.runFor(1000);
    const whole = ([from, to]) => from <= earliest + 600 && to >= now - 600;
    await expect.poll(() => whole(windows[windows.length - 1])).toBe(true);
    const settled = windows.length;
    await zoomOut.click();
    await page.clock.runFor(1000);
    await card.getByTestId("chart-zoom-in").click();
    await page.clock.runFor(1000);
    await expect.poll(() => windows.slice(settled).some((window) => !whole(window))).toBe(true);
    expect(windows.slice(settled).filter(whole)).toEqual([]);

    await card.getByTestId("chart-zoom-reset").click();
    await card.getByTestId("chart-zoom-in").click();
    await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
    await zoomOut.click();
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);

    const range = page.getByTestId("analytics-range-block");
    const local = (seconds) => new Date((seconds - new Date().getTimezoneOffset() * 60) * 1000).toISOString().slice(0, 16);
    const customEnd = now - 2 * day;
    await range.locator('input[type="datetime-local"]').nth(0).fill(local(customEnd - 6 * 3600));
    await range.locator('input[type="datetime-local"]').nth(1).fill(local(customEnd));
    await range.getByRole("button", { name: "Apply" }).click();
    await expect(card.getByTestId("chart-pan-later")).toBeEnabled();
    const custom = windows.length;
    await card.getByTestId("chart-pan-later").click();
    await expect.poll(() => windows.length).toBe(custom + 1);
    expect(windows[windows.length - 1][1]).toBeGreaterThan(customEnd + 3600);
    await expect(card.locator(".legend-time")).toHaveText(/\d{1,2} [A-Z][a-z]{2}/);
    for (let step = 0; step < 4; step += 1) await card.getByTestId("chart-pan-later").click();
    await expect.poll(() => windows[windows.length - 1][0]).toBeGreaterThanOrEqual(customEnd + 3600);
    await expect(card.locator(".legend-time")).not.toHaveText("");
  });

  test("a zoom whose read fails says so and has its way back on the page, with the window free to move too", async ({ page }) => {
    let fail = false;
    await page.route("**/api/analytics/series**", async (route) => {
      if (fail && route.request().url().includes("start=")) return route.fulfill({ status: 500, json: { error: "boom" } });
      const response = await route.fetch();
      const answer = await response.json();
      const now = Date.now() / 1000;
      Object.assign(answer, { start: new Date((now - 86400) * 1000).toISOString(), end: new Date(now * 1000).toISOString() });
      answer.meta = { ...(answer.meta || {}), earliest: Math.floor(now) - 3 * 86400 };
      return route.fulfill({ response, json: answer });
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await expect(page.getByTestId("chart-pan-earlier").first()).toBeEnabled();
    fail = true;
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByText("Could not load this data.")).toBeVisible();
    await page.getByTestId("analytics-zoom-reset").click();
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a click on the range or view already shown leaves a zoom, as in Classic", async ({ page }) => {
    const requests: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/analytics/series")) requests.push(request.url());
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(1);
    await expect.poll(() => requests.at(-1)).toContain("start=");
    await page.getByRole("button", { name: "24 h", exact: true }).click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
    await expect.poll(() => requests.at(-1)).toContain("range=24h");
    await expect(page.locator(".kpi-label").first()).toContainText("24 h");
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(1);
    await page.getByRole("button", { name: "Overview", exact: true }).first().click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a click on the history range already shown leaves the history chart's zoom", async ({ page }) => {
    await openModern(page, "#/devices");
    const card = page.locator(".card", { has: page.getByTestId("history-source") }).first();
    await card.getByTestId("chart-zoom-in").click();
    await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
    await card.getByRole("button", { name: "24 h", exact: true }).click();
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a custom analytics range names the KPIs' period by its length", async ({ page }) => {
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByRole("textbox", { name: "From", exact: true }).fill("2026-10-19T00:00");
    await page.getByRole("textbox", { name: "To", exact: true }).fill("2026-10-22T12:00");
    await page.getByRole("button", { name: "Apply", exact: true }).click();
    await expect(page.locator(".kpi-label").first()).toContainText("3.5 d");
  });

  test("a range whose read fails says so instead of keeping the last range under the new label", async ({ page }) => {
    await page.route("**/api/analytics/series**", (route) => (route.request().url().includes("range=7d") ? route.fulfill({ status: 500, json: { error: "boom" } }) : route.continue()));
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toBeVisible();
    await expect(page.locator(".kpi-value").first()).toHaveText("—");
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/analytics/series**", async (route) => {
      if (!route.request().url().includes("range=6h")) return route.fallback();
      await gate;
      await route.fallback().catch(() => undefined);
    });
    await page.getByRole("button", { name: "6 h", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toHaveCount(0);
    release();
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
  });

  test("a refresh that fails keeps the last answer and says so", async ({ page }) => {
    await page.clock.install();
    let fail = false;
    await page.route("**/api/analytics/series**", (route) => (fail ? route.fulfill({ status: 500, json: { error: "boom" } }) : route.continue()));
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    fail = true;
    await page.clock.fastForward(31_000);
    await expect(page.getByText("Could not refresh; this is the last answer.")).toBeVisible();
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
  });

  test("a history range whose read fails says so on the Devices page", async ({ page }) => {
    await page.route("**/api/history/series**", (route) => (route.request().url().includes("range=7d") ? route.fulfill({ status: 503, json: { error: "history_unavailable" } }) : route.continue()));
    await openModern(page, "#/devices");
    const card = page.locator(".card", { has: page.getByTestId("history-source") }).first();
    await expect(card.locator(".chart .u-over")).toBeVisible();
    await card.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toBeVisible();
  });

  test("a click on the range that failed reads it again, and going back to the last one shows no old error", async ({ page }) => {
    let fail = true;
    const asked: string[] = [];
    await page.route("**/api/analytics/series**", (route) => {
      const url = route.request().url();
      if (url.includes("range=7d")) {
        asked.push(url);
        if (fail) return route.fulfill({ status: 500, json: { error: "boom" } });
      }
      return route.continue();
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toBeVisible();
    fail = false;
    const before = asked.length;
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect.poll(() => asked.length).toBeGreaterThan(before);
    await expect(page.getByText("Could not load this data.")).toHaveCount(0);
    fail = true;
    await page.getByRole("button", { name: "24 h", exact: true }).click();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toBeVisible();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/analytics/series**", async (route) => {
      if (!route.request().url().includes("range=24h")) return route.fallback();
      await gate;
      await route.fallback().catch(() => undefined);
    });
    await page.getByRole("button", { name: "24 h", exact: true }).click();
    await expect(page.getByText("Could not load this data.")).toHaveCount(0);
    release();
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
  });

  test("a reset while a zoom is still read drops that read", async ({ page }) => {
    const aborted: string[] = [];
    page.on("requestfailed", (request) => {
      if (request.url().includes("/api/analytics/series") && request.url().includes("start=")) aborted.push(request.url());
    });
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    let held = 0;
    await page.route("**/api/analytics/series**", async (route) => {
      if (!route.request().url().includes("start=")) return route.continue();
      held += 1;
      await gate;
      await route.continue().catch(() => undefined);
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByTestId("chart-zoom-in").first().click();
    await expect.poll(() => held).toBe(1);
    await page.getByTestId("chart-zoom-reset").first().click();
    await expect.poll(() => aborted.length).toBe(1);
    release();
    await expect(page.locator(".kpi-label").first()).toContainText("24 h");
  });

  test("a zoom the analytics cannot answer has its way back on the page, by button or Escape", async ({ page }) => {
    let refuse = false;
    await page.route("**/api/analytics/series**", (route) => {
      if (refuse && route.request().url().includes("start=")) return route.fulfill({ json: { available: false, reason: "schema_incomplete", hint: "missing bucket" } });
      return route.continue();
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    refuse = true;
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("analytics-unavailable")).toContainText("missing bucket");
    await page.keyboard.press("Escape");
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByTestId("chart-zoom-in").first().click();
    await expect(page.getByTestId("analytics-unavailable")).toBeVisible();
    await page.getByTestId("analytics-zoom-reset").click();
    await expect(page.getByTestId("analytics-unavailable")).toHaveCount(0);
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("a range the analytics cannot answer keeps the controls, and another range shows its chart again", async ({ page }) => {
    await page.route("**/api/analytics/series**", async (route) => {
      if (route.request().url().includes("range=7d")) return route.fulfill({ json: { available: false, reason: "unreachable", hint: "InfluxDB did not answer." } });
      return route.continue();
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
    await page.getByRole("button", { name: "7 d", exact: true }).click();
    await expect(page.getByTestId("analytics-unavailable")).toContainText("InfluxDB analytics is not reachable");
    await page.getByRole("button", { name: "24 h", exact: true }).click();
    await expect(page.getByTestId("analytics-unavailable")).toHaveCount(0);
    await expect(page.locator(".chart .u-over").first()).toBeVisible();
  });

  test("the history names its source and says when it is unavailable", async ({ page }) => {
    await openModern(page);
    await expect(page.getByTestId("history-source").first()).toBeVisible();
    await page.route("**/api/history/series**", (route) => route.fulfill({ json: { time: [], series: {}, meta: { unavailable: true } } }));
    await page.getByRole("button", { name: "6 h", exact: true }).click();
    await expect(page.getByText("The history is not available right now.")).toBeVisible();
  });

  test("every power chart draws the battery charging below zero and reads it back as Charge or Discharge, as Classic", async ({ page }) => {
    const pinned = new Date();
    pinned.setHours(18, 30, 0, 0);
    await page.clock.install({ time: pinned });
    const answer = (source: string) => {
      const now = Math.floor(pinned.getTime() / 1000);
      const flat = [0, 0, 0];
      return { available: true, source, time: [now - 180, now - 120, now - 60], series: { pv: flat, output: flat, home: flat, grid: flat, battery: [200, 0, -450] } };
    };
    await page.route("**/api/history/series**", (route) => route.fulfill({ json: answer("sqlite") }));
    await page.route("**/api/analytics/series**", (route) => route.fulfill({ json: answer("influxdb") }));
    for (const hash of ["#/overview", "#/devices", "#/analytics"]) {
      await openModern(page, hash);
      const card = page.locator(".card", { has: page.locator(".legend") }).first();
      await expect(card.locator(".legend-item", { hasText: "Battery" })).toContainText(/Discharge\s450\sW/);
      await card.getByRole("button", { name: "Table" }).click();
      const rows = card.locator("table.data tbody tr");
      await expect(rows).toHaveCount(3);
      const battery = await card.locator("table.data thead th").allTextContents().then((heads) => heads.indexOf("Battery"));
      await expect(rows.nth(0).locator("td").nth(battery)).toHaveText(/^Charge\s200\sW$/);
      await expect(rows.nth(1).locator("td").nth(battery)).toHaveText(/^0\sW$/);
      await expect(rows.nth(2).locator("td").nth(battery)).toHaveText(/^Discharge\s450\sW$/);
    }
  });

  test("the today chart zooms within today: one step in and one out is the whole day again", async ({ page }) => {
    await openModern(page);
    const card = page.locator(".card", { has: page.getByTestId("history-source") }).first();
    await card.getByTestId("chart-zoom-in").click();
    await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
    await card.getByTestId("chart-zoom-out").focus();
    await page.keyboard.press("Enter");
    await expect(card.getByTestId("chart-zoom-reset")).toHaveCount(0);
    await expect(card.getByTestId("chart-zoom-out")).toBeFocused();
  });

  test("a history that cannot be read says so on the Overview instead of loading forever", async ({ page }) => {
    await page.route("**/api/history/series**", (route) => route.fulfill({ status: 500, json: { error: "boom" } }));
    await openModern(page);
    await expect(page.getByText("Could not load", { exact: false }).first()).toBeVisible();
    await expect(page.getByText("Loading the history…")).toHaveCount(0);
  });

  test("a runtime state that failed before sign-in is asked again at sign-in", async ({ page }) => {
    let signedIn = false;
    let runtimeAsks = 0;
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: signedIn ? SIGNED_IN : { ...SIGNED_IN, authenticated: false, csrf_token: null } }));
    await page.route("**/api/runtime", (route) => {
      runtimeAsks += 1;
      return route.fulfill({ status: 503, json: { error: "unavailable" } });
    });
    await openModern(page);
    await expect.poll(() => runtimeAsks).toBeGreaterThan(0);
    await expect(page.getByText("Read-only").first()).toBeVisible();
    const before = runtimeAsks;
    signedIn = true;
    await page.route("**/api/auth/login", (route) => route.fulfill({ json: SIGNED_IN }));
    await page.getByTestId("sign-in").first().click();
    await page.getByLabel("Password").fill("pw");
    await page.getByRole("dialog").getByRole("button", { name: "Sign in" }).click();
    await expect.poll(() => runtimeAsks, { timeout: 4_000 }).toBeGreaterThan(before);
    await expect(page.getByText("Write mode · runtime state unavailable, retrying").first()).toBeVisible();
  });

  test("a runtime state that does not answer is named beside the write mode and on the Control page, and asked again", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    let failing = true;
    await page.route("**/api/runtime", (route) => (failing ? route.fulfill({ status: 503, json: { error: "unavailable" } }) : route.continue()));
    await openModern(page, "#/control");
    await expect(page.getByText("Write mode · runtime state unavailable, retrying").first()).toBeVisible();
    await expect(page.getByText("The runtime state did not answer. Asking again…")).toBeVisible();
    failing = false;
    await expect(page.getByText("Write mode · runtime state unavailable, retrying")).toHaveCount(0, { timeout: 10_000 });
    await expect(page.getByTestId("runtime-editor")).toBeVisible();
  });

  test("an overdue full-charge assist names how far overdue it is and when it is due next", async ({ page }) => {
    await page.route("**/api/events", (route) => route.abort());
    await page.route("**/api/live", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      const first = Object.values(body.devices)[0] as Record<string, unknown>;
      first.battery_full_charge_assist = { enabled: true, has_battery: true, status: "overdue", days_until_due: -3, next_due_at: "2026-10-30T08:00:00Z", message: "Full charge is overdue" };
      await route.fulfill({ response, json: body });
    });
    await openModern(page, "#/devices");
    const fold = page.getByTestId("device-assist").first();
    await expect(fold.getByTestId("assist-state")).toHaveText(" · Assist overdue");
    await expect(fold).not.toHaveAttribute("open", "");
    await fold.locator("summary").click();
    const facts = page.getByTestId("assist-facts").first();
    await expect(facts).toContainText("Overdue by");
    await expect(facts).toContainText("3 d");
    await expect(page.getByTestId("device-card").first()).toContainText("EMS starts an assist charge as soon as conditions allow.");
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("a today tile names the top of its scale and its hours, and puts the comparison beside the figure", async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 900 });
    await pinTheDay(page);
    await openModern(page);
    const tile = page.getByTestId("today-tiles").locator("section").first();
    await expect(tile.getByTestId("today-scale")).toHaveText(/^\d[\d.,]*\sk?Wh$/);
    await expect(tile.locator(".hours span")).toHaveText(["00", "06", "12", "18", "24"]);
    await expect(tile.locator(".delta span")).toContainText("vs. yesterday by 18:30");
    const [value, delta, note] = await Promise.all([".value", ".delta b", ".delta span"].map((selector) => tile.locator(selector).boundingBox()));
    expect(delta.x).toBeGreaterThan(value.x + value.width);
    expect(note.x).toBeGreaterThan(value.x + value.width);
    expect(note.y + note.height).toBeLessThanOrEqual(value.y + value.height + 4);
  });

  test("with the side menu open the today tiles keep their bars level in every language", async ({ page }) => {
    await pinTheDay(page);
    for (const width of [1024, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      for (const lang of ["en", "de", "nl", "fr"]) {
        await page.goto("about:blank");
        await page.addInitScript((value) => window.localStorage.setItem("ems-modern.lang", value), lang);
        await openModern(page);
        const tiles = page.getByTestId("today-tiles").locator("section");
        await expect(tiles).toHaveCount(4);
        const boxes = await tiles.evaluateAll((nodes) =>
          nodes.map((node) => {
            const tile = node.getBoundingClientRect();
            return { left: Math.round(tile.left), top: Math.round(tile.top), plot: Math.round(node.querySelector("svg.spark").getBoundingClientRect().top) };
          }),
        );
        expect(new Set(boxes.map((box) => box.left)).size, `${width} px, ${lang}: columns`).toBe(2);
        for (const row of new Set(boxes.map((box) => box.top))) {
          const plots = new Set(boxes.filter((box) => box.top === row).map((box) => box.plot));
          expect(plots.size, `${width} px, ${lang}: bars level in the row at ${row}`).toBe(1);
        }
      }
    }
  });

  test("on a narrow tile the comparison wraps below the figure rather than over it", async ({ page }) => {
    await pinTheDay(page);
    for (const width of [360, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("about:blank");
      await openModern(page);
      for (const tile of await page.getByTestId("today-tiles").locator("section").all()) {
        await expect(tile.locator(".delta b")).toBeVisible();
        const [value, delta] = await Promise.all([".value", ".delta b"].map((selector) => tile.locator(selector).boundingBox()));
        expect(delta.x >= value.x + value.width - 1 || delta.y >= value.y + value.height - 1, `${width} px`).toBe(true);
      }
    }
  });

  test("an inverter charging from the grid runs its line to the home backwards in the grid's colour", async ({ page }) => {
    await page.route("**/api/events", (route) => route.abort());
    await page.route("**/api/live", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      for (const device of Object.values(body.devices)) Object.assign(device, { output_w: 0, ac_charge_w: 500 });
      await route.fulfill({ response, json: { ...body, inverter_output_w: 0, inverter_charge_w: 1000 } });
    });
    await openModern(page);
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator('[data-wire="out"]')).toHaveAttribute("stroke", "var(--grid)", { timeout: 10_000 });
    const firstFrame = () => flow.locator('[data-run="out"] .dashes').first().evaluate((node) => node.getAnimations()[0]?.effect.getKeyframes()[0].transform);
    await expect.poll(firstFrame).toBe("translateX(0px)");
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("a value that stops arriving turns the status stale instead of staying normal", async ({ page }) => {
    await page.clock.install();
    let feeding = true;
    await page.route("**/api/events", (route) => route.abort());
    await page.route("**/api/live", (route) => (feeding ? route.continue() : route.abort()));
    await openModern(page);
    await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", "ok");
    feeding = false;
    await page.clock.fastForward(45_000);
    await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", "stale");
    await page.clock.fastForward(10_000);
    await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", "stale");
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("operator pages ask for a password before they show anything", async ({ page }) => {
    await openModern(page, "#/logs");
    await expect(page.locator("#content").getByText("No dashboard password is set.", { exact: false })).toBeVisible();
    await expect(page.getByTestId("logs-output")).toHaveCount(0);
  });

  test("the skip link moves focus to the page it is on, not to the overview", async ({ page }) => {
    await openModern(page, "#/devices");
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#\/devices$/);
    await expect(page.locator("#content")).toBeFocused();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Devices");
  });

  test("on a desktop the side menu shows its text from the start", async ({ page }) => {
    for (const width of [1024, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("about:blank");
      await openModern(page);
      await expect(page.locator(".app")).not.toHaveClass(/\brail\b/);
      await expect(page.locator(".sidebar").getByRole("link", { name: "Overview" }).locator("span")).toBeVisible();
    }
  });

  test("the mark stays when the side menu folds, with EMS beneath it, and heads the phone's top bar", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 800 });
    await openModern(page);
    const brand = page.locator(".sidebar .brand");
    await expect(brand.locator(".brand-mark")).toBeVisible();
    await expect(brand.locator(".brand-short")).toHaveText("EMS");
    await page.setViewportSize({ width: 1280, height: 800 });
    await expect(brand.locator(".brand-short")).toBeHidden();
    await expect(brand.locator(".brand-text")).toBeVisible();
    await expect(brand.locator(".brand-name")).toHaveText("EMS SolarFlow");
    await page.setViewportSize({ width: 390, height: 844 });
    const mark = page.locator(".topbar-mark");
    await expect(mark.locator(".brand-mark")).toBeVisible();
    await expect(mark).toHaveAttribute("href", "#/overview");
  });

  test("the side menu shows its text on request and keeps that choice", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 800 });
    await openModern(page);
    const overview = page.locator(".sidebar").getByRole("link", { name: "Overview" });
    await expect(overview.locator("span")).toBeHidden();
    await page.getByTestId("nav-labels").click();
    await expect(overview.locator("span")).toBeVisible();
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator(".sidebar").getByRole("link", { name: "Overview" }).locator("span")).toBeVisible();

    await page.getByTestId("appearance-button").click();
    await page.getByTestId("appearance").getByRole("button", { name: "Icons" }).click();
    await expect(page.locator(".sidebar").getByRole("link", { name: "Overview" }).locator("span")).toBeHidden();
  });
});

test.describe("Modern dashboard on a phone @smoke", () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
  });

  test("an analytics chart that reloads while it is moved keeps its place: the loading label takes no room of its own", async ({ page }) => {
    let hold = null;
    await page.route("**/api/analytics/series**", async (route) => {
      if (hold) await hold;
      await route.continue();
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card", { has: page.getByTestId("chart-zoom-in") }).first();
    const chart = card.locator(".chart");
    const busy = card.getByText("Loading", { exact: true });
    await expect(chart.locator(".u-over")).toBeVisible();
    const top = async () => (await chart.boundingBox()).y;
    const unzoomed = await top();
    await card.getByTestId("chart-zoom-in").click();
    await expect(busy).toBeHidden();
    const before = await top();
    expect(before).toBe(unzoomed);

    let release;
    hold = new Promise((resolve) => (release = resolve));
    await card.getByTestId("chart-pan-earlier").click();
    await expect(busy).toBeVisible();
    await expect(busy).toHaveCSS("pointer-events", "none");
    expect(await top()).toBe(before);
    release();
    await expect(busy).toBeHidden();
    expect(await top()).toBe(before);
  });

  test("an analytics view that is empty or unavailable shows its loading in place, and nothing moves", async ({ page }) => {
    let answer = { available: true, source: "influxdb", time: [], series: {}, meta: {} };
    let hold = null;
    await page.route("**/api/analytics/series**", async (route) => {
      if (hold) await hold;
      await route.fulfill({ json: answer });
    });
    await page.goto("/#/analytics", { waitUntil: "domcontentloaded" });
    const card = page.locator(".card", { has: page.getByRole("button", { name: "Table" }) }).first();
    const busy = card.getByText("Loading", { exact: true });
    const range = (name) => page.getByRole("button", { name, exact: true }).click();
    const box = async (locator) => {
      const { y, height } = await locator.boundingBox();
      return { y, height };
    };
    const held = async (step) => {
      let release;
      hold = new Promise((resolve) => (release = resolve));
      await step();
      await expect(busy).toBeVisible();
      return () => {
        hold = null;
        release();
      };
    };

    const frame = card.locator(".chart-empty");
    await expect(frame).toBeVisible();
    await expect(busy).toBeHidden();
    const empty = await box(frame);
    let release = await held(() => range("7 d"));
    expect(await box(frame)).toEqual(empty);
    answer = { available: false, reason: "unreachable" };
    release();
    const unavailable = card.getByTestId("analytics-unavailable");
    await expect(unavailable).toBeVisible();
    await expect(busy).toBeHidden();
    const resting = await box(card);
    release = await held(() => range("24 h"));
    expect(await box(card)).toEqual(resting);
    release();
    await expect(busy).toBeHidden();
    expect(await box(card)).toEqual(resting);
  });

  test("the status tiles stay compact, their icon beside the text, so the energy flow starts above the bar", async ({ page }) => {
    await openModern(page);
    const tiles = page.locator(".kpis .kpi");
    await expect(tiles).toHaveCount(4);
    for (let index = 0; index < 4; index += 1) {
      const icon = (await tiles.nth(index).locator(".icon-tile").boundingBox())!;
      const text = (await tiles.nth(index).locator(".kpi-text").boundingBox())!;
      expect(icon.x + icon.width, `tile ${index}`).toBeLessThanOrEqual(text.x);
      expect(icon.y + icon.height / 2, `tile ${index}`).toBeGreaterThan(text.y);
      expect(icon.y + icon.height / 2, `tile ${index}`).toBeLessThan(text.y + text.height);
    }
    const bar = (await page.locator(".bottom-nav").boundingBox())!;
    expect((await page.getByTestId("energy-flow").boundingBox())!.y).toBeLessThan(bar.y);
  });

  test("the sidebar gives way to a bottom bar", async ({ page }) => {
    await openModern(page);
    await expect(page.locator(".sidebar")).toBeHidden();
    await expect(page.locator(".app")).toHaveClass(/\brail\b/);
    expect((await page.locator(".main").boundingBox()).width).toBe(390);
    const bottom = page.locator(".bottom-nav");
    await expect(bottom).toBeVisible();
    await bottom.getByRole("link", { name: "Devices" }).click();
    await expect(page.getByTestId("device-card").first()).toBeVisible();
  });

  test("the system flow on a phone runs the inverter down into the home and the grid into the home beside it", async ({ page }) => {
    await openModern(page);
    const flow = page.getByTestId("energy-flow");
    await expect(flow).toHaveAttribute("data-mode", "system");
    const box = async (selector) => flow.locator(selector).boundingBox();
    await expect(async () => {
      const [hub, bat, home, grid, out, line] = await Promise.all(
        ["[data-node=hub]", "[data-node=bat]", "[data-node=home]", "[data-node=grid]", '[data-wire="out"]', '[data-wire="grid"]'].map(box),
      );
      expect(home.y).toBeGreaterThan(bat.y + bat.height);
      expect(Math.abs(grid.y - home.y)).toBeLessThan(1);
      expect(grid.x + grid.width).toBeLessThan(home.x);
      expect(Math.abs(out.x + out.width / 2 - (home.x + home.width / 2))).toBeLessThan(1);
      expect(out.y).toBeGreaterThan(hub.y + hub.height / 2);
      expect(Math.abs(out.y + out.height - home.y)).toBeLessThan(8);
      expect(Math.abs(line.y + line.height / 2 - (home.y + home.height / 2))).toBeLessThan(1);
      expect(Math.abs(line.x - (grid.x + grid.width))).toBeLessThan(8);
      expect(Math.abs(line.x + line.width - home.x)).toBeLessThan(8);
    }).toPass();
  });

  test("the flow per device stacks the inverters above the home, with room for every line", async ({ page }) => {
    await page.addInitScript(() => window.localStorage.setItem("ems-modern.flow", "devices"));
    await openModern(page);
    const flow = page.getByTestId("energy-flow");
    await expect(flow).toHaveAttribute("data-mode", "devices");
    await expect(flow.locator('[data-wire="bus-above1"]')).toBeAttached();
    const box = async (selector) => flow.locator(selector).boundingBox();
    const [hub0, hub1, home, grid, pv0] = await Promise.all(["[data-node=hub0]", "[data-node=hub1]", "[data-node=home]", "[data-node=grid]", "[data-node=pv0]"].map(box));
    expect(home.y).toBeGreaterThan(hub1.y + hub1.height);
    expect(Math.abs(grid.y - home.y)).toBeLessThan(1);
    expect(grid.x + grid.width).toBeLessThan(home.x);
    expect(hub0.x - (pv0.x + pv0.width)).toBeGreaterThanOrEqual(24);
    await expect(flow.locator('[data-wire="trunk"]')).toHaveCount(0);
    const bus = await flow.locator('[data-wire="bus-above1"]').boundingBox();
    expect(bus.x).toBeGreaterThan(hub0.x + hub0.width + 12);
    expect(bus.x).toBeGreaterThan(home.x + 24);
    expect(bus.x + bus.width).toBeLessThan(home.x + home.width - 16);
    expect(Math.abs(bus.y + bus.height - home.y)).toBeLessThan(8);
  });

  test("signing out from the sheet keeps it open on its page, now offering the sign-in", async ({ page }) => {
    let signedIn = true;
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: signedIn ? SIGNED_IN : { ...SIGNED_IN, authenticated: false, csrf_token: null } }));
    await page.route("**/api/auth/logout", (route) => {
      signedIn = false;
      return route.fulfill({ json: { ok: true } });
    });
    await openModern(page, "#/energy");
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await sheet.getByTestId("sheet-sign-out").click();
    await expect(sheet.getByTestId("sheet-sign-in")).toBeVisible();
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/#\/energy$/);
  });

  test("More opens a sheet that Esc, the scrim, the handle, a swipe and a page close", async ({ page }) => {
    await openModern(page);
    const more = page.getByTestId("nav-more");
    const sheet = page.getByRole("dialog", { name: "More" });
    await more.click();
    await expect(sheet).toBeVisible();
    await expect(sheet.getByRole("link", { name: /^Consumers/ })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(more).toBeFocused();

    await more.click();
    await expect(sheet).toBeVisible();
    await page.mouse.click(195, 30);
    await expect(sheet).toBeHidden();

    await more.click();
    await sheet.getByTestId("sheet-handle").click();
    await expect(sheet).toBeHidden();

    await more.click();
    await settled(sheet);
    const handle = await sheet.getByTestId("sheet-handle").boundingBox();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + 40, { steps: 4 });
    await page.mouse.move(handle.x + handle.width / 2, handle.y + 140, { steps: 4 });
    await page.mouse.up();
    await expect(sheet).toBeHidden();

    await more.click();
    await sheet.getByRole("link", { name: /^Analytics/ }).click();
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL(/#\/analytics$/);
  });

  test("a short drag on the handle springs back instead of closing", async ({ page }) => {
    await openModern(page);
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await settled(sheet);
    const handle = await sheet.getByTestId("sheet-handle").boundingBox();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2, handle.y + 40, { steps: 4 });
    await page.mouse.up();
    await settled(sheet);
    await expect(sheet).toHaveJSProperty("open", true);
    await expect(sheet).not.toHaveAttribute("style", /translateY/);
    await sheet.getByTestId("sheet-handle").press("Enter");
    await expect(sheet).toBeHidden();
  });

  test("on a page under More, the fifth button names that page and opens the sheet", async ({ page }) => {
    await openModern(page, "#/logs");
    const more = page.getByTestId("nav-more");
    await expect(more).toHaveAttribute("aria-current", "page");
    await expect(more).toHaveAccessibleName("Logs — more pages");
    await expect(more).toContainText("Logs");
    await more.click();
    const sheet = page.getByRole("dialog", { name: "More" });
    const logs = sheet.getByRole("link", { name: /^Logs/ });
    await expect(logs).toHaveAttribute("aria-current", "page");
    await expect(logs).toBeFocused();

    await expect(sheet.getByRole("link", { name: /^Overview/ })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await page.locator(".bottom-nav").getByRole("link", { name: "Overview" }).click();
    await expect(more).not.toHaveAttribute("aria-current", "page");
    await expect(more).toHaveAccessibleName("More");
  });

  test("signed out, operator pages carry a lock, and the sheet signs in, sets the language and the scheme", async ({ page }) => {
    await openModern(page);
    await page.getByTestId("nav-more").click();
    const sheet = page.locator("dialog.sheet");
    for (const id of ["schedule", "diagnose", "logs", "maintenance"]) {
      await expect(sheet.locator(`[data-page="${id}"] .lock`)).toBeVisible();
    }
    await expect(sheet.locator('[data-page="analytics"] .lock')).toHaveCount(0);

    await sheet.getByRole("button", { name: "Midnight" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");
    await sheet.getByRole("button", { name: "DE" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "de");
    await expect(sheet.getByRole("link", { name: /^Analysen/ })).toBeVisible();

    await sheet.getByTestId("sheet-sign-in").click();
    await expect(page.getByRole("dialog", { name: "Am Dashboard anmelden" })).toBeVisible();
    await expect(sheet).toBeHidden();
  });

  test("the reader picks the bar's four pages, and the choice survives a reload", async ({ page }) => {
    await openModern(page);
    const bar = page.locator(".bottom-nav");
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await sheet.getByTestId("customize-bar").click();
    await sheet.getByTestId("bar-pages").getByRole("button", { name: "Control" }).click();
    await expect(sheet.getByTestId("bar-pages").getByRole("button", { name: "Control" })).toHaveAttribute("aria-pressed", "true");
    await sheet.getByTestId("more-pages").getByRole("button", { name: "Analytics" }).click();
    await expect(sheet.getByTestId("bar-pages").getByRole("button")).toHaveText(["Overview", "Devices", "Energy", "Analytics"]);
    await expect(sheet.getByTestId("bar-pages").getByRole("button", { name: "Analytics" })).toBeFocused();
    await expect(sheet.locator(".hint")).toHaveText("In the bar: Overview, Devices, Energy, Analytics");
    await expect(bar.getByRole("link")).toHaveText(["Overview", "Devices", "Energy", "Analytics"]);

    await sheet.getByTestId("bar-pages").getByRole("button", { name: "Overview" }).click();
    await sheet.getByTestId("bar-pages").getByRole("button", { name: "Energy" }).click();
    await expect(bar.getByRole("link")).toHaveText(["Energy", "Devices", "Overview", "Analytics"]);
    await sheet.getByTestId("customize-done").click();
    await expect(sheet.getByTestId("customize-bar")).toBeFocused();

    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(bar.getByRole("link")).toHaveText(["Energy", "Devices", "Overview", "Analytics"]);
    await page.getByTestId("nav-more").click();
    await expect(sheet.getByRole("link", { name: /^Control/ })).toBeVisible();
    await sheet.getByTestId("customize-bar").click();
    await sheet.getByTestId("reset-bar").click();
    await expect(bar.getByRole("link")).toHaveText(["Overview", "Devices", "Energy", "Control"]);
    await expect(sheet.getByTestId("reset-bar")).toHaveCount(0);
    await expect(sheet.getByTestId("customize-done")).toBeFocused();
  });

  test("an operator page in the bar carries the lock while signed out", async ({ page }) => {
    await page.addInitScript(() => window.localStorage.setItem("ems-modern.mobilePages", "overview,logs,ghost,logs"));
    await openModern(page);
    const bar = page.locator(".bottom-nav");
    await expect(bar.getByRole("link")).toHaveText(["Overview", "Logs", "Devices", "Energy"]);
    await expect(bar.getByRole("link", { name: "Logs Sign-in required" })).toBeVisible();
  });

  test("the bar and the sheet fit a narrow phone in every language", async ({ page }) => {
    await openModern(page, "#/maintenance");
    for (const width of [360, 390, 414]) {
      await page.setViewportSize({ width, height: 800 });
      for (const lang of ["en", "de", "nl", "fr"]) {
        await page.evaluate((value) => window.localStorage.setItem("ems-modern.lang", value), lang);
        await page.reload({ waitUntil: "domcontentloaded" });
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(overflow, `${width} px, ${lang}`).toBeLessThanOrEqual(0);
        const [mark, title] = await Promise.all([page.locator(".topbar-mark"), page.locator(".page-title")].map((node) => node.boundingBox()));
        expect(title.x, `title beside the mark at ${width} px, ${lang}`).toBeGreaterThan(mark.x + mark.width);
        expect(title.y, `title beside the mark at ${width} px, ${lang}`).toBeLessThan(mark.y + mark.height);
        await page.getByTestId("nav-more").click();
        const content = page.locator("dialog.sheet .sheet-content");
        const sheetOverflow = () => content.evaluate((node) => node.scrollWidth - node.clientWidth);
        expect(await sheetOverflow(), `sheet at ${width} px, ${lang}`).toBeLessThanOrEqual(0);
        await page.getByTestId("customize-bar").click();
        expect(await sheetOverflow(), `editing at ${width} px, ${lang}`).toBeLessThanOrEqual(0);
      }
    }
  });
});

test.describe("Modern dashboard writes @smoke", () => {
  test("a runtime change sends only what changed, with the CSRF token, after confirmation", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await page.route("**/api/runtime/device/WR1", (route) => route.fulfill({ json: { updated: true } }));
    await openModern(page, "#/control");
    const form = page.locator('form[data-endpoint="/api/runtime/device/WR1"]');
    await expect(form).toBeVisible();
    await form.getByRole("group", { name: "Off-grid socket" }).getByRole("button", { name: "Eco" }).click();
    await form.getByRole("button", { name: "Save" }).click();
    await expect(page.locator("dialog[open]")).toContainText("Change the off-grid socket of WR1?");
    await expect(page.getByRole("dialog", { name: "WR1" })).toBeVisible();
    const [request] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/runtime/device/WR1") && sent.method() === "PATCH"),
      page.locator("dialog[open]").getByTestId("confirm").click(),
    ]);
    expect(request.postDataJSON()).toEqual({ offgrid_socket_mode: "eco" });
    expect(request.headers()["x-csrf-token"]).toBe("preview-csrf-token");
  });

  test("the device settings and the rule reasons are said in the reader's language", async ({ page, context }) => {
    await context.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await openModern(page, "#/control");
    const form = page.locator('form[data-endpoint="/api/runtime/device/WR1"]');
    await expect(form.locator('select[name="fan"] option')).toContainText(["Stufe 1", "Stufe 2"]);
    await expect(form).toContainText("Automatisch lässt den Wechselrichter den Lüfter");
    await page.goto("/#/devices", { waitUntil: "domcontentloaded" });
    const card = page.getByTestId("device-card").first();
    await card.getByText("Geräteeinstellungen").click();
    await expect(card).toContainText(/Licht\s*An/);
    await page.goto("/#/overview", { waitUntil: "domcontentloaded" });
    await page.getByText(/\d Regeln inaktiv/).click();
    await expect(page.getByText("inaktiv · alle Geräte online")).toBeVisible();
  });

  test("a field nobody changed is not sent and nothing is written", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    let writes = 0;
    await page.route("**/api/runtime/system", (route) => {
      writes += 1;
      return route.fulfill({ json: { updated: true } });
    });
    await openModern(page, "#/control");
    const form = page.locator('form[data-endpoint="/api/runtime/system"]');
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form).toContainText("Nothing to save");
    expect(writes).toBe(0);
  });

  test("a stored value that changes under an untouched card is shown and never written back", async ({ page }) => {
    await page.clock.install();
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    let changedElsewhere = false;
    await page.route("**/api/runtime", async (route) => {
      const response = await route.fetch();
      const runtime = await response.json();
      if (changedElsewhere) {
        runtime.system.max_total_power = 600;
        runtime.devices.WR1.enabled = false;
      }
      await route.fulfill({ response, json: runtime });
    });
    const sent = [];
    await page.route(/\/api\/runtime\/(system|device\/WR1)$/, (route) => {
      sent.push(route.request().postDataJSON());
      return route.fulfill({ json: { updated: true } });
    });
    await openModern(page, "#/control");
    const system = page.locator('form[data-endpoint="/api/runtime/system"]');
    const device = page.locator('form[data-endpoint="/api/runtime/device/WR1"]');
    await expect(system.locator('input[name="max_total_power"]')).toHaveValue("800");
    await device.locator('input[name="pv_priority_factor"]').fill("3");

    changedElsewhere = true;
    await page.clock.fastForward(31_000);
    await expect(system.locator('input[name="max_total_power"]')).toHaveValue("600");
    await expect(device.locator('input[name="enabled"]')).not.toBeChecked();
    await expect(device.locator('input[name="pv_priority_factor"]')).toHaveValue("3");

    await system.locator('input[name="loop_interval"]').fill("7");
    await system.getByRole("button", { name: "Save" }).click();
    await device.getByRole("button", { name: "Save" }).click();
    await expect.poll(() => sent).toEqual([{ loop_interval: 7 }, { pv_priority_factor: 3 }]);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("a schedule rule is checked by the EMS before it can be saved", async ({ page }, testInfo) => {
    await clearScheduleRules(page.request);
    const name = `Evening cap ${testInfo.project.name} ${Date.now()}`;
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await openModern(page, "#/schedule");
    await page.getByRole("button", { name: "New rule" }).click();
    await expect(page.getByTestId("schedule-save")).toBeDisabled();
    await page.getByLabel("Name").fill(name);
    await page.getByRole("spinbutton", { name: "Set to", exact: true }).fill("600");
    await page.getByRole("spinbutton", { name: "Then set to" }).fill("800");
    await expect(page.getByTestId("schedule-preview")).not.toContainText("Checking");
    await expect(page.getByTestId("schedule-save")).toBeEnabled();
    const [request] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/schedule/rules") && sent.method() === "POST"),
      page.getByTestId("schedule-save").click(),
    ]);
    const body = request.postDataJSON();
    expect(body.rule.name).toBe(name);
    expect(body.rule.action).toEqual({ id: "total_output_limit", value: 600, end_value: 800 });
    await expect(page.locator("[data-rule]").filter({ hasText: name })).toBeVisible();
  });

  test("a session that ends on a screen nobody touches takes the operator page with it", async ({ page }) => {
    await page.clock.install();
    let session = SIGNED_IN;
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: session }));
    await openModern(page, "#/logs");
    await expect(page.getByTestId("logs-output")).toBeVisible();
    session = { auth_configured: true, authenticated: false, write_mode_available: true, write_mode_active: false };
    await page.clock.fastForward(61_000);
    await expect(page.getByTestId("logs-output")).toHaveCount(0);
    await expect(page.locator("#content").getByText("Sign in to see this page.")).toBeVisible();
  });

  test("Clear empties the log view, the EMS keeps its log", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await openModern(page, "#/logs");
    const output = page.getByTestId("logs-output");
    await expect(output).toContainText("control_cycle");
    await page.getByRole("button", { name: "Clear" }).click();
    await expect(output).toContainText("No log lines");
  });

  test("a sign-out the server refuses says so and leaves the session as it is", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await page.route("**/api/auth/logout", (route) => route.fulfill({ status: 500, json: { error: "internal_error" } }));
    await openModern(page);
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("alert")).toHaveText("Sign-out failed");
    await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  });

  test("an on/off rule opens in the editor with the value it holds", async ({ page }) => {
    await clearScheduleRules(page.request);
    const tomorrow = new Date(Date.now() + 86_400_000).toISOString().slice(0, 10);
    const created = await page.request.post("/api/schedule/rules", {
      headers: { "X-CSRF-Token": SIGNED_IN.csrf_token },
      data: {
        rule: {
          name: "Winter off",
          target: { scope: "system" },
          action: { id: "winter_mode", value: false },
          when: { start: `${tomorrow}T06:00` },
        },
      },
    });
    expect(created.status()).toBe(201);
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    await openModern(page, "#/schedule");
    await page.locator("[data-rule]").filter({ hasText: "Winter off" }).getByRole("button", { name: "Edit" }).click();
    await expect(page.getByRole("combobox", { name: "Set to", exact: true })).toHaveValue("false");
  });
});

test.describe("Modern dashboard: About & licenses", () => {
  test("the page names the license, the community notice and every component it is built from", async ({ page }) => {
    await openModern(page);
    await page.getByTestId("nav-about").click();
    await expect(page).toHaveURL(/#\/about$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("About & licenses");
    await expect(page.getByTestId("about-license")).toContainText("GNU Affero General Public License");
    await expect(page.getByTestId("about-license")).toContainText("WITHOUT ANY WARRANTY");
    await expect(page.getByTestId("about-community")).toContainText("it is not a Zendure product");
    await expect(page.getByTestId("about-discussions")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/discussions");
    await expect(page.getByTestId("about-chat-link")).toHaveAttribute("href", "https://matrix.to/#/#ems-solarflow-api-control:matrix.org");
    await expect(page.getByTestId("about-chat-element")).toHaveAttribute("href", "https://app.element.io/#/room/#ems-solarflow-api-control:matrix.org");
    await expect(page.getByTestId("about-chat-guide")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/community-chat.html");
    await expect(page.getByTestId("about-chat-qr")).toBeVisible();
    await expect.poll(() => page.getByTestId("about-chat-qr").evaluate((image) => image.complete && image.naturalWidth > 0)).toBe(true);
    await expect(page.getByTestId("about-issues")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/issues");
    await expect(page.getByTestId("about-device-report")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/issues/new?template=device_compatibility_report.yml");
    await expect(page.getByTestId("about-supported-setups")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/supported-setups.html");
    await expect(page.getByTestId("about-source")).toHaveAttribute("href", /^https:\/\/github\.com\/basecubedev\/ems-solarflow-api-control\/tree\/\S+$/);
    const notices = page.getByTestId("about-notices");
    for (const name of ["clsx", "svelte", "Inter", "Lucide", "uPlot"]) {
      await expect(notices.getByTestId("about-notice").filter({ hasText: name })).toHaveCount(1);
    }
    await expect(page.getByText("could not be read")).toHaveCount(0);
    await notices.getByTestId("about-notice").filter({ hasText: "uPlot" }).click();
    await expect(notices.locator("details[open] pre")).toContainText("Leon Sorokin");
  });
});

test.describe("Modern dashboard: help", () => {
  test("Help in the top bar offers the chat, a question, a problem and the documentation, and leads to the support bundle", async ({ page }) => {
    await openModern(page);
    await page.getByTestId("help-button").click();
    const panel = page.getByTestId("help-panel");
    await expect(panel.getByText("Need help?")).toBeVisible();
    await expect(panel.getByTestId("help-chat-link")).toHaveAttribute("href", "https://matrix.to/#/#ems-solarflow-api-control:matrix.org");
    await expect.poll(() => panel.getByTestId("help-chat-qr").evaluate((image) => image.complete && image.naturalWidth > 0)).toBe(true);
    await expect(panel.getByTestId("help-question")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/discussions");
    await expect(panel.getByTestId("help-problem")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/issues/new/choose");
    await expect(panel.getByTestId("help-docs")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control");
    await expect(panel.getByTestId("help-page")).toContainText("Overview in the user guide");
    await expect(panel.getByTestId("help-page")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/dashboard/overview.html");
    await expect(panel.getByTestId("help-glossary")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/glossary.html");
    await expect(panel.getByTestId("help-support")).toContainText("Support bundle");
    await panel.getByTestId("help-support").click();
    await expect(page).toHaveURL(/#\/diagnose$/);
    await expect(panel).toBeHidden();
  });

  test("on the Control page, Help and the cards lead to the user guide's chapters on it", async ({ page }) => {
    await openModern(page);
    await page.locator(".sidebar").getByRole("link", { name: "Control" }).click();
    await expect(page).toHaveURL(/#\/control$/);
    const pipeline = page.getByTestId("guide-control.pipeline");
    await expect(pipeline).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/dashboard/control.html#how-the-target-is-made");
    await expect(pipeline).toHaveAttribute("target", "_blank");
    await expect(pipeline).toHaveAccessibleName("Open the guide: How the target is made");
    await page.getByTestId("help-button").click();
    await expect(page.getByTestId("help-panel").getByTestId("help-page")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/dashboard/control.html");
  });

  test("on a low screen, the panel scrolls, so its last way is still reached", async ({ page }) => {
    await page.setViewportSize({ width: 844, height: 390 });
    await openModern(page);
    await page.getByTestId("help-button").click();
    const panel = page.getByTestId("help-panel");
    const box = await panel.boundingBox();
    expect(box!.y + box!.height).toBeLessThanOrEqual(390);
    await panel.getByTestId("help-support").click();
    await expect(page).toHaveURL(/#\/diagnose$/);
  });

  test("on a phone, Help keeps its name without its word and offers the chat's link without its code", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await openModern(page);
    const button = page.getByRole("button", { name: "Help", exact: true });
    await expect(button.getByText("Help")).toBeHidden();
    await button.click();
    const panel = page.getByTestId("help-panel");
    await expect(panel.getByTestId("help-chat-link")).toBeVisible();
    await expect(panel.getByTestId("help-chat-qr")).toBeHidden();
  });
});

test.describe("Modern dashboard: a page an update made out of date @smoke", () => {
  const FIRST = { version: "dev-feat-reload", revision: "a".repeat(40), build_id: "1", build_serial: 1, channel: "dev" };
  const NEXT = { ...FIRST, revision: "b".repeat(40), build_id: "2" };
  const WAIT_MS = 1_000;

  async function served(page, first: object | null = FIRST) {
    const current: { build: object | null } = { build: first };
    await page.route("**/build.json", (route) =>
      current.build === null ? route.fulfill({ status: 503, body: "" }) : route.fulfill({ json: current.build, headers: { "cache-control": "no-store" } }),
    );
    await page.clock.install();
    return current;
  }

  async function paused(page) {
    await page.evaluate(() => {
      globalThis.oldPage = true;
    });
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 60_000));
  }

  async function checked(page) {
    await Promise.all([page.waitForResponse("**/build.json"), page.evaluate(() => globalThis.dispatchEvent(new Event("focus")))]);
    await page.evaluate(() => new Promise((resolve) => queueMicrotask(() => resolve(null))));
  }

  async function stillOldAfter(page, ms: number) {
    await page.clock.runFor(ms);
    return page.evaluate(() => globalThis.oldPage === true);
  }

  async function reloadedBy(page, step: () => Promise<unknown>) {
    await Promise.all([page.waitForEvent("load"), step()]);
    await expect(page.getByTestId("nav-version")).toHaveText(/bbbbbbb$/);
    expect(await page.evaluate(() => globalThis.oldPage === true)).toBe(false);
  }

  test("loads again at once when the build changed while nothing is being edited, and not while it is the same", async ({ page }) => {
    const current = await served(page);
    await openModern(page, "#/overview");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    await paused(page);
    await checked(page);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);

    current.build = NEXT;
    await reloadedBy(page, () => page.evaluate(() => globalThis.dispatchEvent(new Event("focus"))));
    await expect(page.getByTestId("update-notice")).toHaveCount(0);
  });

  test("waits while a field is open, says so in the top bar, and loads again once the field is left", async ({ page }) => {
    const current = await served(page);
    await openModern(page, "#/analytics");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    const field = page.locator('input[type="datetime-local"]').first();
    await field.focus();
    await paused(page);

    current.build = NEXT;
    await checked(page);
    const notice = page.locator("header.topbar").getByTestId("update-notice");
    await expect(notice).toHaveText("New version");
    await expect(notice).toHaveAttribute("title", /A new version is installed/);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);
    await expect(field).toBeFocused();

    await reloadedBy(page, async () => {
      await field.blur();
      await page.clock.runFor(WAIT_MS);
    });
  });

  test("waits while a schedule rule is being written, though no field holds the cursor, and loads again once it is cancelled", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    const current = await served(page);
    await openModern(page, "#/schedule");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    await page.getByRole("button", { name: "New rule" }).click();
    await page.getByLabel("Name").fill("Evening cap");
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await paused(page);

    current.build = NEXT;
    await checked(page);
    await expect(page.getByTestId("update-notice")).toBeVisible();
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);
    await expect(page.getByLabel("Name")).toHaveValue("Evening cap");

    await reloadedBy(page, async () => {
      await page.getByRole("button", { name: "Cancel" }).click();
      await page.clock.runFor(WAIT_MS);
    });
  });

  test("waits while a restore is being prepared with a password, and loads again once the password is gone", async ({ page }) => {
    await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
    const current = await served(page);
    await openModern(page, "#/maintenance");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    const password = page.getByLabel("Password (encrypted backups only)");
    await password.fill("backup-secret");
    await password.blur();
    await paused(page);

    current.build = NEXT;
    await checked(page);
    await expect(page.getByTestId("update-notice")).toBeVisible();
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);

    await reloadedBy(page, async () => {
      await password.fill("");
      await password.blur();
      await page.clock.runFor(WAIT_MS);
    });
  });

  test("a build file that did not answer at first is read again, and the build it then names is the page's own", async ({ page }) => {
    const current = await served(page, null);
    await openModern(page, "#/overview");
    await expect(page.getByTestId("nav-version")).toHaveCount(0);
    await paused(page);
    current.build = FIRST;
    await checked(page);
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);

    current.build = NEXT;
    await reloadedBy(page, () => page.evaluate(() => globalThis.dispatchEvent(new Event("focus"))));
  });

  test("a build file that later names nothing or does not answer leaves the page as it is", async ({ page }) => {
    const current = await served(page);
    await openModern(page, "#/overview");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    await paused(page);
    for (const build of [{}, null]) {
      current.build = build;
      await checked(page);
      expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);
    }
    await expect(page.getByTestId("update-notice")).toHaveCount(0);
  });

  test("a build file that names no build never reloads the page", async ({ page }) => {
    const current = await served(page, {});
    await openModern(page, "#/overview");
    await paused(page);
    current.build = NEXT;
    await page.evaluate(() => globalThis.dispatchEvent(new Event("focus")));
    expect(await stillOldAfter(page, 3 * 10_000)).toBe(true);
    await expect(page.getByTestId("update-notice")).toHaveCount(0);
  });
});

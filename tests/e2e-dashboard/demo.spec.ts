// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The dashboard demo as the documentation website serves it: under
// /ems-solarflow-api-control/dashboard-demo/, built and served by
// scripts/build_dashboard_demo.py --serve (playwright.dashboard.config.ts).
// A reader clicks through it like the real dashboard; nothing is saved.
import { test, expect } from "@playwright/test";

const DEMO = process.env.EMS_DASHBOARD_DEMO_URL!;

test.describe("Dashboard demo on the documentation website", () => {
  test.beforeEach(async ({ page }, info) => {
    if (info.title.startsWith("without its sample data")) return;
    await page.goto(DEMO);
    await expect(page.getByTestId("energy-flow")).toBeVisible();
  });

  test("the note says it is a demo of the dashboard only, and the page shows a regulating system", async ({ page }) => {
    const note = page.getByTestId("demo-note");
    await expect(note).toContainText("Demo with sample data. Nothing you change is saved.");
    await expect(note).toContainText("Only the EMS dashboard is in the demo, not the Admin console.");
    await expect(page.getByTestId("demo-scenario")).toHaveCount(0);
    await expect(page.getByTestId("demo-install")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/first-day.html");
    await expect(page.getByText("All normal")).toBeVisible();
    await expect(page.getByText("EMS regulating · 2 of 2 devices online")).toBeVisible();
  });

  test("the reader clicks through to the Control page and its schedules, which hold the examples", async ({ page }) => {
    await page.locator(".sidebar").getByRole("link", { name: "Control" }).click();
    await expect(page).toHaveURL(/#\/control$/);
    await expect(page.getByText("What the EMS is doing now")).toBeVisible();
    await page.locator(".sidebar").getByRole("link", { name: "Schedule" }).click();
    await expect(page).toHaveURL(/#\/schedule$/);
    await expect(page.getByText("Evening: at most 600 W").first()).toBeVisible();
    await expect(page.getByText("Clock not trusted")).toHaveCount(0);
  });

  test("a change is refused in words and the reader stays signed in", async ({ page }) => {
    await page.locator(".sidebar").getByRole("link", { name: "Schedule" }).click();
    await page.getByRole("button", { name: "Pause all" }).click();
    await expect(page.locator("main").getByText("This is a demo: nothing is saved.")).toBeVisible();
    const notice = page.getByTestId("notices").getByTestId("notice");
    await expect(notice).toContainText("This is a demo: nothing is saved.");
    await expect(notice).toHaveAttribute("data-tone", "info");
    await expect(page.getByRole("button", { name: "Pause all" })).toBeVisible();
    await expect(page.getByTestId("sign-out")).toBeVisible();
  });

  test("at the start WR2 charges from WR1's PV, and the live values move with the day", async ({ page }) => {
    await expect(page.getByText("Charging +").first()).toBeVisible();
    const flow = page.getByTestId("energy-flow");
    const first = await flow.innerText();
    await expect.poll(async () => (await flow.innerText()) !== first, { timeout: 30_000 }).toBe(true);
  });

  test("the note sits above the page without covering the top bar or the menus it opens", async ({ page }) => {
    const note = await page.getByTestId("demo-note").boundingBox();
    const topbar = await page.locator(".topbar").boundingBox();
    expect(topbar!.y).toBeGreaterThanOrEqual(note!.y + note!.height - 1);
    await page.getByTestId("appearance-button").click();
    const menu = await page.getByTestId("appearance").boundingBox();
    expect(menu!.y).toBeGreaterThanOrEqual(note!.y + note!.height);
  });

  test("on a phone the note scrolls away with the page, and the menus open where the real dashboard opens them", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const note = page.getByTestId("demo-note");
    await page.getByTestId("appearance-button").click();
    const atTop = (await page.getByTestId("appearance").boundingBox())!;
    const noteBox = (await note.boundingBox())!;
    expect(atTop.y).toBeGreaterThanOrEqual(noteBox.y + noteBox.height);
    await page.keyboard.press("Escape");
    await page.mouse.wheel(0, 600);
    await expect.poll(async () => { const box = (await note.boundingBox())!; return box.y + box.height; }).toBeLessThanOrEqual(0);
    expect((await page.locator(".topbar").boundingBox())!.y).toBeLessThanOrEqual(1);
    await page.getByTestId("appearance-button").click();
    await expect.poll(async () => Math.round((await page.getByTestId("appearance").boundingBox())!.y)).toBe(64);
  });

  test("the build file an installed system carries is never asked for", async ({ page }) => {
    const asked: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/build.json")) asked.push(request.url());
    });
    await page.reload();
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await page.locator(".sidebar").getByRole("link", { name: "Control" }).click();
    expect(asked).toEqual([]);
  });

  test("the reader signs out and in again, on the page only", async ({ page }) => {
    await page.getByTestId("sign-out").click();
    await expect(page.getByTestId("sign-in")).toBeVisible();
    await page.getByTestId("sign-in").click();
    await page.locator("#login-password").fill("anything");
    await page.locator("#login-password").press("Enter");
    await expect(page.getByTestId("sign-out")).toBeVisible();
  });

  test("a backup's details are shown, and the schedule editor's preview says it needs a running EMS", async ({ page }) => {
    await page.locator(".sidebar").getByRole("link", { name: "Maintenance" }).click();
    await page.getByRole("button", { name: "Details" }).first().click();
    await expect(page.getByText("Provenance of ems-config-manual-2026-06-29-201500.tar.gz")).toBeVisible();
    await expect(page.getByText("No manifest available.")).toHaveCount(0);
    await expect(page.getByText("Not in the demo")).toHaveCount(0);
    await page.locator(".sidebar").getByRole("link", { name: "Schedule" }).click();
    await page.getByRole("button", { name: "New rule" }).click();
    await expect(page.getByTestId("schedule-preview")).toContainText("Not in the demo: this needs a running EMS.");
  });

  test("without its sample data the page says so instead of staying blank", async ({ page }) => {
    await page.route("**/demo-data/day.json", (route) => route.fulfill({ status: 404, body: "" }));
    await page.goto(DEMO);
    await expect(page.getByTestId("demo-note")).toContainText("The demo could not load its sample data.");
  });

  test("the note follows the language the reader picks", async ({ page }) => {
    await page.getByTestId("appearance-button").click();
    await page.getByTestId("appearance").getByRole("button", { name: "DE", exact: true }).click();
    await expect(page.getByTestId("demo-note")).toContainText("Die Demo zeigt nur das EMS-Dashboard, nicht die Admin-Konsole.");
  });
});

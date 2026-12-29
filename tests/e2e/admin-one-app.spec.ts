// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The console is the product's one address: the dashboard's pages and its own
// in one menu. The dashboard's pages read the EMS through the console -- here
// the dashboard preview server, which playwright.config.ts starts beside the
// test-mode Admin -- and are readable signed out; the console's pages and the
// dashboard's operator pages need the console's sign-in, the only one. That
// the console vouches for its operator to a real EMS, and only through its
// socket, is held by tests/test_ems_forwarding.py; the preview server takes it
// as given.
import { expect, test, ADMIN_PASSWORD } from "./fixtures/admin";
import { request as apiRequest, type Page } from "@playwright/test";

async function installConfig(baseURL: string | undefined) {
  const ctx = await apiRequest.newContext({ baseURL });
  const login = await ctx.post("/api/admin/auth/login", { data: { password: ADMIN_PASSWORD } });
  const { csrf_token: csrf } = await login.json();
  const seeded = await ctx.post("/api/admin/test/seed", { headers: { "X-CSRF-Token": csrf }, data: { scenario: "mixed_transports" } });
  expect(seeded.ok()).toBeTruthy();
  await ctx.post("/api/admin/auth/logout", { headers: { "X-CSRF-Token": csrf } });
  await ctx.dispose();
}

async function signIn(page: Page) {
  await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
  await page.fill("#admin-password", ADMIN_PASSWORD);
  await page.getByTestId("sign-in-submit").click();
  await expect(page.locator(".app")).toBeVisible();
}

test.describe("One app for the dashboard and the console", { tag: ["@authority"] }, () => {
  test("signed out, the address opens the dashboard; a console page asks for the sign-in and lets the reader go back", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    const menu = page.locator("aside.sidebar nav");
    await expect(menu.getByText("Dashboard", { exact: true })).toBeVisible();
    await expect(menu.getByText("Admin", { exact: true })).toBeVisible();
    await expect(menu.locator('a[data-page="status"] .lock')).toBeVisible();
    await expect(menu.locator('a[data-page="energy"] .lock')).toHaveCount(0);

    await menu.locator('a[data-page="status"]').click();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await expect(page.getByTestId("sign-in-or")).toBeVisible();
    await expect(page.getByTestId("sign-in-continue").locator(".icon-tile")).toBeVisible();
    await expect(page.getByTestId("sign-in-continue")).toContainText("View the dashboard");
    await expect(page.getByTestId("sign-in-continue")).toContainText("no password needed");
    await page.getByTestId("sign-in-continue").click();
    await expect(page).toHaveURL(/#\/overview$/);
    await expect(page.getByTestId("energy-flow")).toBeVisible();
  });

  test("a sign-in opened on a dashboard page closes with one click on View the dashboard after the reader went on to a console page", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await page.locator("header").getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await page.goto("/#/status");
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await page.getByTestId("sign-in-continue").click();
    await expect(page).toHaveURL(/#\/overview$/);
    await expect(page.getByTestId("sign-in-screen")).toHaveCount(0);
    await expect(page.getByTestId("energy-flow")).toBeVisible();
  });

  test("one sign-in opens the console's pages and the dashboard's operator pages", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/#/status");
    await signIn(page);
    await expect(page.getByTestId("health-state")).toBeVisible();
    await page.locator('aside.sidebar a[data-page="schedule"]').click();
    await expect(page.getByRole("button", { name: "New rule" })).toBeVisible();
    await expect(page.locator(".content")).not.toContainText("Sign in to see this page.");
    await expect(page.locator('aside.sidebar a[data-page="schedule"] .lock')).toHaveCount(0);
  });

  test("an installation without an EMS says so on the dashboard's pages and leads to the assistant", async ({ page }) => {
    await page.goto("/");
    const unavailable = page.getByTestId("ems-unavailable");
    await expect(unavailable).toHaveAttribute("data-state", "ems_not_configured");
    await page.getByTestId("ems-unavailable-next").click();
    await expect(page).toHaveURL(/#\/assistant$/);
    await signIn(page);
    await expect(page.locator(".app")).toBeVisible();
  });

  test("an address that names no page opens the first one, and the removed Classic addresses answer nothing", async ({ page, request, seedAdminScenario }) => {
    await page.goto("/#/status");
    await signIn(page);
    await page.goto("/#maintenance-upgrade");
    await expect(page.getByTestId("ems-unavailable")).toHaveAttribute("data-state", "ems_not_configured");
    await expect(page.getByTestId("ems-unavailable-next")).toHaveAttribute("href", "#/assistant");
    await expect(page.locator("aside.sidebar a[data-page='overview']")).toHaveCount(0);
    await seedAdminScenario("mixed_transports");
    await page.reload();
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await expect(page.locator("aside.sidebar a[data-page]").first()).toHaveAttribute("aria-current", "page");
    expect((await request.get("/classic/")).status()).toBe(404);
  });

  test("signed out, a dashboard page's sign-in is the console's, and the menu's sign-out ends it for every page and leads to the Overview", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/#/schedule");
    await expect(page.locator(".content").getByRole("button", { name: "Sign in" })).toBeVisible();
    await page.locator(".content").getByRole("button", { name: "Sign in" }).click();
    await signIn(page);
    await expect(page.getByRole("button", { name: "New rule" })).toBeVisible();
    await expect(page.locator('aside.sidebar a[data-page="schedule"] .lock')).toHaveCount(0);

    await page.getByTestId("sign-out").click();
    await expect(page).toHaveURL(/#\/overview$/);
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await expect(page.locator('aside.sidebar a[data-page="schedule"] .lock')).toBeVisible();
  });

  for (const from of ["status", "overview"]) {
    test(`on a phone, signing out from the More sheet on ${from} closes it on the Overview`, async ({ page, baseURL }) => {
      await installConfig(baseURL);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto("/#/status");
      await signIn(page);
      if (from === "overview") {
        await page.goto("/#/overview");
        await expect(page.getByTestId("energy-flow")).toBeVisible();
      }
      await page.getByTestId("nav-more").click();
      await page.getByTestId("sheet-sign-out").click();
      await expect(page).toHaveURL(/#\/overview$/);
      await expect(page.getByRole("dialog", { name: "More" })).toBeHidden();
      await expect(page.getByTestId("sign-in-screen")).toHaveCount(0);
      await expect(page.getByTestId("nav-more")).toBeFocused();
    });
  }

  test("on a phone, a sign-out the server refuses keeps the sheet open on its page and says so", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/#/status");
    await signIn(page);
    await page.route("**/api/admin/auth/logout", (route) => route.fulfill({ status: 500, json: { error: "internal_error" } }));
    await page.getByTestId("nav-more").click();
    await page.getByTestId("sheet-sign-out").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await expect(sheet.getByRole("alert")).toBeVisible();
    await expect(sheet).toBeVisible();
    await expect(page).toHaveURL(/#\/status$/);
    await expect(page.getByTestId("sign-in-screen")).toHaveCount(0);
  });

  test("the switched-off forecast leads straight to its own section in the settings, its switch in hand", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.route("**/api/forecast", (route) => route.fulfill({ json: { enabled: false, placed: false, status: null } }));
    await page.goto("/#/forecast");
    const open = page.getByTestId("forecast-gate-open");
    await expect(open).toHaveText("Switch on in the settings");
    await expect(open).toHaveAttribute("href", "#/settings/features/forecast");
    await expect(page.getByTestId("forecast-gate-path")).toHaveCount(0);
    await open.click();
    await expect(page).toHaveURL(/#\/settings\/features\/forecast$/);
    await signIn(page);
    const forecast = page.locator('[data-section="forecast"]');
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "true");
    await expect(forecast.locator(".head").getByRole("switch")).toBeFocused();
    await expect(forecast.getByRole("searchbox")).toBeVisible();
    await expect(page.locator('[data-section="influxdb"] .summary')).toHaveAttribute("aria-expanded", "false");
  });

  test("on a phone, the forecast without its place leads to its section clear of the top bar, and switched on there it opens on the place search", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.setViewportSize({ width: 390, height: 800 });
    await page.route("**/api/forecast", (route) => route.fulfill({ json: { enabled: true, placed: false, status: { state: "location_missing" } } }));
    await page.goto("/#/forecast");
    const open = page.getByTestId("forecast-gate-open");
    await expect(open).toHaveText("Enter the place");
    await expect(open).toHaveAttribute("href", "#/settings/features/forecast");
    await open.click();
    await signIn(page);
    const forecast = page.locator('[data-section="forecast"]');
    const toggle = forecast.locator(".head").getByRole("switch");
    await expect(toggle).toBeFocused();
    const uncovered = await toggle.evaluate((element) => {
      const box = element.getBoundingClientRect();
      const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      return Boolean(hit?.closest('[data-section="forecast"]'));
    });
    expect(uncovered).toBe(true);
    await toggle.check();
    await expect(page.getByTestId("section-missing-forecast")).toHaveText("Place missing");
    await expect(forecast.getByRole("searchbox")).toBeInViewport();
  });

  test("a browser new to the console meets the one app without its notice, and remembers that", async ({ browser, baseURL }) => {
    await installConfig(baseURL);
    const context = await browser.newContext({ baseURL });
    const fresh = await context.newPage();
    await fresh.goto("/");
    await expect(fresh.locator("aside.sidebar nav")).toBeVisible();
    await expect(fresh.getByTestId("one-app-notice")).toHaveCount(0);
    await expect.poll(() => fresh.evaluate(() => localStorage.getItem("ems-admin.oneAppSeen"))).toBe("1");
    await fresh.evaluate(() => localStorage.setItem("ems-modern.lang", "en"));
    await fresh.reload();
    await expect(fresh.locator("aside.sidebar nav")).toBeVisible();
    await expect(fresh.getByTestId("one-app-notice")).toHaveCount(0);
    await context.close();
  });

  test("a browser new to the console that picks a language on the sign-in and comes back is not told either", async ({ browser, baseURL }) => {
    await installConfig(baseURL);
    const context = await browser.newContext({ baseURL });
    const page = await context.newPage();
    await page.goto("/#/status");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    await page.getByTestId("sign-in-screen").getByRole("button", { name: "DE", exact: true }).click();
    await expect.poll(() => page.evaluate(() => localStorage.getItem("ems-modern.lang"))).toBe("de");
    await page.reload();
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    await page.fill("#admin-password", ADMIN_PASSWORD);
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("overview-tiles")).toBeVisible();
    await expect(page.getByTestId("one-app-notice")).toHaveCount(0);
    await page.reload();
    await expect(page.getByTestId("overview-tiles")).toBeVisible();
    await expect(page.getByTestId("one-app-notice")).toHaveCount(0);
    await context.close();
  });

  test("a browser that knew the console meets the notice once, and not while nothing is installed", async ({ browser, baseURL }) => {
    const before = await browser.newContext({ baseURL });
    await before.addInitScript(() => localStorage.setItem("ems-modern.lang", "en"));
    const empty = await before.newPage();
    await empty.goto("/");
    await expect(empty.getByTestId("ems-unavailable")).toHaveAttribute("data-state", "ems_not_configured");
    await expect(empty.getByTestId("one-app-notice")).toHaveCount(0);
    await empty.goto("/#/status");
    await signIn(empty);
    await expect(empty.getByTestId("start-setup")).toBeVisible();
    await expect(empty.getByTestId("one-app-notice")).toHaveCount(0);
    await empty.reload();
    await expect(empty.getByTestId("start-setup")).toBeVisible();
    await expect(empty.getByTestId("one-app-notice")).toHaveCount(0);
    expect(await empty.evaluate(() => localStorage.getItem("ems-admin.oneAppSeen"))).toBeNull();
    await before.close();

    await installConfig(baseURL);
    const context = await browser.newContext({ baseURL });
    await context.addInitScript(() => localStorage.setItem("ems-modern.lang", "en"));
    const page = await context.newPage();
    const notice = page.getByTestId("one-app-notice");
    await page.goto("/");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await expect(notice).toContainText("Dashboard and Admin are one app now");
    await page.goto("/#/status");
    await signIn(page);
    await expect(notice).toContainText("Dashboard and Admin are one app now");
    await expect(notice).toContainText("old dashboard address");
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route("**/api/admin/auth/status", async (route) => { await held; await route.continue().catch(() => undefined); });
    await page.goto("/#/overview");
    await page.reload();
    await expect(page.locator("aside.sidebar nav")).toBeVisible();
    await expect(notice).toHaveCount(0);
    release();
    await page.unroute("**/api/admin/auth/status");
    await expect(notice).toContainText("Dashboard and Admin are one app now");
    await page.getByTestId("one-app-dismiss").click();
    await expect(notice).toHaveCount(0);
    await page.reload();
    await expect(page.locator("aside.sidebar nav")).toBeVisible();
    await expect(page.getByTestId("one-app-notice")).toHaveCount(0);
    await context.close();
  });

  test("the top bar names a live fault of the EMS over the installation's verdict, and leads to the Overview", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.route("**/api/admin/maintenance/overview", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.health = { ...(body.health || {}), findings: [] };
      await route.fulfill({ response, json: body });
    });
    await page.route("**/api/events", (route) => route.abort());
    await page.route("**/api/live", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.grid_power_valid = false;
      await route.fulfill({ response, json: body });
    });
    await page.goto("/#/status");
    await signIn(page);
    const pill = page.getByTestId("health-state");
    await expect(pill).toHaveAttribute("data-source", "ems");
    await expect(pill).toHaveText("Grid meter offline");
    await expect(pill).toHaveAttribute("href", "#/overview");
    await pill.click();
    await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", "fault");
    await page.unroute("**/api/live");
    await expect(page.getByTestId("kpi-status")).not.toHaveAttribute("data-level", "fault");
    await expect(pill).toHaveAttribute("data-source", "console");
    await expect(pill).toHaveText("All good");
    await expect(pill).toHaveAttribute("href", "#/status");
  });

  test("a console that cannot say whether it has an EMS asks the EMS as before", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    const asked: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === "/api/ui-config") asked.push(request.url());
    });
    await page.route("**/api/admin/ems/upstream", (route) => route.fulfill({ status: 500, json: { error: "internal_error" } }));
    await page.goto("/#/energy");
    await expect.poll(() => asked.length).toBeGreaterThan(0);
    await expect(page.locator('aside.sidebar a[data-page="energy"]')).toBeVisible();
    await expect(page.getByTestId("ems-unavailable")).toHaveCount(0);
    await expect(page.getByTestId("ems-interrupted")).toHaveCount(0);
  });

  test("an EMS that does not take the console's sign-in says why: older, or reached without its socket", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.route("**/api/ui-config", async (route) => {
      const response = await route.fetch();
      const { console_operator: _, ...older } = await response.json();
      await route.fulfill({ response, json: older });
    });
    await page.goto("/#/energy");
    await expect(page.getByTestId("ems-too-old")).toContainText("older than the console");
    await page.unroute("**/api/ui-config");
    await page.route("**/api/ui-config", async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), console_operator: false } });
    });
    await page.reload();
    await expect(page.getByTestId("ems-unlinked")).toContainText("socket file");
    await expect(page.getByTestId("ems-too-old")).toHaveCount(0);
    await page.unroute("**/api/ui-config");
    await page.reload();
    await expect(page.getByTestId("ems-too-old")).toHaveCount(0);
    await expect(page.getByTestId("ems-unlinked")).toHaveCount(0);
  });

  test("a dashboard page the EMS answered stays open while the EMS does not answer, and says so", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.clock.install();
    await page.goto("/#/status");
    await signIn(page);
    await page.locator('aside.sidebar a[data-page="schedule"]').click();
    await page.getByRole("button", { name: "New rule" }).click();
    await page.getByLabel("Name").fill("Kept while the EMS restarts");
    await page.route("**/api/ui-config", (route) => route.fulfill({ status: 502, json: { error: "ems_unreachable", message: "The EMS does not answer." } }));
    await page.clock.fastForward(16_000);
    await expect(page.getByTestId("ems-interrupted")).toHaveAttribute("data-state", "ems_unreachable");
    await expect(page.getByLabel("Name")).toHaveValue("Kept while the EMS restarts");
    await page.unroute("**/api/ui-config");
    await page.clock.fastForward(16_000);
    await expect(page.getByTestId("ems-interrupted")).toHaveCount(0);
    await expect(page.getByLabel("Name")).toHaveValue("Kept while the EMS restarts");
  });

  test("signed in, a runtime state that does not answer is named on the Control page and asked again", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    let failing = true;
    await page.route("**/api/runtime", (route) => (failing ? route.fulfill({ status: 503, json: { error: "unavailable" } }) : route.continue()));
    await page.goto("/#/status");
    await signIn(page);
    await page.locator('aside.sidebar a[data-page="control"]').click();
    await expect(page.getByText("The runtime state did not answer. Asking again…")).toBeVisible();
    failing = false;
    await expect(page.getByTestId("runtime-editor")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText("The runtime state did not answer. Asking again…")).toHaveCount(0);
  });

  test("the Control page's installation limit leads to the Safety settings that set it", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/#/status");
    await signIn(page);
    await page.locator('aside.sidebar a[data-page="control"]').click();
    const system = page.locator('form[data-endpoint="/api/runtime/system"]');
    await expect(system.getByText(/: the installation limit\. Change it in the Admin console under Safety\./)).toBeVisible({ timeout: 10_000 });
    await system.getByRole("link", { name: "Open Safety" }).click();
    await expect(page).toHaveURL(/#\/settings\/safety$/);
  });

  test("a browser too old for the app is told so instead of a blank page", async ({ page }) => {
    await page.addInitScript(() => {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).popover;
    });
    await page.goto("/");
    await expect(page).toHaveURL(/\/unsupported\.html$/);
    await expect(page.getByTestId("browser-too-old")).toContainText("Chrome or Edge 114");
  });
});

test.describe("One app: help on the sign-in and in the top bar", { tag: ["@smoke"] }, () => {
  test("the sign-in offers help under its form in the same card, below the language: the chat with its code, a question, a problem and the documentation", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.setViewportSize({ width: 1280, height: 860 });
    await page.goto("/#/status");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    const help = page.getByTestId("sign-in-help");
    await expect(help.getByRole("heading", { name: "Questions or ideas?" })).toBeVisible();
    await expect(help.getByTestId("help-chat-link")).toHaveAttribute("href", "https://matrix.to/#/#ems-solarflow-api-control:matrix.org");
    await expect(help.getByTestId("help-chat-element")).toHaveAttribute("href", "https://app.element.io/#/room/#ems-solarflow-api-control:matrix.org");
    await expect.poll(() => help.getByTestId("help-chat-qr").evaluate((image: HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true);
    await expect(help.getByTestId("help-question")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/discussions");
    await expect(help.getByTestId("help-problem")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/issues/new/choose");
    await expect(help.getByTestId("help-problem")).toHaveAttribute("target", "_blank");
    await expect(help.getByTestId("help-docs")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control");
    await expect(help.getByTestId("help-support")).toHaveCount(0);
    await expect(help.getByTestId("help-page")).toHaveCount(0);
    await expect(help.getByTestId("help-glossary")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/glossary.html");
    await expect(help.getByTestId("help-chat-link")).toHaveClass(/\bsecondary\b/);
    await expect(page.locator(".btn:not(.secondary)")).toHaveCount(1);
    const form = await page.getByTestId("sign-in-submit").boundingBox();
    const dashboard = await page.getByTestId("sign-in-continue").boundingBox();
    const about = await page.getByTestId("sign-in-about").boundingBox();
    const card = await help.boundingBox();
    expect(about!.y).toBeGreaterThan(dashboard!.y + dashboard!.height);
    expect(card!.y).toBeGreaterThan(about!.y + about!.height);
    expect(card!.x).toBeLessThanOrEqual(form!.x);
    expect(card!.x + card!.width).toBeGreaterThanOrEqual(form!.x + form!.width);
  });

  test("on a phone, the sign-in's help sits under the form with the chat's link and without its code", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/#/status");
    const help = page.getByTestId("sign-in-help");
    await expect(help.getByTestId("help-chat-link")).toBeVisible();
    await expect(help.getByTestId("help-chat-qr")).toBeHidden();
    const about = await page.getByTestId("sign-in-about").boundingBox();
    const card = await help.boundingBox();
    expect(card!.y).toBeGreaterThan(about!.y + about!.height);
  });

  test("Help in the top bar leads to the support bundle on Diagnostics, behind the console's sign-in", async ({ page, baseURL }) => {
    await installConfig(baseURL);
    await page.goto("/");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await page.getByTestId("help-button").click();
    const panel = page.getByTestId("help-panel");
    await expect(panel.getByTestId("help-chat-link")).toHaveAttribute("href", "https://matrix.to/#/#ems-solarflow-api-control:matrix.org");
    await expect(panel.getByTestId("help-page")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/dashboard/overview.html");
    await expect(panel.getByTestId("help-support")).toContainText("Support bundle");
    await panel.getByTestId("help-support").click();
    await expect(page).toHaveURL(/#\/diagnostics$/);
    await signIn(page);
    await expect(page).toHaveURL(/#\/diagnostics$/);
    await expect(page.getByRole("button", { name: "Support bundle" })).toBeVisible();
  });
});

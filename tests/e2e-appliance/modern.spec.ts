// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The Modern Appliance Manager at the root, against the deterministic test
// server. Every assertion waits on a locator or a response, never on a fixed
// timeout.
import { expect, test, type Page } from "@playwright/test";
import { PASSWORD, PUBLIC_KEY, resetAppliance } from "./helpers";

test.beforeEach(async ({ request }) => {
  await resetAppliance(request);
});

async function createPassword(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "create");
  await page.locator("#appliance-password").fill(PASSWORD);
  await page.locator("#appliance-password-confirm").fill(PASSWORD);
  await Promise.all([
    page.waitForResponse((response) => response.url().includes("/api/session/setup") && response.ok()),
    page.getByTestId("sign-in-submit").click(),
  ]);
  await expect(page.getByTestId("overview-hero")).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
}

async function open(page: Page, id: string) {
  await page.locator(`.sidebar a[data-page="${id}"]`).click();
  await expect(page.locator(`.sidebar a[data-page="${id}"]`)).toHaveAttribute("aria-current", "page");
}

/** Updates with its detail sections, which Basic folds away until they are asked for. */
async function openUpdates(page: Page) {
  await open(page, "updates");
  const toggle = page.getByTestId("update-details-toggle");
  if (await toggle.isVisible()) await toggle.click();
}

async function confirmPlan(page: Page) {
  await Promise.all([
    page.waitForResponse((response) => response.url().includes("/api/operations/confirm") && response.ok()),
    page.getByTestId("plan-confirm").click(),
  ]);
  await expect(page.getByTestId("plan-dialog")).toBeHidden();
}

async function settled(page: Page) {
  await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "succeeded", { timeout: 20_000 });
}

test.describe("the console at the root", () => {
  test("the address opens the console, and the removed Classic page and old addresses answer nothing", async ({ page, request }) => {
    await page.goto("/");
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await expect(page.getByTestId("sign-in-classic")).toHaveCount(0);
    for (const path of ["/classic/", "/classic/app.js", "/modern/"]) {
      expect((await request.get(path, { maxRedirects: 0 })).status(), path).toBe(404);
    }
    await page.goto("/?ui=classic");
    await expect(page).toHaveURL(/\/\?ui=classic$/);
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("ems-appliance-ui"))).toBeNull();
  });
});

async function signInHere(page: Page) {
  await page.goto("/");
  await page.locator("#appliance-password").fill(PASSWORD);
  await page.locator("#appliance-password-confirm").fill(PASSWORD);
  await page.getByTestId("sign-in-submit").click();
  await expect(page.getByTestId("overview-hero")).toBeVisible();
}

async function onPage(page: Page, id: string) {
  await expect(page.locator(`.sidebar a[data-page="${id}"]`)).toHaveAttribute("aria-current", "page");
}

test.describe("the home page", () => {
  test("a freshly flashed card with nothing else to report is ready to set up, not broken", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true, up_to_date: true });
    await signInHere(page);
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-kind", "bootstrap");
    await expect(page.getByTestId("health-state")).toHaveText("Ready to set up");
    await expect(page.getByTestId("health-state")).toHaveAttribute("data-tone", "ok");
    await expect(page.locator("section.card", { has: page.getByTestId("card-host") })).toContainText("Healthy");
    await expect(page.getByTestId("nav-mark-admin")).toHaveClass(/info/);
    await expect(page.getByTestId("first-start-plan")).toBeVisible();
  });

  test("a fresh appliance greets with the next steps, EMS Admin is the step to take, and the old assistant address opens it", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true });
    await signInHere(page);
    await expect(page).toHaveURL(/\/$/);
    await onPage(page, "overview");
    await expect(page.locator('.sidebar a[data-page="assistant"]')).toHaveCount(0);
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-kind", "bootstrap");
    await expect(page.getByTestId("overview-welcome")).toHaveText("Welcome to EMS SolarFlow");
    const steps = page.getByTestId("assistant-steps");
    await expect(steps.locator('[data-step="admin"]')).toHaveAttribute("data-state", "todo");
    await expect(steps.locator('[data-step="admin"]')).toHaveAttribute("aria-current", "step");
    await expect(steps.locator('[data-step="ems"]')).toHaveAttribute("data-state", "later");
    await expect(page.getByTestId("card-ems")).toHaveCount(0);
    await expect(page.getByTestId("card-admin")).toHaveCount(0);
    await expect(page.getByTestId("quick-admin")).toHaveCount(0);
    await expect(page.getByTestId("nav-mark-overview")).toHaveClass(/warning/);
    await expect(page.getByTestId("health-state")).toHaveText("Attention");
    await expect(page.getByTestId("nav-mark-admin")).toHaveClass(/info/);
    await expect(page.locator("section.card", { has: page.getByTestId("card-host") })).toContainText("Needs attention");
    await page.getByTestId("assistant-admin").click();
    await expect(page).toHaveURL(/\/#\/admin$/);
    await expect(page.getByTestId("admin-bootstrap-install")).toBeVisible();
    await page.goto("/#/assistant");
    await onPage(page, "overview");
    await expect(page.getByTestId("assistant-steps")).toBeVisible();
  });

  test("one click on a fresh card installs the latest stable EMS Admin and then opens it in this tab", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true, bootstrap_installs: true });
    await signInHere(page);
    const manager = new URL(page.url());
    await page.route((url) => url.port !== manager.port, (route) => route.fulfill({ contentType: "text/html", body: "<!doctype html><title>EMS Admin</title><h1>EMS Admin</h1>" }));
    await expect(page.getByTestId("first-start")).toContainText("latest stable EMS Admin");
    await expect(page.getByTestId("assistant-admin")).toHaveText("Choose a version");
    const plan = page.waitForRequest((sent) => sent.url().includes("/api/admin/plan-install"));
    await page.getByTestId("first-start-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "latest_stable", reinstall: false });
    await expect(page.getByTestId("plan-creates-deployment")).toContainText("docker-compose.admin.yml");
    await confirmPlan(page);
    await page.waitForURL((url) => url.port !== manager.port, { timeout: 30_000 });
    await expect(page.locator("h1")).toHaveText("EMS Admin");
    await page.goto(manager.href);
    await expect(page.getByTestId("operation-banner")).toHaveCount(0);
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-kind", "setup");
  });

  test("a first start whose install does not succeed stays here, says what happened and offers the button again", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true });
    await signInHere(page);
    await page.getByTestId("first-start-plan").click();
    await confirmPlan(page);
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", /^(failed_recoverable|failed_terminal|manual_action_required|rolled_back)$/, { timeout: 20_000 });
    await expect(page.getByTestId("first-start-waiting")).toHaveCount(0);
    await expect(page.getByTestId("first-start-plan")).toBeVisible();
    await expect(page).toHaveURL(/\/$/);
  });

  test("a first start whose plan is dropped opens nothing, and the version choice stays one click away", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true });
    await signInHere(page);
    await page.getByTestId("first-start-plan").click();
    await page.getByTestId("plan-cancel").click();
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("first-start-plan")).toBeEnabled();
    await page.getByTestId("assistant-admin").click();
    await expect(page).toHaveURL(/\/#\/admin$/);
    await expect(page.getByTestId("admin-bootstrap-plan")).toBeVisible();
  });

  test("an installed appliance without the EMS lists what is left, and each step leads to its page", async ({ page }) => {
    await signInHere(page);
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-kind", "setup");
    const steps = page.getByTestId("assistant-steps");
    await expect(steps.locator('[data-step="network"]')).toHaveAttribute("data-state", "done");
    await expect(steps.locator('[data-step="network"]')).toContainText("HomeNet");
    await expect(steps.locator('[data-step="admin"]')).toHaveAttribute("data-state", "done");
    await expect(steps.locator('[data-step="ems"]')).toHaveAttribute("data-state", "todo");
    await expect(steps.locator('[data-step="ems"]')).toHaveAttribute("aria-current", "step");
    await expect(steps.locator('[data-step="ems"]')).toContainText("its assistant finds your devices");
    await expect(page.getByTestId("assistant-open-admin")).toHaveAttribute("href", /^http:\/\/[^/]+:\d+\/$/);
    await expect(page.getByTestId("assistant-open-admin")).toHaveAttribute("target", "_blank");
    await expect(steps.locator('[data-step="updates"]')).toContainText("2 security updates are waiting.");
    await expect(steps.locator('[data-step="backup"]')).toHaveAttribute("data-state", "todo");
    await expect(page.getByTestId("card-admin")).toContainText("v1.0.0");
    await expect(page.getByTestId("nav-mark-overview")).toHaveClass(/warning/);
    for (const [testid, id] of [["assistant-updates", "updates"], ["assistant-access", "access"]]) {
      await page.evaluate(() => (globalThis.location.hash = "#/overview"));
      await page.getByTestId(testid).click();
      await onPage(page, id);
    }
  });

  test("a running EMS shows the verdict instead of the steps, and Basic leaves out the host internals Expert shows", async ({ page, request }) => {
    await resetAppliance(request, { ems_running: true });
    await signInHere(page);
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-kind", "running");
    await expect(page.getByTestId("overview-verdict")).toBeVisible();
    await expect(page.getByTestId("assistant-steps")).toHaveCount(0);
    await expect(page.locator("section.card", { has: page.getByTestId("card-ems") })).toContainText("Running");
    await expect(page.getByTestId("card-ems")).not.toContainText("ems-solarflow-api-control");
    await expect(page.getByTestId("card-admin")).not.toContainText("Container");
    await expect(page.getByTestId("card-docker")).toHaveCount(0);
    await expect(page.getByTestId("card-network")).toContainText("Local name");
    await expect(page.getByTestId("card-network")).not.toContainText("mDNS");
    await expect(page.getByTestId("card-updates")).not.toContainText("Package index");
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await expect(page.getByTestId("card-docker")).toBeVisible();
    await expect(page.getByTestId("card-ems")).toContainText("ems-solarflow-api-control");
    await expect(page.getByTestId("card-network")).toContainText("Local name (mDNS)");
    await expect(page.getByTestId("card-updates")).toContainText("Package index");
  });

  test("a saved backup key ends the optional step; without Docker the step leads to Diagnostics", async ({ page, request }) => {
    await resetAppliance(request, { authorized_keys: [PUBLIC_KEY], docker_missing: true });
    await signInHere(page);
    const steps = page.getByTestId("assistant-steps");
    await expect(steps.locator('[data-step="backup"]')).toHaveAttribute("data-state", "done");
    await expect(steps.locator('[data-step="admin"]')).toContainText("Docker does not run");
    await page.getByTestId("assistant-diagnostics").click();
    await onPage(page, "diagnostics");
    await open(page, "overview");
    await expect(page.locator(".card", { has: page.getByTestId("card-admin") }).locator(".status")).toHaveText("Unknown");
    await expect(page.locator(".card", { has: page.getByTestId("card-admin") })).not.toContainText("Missing");
  });
});

test.describe("signing in @smoke", () => {
  test("the first start creates the password, and a mismatch is refused", async ({ page }) => {
    await page.goto("/");
    await page.locator("#appliance-password").fill("one-secret");
    await page.locator("#appliance-password-confirm").fill("another-secret");
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("sign-in-error")).toContainText("do not match");
    await expect(page.locator("body")).not.toContainText("Raspberry Pi 5");
    await createPassword(page);
  });

  test("a wrong password is said in the reader's language", async ({ page, context }) => {
    await createPassword(page);
    await page.getByTestId("sign-out").click();
    await context.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await page.reload();
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    await page.locator("#appliance-password").fill("not-it");
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("sign-in-error")).toHaveText("Das Passwort ist nicht richtig.");
  });

  test("an expired session returns to the sign-in and says why", async ({ page, request }) => {
    await createPassword(page);
    await request.post("/api/test/reset", { data: { expire_sessions: true } });
    await page.getByTestId("refresh").click();
    await expect(page.getByTestId("sign-in-notice")).toContainText("session ended", { timeout: 15_000 });
  });

  test("a deleted password file does not offer the first-time setup again", async ({ page, request }) => {
    await resetAppliance(request, { confirmed_password: "the-previous-manager-password" });
    await page.goto("/");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "missing");
    await expect(page.getByTestId("sign-in-lead")).toContainText("password-reset");
    await expect(page.locator("#appliance-password-confirm")).toHaveCount(0);
  });
});

test.describe("the overview", () => {
  test("leads with a verdict and the finding, which opens the page that fixes it", async ({ page, request }) => {
    await resetAppliance(request, { ems_running: true });
    await createPassword(page);
    await expect(page.getByTestId("overview-verdict")).toHaveText("This appliance is running and needs a little attention.");
    const finding = page.locator('[data-code="security_updates_pending"]');
    await expect(finding).toContainText("2 packages have security updates available.");
    await finding.getByTestId("finding-open-updates").click();
    await expect(page.locator('.sidebar a[data-page="updates"]')).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("health-state")).toContainText("Attention");
  });

  test("security updates are one click from their plan, and the navigation marks Updates", async ({ page }) => {
    await createPassword(page);
    await expect(page.locator('.sidebar a[data-page="updates"]')).toHaveAttribute("aria-label", "Updates, needs attention");
    await page.getByTestId("quick-security-updates").click();
    await expect(page.getByRole("dialog")).toContainText("Install security updates");
    await expect(page.getByTestId("package-table")).toContainText("openssl");
  });

  test("a page opened from a link takes the focus", async ({ page, request }) => {
    await resetAppliance(request, { ems_running: true });
    await createPassword(page);
    await page.locator('[data-code="security_updates_pending"]').getByTestId("finding-open-updates").focus();
    await page.keyboard.press("Enter");
    await expect(page.locator(".sidebar a[data-page=\"updates\"]")).toHaveAttribute("aria-current", "page");
    await expect(page.locator("#content")).toBeFocused();
  });

  test("another Manager answering reloads the page from the address it decides on", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await page.route("**/api/status", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, appliance_version: "9.9.9" } });
    });
    const reload = page.waitForRequest((request) => request.isNavigationRequest() && new URL(request.url()).pathname === "/");
    await page.getByTestId("refresh").click();
    await reload;
    await expect(page).toHaveURL(/\/#\/updates$/);
    await expect(page.getByTestId("update-summary-manager")).toBeVisible();
  });

  test("a page that waited at the sign-in reloads when another Manager answers the sign-in", async ({ page }) => {
    await page.route("**/api/session", async (route) => {
      const response = await route.fetch().catch(() => null);
      const body = response && (await response.json().catch(() => null));
      if (!body) return;
      await route.fulfill({ response, json: { ...body, appliance_version: "0.1.0" } }).catch(() => undefined);
    });
    await createPassword(page);
    await page.getByTestId("sign-out").click();
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    await page.route("**/api/session/login", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, appliance_version: "9.9.9" } });
    });
    const reload = page.waitForRequest((request) => request.isNavigationRequest() && new URL(request.url()).pathname === "/");
    await page.locator("#appliance-password").fill(PASSWORD);
    await page.getByTestId("sign-in-submit").click();
    await reload;
    await expect.poll(() => new URL(page.url()).pathname).toBe("/");
  });

  test("the updates card does not call a failed update check up to date", async ({ page }) => {
    await page.route("**/api/status", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      const updates = { ...body.updates, security_count: 0, normal_count: 0, error: "update_check_failed" };
      await route.fulfill({ response, json: { ...body, updates } });
    });
    await createPassword(page);
    const state = page.getByTestId("overview-updates-state");
    await expect(state).toHaveText("The package counts are not an answer");
    await expect(page.locator(".card", { has: page.getByTestId("card-updates") })).not.toContainText("Up to date");
    await openUpdates(page);
    await expect(page.getByTestId("updates-security")).toContainText("Not certain");
    await expect(page.getByTestId("updates-security").locator(".tile-value")).toHaveText("—");
    await expect(page.getByTestId("updates-install-security")).toBeDisabled();
    await expect(page.getByTestId("update-summary-os").locator("dd").first()).toHaveText("—");
  });

  test("the link to EMS Admin keeps its place and the focus while the settings are read again", async ({ page }) => {
    await createPassword(page);
    const link = page.getByTestId("open-admin");
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute("target", "_blank");
    await link.focus();
    const settings = page.waitForResponse((response) => response.url().includes("/api/settings"));
    await page.getByTestId("refresh").dispatchEvent("click");
    await settings;
    await expect(link).toBeFocused();
  });

  test("a read of the held listings again leaves the controls on screen and the focus in them", async ({ page, request }) => {
    await resetAppliance(request, { manager_index: true });
    await createPassword(page);
    await open(page, "diagnostics");
    const source = page.getByTestId("log-source");
    await source.focus();
    const settings = page.waitForResponse((response) => response.url().includes("/api/settings"));
    await page.getByTestId("refresh").dispatchEvent("click");
    await settings;
    await expect(source).toBeFocused();

    await openUpdates(page);
    const version = page.getByTestId("manager-version");
    await version.focus();
    const sources = page.waitForResponse((response) => response.url().includes("/api/manager/sources"));
    await page.getByTestId("refresh").dispatchEvent("click");
    await sources;
    await expect(version).toBeFocused();
  });

  test("what a plan keeps is the appliance's English, marked as such", async ({ page, context }) => {
    await context.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await createPassword(page);
    await openUpdates(page);
    await page.getByTestId("update-admin-latest").click();
    const kept = page.getByTestId("plan-dialog").locator(".note", { hasText: "Bleibt erhalten:" });
    await expect(kept.locator('[lang="en"]')).toContainText("EMS");
  });

  test("after an install settles on Updates, the releases wait for the new status and are read once", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    const reads: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/admin/releases")) reads.push(request.url());
    });
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/status", async (route) => {
      await held;
      await route.continue();
    });
    await page.getByTestId("update-admin-latest").click();
    await confirmPlan(page);
    await settled(page);
    const before = reads.length;
    await page.waitForRequest((request) => request.url().includes("/api/operations"));
    expect(reads.length).toBe(before);
    const answered = page.waitForResponse((response) => response.url().includes("/api/admin/releases"));
    release();
    await answered;
    await expect(page.getByTestId("update-summary-admin-state")).toHaveText("Up to date");
    await page.waitForRequest((request) => request.url().includes("/api/operations"));
    expect(reads.length).toBe(before + 1);
  });

  test("the link to EMS Admin goes when Admin is gone, even while the settings cannot be read", async ({ page }) => {
    await createPassword(page);
    await expect(page.getByTestId("open-admin")).toBeVisible();
    await page.route("**/api/settings", (route) => route.fulfill({ status: 503, json: { error: "agent_unavailable", message: "x" } }));
    await page.route("**/api/status", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, admin: { ...body.admin, installed: false } } });
    });
    await page.getByTestId("refresh").click();
    await expect(page.getByTestId("open-admin")).toHaveCount(0);
  });

  test("a settle the owner's Refresh sees still holds the releases until the new status", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    const reads: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/admin/releases")) reads.push(request.url());
    });
    let releaseOperations: () => void = () => {};
    const operationsHeld = new Promise<void>((resolve) => (releaseOperations = resolve));
    await page.route("**/api/operations", async (route) => {
      await operationsHeld;
      await route.continue();
    });
    await page.getByTestId("update-admin-latest").click();
    await confirmPlan(page);
    await expect.poll(async () => (await (await page.request.get("/api/operations")).json()).active, { timeout: 20_000 }).toBeNull();
    const refreshed = page.waitForResponse((response) => response.url().endsWith("/api/status"));
    await page.getByTestId("refresh").click();
    await refreshed;
    let releaseStatus: () => void = () => {};
    const statusHeld = new Promise<void>((resolve) => (releaseStatus = resolve));
    await page.route("**/api/status", async (route) => {
      await statusHeld;
      await route.continue();
    });
    const before = reads.length;
    releaseOperations();
    await expect(page.getByTestId("refresh")).toBeEnabled();
    await page.waitForRequest((request) => request.url().includes("/api/operations"));
    expect(reads.length).toBe(before);
    const answered = page.waitForResponse((response) => response.url().includes("/api/admin/releases"));
    releaseStatus();
    await answered;
    await expect(page.getByTestId("update-summary-admin-state")).toHaveText("Up to date");
  });

  test("a new session does not offer the last session's link to EMS Admin", async ({ page }) => {
    await createPassword(page);
    await expect(page.getByTestId("open-admin")).toBeVisible();
    await page.getByTestId("sign-out").click();
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
    await page.route("**/api/settings", (route) => route.fulfill({ status: 503, json: { error: "agent_unavailable", message: "x" } }));
    await page.locator("#appliance-password").fill(PASSWORD);
    const settings = page.waitForResponse((response) => response.url().includes("/api/settings"));
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("overview-hero")).toBeVisible();
    await settings;
    await expect(page.getByTestId("open-admin")).toHaveCount(0);
  });

  test("shows the host, EMS, EMS Admin, updates, Docker and network", async ({ page }) => {
    await createPassword(page);
    await expect(page.getByTestId("card-host")).toContainText("Raspberry Pi OS");
    await expect(page.getByTestId("card-admin")).toContainText("v1.0.0");
    await expect(page.getByTestId("card-updates")).toContainText("Security updates");
    await expect(page.getByTestId("card-network")).toContainText("ems-solarflow.local");
  });
});

test.describe("plan, confirm, follow, acknowledge @authority", () => {
  test("a restart shows its plan, runs, and stays until it is acknowledged", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-restart-admin").click();
    const dialog = page.getByTestId("plan-dialog");
    await expect(dialog).toContainText("Container state now");
    await expect(page.getByRole("dialog")).toContainText("Restart the EMS Admin container");
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("operation-banner")).toContainText("EMS Admin container");
    await expect(page.getByTestId("operation-outcome")).toHaveText("Completed");
    await page.getByTestId("acknowledge-operation").click();
    await expect(page.getByTestId("operation-banner")).toHaveCount(0);
  });

  test("an operation that settles while the page watches is announced by a notice; a reload announces nothing", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-restart-admin").click();
    await confirmPlan(page);
    await settled(page);
    const notice = page.getByTestId("notices").getByTestId("notice");
    await expect(notice).toHaveCount(1);
    await expect(notice).toContainText("Completed");
    await expect(notice).toHaveAttribute("data-tone", "ok");
    await expect(notice).toHaveAttribute("data-important", "true");
    await page.reload();
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "succeeded");
    await expect(page.getByTestId("notices").getByTestId("notice")).toHaveCount(0);
  });

  test("closing a plan cancels it and leaves nothing behind", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-repair-admin").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await Promise.all([
      page.waitForResponse((response) => response.url().includes("/api/operations/acknowledge")),
      page.keyboard.press("Escape"),
    ]);
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("operation-banner")).toHaveCount(0);
  });

  test("a plan whose answer never arrived opens once the appliance has made it", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await page.route("**/api/updates/plan", async (route) => {
      await route.fetch();
      await route.abort("timedout");
    });
    await Promise.all([
      page.waitForResponse((response) => response.url().includes("/api/operations/resume-plan") && response.ok()),
      page.getByTestId("updates-install-security").click(),
    ]);
    await expect(page.getByTestId("package-table")).toContainText("openssl");
    await expect(page.getByTestId("action-notice")).toHaveCount(0);
    await confirmPlan(page);
    await settled(page);
  });

  test("a plan started with another request id is left to the banner, which can cancel it", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await page.route("**/api/updates/plan", async (route) => {
      const body = route.request().postDataJSON();
      await route.fetch({ postData: JSON.stringify({ ...body, plan_request: "fedcba9876543210fedcba9876543210" }) });
      await route.abort("timedout");
    });
    const refused = page.waitForResponse((response) => response.url().includes("/api/operations/resume-plan"));
    await page.getByTestId("updates-install-security").click();
    expect((await refused).status()).toBe(403);
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("action-notice")).toContainText("did not ask for");
    await page.getByTestId("cancel-operation").click();
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "cancelled");
    await page.getByTestId("acknowledge-operation").click();
    await expect(page.getByTestId("operation-banner")).toHaveCount(0);
  });

  test("shutting down says to switch the Raspberry Pi back on", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-shutdown").click();
    await expect(page.getByTestId("plan-confirm")).toHaveText("Shut down");
    await expect(page.getByTestId("plan-note")).toContainText("disconnect its power supply and connect it again");
    await confirmPlan(page);
    await expect(page.getByTestId("reconnect-detail")).toContainText("switch the Raspberry Pi back on");
  });

  test("after a restart the sign-in screen asks the appliance nothing", async ({ page, context }) => {
    await page.clock.install();
    await createPassword(page);
    await page.getByTestId("quick-reboot").click();
    await confirmPlan(page);
    await expect(page.getByTestId("reconnect-screen")).toBeVisible();
    await context.clearCookies();
    await page.getByTestId("reconnect-check").click();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    const polled: string[] = [];
    page.on("request", (request) => {
      if (/\/api\/(operations|status|manager)$/.test(new URL(request.url()).pathname)) polled.push(request.url());
    });
    await page.clock.runFor(12_000);
    expect(polled).toEqual([]);
  });

  test("a restart of the Raspberry Pi waits for it to come back", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-reboot").click();
    await expect(page.getByTestId("plan-confirm")).toHaveText("Restart");
    await expect(page.getByTestId("plan-note")).toContainText("The EMS stops controlling the devices");
    await confirmPlan(page);
    await expect(page.getByTestId("reconnect-detail")).toContainText("restarting");
    await page.getByTestId("reconnect-check").click();
    await expect(page.getByTestId("sign-in-screen").or(page.getByTestId("overview-hero"))).toBeVisible();
  });
});

test.describe("updates @smoke", () => {
  test("Basic shows the three cards and folds the rest, a card's details link unfolds it there, and Expert shows it all", async ({ page }) => {
    await createPassword(page);
    await open(page, "updates");
    await expect(page.getByTestId("update-summary-manager")).toBeVisible();
    await expect(page.getByTestId("update-summary-admin")).toBeVisible();
    await expect(page.getByTestId("update-summary-os")).toBeVisible();
    await expect(page.getByTestId("update-details-toggle")).toHaveText("Details and every version");
    await expect(page.getByTestId("update-details-toggle")).toHaveAttribute("aria-expanded", "false");
    await expect(page.locator("#update-sections")).toHaveAttribute("hidden", "");
    for (const testid of ["manager-section", "admin-versions", "os-section"]) await expect(page.getByTestId(testid)).toHaveCount(0);
    await page.getByTestId("update-summary-admin-details").click();
    await expect(page.getByTestId("admin-versions")).toBeFocused();
    await expect(page.locator("#update-sections")).not.toHaveAttribute("hidden");
    await expect(page.getByTestId("update-details-toggle")).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("manager-section")).toBeVisible();
    await page.getByTestId("update-details-toggle").click();
    await expect(page.getByTestId("admin-versions")).toHaveCount(0);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await expect(page.getByTestId("update-details-toggle")).toHaveCount(0);
    for (const testid of ["manager-section", "admin-versions", "os-section"]) await expect(page.getByTestId(testid)).toBeVisible();
  });

  test("details that stop folding while they are open stay where they are, not drawn again", async ({ page }) => {
    await createPassword(page);
    await open(page, "updates");
    await page.getByTestId("update-details-toggle").click();
    await expect(page.getByTestId("update-details-toggle")).toHaveAttribute("aria-expanded", "true");
    await page.getByTestId("manager-section").evaluate((element) => (element.dataset.drawn = "once"));
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await expect(page.getByTestId("update-details-toggle")).toHaveCount(0);
    await expect(page.getByTestId("manager-section")).toHaveAttribute("data-drawn", "once");
  });

  test("a Manager install still being judged keeps the details unfolded in Basic", async ({ page, request }) => {
    await resetAppliance(request, { manager_deadline_armed: true });
    await createPassword(page);
    await open(page, "updates");
    await expect(page.getByTestId("manager-deadline")).toBeVisible();
    await expect(page.getByTestId("update-details-toggle")).toHaveCount(0);
  });

  test("the latest stable versions are one click from their plans", async ({ page, request }) => {
    await resetAppliance(request, { manager_index: true, manager_package_kept: true });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("update-summary-admin-state")).toHaveText("Update available");
    await page.getByTestId("update-admin-latest").click();
    await expect(page.getByRole("dialog")).toContainText("Install EMS Admin v1.1.0");
    await page.getByTestId("plan-cancel").click();
    await expect(page.getByTestId("plan-dialog")).toBeHidden();

    const latest = page.waitForRequest((request) => request.url().includes("/api/manager/plan-update"));
    await page.getByTestId("update-manager-latest").click();
    expect((await latest).postDataJSON()).toMatchObject({ release_id: "ems-appliance-manager-0.2.0-arm64" });
    await page.getByTestId("action-notice").getByRole("button").click();

    await expect(page.getByTestId("manager-version")).toHaveValue("ems-appliance-manager-0.2.0-arm64");
    await expect(page.getByTestId("manager-version").locator("optgroup")).toHaveCount(2);
    await page.getByTestId("manager-version").selectOption("ems-appliance-manager-0.1.0-arm64");
    const plan = page.waitForRequest((request) => request.url().includes("/api/manager/plan-update"));
    await page.getByTestId("manager-plan-update").click();
    expect((await plan).postDataJSON()).toMatchObject({ release_id: "ems-appliance-manager-0.1.0-arm64" });
    // The test server's index points at example.invalid, so the agent refuses
    // the download, said in the reader's language.
    await expect(page.getByTestId("action-notice")).toContainText("could not be downloaded");
  });

  test("only the button that asked for a Manager plan says it is planning", async ({ page, request }) => {
    await resetAppliance(request, { manager_index: true });
    await createPassword(page);
    await openUpdates(page);
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/manager/plan-update", async (route) => {
      await held;
      await route.continue();
    });
    await page.getByTestId("update-manager-latest").click();
    await expect(page.getByTestId("update-manager-latest")).toHaveAttribute("aria-busy", "true");
    await expect(page.getByTestId("manager-plan-update")).not.toHaveAttribute("aria-busy", "true");
    const answer = page.waitForResponse((response) => response.url().includes("/api/manager/plan-update"));
    release();
    await answer;
  });

  test("Expert can type an exact tag, also on a fresh card, and ask for a reinstall", async ({ page, request }) => {
    await createPassword(page);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await openUpdates(page);
    await page.getByTestId("install-channel").selectOption("exact");
    await page.getByTestId("install-tag").fill("v1.1.0");
    await page.getByTestId("install-reinstall").check();
    const plan = page.waitForRequest((sent) => sent.url().includes("/api/admin/plan-install"));
    await page.getByTestId("install-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.1.0", reinstall: true });
    await page.getByTestId("plan-cancel").click();

    await resetAppliance(request, { never_installed: true });
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("install-channel").selectOption("exact");
    await page.getByTestId("install-tag").fill("v1.0.0");
    const bootstrap = page.waitForRequest((sent) => sent.url().includes("/api/admin/plan-install"));
    await page.getByTestId("admin-bootstrap-plan").click();
    expect((await bootstrap).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.0.0", reinstall: false });
  });

  test("a version picked from the list is planned as that exact tag", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await page.getByTestId("install-channel").selectOption("tag:v1.2.0-rc1");
    const plan = page.waitForRequest((request) => request.url().includes("/api/admin/plan-install"));
    await page.getByTestId("install-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.2.0-rc1", reinstall: false });
  });

  test("the version list names the latest stable tag and which way each version goes", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    const select = page.getByTestId("install-channel");
    await expect(select.locator('option[value="latest_stable"]')).toHaveText("Latest stable (v1.1.0)");
    await expect(select.locator('option[value="tag:v1.1.0"]')).toHaveText("v1.1.0 · newer");
    await expect(select.locator('option[value="tag:v1.0.0"]')).toHaveText("v1.0.0 · installed");
  });

  test("a release candidate is installed only after it is confirmed for this install", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("install-channel").locator("optgroup")).toHaveCount(3);
    await page.getByTestId("install-channel").selectOption("tag:v1.2.0-rc1");
    await page.getByTestId("install-plan").click();
    await expect(page.getByTestId("plan-dialog")).toContainText("Release candidate");
    await expect(page.getByTestId("plan-confirm")).toBeDisabled();
    await page.getByTestId("plan-prerelease-ack").locator("input").check();
    await expect(page.getByTestId("plan-confirm")).toBeEnabled();
    await page.getByTestId("plan-cancel").click();
  });

  test("the kept Manager package is offered as the way back", async ({ page, request }) => {
    await resetAppliance(request, { manager_package_kept: true });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-kept")).toContainText("0.0.9");
    await page.getByTestId("manager-plan-revert").click();
    await expect(page.getByRole("dialog")).toContainText("Go back to Appliance Manager 0.0.9");
    await expect(page.getByTestId("plan-confirm")).toHaveClass(/danger/);
    const facts = page.getByTestId("plan-dialog").locator(".kv");
    await expect(facts.locator("dt", { hasText: "Installed version" })).toBeVisible();
    await expect(facts.locator("div", { hasText: "Time to confirm it works" }).locator("dd")).toHaveText("15 minutes");
    await expect(facts.locator('dt[lang="en"]')).toHaveCount(0);
    await expect(facts).not.toContainText("warning");
  });

  test("going back to the kept Manager package waits for its restart and asks to sign in again", async ({ page, request }) => {
    await resetAppliance(request, { manager_package_kept: true });
    await createPassword(page);
    await openUpdates(page);
    await page.getByTestId("manager-plan-revert").click();
    await confirmPlan(page);
    await expect(page.getByTestId("reconnect-detail")).toContainText("Appliance Manager is being installed");
    // The old service still answers and still knows the session: the page keeps waiting.
    await page.getByTestId("reconnect-check").click();
    await expect(page.getByTestId("reconnect-screen")).toBeVisible();
    // The package's postinst restarts the web service, which forgets every session.
    await request.post("/api/test/reset", { data: { expire_sessions: true } });
    await page.getByTestId("reconnect-check").click();
    await expect(page.getByTestId("sign-in-notice")).toContainText("installed and restarted");
  });

  test("a plan field this build has no name for is labelled in the appliance's English", async ({ page }) => {
    await createPassword(page);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await openUpdates(page);
    await page.route("**/api/updates/plan", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, plan: { ...body.plan, held_back_count: 1 } } });
    });
    await page.getByTestId("updates-install-security").click();
    const row = page.getByTestId("plan-dialog").locator(".kv > div", { hasText: "held back count" });
    await expect(row.locator("dt")).toHaveAttribute("lang", "en");
    await expect(row.locator("dd")).not.toHaveAttribute("lang", "en");
  });

  test("a repair of the package manager is planned in Expert", async ({ page }) => {
    await createPassword(page);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await openUpdates(page);
    await expect(page.getByTestId("updates-repair-refresh_index")).toHaveCount(0);
    await expect(page.getByTestId("updates-refresh-index")).toHaveCount(1);
    await page.getByTestId("updates-repair-fix_broken").click();
    await expect(page.getByRole("dialog")).toContainText("Repair dependencies");
    await expect(page.getByTestId("plan-confirm")).toHaveText("Run repair");
  });

  test("an old package index is refreshed from Updates without Expert", async ({ page, request }) => {
    await resetAppliance(request, { index_days_old: 17 });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("updates-index-age")).toContainText("17 days old");
    await page.getByTestId("updates-refresh-index").click();
    await expect(page.getByRole("dialog")).toContainText("Refresh package indexes");
    await expect(page.getByTestId("plan-confirm")).toHaveText("Refresh");
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("operation-banner")).toContainText("Refreshing the package index");
    await expect(page.getByTestId("updates-index-age")).toContainText("0 hours old");
  });

  test("a deadline in flight blocks installing and going back", async ({ page, request }) => {
    await resetAppliance(request, { manager_index: true, manager_package_kept: true, manager_deadline_armed: true });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-deadline")).toBeVisible();
    await expect(page.getByTestId("manager-plan-update")).toBeDisabled();
    await expect(page.getByTestId("manager-plan-revert")).toBeDisabled();
  });

  test("kernel and runtime updates are named as important and can be planned without Expert", async ({ page, request }) => {
    await resetAppliance(request, { manual_updates: true });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("updates-security-scope")).toContainText("Debian security archive only");
    await expect(page.getByTestId("updates-manual")).toContainText("linux-image-rpi-v8, containerd.io");
    await page.getByTestId("updates-install-all").click();
    await expect(page.getByTestId("plan-dialog")).toContainText("restarts the Docker engine");
  });

  test("Expert adds every update and the package-manager repairs, and is remembered", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("updates-install-all")).toHaveCount(0);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await expect(page.getByTestId("updates-install-all")).toBeVisible();
    await expect(page.getByTestId("updates-repair-fix_broken")).toBeVisible();
    await page.reload();
    await page.getByTestId("updates-install-all").click();
    await expect(page.getByRole("dialog")).toContainText("Install all OS updates");
    await expect(page.getByTestId("plan-dialog")).toContainText("Every available update");
  });
});

test.describe("EMS Admin @authority", () => {
  test("another EMS Admin version is chosen on the EMS Admin page itself", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-install").getByTestId("install-channel").selectOption("tag:v1.1.0");
    const plan = page.waitForRequest((request) => request.url().includes("/api/admin/plan-install"));
    await page.getByTestId("admin-install").getByTestId("install-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.1.0" });
    await page.getByTestId("plan-cancel").click();
  });

  test("the container is stopped and started through its plans", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-stop").click();
    await expect(page.getByRole("dialog")).toContainText("Stop the EMS Admin container");
    await confirmPlan(page);
    await settled(page);
    await page.getByTestId("acknowledge-operation").click();
    await page.getByTestId("admin-start").click();
    await confirmPlan(page);
    await settled(page);
  });

  test("plan buttons wait while another operation holds the appliance", async ({ page, request }) => {
    await resetAppliance(request, { operation_running: true });
    await createPassword(page);
    await open(page, "admin");
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "running");
    await expect(page.getByTestId("admin-stop")).toBeDisabled();
    await expect(page.getByTestId("admin-stop")).toHaveAttribute("title", /Waiting for the operation/);
  });

  test("a running operation the appliance stopped answering about is not shown as running", async ({ page, request }) => {
    await resetAppliance(request, { operation_running: true });
    await createPassword(page);
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "running");
    await page.route("**/api/operations", (route) => route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: "agent_unavailable" }) }));
    await expect(page.getByTestId("operation-unknown")).toBeVisible();
    await page.unroute("**/api/operations");
    await expect(page.getByTestId("operation-unknown")).toBeHidden();
  });

  test("a sign-in in another tab does not leave this tab with a stale token", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    const again = await page.request.post("/api/session/login", { data: { password: PASSWORD }, headers: { Origin: new URL(page.url()).origin } });
    expect(again.ok()).toBe(true);
    await page.getByTestId("admin-stop").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await page.getByTestId("plan-cancel").click();
  });

  test("focus returns to the control that asked, and to the banner after a confirm", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-stop").click();
    await page.getByTestId("plan-cancel").click();
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("admin-stop")).toBeFocused();
    await page.getByTestId("admin-stop").click();
    await confirmPlan(page);
    await expect(page.getByTestId("operation-banner")).toBeFocused();
  });

  test("a plan cancelled in another tab closes its dialog here", async ({ page, context }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-stop").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    const other = await context.newPage();
    await other.goto("/");
    await other.getByTestId("cancel-operation").click();
    await expect(page.getByTestId("plan-dialog")).toBeHidden({ timeout: 15_000 });
    await expect(page.getByTestId("action-notice")).toContainText("cancelled or ended elsewhere");
    await other.close();
  });

  test("a confirmation whose answer was lost hands over to the banner", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-stop").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await page.route("**/api/operations/confirm", async (route) => {
      await route.fetch();
      await route.abort();
    });
    await page.getByTestId("plan-confirm").click();
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await settled(page);
    await page.unroute("**/api/operations/confirm");
  });

  test("an appliance that never had EMS Admin offers to install it", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true });
    await createPassword(page);
    await expect(page.getByTestId("assistant-admin")).toBeVisible();
    await open(page, "admin");
    await expect(page.getByTestId("admin-restart")).toHaveCount(0);
    const plan = page.waitForRequest((request) => request.url().includes("/api/admin/plan-install"));
    await page.getByTestId("admin-bootstrap-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "latest_stable", reinstall: false });
  });

  test("rollback names the version it goes back to", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-rollback").click();
    await expect(page.getByRole("dialog")).toContainText("Roll back to the previous known-good EMS Admin");
    await expect(page.getByTestId("plan-confirm")).toHaveText("Roll back");
  });
});

test.describe("access, network and diagnostics", () => {
  test("a public key shows its fingerprint first and lands in the table", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await page.getByTestId("key-value").fill(PUBLIC_KEY);
    await page.getByTestId("key-add").click();
    await expect(page.getByTestId("plan-key")).toContainText("SHA256:");
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("key-value")).toHaveValue("");
    await expect(page.getByTestId("ssh-key-table")).toContainText("appliance-test@example.invalid", { timeout: 15_000 });
  });

  test("a key that is in the file twice is listed twice and can be removed", async ({ page, request }) => {
    await resetAppliance(request, { authorized_keys: [PUBLIC_KEY, PUBLIC_KEY.replace("appliance-test@example.invalid", "second-copy")] });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("ssh-key-table").locator("tbody tr")).toHaveCount(2);
    await page.getByTestId("ssh-remove-key").first().click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
  });

  test("a key line the page cannot show is named and every key can be revoked", async ({ page, request }) => {
    await resetAppliance(request, { authorized_keys: [PUBLIC_KEY, `from="10.0.0.1",no-pty ${PUBLIC_KEY}`] });
    await createPassword(page);
    await open(page, "access");
    const backupCard = page.locator(".card").filter({ has: page.getByTestId("ssh-key-table") }).first();
    await expect(backupCard.getByTestId("ssh-key-table").locator("tbody tr")).toHaveCount(1);
    await expect(backupCard.getByTestId("ssh-unparsed-lines")).toContainText("1");
    await backupCard.getByTestId("ssh-revoke-all").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await expect(page.getByTestId("plan-block-keys")).toContainText("SHA256:");
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("ssh-key-table")).toHaveCount(0, { timeout: 15_000 });
    await expect(page.getByTestId("ssh-unparsed-lines")).toHaveCount(0);
  });

  test("a key set aside by a failed export is shown and can be removed before it returns", async ({ page, request }) => {
    await resetAppliance(request, { set_aside_keys: [PUBLIC_KEY] });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("ssh-set-aside-note")).toBeVisible();
    await expect(page.getByTestId("ssh-set-aside-table")).toContainText("appliance-test@example.invalid");
    await page.getByTestId("ssh-remove-set-aside-key").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("ssh-set-aside-table")).toHaveCount(0, { timeout: 15_000 });
  });

  test("the SSH card says whether a socket or the service listens", async ({ page, request }) => {
    await resetAppliance(request, { ssh_socket: true });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("ssh-listens-via")).toContainText("ssh.socket");
  });

  test("backup access is switched off at the console and says it stays off", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await page.getByTestId("backup-access-disable").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("backup-access-revoked")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId("backup-access-enable")).toBeVisible();
  });

  test("a password state the agent cannot answer is shown as that, not as a sign-in", async ({ page, request }) => {
    await resetAppliance(request, { auth_agent_offline: true });
    await page.goto("/");
    await expect(page.getByTestId("sign-in-agent")).toBeVisible();
    await resetAppliance(request, {});
  });

  test("a private key is refused with the appliance's reason", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await page.getByTestId("key-value").fill("-----BEGIN OPENSSH PRIVATE KEY-----\nsecret\n-----END OPENSSH PRIVATE KEY-----");
    await page.getByTestId("key-add").click();
    await expect(page.getByTestId("action-notice")).toContainText("private key");
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
  });

  test("each interface shows its MAC address and the WLAN radio its switch", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    await expect(page.getByTestId("network-mac").first()).toContainText("B8:27:EB:12:34:56");
    await expect(page.getByTestId("network-radio")).toContainText("On");
  });

  test.describe("in a browser in another zone", () => {
    test.use({ timezoneId: "Asia/Tokyo" });

    test("the time zone is picked from a list, and the browser's own zone is offered", async ({ page }) => {
      await createPassword(page);
      await open(page, "network");
      expect(await page.locator("#timezone-options option").count()).toBeGreaterThan(100);
      await page.getByTestId("timezone-browser").click();
      await expect(page.getByTestId("timezone-input")).toHaveValue("Asia/Tokyo");
    });
  });

  test("the SSH card shows the host's own key fingerprints and says yes or no in the reader's words", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("ssh-host-keys")).toContainText("ssh-ed25519");
    await expect(page.getByTestId("ssh-host-keys")).toContainText("SHA256:");
  });

  test("the shipped rescue password says how to change it without SSH", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await page.getByTestId("rescue-console-route").locator("summary").click();
    await expect(page.getByTestId("rescue-console-route")).toContainText("passwd");
    await expect(page.getByTestId("rescue-console-route")).toContainText("keyboard");
  });

  test("a hostname change is planned with the new name", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    await page.getByTestId("hostname-input").fill("ems-garage");
    await page.getByTestId("hostname-plan").click();
    await expect(page.getByTestId("plan-dialog")).toContainText("ems-garage");
    await confirmPlan(page);
    await settled(page);
    await expect(page.getByTestId("operation-new-address").locator("a").first()).toHaveAttribute("href", /^http:\/\/ems-garage\.local:/);
  });

  test("a WLAN change warns about the disconnect and keeps no passphrase", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    await page.getByTestId("wifi-ssid").fill("GuestNet");
    await page.getByTestId("wifi-pass").fill("correct-horse-battery");
    const plan = page.waitForRequest((request) => request.url().includes("/api/network/wifi/plan"));
    await page.getByTestId("wifi-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ ssid: "GuestNet", passphrase: "correct-horse-battery", hidden: false });
    await expect(page.getByTestId("plan-dialog")).toContainText("previous profile is kept");
    await page.getByTestId("plan-cancel").click();
    await expect(page.getByTestId("wifi-pass")).toHaveValue("");
    await expect(page.getByTestId("wifi-ssid")).toHaveValue("GuestNet");
  });

  test("a WLAN scan lists the networks and fills in the chosen one", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    await page.getByTestId("wifi-scan").click();
    await expect(page.getByTestId("wifi-select").locator("option", { hasText: "HomeNet" })).toContainText("connected");
    await page.getByTestId("wifi-select").selectOption("GuestNet");
    await expect(page.getByTestId("wifi-ssid")).toHaveValue("GuestNet");
  });

  test("a scan whose answer comes after a refresh still ends", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/network/wifi/scan", async (route) => {
      await held;
      await route.continue();
    });
    await page.getByTestId("wifi-scan").click();
    await expect(page.getByTestId("wifi-scan")).toBeDisabled();
    await page.getByTestId("refresh").click();
    release();
    await expect(page.getByTestId("wifi-scan")).toBeEnabled();
    await expect(page.getByTestId("wifi-select")).toBeVisible();
  });

  test("a time zone change is planned with the typed zone", async ({ page }) => {
    await createPassword(page);
    await open(page, "network");
    await expect(page.getByTestId("timezone-input")).toHaveValue("UTC");
    await page.getByTestId("timezone-input").fill("Europe/Berlin");
    const plan = page.waitForRequest((request) => request.url().includes("/api/system/timezone"));
    await page.getByTestId("timezone-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ timezone: "Europe/Berlin" });
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
  });

  test("the root-capable shell account is switched on only through a warned plan", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("shell-access-disable")).toBeDisabled();
    await page.getByTestId("shell-access-enable").click();
    await expect(page.getByRole("dialog")).toContainText("Enable the root-capable shell account");
    await expect(page.getByTestId("plan-confirm")).toHaveClass(/danger/);
  });

  test("SSH is switched on and off through its plans", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await page.getByTestId("ssh-enable").click();
    await expect(page.getByRole("dialog")).toContainText("Switch the SSH service on");
    await confirmPlan(page);
    await settled(page);
    await page.getByTestId("acknowledge-operation").click();
    await page.getByTestId("ssh-disable").click();
    await expect(page.getByRole("dialog")).toContainText("Switch the SSH service off");
    await expect(page.getByTestId("plan-confirm")).toHaveClass(/danger/);
  });

  test("the memory card shows each swap area with what it holds, and none when no swap is on", async ({ page }) => {
    await createPassword(page);
    await open(page, "diagnostics");
    const memory = page.getByTestId("diag-memory");
    await expect(memory.getByTestId("diag-swap-zram")).toContainText("Compressed swap (zram)");
    await expect(memory.getByTestId("diag-swap-zram")).toContainText("12 MB of 3.8 GB in use");
    await expect(memory.getByTestId("diag-swap-file")).toContainText("0 MB of 2.0 GB in use");
    await expect(memory.getByTestId("diag-swappiness")).toHaveCount(0);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await expect(memory.getByTestId("diag-swappiness")).toContainText("100");

    await page.route("**/api/status", async (route) => {
      const answer = await route.fetch();
      const status = await answer.json();
      status.system.memory.swap = { total_mb: 0, used_mb: 0, swappiness: 60, areas: [] };
      await route.fulfill({ response: answer, json: status });
    });
    await page.reload();
    await open(page, "diagnostics");
    await expect(page.getByTestId("diag-swap-none")).toContainText("None switched on");
    await expect(page.getByTestId("diag-swap-zram")).toHaveCount(0);
  });

  test("a support archive can be downloaded once it is made", async ({ page }) => {
    await createPassword(page);
    await open(page, "diagnostics");
    await page.getByTestId("support-archive").click();
    await confirmPlan(page);
    await settled(page);
    const download = page.waitForEvent("download");
    await page.getByTestId("download-support-archive").click();
    expect((await download).suggestedFilename()).toMatch(/\.tar\.gz$/);
    await page.getByTestId("acknowledge-operation").click();
    await expect(page.getByTestId("operation-banner")).toHaveCount(0);
    const again = page.waitForEvent("download");
    await page.getByTestId("diag-archives").locator("a").first().click();
    expect((await again).suggestedFilename()).toMatch(/\.tar\.gz$/);
  });

  test("a slow earlier log answer does not replace the log asked for last", async ({ page }) => {
    await createPassword(page);
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
    await open(page, "diagnostics");
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/api/logs/admin_container*", async (route) => {
      await held;
      await route.continue();
    });
    await page.getByTestId("log-source").selectOption("admin_container");
    await page.getByTestId("log-load").click();
    await page.getByTestId("log-source").selectOption("appliance_web");
    await page.getByTestId("log-load").click();
    await expect(page.getByTestId("log-output")).toContainText("journal line one");
    const late = page.waitForResponse((response) => response.url().includes("/api/logs/admin_container"));
    release();
    await late;
    await expect(page.getByTestId("log-output")).toContainText("journal line one");
    await expect(page.getByTestId("log-load")).toBeEnabled();
  });

  test("a log that could not be read is said on its own panel only", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await Promise.all([
      page.waitForResponse((response) => response.url().includes("/api/logs/admin_container")),
      page.getByTestId("log-load").click(),
    ]);
    await page.route("**/api/logs/operations*", (route) => route.fulfill({ status: 503, json: { error: "agent_unavailable", message: "x" } }));
    await open(page, "diagnostics");
    await page.getByTestId("log-source").selectOption("operations");
    await page.getByTestId("log-load").click();
    await expect(page.getByTestId("log-panel")).toContainText("agent is not reachable");
    await open(page, "admin");
    await expect(page.getByTestId("log-panel")).not.toContainText("agent is not reachable");
  });

  test("a log is read on request, and one that cannot be read says so", async ({ page }) => {
    await createPassword(page);
    await open(page, "diagnostics");
    await page.getByTestId("log-source").selectOption("audit");
    const [response] = await Promise.all([
      page.waitForResponse((answer) => answer.url().includes("/api/logs/audit")),
      page.getByTestId("log-load").click(),
    ]);
    expect(response.ok()).toBeTruthy();
    await expect(page.getByTestId("log-output")).toContainText("password.change");
    await page.route("**/api/logs/operations*", (route) =>
      route.fulfill({ json: { text: "", lines: 0, truncated: false, source: "operations", unreadable: "PermissionError" } }),
    );
    await page.getByTestId("log-source").selectOption("operations");
    await page.getByTestId("log-load").click();
    await expect(page.getByTestId("log-panel")).toContainText("This log could not be read (PermissionError).");
    await expect(page.getByTestId("log-output")).toHaveCount(0);
  });
});

test.describe("settings", () => {
  test("a password set elsewhere holds SSH changes back until it is confirmed", async ({ page, request }) => {
    const previous = "the-previous-manager-password";
    await resetAppliance(request, { confirmed_password: previous, shared_password: PASSWORD });
    await page.goto("/");
    await page.locator("#appliance-password").fill(PASSWORD);
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("overview-hero")).toBeVisible();
    await open(page, "overview");
    await expect(page.locator('[data-code="password_unconfirmed"]')).toBeVisible();
    await open(page, "access");
    await expect(page.getByTestId("ssh-unconfirmed")).toBeVisible();
    await expect(page.getByTestId("shell-access-enable")).toBeDisabled();
    await expect(page.getByTestId("shell-access-unconfirmed")).toBeVisible();
    await expect(page.getByTestId("key-add-unconfirmed")).toBeVisible();

    await open(page, "settings");
    await page.getByTestId("pw-previous").fill("not-the-previous-one");
    await page.getByTestId("pw-previous-submit").click();
    await expect(page.getByTestId("pw-previous-message")).toContainText("knew before");
    await page.getByTestId("pw-previous").fill(previous);
    await page.getByTestId("pw-previous-submit").click();
    await expect(page.getByTestId("settings-password-confirm")).toHaveCount(0);
    await open(page, "overview");
    await expect(page.locator('[data-code="password_unconfirmed"]')).toHaveCount(0);
    await open(page, "access");
    await expect(page.getByTestId("ssh-unconfirmed")).toHaveCount(0);
  });

  test("changing the password signs out and the new one signs in", async ({ page }) => {
    await createPassword(page);
    await open(page, "settings");
    await page.getByTestId("pw-current").fill(PASSWORD);
    await page.getByTestId("pw-new").fill("a-new-password-2");
    await page.getByTestId("pw-confirm").fill("a-new-password-2");
    await page.getByTestId("pw-submit").click();
    await expect(page.getByTestId("sign-in-notice")).toContainText("password was changed");
    await page.locator("#appliance-password").fill("a-new-password-2");
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("settings-password")).toBeVisible();
  });
});

test.describe("what an outcome says", () => {
  test("a restart that fails verification names the fact that failed", async ({ page, request }) => {
    await resetAppliance(request, { admin_unreachable: true });
    await createPassword(page);
    await page.getByTestId("quick-restart-admin").click();
    await confirmPlan(page);
    await expect(page.getByTestId("verification-reasons")).toContainText("the EMS Admin web interface did not answer", { timeout: 20_000 });
    await expect(page.getByTestId("operation-banner")).not.toHaveAttribute("data-state", "succeeded");
  });

  test("an update refused before the write says nothing was written", async ({ page, request }) => {
    await resetAppliance(request, { deployment_drift: true });
    await createPassword(page);
    await expect(page.getByTestId("replan-required")).toContainText("Nothing was written", { timeout: 20_000 });
    await expect(page.getByTestId("operation-outcome")).toHaveText("Incomplete");
    await expect(page.getByTestId("operation-next")).toContainText("installs a version again");
    await expect(page.getByTestId("cancel-operation")).toHaveCount(0);
    await expect(page.getByTestId("acknowledge-operation")).toBeVisible();
  });

  test("a rollback that fails preflight says the running EMS Admin was left alone", async ({ page, request }) => {
    await resetAppliance(request, { rollback_image_missing: true });
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-rollback").click();
    await confirmPlan(page);
    await expect(page.getByTestId("admin-untouched")).toContainText("still running", { timeout: 20_000 });
  });

  test("an operation state this build has no word for keeps the appliance's English, marked as such", async ({ page, context }) => {
    await context.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await page.route("**/api/operations", (route) =>
      route.fulfill({ json: { active: { operation_id: "op-unknown", type: "admin.reticulate", state: "paused_for_input", settled: false }, unacknowledged: [] } }),
    );
    await createPassword(page);
    const outcome = page.getByTestId("operation-outcome").locator(".status");
    await expect(outcome).toHaveText("paused for input");
    await expect(outcome).toHaveAttribute("lang", "en");
    await expect(page.getByTestId("operation-banner").locator("[role=status] span").last()).toHaveAttribute("lang", "en");
    await expect(page.locator("#operation-title")).toHaveText("admin reticulate");
    await expect(page.locator("#operation-title")).toHaveAttribute("lang", "en");
  });

  test("a host without Docker shows it as not installed and offers no EMS Admin version", async ({ page, request }) => {
    await resetAppliance(request, { docker_missing: true });
    await createPassword(page);
    await expect(page.getByTestId("card-docker")).toContainText("Docker is not installed, so containers cannot be managed here.");
    await openUpdates(page);
    await expect(page.getByTestId("admin-versions-docker")).toContainText("Docker is not installed");
    await expect(page.getByTestId("install-plan")).toHaveCount(0);
  });

  test("a Manager install that was not confirmed says what dpkg holds and what to run", async ({ page, request }) => {
    await resetAppliance(request, { manager_package_kept: true, manager_verdict: "revert_failed", manager_dpkg: ["half-configured", "0.4.0"] });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-dpkg")).toContainText("0.4.0");
    await expect(page.getByTestId("manager-dpkg")).toContainText("half-configured");
    await expect(page.getByTestId("manager-dpkg").locator("code")).toHaveText("sudo dpkg --configure -a");
  });

  test("a reverted Manager install and an expired deadline are said, not left silent", async ({ page, request }) => {
    await resetAppliance(request, { manager_package_kept: true, manager_verdict: "reverted" });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-verdict")).toContainText("previous package was put back");
    await resetAppliance(request, { manager_package_kept: true, manager_deadline_expired: true });
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-deadline-expired")).toBeVisible();
    await expect(page.getByTestId("manager-plan-revert")).toBeEnabled();
  });

  test("a confined export whose setup has not reported yet says not set up, once", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("backup-export")).toContainText("Not set up yet");
    await expect(page.getByTestId("backup-export")).not.toContainText("Confined to the export root");
  });

  test("an export mounted read-write is never shown as read-only", async ({ page, request }) => {
    await resetAppliance(request, { export_read_write: true });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("backup-export")).toContainText("Not confined");
    await expect(page.getByTestId("backup-paths")).toContainText("Exported read-write");
    await expect(page.getByTestId("backup-paths")).not.toContainText("Read-only export");
  });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("each update summary takes the owner straight to its details", async ({ page }) => {
    await createPassword(page);
    await page.locator('.bottom-nav a[data-page="updates"]').click();
    await page.getByTestId("update-summary-os-details").click();
    await expect(page.getByTestId("os-section")).toBeFocused();
    await expect(page.getByTestId("os-section")).toBeInViewport();
  });

  test("the bar holds four pages and More reaches the rest, handing focus to the page", async ({ page }) => {
    await createPassword(page);
    const bar = page.locator(".bottom-nav");
    await expect(bar.locator("a")).toHaveCount(4);
    await page.getByTestId("nav-more").click();
    await expect(page.getByTestId("sheet-open-admin")).toHaveAttribute("target", "_blank");
    await page.locator('.sheet a[data-page="settings"]').click();
    await expect(page.getByTestId("settings-password")).toBeVisible();
    await expect(page.locator("#content")).toBeFocused();
  });

  test("More ends with the Manager's version, as the side menu does on a wide screen", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("nav-more").click();
    await expect(page.getByTestId("sheet-version")).toHaveText(/^Manager \d+\.\d+\.\d+/);
  });

  test("a page opened through More keeps the chevron free of its attention mark", async ({ page, request }) => {
    await resetAppliance(request, { confirmed_password: "the-previous-manager-password", shared_password: PASSWORD });
    await page.goto("/");
    await page.locator("#appliance-password").fill(PASSWORD);
    await page.getByTestId("sign-in-submit").click();
    await page.getByTestId("nav-more").click();
    await page.locator('.sheet a[data-page="settings"]').click();
    const more = page.getByTestId("nav-more");
    const mark = await more.getByTestId("nav-more-mark").boundingBox();
    const chevron = await more.locator("svg.slot-badge").boundingBox();
    expect(mark && chevron).toBeTruthy();
    const apart = mark!.x + mark!.width <= chevron!.x || chevron!.x + chevron!.width <= mark!.x || mark!.y + mark!.height <= chevron!.y || chevron!.y + chevron!.height <= mark!.y;
    expect(apart).toBe(true);
  });
});

test.describe("what the removed Classic console's suite proved", () => {
  async function expert(page: Page) {
    await page.locator(".topbar .seg button", { hasText: "Expert" }).click();
  }

  async function exactTag(page: Page, tag: string) {
    await expert(page);
    await openUpdates(page);
    await page.getByTestId("install-channel").selectOption("exact");
    await page.getByTestId("install-tag").fill(tag);
  }

  function holdRequests(page: Page, pattern: string) {
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    const seen = { count: 0 };
    const routed = page.route(pattern, async (route) => {
      seen.count += 1;
      await gate;
      await route.continue();
    });
    return routed.then(() => ({ release, seen }));
  }

  test("a short password is accepted, because the length is the owner's", async ({ page }) => {
    await page.goto("/");
    await page.locator("#appliance-password").fill("x");
    await page.locator("#appliance-password-confirm").fill("x");
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByTestId("overview-hero")).toBeVisible();
  });

  test("creating the password holds its button and sends one request", async ({ page }) => {
    await page.goto("/");
    const held = await holdRequests(page, "**/api/session/setup");
    await page.locator("#appliance-password").fill(PASSWORD);
    await page.locator("#appliance-password-confirm").fill(PASSWORD);
    const submit = page.getByTestId("sign-in-submit");
    await Promise.all([page.waitForRequest((sent) => sent.url().includes("/api/session/setup")), submit.click()]);
    await expect(submit).toHaveAttribute("aria-busy", "true");
    await expect(submit).toBeDisabled();
    await page.locator("#appliance-password-confirm").press("Enter");
    held.release();
    await expect(page.getByTestId("overview-hero")).toBeVisible();
    expect(held.seen.count).toBe(1);
  });

  test("Confirm holds itself and Cancel until the appliance answers, and a refusal gives both back", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-restart").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    let seen = 0;
    await page.route("**/api/operations/confirm", async (route) => {
      seen += 1;
      await gate;
      await route.fulfill({ status: 409, json: { error: "operation_not_confirmable", message: "this plan can no longer be confirmed" } });
    });
    const confirm = page.getByTestId("plan-confirm");
    const cancel = page.getByTestId("plan-cancel");
    await Promise.all([page.waitForRequest((sent) => sent.url().includes("/api/operations/confirm")), confirm.click()]);
    await expect(confirm).toHaveAttribute("aria-busy", "true");
    await expect(confirm).toBeDisabled();
    await expect(cancel).toBeDisabled();
    await confirm.press("Enter");
    release();
    await expect(page.getByTestId("plan-error")).toContainText("can no longer be confirmed");
    await expect(confirm).toBeEnabled();
    await expect(confirm).not.toHaveAttribute("aria-busy", "true");
    await expect(cancel).toBeEnabled();
    expect(seen).toBe(1);
  });

  test("changing the password holds its button and sends one request", async ({ page }) => {
    await createPassword(page);
    await open(page, "settings");
    const held = await holdRequests(page, "**/api/settings/password");
    await page.getByTestId("pw-current").fill(PASSWORD);
    await page.getByTestId("pw-new").fill("a-second-appliance-secret");
    await page.getByTestId("pw-confirm").fill("a-second-appliance-secret");
    const submit = page.getByTestId("pw-submit");
    await Promise.all([page.waitForRequest((sent) => sent.url().includes("/api/settings/password")), submit.click()]);
    await expect(submit).toHaveAttribute("aria-busy", "true");
    await expect(submit).toBeDisabled();
    await page.getByTestId("pw-confirm").press("Enter");
    held.release();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible({ timeout: 15_000 });
    expect(held.seen.count).toBe(1);
  });

  test("Basic hides the image and the exact tag, Expert shows the digest", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await expect(page.getByTestId("admin-version")).toBeVisible();
    await expect(page.getByTestId("admin-image")).toHaveCount(0);
    await openUpdates(page);
    await expect(page.getByTestId("install-channel").locator('option[value="exact"]')).toHaveCount(0);
    await expert(page);
    await open(page, "admin");
    await expect(page.getByTestId("admin-image")).toContainText("sha256:");
  });

  test("an install plan reads what happens before the image, with its immutable reference, inside the dialog", async ({ page }) => {
    await createPassword(page);
    await exactTag(page, "v1.1.0");
    await page.getByTestId("install-plan").click();
    const dialog = page.getByTestId("plan-dialog");
    await expect(dialog).toContainText("v1.1.0");
    await expect(dialog).toContainText("@sha256:");
    const body = await dialog.innerText();
    expect(body.indexOf("v1.1.0")).toBeLessThan(body.indexOf("@sha256:"));
    const width = await dialog.evaluate((node) => ({ box: node.clientWidth, content: node.scrollWidth }));
    expect(width.content).toBeLessThanOrEqual(width.box);
    await expect(page.getByTestId("plan-confirm")).toBeInViewport();
    await page.getByTestId("plan-cancel").click();
    await expect(page.getByTestId("update-summary-admin")).toContainText("v1.0.0");
  });

  test("an unknown tag and a digest that cannot be resolved are refused and change nothing", async ({ page, request }) => {
    await createPassword(page);
    await exactTag(page, "v9.9.9");
    await page.getByTestId("install-plan").click();
    await expect(page.getByTestId("action-notice")).toContainText("v9.9.9");
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await resetAppliance(request, { break_digest: true });
    await createPassword(page);
    await exactTag(page, "v1.1.0");
    await page.getByTestId("install-plan").click();
    await expect(page.getByTestId("action-notice")).toContainText("digest");
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("update-summary-admin")).toContainText("v1.0.0");
  });

  test("a first installation picks a version from the list and creates the deployment", async ({ page, request }) => {
    await resetAppliance(request, { never_installed: true });
    await createPassword(page);
    await open(page, "admin");
    await expect(page.getByTestId("admin-repair-stage")).toHaveCount(0);
    await expect(page.getByTestId("admin-rollback-stage")).toHaveCount(0);
    await page.getByTestId("install-channel").selectOption("tag:v1.0.0");
    const plan = page.waitForRequest((sent) => sent.url().includes("/api/admin/plan-install"));
    await page.getByTestId("admin-bootstrap-plan").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.0.0" });
    await expect(page.getByTestId("plan-creates-deployment")).toContainText("docker-compose.admin.yml");
  });

  test("a host that refuses candidates still lists them, refused with the reason", async ({ page, request }) => {
    await resetAppliance(request, { refuse_prereleases: true });
    await createPassword(page);
    await openUpdates(page);
    const candidate = page.getByTestId("install-channel").locator('option[value="tag:v1.2.0-rc1"]');
    await expect(candidate).toBeDisabled();
    await expect(candidate).toContainText("pre-releases are not enabled on this appliance");
    await expect(page.getByTestId("install-channel").locator('option[value="tag:v1.1.0"]')).toBeEnabled();
  });

  test("rollback names the known-good version before it is planned", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await expect(page.getByTestId("admin-known-good")).toContainText("v0.9.0");
  });

  test("a repair lists its findings first, and one that cannot fix anything says what to do by hand", async ({ page, request }) => {
    await resetAppliance(request, { break_compose: true });
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-repair").click();
    await expect(page.getByTestId("repair-findings")).toContainText("docker daemon");
    await confirmPlan(page);
    const banner = page.getByTestId("operation-banner");
    await expect(banner).not.toHaveAttribute("data-state", "running", { timeout: 20_000 });
    await expect(banner).not.toHaveAttribute("data-state", "succeeded");
    await expect(page.getByTestId("manual-actions")).toContainText("install-admin-console.sh");
  });

  test("a port check that could not run is not shown as passed", async ({ page, request }) => {
    await resetAppliance(request, { port_check_broken: true });
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-repair").click();
    const row = page.getByTestId("repair-findings").locator("tr", { hasText: "admin port" });
    await expect(row.locator(".status")).toHaveClass(/c-warn/);
  });

  test("a waiting plan survives a reload and holds the other changes back", async ({ page }) => {
    await createPassword(page);
    await open(page, "admin");
    await page.getByTestId("admin-restart").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await page.reload();
    await expect(page.locator(".app")).toBeVisible();
    await expect(page.getByTestId("operation-banner")).toHaveAttribute("data-state", "awaiting_confirmation");
    await open(page, "admin");
    await expect(page.getByTestId("admin-stop")).toBeDisabled();
  });

  test("Updates explains the major OS upgrade and what recovery is", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await expect(page.locator("main")).toContainText("flash the new supported appliance image");
    await expect(page.getByTestId("updates-recovery")).toContainText("patched in place");
  });

  test("Access says password login stays off and backups are SFTP only, read-only, without a shell", async ({ page }) => {
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("ssh-service")).toContainText("No");
    await expect(page.getByTestId("backup-example").first()).toContainText("sftp -r");
    await expect(page.locator("main")).not.toContainText("rsync -a");
    await expect(page.getByTestId("backup-paths")).toContainText("Read-only");
    await expect(page.getByTestId("backup-account")).toContainText("SFTP");
  });

  test("an export sshd does not confine and an export source it refused are said on the export card", async ({ page, request }) => {
    await resetAppliance(request, { forwarding_allowed: true });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("backup-export")).toContainText("Not confined");
    await expect(page.getByTestId("backup-export")).toContainText("allowtcpforwarding");
    await resetAppliance(request, { export_source_rejected: true });
    await createPassword(page);
    await expert(page);
    await open(page, "access");
    await expect(page.getByTestId("backup-export")).toContainText("failed");
    await expect(page.getByTestId("backup-export")).toContainText("symlink");
  });

  test("a degraded audit trail is stated, a healthy one shows no warning", async ({ page, request }) => {
    await resetAppliance(request, { agent_offline: true });
    await createPassword(page);
    await expect(page.locator('.finding[data-code="security_audit_degraded"]')).toBeVisible();
    await open(page, "settings");
    await expect(page.getByTestId("settings-audit")).toContainText("agent_unavailable");
    await resetAppliance(request, {});
    await createPassword(page);
    await expect(page.locator('.finding[data-code="security_audit_degraded"]')).toHaveCount(0);
    await open(page, "settings");
    await expect(page.getByTestId("settings-audit")).toContainText("Recorded events");
    await expect(page.getByTestId("settings-audit")).not.toContainText("agent_unavailable");
  });

  test("a host without Docker is not shown as a failure", async ({ page, request }) => {
    await resetAppliance(request, { docker_missing: true });
    await createPassword(page);
    await expect(page.getByTestId("card-docker")).toContainText("Docker is not installed");
    const card = page.locator("section.card", { has: page.getByTestId("card-docker") });
    await expect(card.locator(".card-head .status")).not.toHaveClass(/c-idle/);
    await expect(card.locator(".card-head .status")).not.toHaveClass(/c-fault/);
  });

  test("a log stays free of secrets and the support archive says what it leaves out", async ({ page }) => {
    await createPassword(page);
    await open(page, "diagnostics");
    await page.getByTestId("log-load").click();
    await expect(page.getByTestId("log-output")).toBeVisible();
    await expect(page.getByTestId("log-output")).not.toContainText("supersecret");
    await expect(page.getByTestId("diag-support")).toContainText("Passwords");
  });

  test("Settings shows the web port and the image the appliance reports", async ({ page }) => {
    await createPassword(page);
    await open(page, "settings");
    const settings = await (await page.request.get("/api/settings")).json();
    await expect(page.getByTestId("settings-appliance")).toContainText(String(settings.web_port));
    await expect(page.getByTestId("settings-updates")).toContainText("ghcr.io/basecubedev/ems-solarflow-admin");
  });

  test("a quiet appliance keeps no Manager package to go back to and says it has no package index", async ({ page }) => {
    await createPassword(page);
    await openUpdates(page);
    await expect(page.getByTestId("manager-plan-revert")).toBeDisabled();
    await expect(page.getByTestId("manager-sources-unconfigured")).toContainText("manager_index_url");
  });

  test("the rescue account's changed and absent states are said, with nothing to press", async ({ page, request }) => {
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("rescue-account").locator("button")).toHaveCount(0);
    await resetAppliance(request, { rescue_password_changed: true });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("rescue-account")).toContainText("no longer the shipped one");
    await resetAppliance(request, { rescue_account_absent: true });
    await createPassword(page);
    await open(page, "access");
    await expect(page.getByTestId("rescue-account")).toContainText("has no rescue account");
  });

  test("the latest stable EMS Admin is planned as its exact tag, and the overview and Admin lead to Updates", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-open-updates").click();
    await onPage(page, "updates");
    const plan = page.waitForRequest((sent) => sent.url().includes("/api/admin/plan-install"));
    await page.getByTestId("update-admin-latest").click();
    expect((await plan).postDataJSON()).toMatchObject({ channel: "exact", tag: "v1.1.0" });
    await page.getByTestId("plan-cancel").click();
    await expert(page);
    await open(page, "admin");
    await page.getByTestId("admin-open-updates").click();
    await onPage(page, "updates");
  });

  test("a confirmation dialog takes the focus, and a cancelled restart shows no reconnect screen", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("quick-reboot").click();
    await expect(page.getByTestId("plan-dialog")).toBeVisible();
    await expect.poll(() => page.evaluate(() => Boolean(document.activeElement?.closest("dialog[open]")))).toBe(true);
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("plan-dialog")).toBeHidden();
    await expect(page.getByTestId("reconnect-screen")).toBeHidden();
  });

  test("the appearance chosen in the menu is kept across a reload and on the sign-in screen", async ({ page, context }) => {
    await createPassword(page);
    await page.getByTestId("appearance-button").click();
    await page.getByRole("button", { name: "Midnight" }).click();
    await page.getByRole("button", { name: "Compact" }).click();
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");
    await expect(page.locator("html")).toHaveAttribute("data-density", "compact");
    await context.clearCookies();
    await page.reload();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");
  });

  test.describe("on a phone", () => {
    test.use({ viewport: { width: 390, height: 780 } });

    test("no page scrolls sideways", async ({ page }) => {
      await createPassword(page);
      const shown = { overview: "overview-hero", updates: "update-summary-admin", admin: "admin-version", network: "network-hostname", access: "ssh-service", diagnostics: "diag-support", settings: "settings-appliance" };
      for (const [id, testid] of Object.entries(shown)) {
        await page.evaluate((hash) => (globalThis.location.hash = hash), `#/${id}`);
        await expect(page.getByTestId(testid)).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), id).toBeTruthy();
      }
    });
  });
});

test.describe("About & licenses", () => {
  test("the sign-in screen opens the same page before a password exists", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "create");
    await page.getByTestId("sign-in-about").click();
    const dialog = page.getByTestId("about-dialog");
    await expect(dialog.getByTestId("about-community")).toContainText("it is not a Zendure product");
    await expect(dialog.getByTestId("about-notice").filter({ hasText: "Lucide" })).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
  });

  test("the sign-in offers help under its form in the same card, and Help in the top bar leads to the support archive", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 860 });
    await page.goto("/");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "create");
    const help = page.getByTestId("sign-in-help");
    await expect(help.getByTestId("help-chat-link")).toHaveAttribute("href", "https://matrix.to/#/#ems-solarflow-api-control:matrix.org");
    await expect(help.getByTestId("help-chat-qr")).toBeVisible();
    await expect(help.getByTestId("help-problem")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/issues/new/choose");
    await expect(help.getByTestId("help-support")).toHaveCount(0);
    await expect(help.getByTestId("help-page")).toHaveCount(0);
    const form = await page.getByTestId("sign-in-submit").boundingBox();
    const about = await page.getByTestId("sign-in-about").boundingBox();
    const card = await help.boundingBox();
    expect(card!.y).toBeGreaterThan(about!.y + about!.height);
    expect(card!.x).toBeLessThanOrEqual(form!.x);
    expect(card!.x + card!.width).toBeGreaterThanOrEqual(form!.x + form!.width);
    await createPassword(page);
    await page.getByTestId("help-button").click();
    const panel = page.getByTestId("help-panel");
    await expect(panel.getByTestId("help-page")).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/appliance/overview.html");
    await expect(panel.getByTestId("help-support")).toContainText("Support archive");
    await panel.getByTestId("help-support").click();
    await expect(page).toHaveURL(/#\/diagnostics$/);
    await expect(panel).toBeHidden();
  });

  test("the page links the source of the running Manager and of the image, and every component it is built from", async ({ page }) => {
    await createPassword(page);
    await page.getByTestId("nav-about").click();
    await expect(page).toHaveURL(/#\/about$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("About & licenses");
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
    const version = (await page.locator(".sidebar .version").textContent())?.replace("Manager ", "").trim();
    expect(version).toMatch(/^\d+\.\d+\.\d+/);
    await expect(page.getByTestId("about-source")).toHaveAttribute(
      "href",
      `https://github.com/basecubedev/ems-solarflow-api-control/tree/appliance-manager-v${version}`,
    );
    await expect(page.getByTestId("about-image-sources")).toHaveAttribute("href", "https://github.com/basecubedev/ems-solarflow-api-control/releases");
    const notices = page.getByTestId("about-notices");
    for (const name of ["svelte", "Inter", "Lucide"]) {
      await expect(notices.getByTestId("about-notice").filter({ hasText: name })).toHaveCount(1);
    }
    await expect(page.getByText("could not be read")).toHaveCount(0);
  });
});

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The welcome screen of a host with nothing installed and its one-click
// setup, against the deterministic test-mode Admin: Guided Setup run through
// by itself on the newest release, its found devices shown before anything is
// saved, and Guided Setup taking over where an answer is needed.
import { expect, test, ADMIN_PASSWORD } from "./fixtures/admin";
import type { Page, Route } from "@playwright/test";
import { SHELLY_METER, apiInverter } from "./helpers/discovery-state";

const SECOND_METER = { ...SHELLY_METER, ip: "192.168.100.95", serial: "SHELLYE2E2" };

/** Signed in from the top bar of the page the bare address shows, as an owner opens the console. */
async function signedIn(page: Page) {
  await page.goto("/");
  const screen = page.getByTestId("sign-in-screen");
  await expect(screen.or(page.getByTestId("sign-in"))).toBeVisible();
  if (!(await screen.isVisible())) await page.getByTestId("sign-in").click();
  await page.fill("#admin-password", ADMIN_PASSWORD);
  await page.getByTestId("sign-in-submit").click();
  await expect(page.locator(".app")).toBeVisible();
  await expect(page).toHaveURL(/\/#\/welcome$/);
}

/** The catalogue as the server sends it, with the build already aligned with this Admin as the newest release, or another one named. */
async function newestRelease(page: Page, tag = "latest") {
  await page.route("**/api/setup/releases", async (route: Route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), default_release: tag } });
  });
}

/** A deployment that prepares once and then starts, as the server answers it. */
async function deployment(page: Page) {
  const state = { prepared: false, running: false, prepares: 0, starts: 0 };
  const plan = () => ({ prepared: state.prepared, can_prepare: true, workspace: "/srv/ems", generated_config: { ready: true, path: "/data/generated/config.json" }, docker: { state: "ready", mode: "deployment_controller", server_version: "27.0", message: "Docker is available." }, images: [{ service: "ems", image: "ghcr.io/x/ems:latest" }] });
  await page.route("**/api/setup/deployment/plan", (route: Route) => route.fulfill({ json: plan() }));
  await page.route("**/api/setup/deployment/prepare", (route: Route) => {
    state.prepares += 1;
    return route.fulfill({ json: { ok: true, job_id: "prep-1", status: "running", steps: [{ label: "Download images", status: "running" }] } });
  });
  await page.route("**/api/setup/deployment/jobs/*", (route: Route) => {
    state.prepared = true;
    return route.fulfill({ json: { job_id: "prep-1", status: "succeeded", steps: [{ label: "Download images", status: "done" }] } });
  });
  await page.route("**/api/setup/deployment/status", (route: Route) => route.fulfill({ json: { prepared: state.prepared, running: state.running, services: [], errors: [], dashboard_url: "http://localhost:8080" } }));
  await page.route("**/api/setup/deployment/start", (route: Route) => {
    state.starts += 1;
    return route.fulfill({ json: { ok: true, job_id: "start-1", status: "running", steps: [{ label: "Start containers", status: "running" }] } });
  });
  await page.route("**/api/setup/deployment/start/jobs/*", (route: Route) => {
    state.running = true;
    return route.fulfill({ json: { job_id: "start-1", status: "succeeded", steps: [{ label: "Start containers", status: "done" }], dashboard_url: "http://localhost:8080" } });
  });
  return state;
}

test.describe("Modern Admin: the welcome screen", { tag: ["@smoke", "@setup"] }, () => {
  test("with nothing installed the console opens on it without the menu, the automatic setup and step by step side by side and a restore below", async ({ page }) => {
    await signedIn(page);
    await expect(page).toHaveURL(/\/#\/welcome$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Get started");
    await expect(page.getByTestId("welcome")).toHaveAttribute("data-phase", "idle");
    await expect(page.locator(".sidebar")).toHaveCount(0);
    await expect(page.locator(".topbar-mark")).toBeVisible();
    const auto = page.getByTestId("quick-path-auto");
    const manual = page.getByTestId("quick-path-manual");
    for (const path of [auto, manual]) {
      await expect(path.locator(".pros li")).toHaveCount(3);
      await expect(path.locator(".cons li")).toHaveCount(2);
    }
    await expect(auto.getByRole("heading", { level: 3 })).toHaveText("Automatic");
    await expect(manual.getByRole("heading", { level: 3 })).toHaveText("Step by step");
    const [autoBox, manualBox] = [await auto.boundingBox(), await manual.boundingBox()];
    expect(manualBox.x).toBeGreaterThan(autoBox.x + autoBox.width - 1);
    expect([manualBox.y, manualBox.height].map(Math.round)).toEqual([autoBox.y, autoBox.height].map(Math.round));
    await expect(page.getByTestId("quick-begin")).toHaveText("Set up automatically");
    await expect(page.getByTestId("quick-manual")).toHaveText("Set up step by step");
    expect(await page.getByTestId("quick-manual").getAttribute("class")).toBe(await page.getByTestId("quick-begin").getAttribute("class"));
    await expect(page.getByTestId("quick-manual")).toHaveAttribute("href", "#/setup");
    await expect(page.getByTestId("quick-restore")).toHaveAttribute("href", "#/backups/restore");
    const help = page.getByTestId("welcome-help");
    await expect(help.getByRole("heading", { level: 3 })).toHaveText("Need help?");
    await expect(help.getByTestId("help-chat-link")).toHaveAttribute("href", /^https:\/\/matrix\.to\//);
    await expect(help.getByTestId("help-page")).toHaveAttribute("href", /automatic-setup/);
    for (const way of ["question", "problem", "docs", "glossary"]) await expect(help.getByTestId(`help-${way}`)).toHaveAttribute("target", "_blank");
    await expect(help.getByTestId("help-support")).toHaveCount(0);
    const desktop = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.locator(".bottom-nav")).toHaveCount(0);
    expect((await manual.boundingBox()).y).toBeGreaterThan((await auto.boundingBox()).y);
    await page.setViewportSize(desktop);
    await page.goto("/#/status");
    await expect(page.locator(".sidebar")).toBeVisible();
    await expect(page.getByTestId("start-setup")).toHaveAttribute("href", "#/welcome");
    await page.goto("/#/welcome");
    await expect(page.locator(".sidebar")).toHaveCount(0);
    await page.getByTestId("quick-manual").click();
    await expect(page.getByTestId("setup-begin")).toBeEnabled();
    await expect(page.locator(".sidebar")).toBeVisible();
  });

  test("with nothing installed the console checks for an EMS without asking one, so no check is refused", async ({ page }) => {
    const checks = ["/api/ui-config", "/api/admin/ems/upstream"];
    const refused: string[] = [];
    const asked: string[] = [];
    page.on("response", (response) => {
      const path = new URL(response.url()).pathname;
      if (checks.includes(path) && response.status() >= 400) refused.push(`${response.status()} ${path}`);
    });
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (checks.includes(path)) asked.push(path);
    });
    await page.clock.install();
    await signedIn(page);
    await page.clock.runFor(31_000);
    await expect.poll(() => asked.filter((path) => path === "/api/admin/ems/upstream").length).toBeGreaterThanOrEqual(3);
    expect(asked).not.toContain("/api/ui-config");
    expect(refused).toEqual([]);
  });
});

test.describe("Modern Admin: the welcome screen of a host already set up", { tag: ["@setup"] }, () => {
  test("says so, still without the menu, and leads to the dashboard and the assistant", async ({ page, seedAdminScenario }) => {
    await signedIn(page);
    await expect(page.getByTestId("quick-paths")).toBeVisible();
    await seedAdminScenario("mixed_transports");
    await page.route("**/api/admin/maintenance/overview", async (route: Route) => {
      const response = await route.fetch().catch(() => null);
      const body = await response?.json().catch(() => null);
      if (!response || !body) return;
      body.install_state = { ...body.install_state, state: "standard_install" };
      body.docker = { ...body.docker, available: true };
      body.containers = { ...body.containers, ems: { ...body.containers?.ems, found: true, running: true, status: "running" } };
      await route.fulfill({ response, json: body }).catch(() => {});
    });
    await page.reload();
    await expect(page.getByTestId("quick-settled")).toBeVisible();
    await expect(page.locator(".sidebar")).toHaveCount(0);
    await expect(page.getByTestId("quick-dashboard")).toHaveAttribute("href", "#/overview");
    await expect(page.getByTestId("quick-settled").getByRole("link", { name: "To the assistant" })).toHaveAttribute("href", "#/assistant");
    await page.getByTestId("quick-dashboard").click();
    await expect(page.locator(".sidebar")).toBeVisible();
  });
});

test.describe("Modern Admin: the one-click setup", { tag: ["@setup"] }, () => {
  test("finds the devices, shows them before anything is saved, keeps them over a reload, and Save sets up and starts the EMS", async ({ page, seedDiscoveryState }) => {
    await newestRelease(page);
    const deploy = await deployment(page);
    await signedIn(page);
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER, apiInverter("SNE2EQUICK1", "192.168.100.21")] });
    const writes: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/api\/setup\/config\/(write|apply)$/.test(request.url())) writes.push(request.url());
    });

    await page.getByTestId("quick-begin").click();
    const review = page.getByTestId("quick-review");
    await expect(review).toBeVisible({ timeout: 60_000 });
    const found = page.getByTestId("quick-found");
    await expect(found.locator("li[data-kind='grid_meter']")).toContainText("192.168.100.93");
    await expect(found.locator("li[data-kind='battery']")).toHaveCount(1);
    await expect(found.locator("li[data-kind='battery']")).toContainText("192.168.100.21");
    await expect(found.locator("li[data-kind='grid_meter'] .chip")).toHaveText("Grid meter");
    await expect(found.locator("li[data-kind='battery'] .chip")).toHaveText("Inverter with battery");
    await expect(page.getByTestId("quick-blocker")).toHaveCount(0);
    await expect(page.getByTestId("quick-limits")).toHaveText(/^Release latest · max 800\sW · per device 800\sW$/);
    await expect(page.getByTestId("quick-save")).toBeEnabled();
    expect(writes).toEqual([]);
    expect(deploy.prepares).toBe(0);

    await expect(page.getByTestId("workflow-banner")).toHaveCount(0);
    await page.goto("/#/status");
    await expect(page.getByTestId("workflow-continue")).toHaveAttribute("href", "#/welcome");
    await page.getByTestId("workflow-continue").click();
    await expect(page.getByTestId("quick-review")).toBeVisible();

    await page.reload();
    await expect(page.getByTestId("quick-review")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId("quick-found").locator("li[data-kind='battery']")).toHaveCount(1);

    await page.getByTestId("quick-save").click();
    await expect(page.getByTestId("quick-done")).toBeVisible({ timeout: 60_000 });
    expect(writes.length).toBe(1);
    expect(writes[0]).toMatch(/\/config\/write$/);
    expect([deploy.prepares, deploy.starts]).toEqual([1, 1]);
    await expect(page.getByTestId("quick-dashboard")).toHaveAttribute("href", "#/overview");
    await expect(page.getByTestId("notice").filter({ hasText: "EMS is installed and running" })).toHaveAttribute("data-important", "true");
    expect(await page.evaluate(() => localStorage.getItem("ems-admin-quick-setup"))).toBeNull();
  });

  test("with more than one grid meter it asks which, and Save waits for the answer", async ({ page, seedDiscoveryState }) => {
    await newestRelease(page);
    await signedIn(page);
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER, SECOND_METER, apiInverter("SNE2EQUICK2", "192.168.100.22")] });
    await page.getByTestId("quick-begin").click();
    await expect(page.getByTestId("quick-review")).toBeVisible({ timeout: 60_000 });
    const meters = page.getByTestId("quick-meters");
    await expect(meters.locator("label")).toHaveCount(2);
    await expect(page.getByTestId("quick-blocker")).toHaveAttribute("data-blocker", "chooseMeter");
    await expect(page.getByTestId("quick-save")).toBeDisabled();
    await meters.locator("label").filter({ hasText: "192.168.100.95" }).click();
    await expect(page.getByTestId("quick-found").locator("li[data-kind='grid_meter']")).toContainText("192.168.100.95");
    await expect(page.getByTestId("quick-meters")).toHaveCount(0);
    await expect(page.getByTestId("quick-save")).toBeEnabled();
  });

  test("with no battery found it says so, and step by step takes over at the search", async ({ page }) => {
    await newestRelease(page);
    await signedIn(page);
    await page.getByTestId("quick-begin").click();
    await expect(page.getByTestId("quick-review")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId("quick-blocker")).toHaveAttribute("data-blocker", "noBattery");
    await expect(page.getByTestId("quick-save")).toBeDisabled();
    await page.getByTestId("quick-change").click();
    await expect(page).toHaveURL(/\/#\/setup$/);
    await expect(page.getByTestId("setup-step-devices")).toHaveAttribute("aria-selected", "true");
  });

  test("a reload while the EMS downloads carries on saving without writing the settings again, and the way out stays offered", async ({ page, seedDiscoveryState }) => {
    await newestRelease(page);
    const state = { prepares: 0, held: true };
    await page.route("**/api/setup/deployment/plan", (route: Route) => route.fulfill({ json: { prepared: !state.held, can_prepare: true, workspace: "/srv/ems", generated_config: { ready: true, path: "/data/generated/config.json" }, docker: { state: "ready", mode: "deployment_controller" }, images: [] } }));
    await page.route("**/api/setup/deployment/prepare", (route: Route) => {
      state.prepares += 1;
      return route.fulfill({ json: { ok: true, job_id: `prep-${state.prepares}`, status: "running", steps: [] } });
    });
    await page.route("**/api/setup/deployment/jobs/*", (route: Route) => route.fulfill({ json: state.held ? { status: "running", steps: [] } : { status: "succeeded", steps: [] } }));
    let running = false;
    await page.route("**/api/setup/deployment/status", (route: Route) => route.fulfill({ json: { prepared: !state.held, running, services: [], errors: [] } }));
    await page.route("**/api/setup/deployment/start", (route: Route) => route.fulfill({ json: { ok: true, job_id: "start-1", status: "running", steps: [] } }));
    await page.route("**/api/setup/deployment/start/jobs/*", (route: Route) => {
      running = true;
      return route.fulfill({ json: { status: "succeeded", steps: [] } });
    });
    await signedIn(page);
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER, apiInverter("SNE2EQUICK5", "192.168.100.25")] });
    const writes: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith("/api/setup/config/write")) writes.push(request.url());
    });
    await page.getByTestId("quick-begin").click();
    await expect(page.getByTestId("quick-save")).toBeEnabled({ timeout: 60_000 });
    await page.getByTestId("quick-save").click();
    const welcome = page.getByTestId("welcome");
    await expect(welcome.locator("[data-stage='prepare']")).toHaveAttribute("data-state", "running");
    await expect(page.getByTestId("quick-instead")).toBeVisible();
    expect([writes.length, state.prepares]).toEqual([1, 1]);

    state.held = false;
    await page.reload();
    await expect(page.getByTestId("quick-done")).toBeVisible({ timeout: 60_000 });
    expect(writes.length).toBe(1);
    expect(await page.evaluate(() => localStorage.getItem("ems-admin-quick-setup"))).toBeNull();
  });

  test("a reload once the EMS runs, before the start job answered, finishes without asking anything again", async ({ page, seedDiscoveryState }) => {
    await newestRelease(page);
    const deploy = await deployment(page);
    await page.unroute("**/api/setup/deployment/start/jobs/*");
    await page.route("**/api/setup/deployment/start/jobs/*", (route: Route) => route.fulfill({ json: { job_id: "start-1", status: "running", steps: [] } }));
    await signedIn(page);
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER, apiInverter("SNE2EQUICK6", "192.168.100.26")] });
    await page.getByTestId("quick-begin").click();
    await expect(page.getByTestId("quick-save")).toBeEnabled({ timeout: 60_000 });
    await page.getByTestId("quick-save").click();
    await expect(page.getByTestId("welcome").locator("[data-stage='start']")).toHaveAttribute("data-state", "running");
    const starts: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/api\/(setup\/deployment\/start|admin\/start-path)$/.test(request.url())) starts.push(request.url());
    });
    deploy.running = true;
    await page.route("**/api/setup/workflow", (route: Route) => route.fulfill({ json: { ok: true, workflow: null } }));
    await page.route("**/api/admin/system-alignment/status", async (route: Route) => {
      const response = await route.fetch();
      const data = await response.json();
      await route.fulfill({ response, json: { ...data, transition: data.transition ? { ...data.transition, stage: "completed" } : null } });
    });
    await page.reload();
    await expect(page.getByTestId("quick-done")).toBeVisible({ timeout: 60_000 });
    expect(starts).toEqual([]);
    expect(deploy.starts).toBe(1);
    expect(await page.evaluate(() => localStorage.getItem("ems-admin-quick-setup"))).toBeNull();
  });

  test("a deployment that needs an answer stops there, and step by step takes over at that step", async ({ page, seedDiscoveryState }) => {
    await newestRelease(page);
    await page.route("**/api/setup/deployment/plan", (route: Route) => route.fulfill({ json: { prepared: false, can_prepare: false, workspace: "/srv/ems", generated_config: { ready: true, path: "/data/generated/config.json" }, docker: { state: "socket_missing", mode: "discovery_only", message: "Docker is not reachable." }, images: [] } }));
    await signedIn(page);
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER, apiInverter("SNE2EQUICK3", "192.168.100.23")] });
    await page.getByTestId("quick-begin").click();
    await expect(page.getByTestId("quick-save")).toBeEnabled({ timeout: 60_000 });
    await page.getByTestId("quick-save").click();
    const stopped = page.getByTestId("quick-stopped");
    await expect(stopped).toHaveAttribute("data-reason", "prepare");
    await expect(page.getByTestId("welcome-help").getByTestId("help-chat-link")).toBeVisible();
    await expect(stopped.locator("[data-stage='save']")).toHaveAttribute("data-state", "done");
    await expect(stopped.locator("[data-stage='prepare']")).toHaveAttribute("data-state", "failed");
    await page.getByTestId("quick-continue").click();
    await expect(page).toHaveURL(/\/#\/setup$/);
    await expect(page.getByTestId("setup-step-deployment")).toHaveAttribute("aria-selected", "true");
  });

  test("a newest release that needs a newer Admin console updates it first, and a refused update stops there", async ({ page }) => {
    await newestRelease(page, "v9.9.10");
    const updates: string[] = [];
    await page.route("**/api/setup/system-build/update-admin", (route: Route) => {
      updates.push(route.request().postDataJSON().tag);
      return route.fulfill({ status: 503, json: { ok: false, error: "admin_update_unavailable", message: "The Admin console cannot be replaced here." } });
    });
    await signedIn(page);
    await page.getByTestId("quick-begin").click();
    const stopped = page.getByTestId("quick-stopped");
    await expect(stopped).toHaveAttribute("data-reason", "adminUpdate", { timeout: 60_000 });
    expect(updates).toEqual(["v9.9.10"]);
    await expect(stopped.locator("[data-stage='release']")).toHaveAttribute("data-state", "failed");
    await page.getByTestId("quick-continue").click();
    await expect(page.getByTestId("setup-release")).toBeVisible();
  });
});

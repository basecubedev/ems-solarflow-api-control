// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// The Admin console's own pages in the one app at the root. It is driven here
// against the deterministic test-mode Admin: the sign-in, the language, and the
// pages whose writes it runs itself -- a backup from creation through details,
// restore and deletion.
import { readFileSync } from "node:fs";
import { expect, test, ADMIN_PASSWORD } from "./fixtures/admin";
import type { Page, Route } from "@playwright/test";
import { post } from "./helpers/setup-authority";
import { E3DC_SYSTEM, OPENDTU_INVERTER, SHELLY_METER, SUNSPEC_INVERTER, apiInverter } from "./helpers/discovery-state";
import { routeRunnablePlan } from "./helpers/container-plan";

/** The sign-in, opened from the top bar where the address showed the dashboard's pages. */
async function signIn(page: Page, password = ADMIN_PASSWORD) {
  const screen = page.getByTestId("sign-in-screen");
  await expect(screen.or(page.getByTestId("sign-in"))).toBeVisible();
  if (!(await screen.isVisible())) await page.getByTestId("sign-in").click();
  await expect(screen).toBeVisible();
  await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "login");
  await page.fill("#admin-password", password);
  await page.getByTestId("sign-in-submit").click();
}

async function openModern(page: Page, hash = "") {
  await page.goto(`/${hash}`);
  await signIn(page);
  await expect(page.locator(".app")).toBeVisible();
  if (!hash) await expect(page).toHaveURL(/\/#\/welcome$/);
}


/** Adds a device the way the page offers it: **Add a device**, then its row. */
async function addDevice(page, id) {
  await page.getByTestId("add-device").click();
  const dialog = page.getByTestId("add-device-dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByTestId(`add-${id}`).click();
  await expect(dialog).toBeHidden();
}

test.describe("Modern Admin: signing in", { tag: ["@smoke"] }, () => {
  test("a wrong password is refused in words, the right one opens the console, signing out leads to the Overview", async ({ page }) => {
    await page.goto("/");
    await signIn(page, "not-the-password");
    await expect(page.getByRole("alert")).toHaveText("Wrong password.");
    await expect(page.locator(".app")).toHaveCount(0);

    await page.fill("#admin-password", ADMIN_PASSWORD);
    await page.getByTestId("sign-in-submit").click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Get started");

    await page.evaluate(() => {
      const seen = { signIn: false };
      (globalThis as unknown as { signInSeen: typeof seen }).signInSeen = seen;
      new MutationObserver((records) => {
        for (const record of records) {
          for (const node of record.addedNodes) {
            if (node instanceof Element && (node.matches('[data-testid="sign-in-screen"]') || node.querySelector('[data-testid="sign-in-screen"]'))) seen.signIn = true;
          }
        }
      }).observe(document.body, { childList: true, subtree: true });
    });
    const entries = await page.evaluate(() => history.length);
    await page.getByTestId("sign-out").click();
    await expect(page).toHaveURL(/#\/overview$/);
    await expect(page.locator('aside.sidebar a[data-page="assistant"] .lock')).toBeVisible();
    expect(await page.evaluate(() => history.length)).toBe(entries);
    await expect(page.getByTestId("sign-in")).toBeFocused();
    const status = await (await page.request.get("/api/admin/auth/status")).json();
    expect(status.authenticated).toBe(false);
    await expect(page.getByTestId("sign-in-screen")).toHaveCount(0);
    expect(await page.evaluate(() => (globalThis as unknown as { signInSeen: { signIn: boolean } }).signInSeen.signIn)).toBe(false);
  });

  test("a session that ended elsewhere brings the sign-in back", async ({ page }) => {
    await openModern(page);
    await page.request.post("/api/admin/auth/logout");
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
  });

  test("a run the ended session refused is not left behind as a failure once signed in again", async ({ page }) => {
    await openModern(page, "#/diagnostics");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Diagnostics");
    await page.request.post("/api/admin/auth/logout");
    await page.getByTestId("run-checks").click();
    await signIn(page);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Diagnostics");
    await expect(page.getByTestId("run-checks")).toBeEnabled();
    await expect(page.getByRole("alert")).toHaveCount(0);
  });

  test("a sign-out the server refuses leaves the console signed in and says so", async ({ page }) => {
    await openModern(page);
    await page.route("**/api/admin/auth/logout", (route: Route) => route.fulfill({ status: 500, json: { error: "internal_error" } }));
    await page.getByTestId("sign-out").click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page.locator(".app")).toBeVisible();
    await expect(page.getByTestId("sign-in-screen")).toHaveCount(0);
    await expect(page).toHaveURL(/#\/welcome$/);
  });

  test("a password file the console cannot read shows the repair, never a password form", async ({ page }) => {
    await page.route("**/api/admin/auth/status", (route: Route) =>
      route.fulfill({ json: { auth_configured: true, authenticated: false, requires_initial_password: false, recovery_required: true, error: "auth_file_invalid", message: "The password file cannot be read." } }),
    );
    await page.goto("/#/status");
    await expect(page.getByTestId("sign-in-screen")).toHaveAttribute("data-mode", "recovery");
    await expect(page.getByTestId("recovery-retry")).toBeVisible();
    await expect(page.locator("#admin-password")).toHaveCount(0);
  });

  test("the language chosen at the sign-in carries into the console", async ({ page }) => {
    await page.goto("/#/status");
    await page.getByTestId("sign-in-screen").getByRole("button", { name: "DE" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Anmelden");
    await signIn(page);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Status");
    await expect(page.locator("html")).toHaveAttribute("lang", "de");
  });
});

async function withoutBackups(page: Page) {
  await page.route("**/api/admin/maintenance/backups", async (route: Route) => {
    const response = await route.fetch().catch(() => null);
    const body = await response?.json().catch(() => null);
    if (!response || !body) return;
    await route.fulfill({ response, json: { ...body, backups: [], sets: [], summary: { ...body.summary, total: 0, latest_created_at: null } } }).catch(() => {});
  });
}

async function installedAs(page: Page, ems: { running: boolean; found?: boolean }) {
  await page.route("**/api/admin/maintenance/overview", async (route: Route) => {
    const response = await route.fetch().catch(() => null);
    const body = await response?.json().catch(() => null);
    if (!response || !body) return;
    body.install_state = { ...body.install_state, state: "standard_install" };
    body.docker = { ...body.docker, available: true };
    body.containers = { ...body.containers, ems: { ...body.containers?.ems, found: ems.found ?? true, running: ems.running, status: ems.running ? "running" : "exited" } };
    body.links = { ...body.links, dashboard_url: "http://127.0.0.1:9/" };
    await route.fulfill({ response, json: body }).catch(() => {});
  });
}

async function landedAt(page: Page, address: string) {
  await page.goto("about:blank");
  await page.goto(address);
  await expect(page.locator(".app[data-landed]")).toBeVisible();
}

async function opens(page: Page, task: string, address: RegExp, target: string) {
  await page.goto("/#/assistant");
  await page.getByTestId("assistant-tasks").locator(`[data-task="${task}"]`).click();
  await expect(page).toHaveURL(address);
  await expect(page.getByTestId(target)).toBeVisible();
}

test.describe("Modern Admin: the assistant", { tag: ["@smoke"] }, () => {
  test("with nothing installed its first step leads to the welcome screen, where the app opens", async ({ page }) => {
    await openModern(page, "#/assistant");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Assistant");
    const steps = page.getByTestId("assistant-steps");
    await expect(steps.locator('[data-step="install"]')).toHaveAttribute("data-state", "todo");
    await expect(steps.locator('[data-step="install"]')).toHaveClass(/next/);
    await expect(steps.locator('[data-step="install"]')).toHaveAttribute("aria-current", "step");
    await expect(steps.locator('[data-step="devices"]')).not.toHaveAttribute("aria-current", "step");
    await expect(page.getByTestId("assistant-setup")).toHaveAttribute("href", "#/welcome");
    await expect(page.getByTestId("assistant-setup")).not.toHaveClass(/secondary/);
    await expect(page.getByTestId("assistant-restore")).toHaveAttribute("href", "#/backups/restore");
    await expect(steps.locator('[data-step="devices"]')).toHaveAttribute("data-state", "later");
    await expect(steps.locator('[data-step="backup"]')).toHaveAttribute("data-state", "later");
    await expect(steps.locator("li")).toHaveCount(3);
    await expect(page.getByText("0 of 3 done", { exact: true })).toBeVisible();
    const goal = page.getByTestId("assistant-goal").locator('[data-step="dashboard"]');
    await expect(goal).toHaveAttribute("data-state", "later");
    await expect(goal).toContainText("Watch your system");
    await expect(goal.locator(".status")).toHaveCount(0);
    await expect(page.getByTestId("assistant-tasks")).toHaveCount(0);
    await expect(page.getByTestId("assistant-attention")).toHaveCount(0);
    await expect(page.locator(".sidebar a[href='#/assistant']")).toBeVisible();
    await expect(page.locator(".sidebar a[data-page='overview']")).toHaveCount(0);
    await expect(page.locator(".sidebar .nav-group-label")).toHaveText(["Admin"]);
    await expect(page.getByTestId("nav-mark-assistant")).toHaveClass(/warning/);

    await landedAt(page, "/");
    await expect(page).toHaveURL(/\/#\/welcome$/);
    await page.goBack();
    await expect(page).toHaveURL("about:blank");
    await page.goto("/#/assistant");

    await page.getByTestId("assistant-restore").click();
    await expect(page).toHaveURL(/\/#\/backups\/restore$/);
    await expect(page.getByTestId("bring-back")).toBeFocused();
    await page.goto("/#/assistant");
    await page.getByTestId("assistant-setup").click();
    await expect(page).toHaveURL(/\/#\/welcome$/);
    await expect(page.getByTestId("quick-begin")).toBeEnabled();
  });

  test("an unfinished guided setup opens in place of it, at the bare address and at its own", async ({ page }) => {
    const transition = { mode: "fresh_install", stage: "failed_recoverable", system_tag: "latest", operation_id: "op-stuck", resume_available: true, cancel_available: true, worker_active: false, worker_status_available: true };
    await page.route("**/api/admin/system-alignment/status", async (route: Route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), transition } });
    });
    await page.goto("/");
    await signIn(page);
    await expect(page).toHaveURL(/\/#\/setup$/);
    await expect(page.getByTestId("setup-recovery")).toBeVisible();
    await landedAt(page, "/#/assistant");
    await expect(page).toHaveURL(/\/#\/setup$/);
    await landedAt(page, "/#/updates");
    await expect(page).toHaveURL(/\/#\/updates$/);
  });

  test("on an installed system it lists what is left and the ways to the rest, and the app opens on the dashboard", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await installedAs(page, { running: true });
    await withoutBackups(page);
    await landedAt(page, "/");
    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.sidebar a[data-page="overview"]')).toHaveAttribute("aria-current", "page");
    await landedAt(page, "/#/assistant");
    const steps = page.getByTestId("assistant-steps");
    await expect(steps.locator('[data-step="install"]')).toHaveAttribute("data-state", "done");
    await expect(steps.locator('[data-step="devices"]')).toHaveAttribute("data-state", "done");
    await expect(steps.locator('[data-step="devices"]')).toContainText("3 devices are set up.");
    await expect(steps.locator('[data-step="backup"]')).toHaveAttribute("data-state", "todo");
    await expect(steps.locator('[data-step="backup"]')).toHaveClass(/next/);
    await expect(page.getByTestId("assistant-backup")).toHaveAttribute("href", "#/backups/create");
    await expect(page.getByTestId("assistant-dashboard")).toHaveAttribute("href", "#/overview");
    await expect(page.getByTestId("assistant-attention")).toHaveAttribute("href", "#/status");
    await expect(page.getByTestId("assistant-attention")).toContainText(/needs? your attention/);
    await expect(page.getByTestId("assistant-attention")).toContainText("Go to the Status page");
    const tasks = page.getByTestId("assistant-tasks");
    await expect(tasks.locator("[data-task]")).toHaveCount(6);
    await expect(tasks.locator('[data-task="reinstall"]')).toContainText("make a backup first");
    await tasks.locator('[data-task="device"]').click();
    await expect(page).toHaveURL(/\/#\/settings\/devices$/);
    await expect(page.getByTestId("devices-editor")).toBeVisible();

    await page.goto("/#/assistant");
    await page.getByTestId("assistant-backup").click();
    await expect(page).toHaveURL(/\/#\/backups\/create$/);
    await expect(page.getByTestId("create-backup")).toBeFocused();
    await opens(page, "update", /\/#\/updates$/, "releases");
    await opens(page, "settings", /\/#\/settings$/, "settings-features");
    await opens(page, "backup", /\/#\/backups$/, "create-backup");
    await opens(page, "check", /\/#\/diagnostics$/, "run-checks");
    await opens(page, "reinstall", /\/#\/setup$/, "setup-begin");
    await opens(page, "device", /\/#\/settings\/devices$/, "discovery-start");

    await landedAt(page, "/#/services");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Services");
    await expect(page.getByTestId("nav-mark-assistant")).toHaveClass(/info/);
  });

  test("settings without an EMS container leave the installation to do, with the way to Updates", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await installedAs(page, { running: false, found: false });
    await landedAt(page, "/#/assistant");
    await expect(page.getByTestId("assistant-welcome")).toContainText("EMS itself is not installed yet");
    await expect(page.getByTestId("assistant-welcome")).not.toContainText("Your EMS is installed");
    const install = page.getByTestId("assistant-steps").locator('[data-step="install"]');
    await expect(install).toHaveAttribute("data-state", "todo");
    await expect(install).toContainText("the EMS container does not exist");
    await expect(page.getByTestId("nav-mark-assistant")).toHaveClass(/warning/);
    await page.getByTestId("assistant-updates").click();
    await expect(page).toHaveURL(/\/#\/updates$/);
    await expect(page.getByTestId("releases")).toBeVisible();
  });

  test("an overview that cannot be read again is said, with the time of the last answer", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await installedAs(page, { running: true });
    await landedAt(page, "/#/assistant");
    await expect(page.getByTestId("assistant-attention")).toBeVisible();
    await expect(page.getByTestId("assistant-unreadable")).toHaveCount(0);
    await page.route("**/api/admin/maintenance/overview", (route: Route) => route.fulfill({ status: 500, json: { ok: false, error: "internal_error" } }));
    await page.goto("/#/status");
    await page.getByTestId("refresh").click();
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-level", "unreadable");
    await page.goto("/#/assistant");
    await expect(page.getByTestId("assistant-unreadable")).toBeVisible();
    await expect(page.getByTestId("assistant-stale")).toContainText("last readable answer");
    await expect(page.getByTestId("assistant-attention")).toBeVisible();
  });

  test("the dashboard waits while EMS is stopped, and the page speaks the reader's language", async ({ page, seedAdminScenario }) => {
    await page.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await installedAs(page, { running: false });
    await landedAt(page, "/#/assistant");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Assistent");
    await expect(page.getByTestId("assistant-welcome")).toContainText("Dein EMS ist installiert.");
    await expect(page.getByTestId("assistant-goal").locator('[data-step="dashboard"]')).toHaveAttribute("data-state", "later");
    await expect(page.getByTestId("assistant-goal").locator('[data-step="dashboard"]')).toContainText("Öffnet sich, sobald das EMS läuft.");
    await expect(page.getByTestId("assistant-dashboard")).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 2, name: "Was möchtest du tun?" })).toBeVisible();
    await expect(page.getByTestId("assistant-tasks").locator('[data-task="reinstall"]')).toContainText("Neu einrichten");
  });
});

// The seed hook runs behind the page's own session, so the console is signed
// in first and read again once the scenario is in place.
async function seededAt(page: Page, seed: (scenario: string) => Promise<void>, hash: string) {
  await openModern(page);
  await seed("mixed_transports");
  await page.goto(`/${hash}`);
  await page.reload();
  await expect(page.locator(".app")).toBeVisible();
}

test.describe("Modern Admin: overview and status", { tag: ["@smoke"] }, () => {

  test("an incomplete installation is named, with the way out of it", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/status");
    const hero = page.getByTestId("overview-hero");
    await expect(hero).toHaveAttribute("data-level", "error");
    const finding = page.locator('[data-code="installation_incomplete"]');
    await expect(finding).toContainText("Settings without container setup");
    await expect(finding).toContainText("Missing here: Container setup");
    await expect(finding.getByRole("link", { name: "Set up a new system" })).toHaveAttribute("href", "#/setup");
    await expect(page.getByTestId("health-state")).toHaveText("Needs attention");
    await expect(page.getByTestId("tile-control")).toContainText("Calculates only");
  });

  test("the restart saved settings wait for runs in place from the overview's finding: a failure says why and offers it again, a success ends the finding, and a later save raises it afresh", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/status");
    await expect(page.getByTestId("overview-hero")).toHaveAttribute("data-level", "error");
    let restarted = false;
    let rewritten = false;
    let attempts = 0;
    await routeRunnablePlan(page, () => ({ state: restarted && !rewritten ? "current" : "pending" }));
    await page.route("**/api/admin/maintenance/overview", async (route) => {
      const response = await route.fetch();
      const overview = await response.json();
      if (!restarted || rewritten) {
        const waiting = { code: "settings_await_restart", severity: "info", title: "Saved settings are newer than the running EMS", message: "", next: "" };
        overview.health = { ...overview.health, findings: [...(overview.health?.findings || []), waiting] };
      }
      await route.fulfill({ response, json: overview });
    });
    await page.route("**/api/admin/maintenance/containers/sync", (route) => {
      attempts += 1;
      if (attempts === 1) return route.fulfill({ status: 500, json: { ok: false, status: "error", error: "sync_failed", message: "docker compose up failed" } });
      restarted = true;
      return route.fulfill({ json: { ok: true, status: "completed", steps: [{ service: "ems", action: "recreate", status: "ok" }], warnings: [] } });
    });
    await page.getByTestId("refresh").click();

    const finding = page.locator('[data-code="settings_await_restart"]');
    await expect(finding).toBeInViewport();
    await expect(finding).toContainText("Restart EMS to apply the saved settings.");
    const confirmation = page.getByRole("dialog", { name: "Restart EMS now?" });
    await finding.getByTestId("restart-ems").click();
    await confirmation.getByTestId("confirm").click();
    await expect(finding.getByTestId("services-result")).toHaveClass(/fault/);
    await expect(finding.getByTestId("restart-ems")).toBeEnabled();

    const reread = page.waitForResponse("**/api/admin/maintenance/overview");
    await finding.getByTestId("restart-ems").click();
    await confirmation.getByTestId("confirm").click();
    await reread;
    await expect(finding).toHaveCount(0);
    await expect(page).toHaveURL(/#\/status$/);
    expect(attempts).toBe(2);

    rewritten = true;
    await page.getByTestId("refresh").click();
    await expect(finding).toBeVisible();
    await expect(finding.getByTestId("services-result")).toHaveCount(0);
    await expect(finding.getByTestId("restart-ems")).toBeEnabled();
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("an inverter just added stays open when the next one is added", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const inverters = page.locator('section.device[data-device^="inverter-"]');
    await addDevice(page, "local");
    const first = inverters.last();
    const firstId = await first.getAttribute("data-device");
    await expect(first.locator("button.summary")).toHaveAttribute("aria-expanded", "true");

    await addDevice(page, "local");
    await expect(inverters.last()).not.toHaveAttribute("data-device", firstId as string);
    await expect(page.locator(`section.device[data-device="${firstId}"] button.summary`)).toHaveAttribute("aria-expanded", "true");
  });

  test("services show what should run and refuse a restart they cannot do", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/services");
    await expect(page.locator('[data-service="ems"]')).toContainText("Not set up");
    await expect(page.getByTestId("sync")).toBeDisabled();
    await expect(page.getByText("Docker or the container setup is not available")).toBeVisible();
  });

  test("the bundled InfluxDB is offered under Updates, lit in the menu, upgraded behind its backup and rolled back", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    await page.goto("/#/status");
    await page.reload();
    await expect(page.getByTestId("nav-mark-updates")).toHaveClass(/info/);
    await page.locator('.sidebar a[data-page="updates"]').click();
    const row = page.getByTestId("update-influxdb");
    await expect(row).toHaveAttribute("data-state", "available");
    await expect(row).toContainText("The update may take a very long time. Do not restart the system while it runs.");
    await expect(page.getByTestId("influx-state")).toHaveCount(0);
    const offer = (await row.locator(".name .num").textContent()) || "";
    expect(offer).toMatch(/^InfluxDB 2\.7 → 2\.\d+\.\d+$/);
    const target = offer.split("→")[1].trim();

    await page.getByTestId("influx-upgrade").click();
    const upgrade = page.getByRole("dialog", { name: `Upgrade InfluxDB to ${target}?` });
    await expect(upgrade).toContainText("A full InfluxDB backup is made first and checked");
    await expect(upgrade).toContainText("Do not restart the system while it runs.");
    await expect(upgrade).toContainText("2.7 cannot open the converted data");
    await upgrade.getByTestId("confirm").click();

    await expect(page.getByTestId("influx-outcome")).toContainText("InfluxDB is upgraded.");
    await expect(page.getByRole("list", { name: "Upgrade progress" }).locator('li[data-state="done"]')).toHaveCount(7);
    await expect(page.getByTestId("influx-current")).toHaveText(target);
    await expect(page.getByTestId("influx-last")).toContainText(`Upgraded from 2.7 to ${target}`);
    await expect(row).toHaveAttribute("data-state", "current");
    await expect(row).toContainText("Up to date");
    await expect(page.getByTestId("influx-upgrade")).toHaveCount(0);
    await expect(page.getByTestId("nav-mark-updates")).toHaveCount(0);

    const wayBack = page.getByTestId("influx-way-back");
    await expect(wayBack).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("influx-rollback")).toBeHidden();
    await wayBack.getByText("Way back to the previous version").click();
    await page.getByTestId("influx-rollback").click();
    const rollback = page.getByRole("dialog", { name: "Roll InfluxDB back to 2.7?" });
    await expect(rollback).toContainText("set aside (not deleted)");
    await rollback.getByTestId("confirm").click();

    await expect(page.getByTestId("influx-outcome")).toContainText("InfluxDB is back on the previous version.");
    await expect(page.getByTestId("influx-current")).toHaveText("2.7");
    await expect(page.getByTestId("influx-last")).toContainText("Rolled back to 2.7");
    await expect(page.getByTestId("influx-rollback")).toHaveCount(0);
    await expect(page.getByTestId("influx-way-back")).toHaveCount(0);
    await expect(page.getByTestId("influx-upgrade")).toBeVisible();
    await expect(page.getByTestId("nav-mark-updates")).toHaveClass(/info/);
  });

  test("an InfluxDB upgrade says in its own line which step runs, and there how it ended, with the new version up to date", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    let held = true;
    await page.route("**/api/admin/maintenance/influxdb/jobs/*", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      if (held) {
        body.status = "running";
        body.steps = body.steps.map((step: Record<string, unknown>, index: number) => ({ ...step, state: index < 3 ? "done" : index === 3 ? "running" : "pending" }));
        delete body.result;
      }
      await route.fulfill({ response, json: body });
    });
    await page.goto("/#/updates");
    await page.reload();
    const row = page.getByTestId("update-influxdb");
    await expect(row).toHaveAttribute("data-state", "available");
    await page.getByTestId("influx-upgrade").click();
    await page.getByRole("dialog", { name: /Upgrade InfluxDB to/ }).getByTestId("confirm").click();

    await expect(row).toHaveAttribute("data-run", "running");
    await expect(row).toContainText("Step 4 of 7 · Back up InfluxDB and check the backup");
    await expect(row.locator(".status")).toHaveText("Upgrading");
    await expect(page.getByTestId("influx-upgrade")).toHaveCount(0);

    held = false;
    await expect(row).toHaveAttribute("data-run", "done");
    await expect(row.getByTestId("influx-line-outcome")).toHaveText("InfluxDB is upgraded.");
    await expect(page.getByTestId("update-influxdb-version")).toHaveText(/^InfluxDB 2\.\d+\.\d+$/);
    await expect(row.locator(".status")).toHaveText("Up to date");
    const running = page.locator(".fact", { has: page.getByTestId("influx-current") });
    await expect(running.locator(".status")).toHaveText("Up to date");
    await expect(page.getByTestId("influx-outcome")).toContainText("InfluxDB is upgraded.");
  });

  test("an InfluxDB upgrade the device lacks the memory for is shown with its figures and not offered", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_low_memory");
    await page.goto("/#/status");
    await page.reload();
    await expect(page.getByTestId("nav-mark-updates")).toHaveClass(/info/);
    await page.locator('.sidebar a[data-page="updates"]').click();
    const row = page.getByTestId("update-influxdb");
    await expect(row).toHaveAttribute("data-state", "low_memory");
    await expect(row.locator(".name .num")).toHaveText(/^InfluxDB 2\.7 → 2\.\d+\.\d+$/);
    await expect(row).toContainText("it needs about 124 MB free, 100 MB of memory and swap are free");
    await expect(page.getByTestId("influx-upgrade")).toHaveCount(0);
    await expect(page.getByTestId("influx-state")).toContainText("Switch on swap, shorten the retention under Settings");
  });

  test("a start that takes long is stopped from the card, and the run that did not finish is checked again", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    const record = { from_image: "influxdb:2.7", to_image: "influxdb:2.9.1", backup: "ems-influxdb-b.tar.gz", started_at: "2026-11-18T10:00:00Z" };
    const base = { ok: true, current_image: "influxdb:2.9.1", target_image: "influxdb:2.9.1", current_version: "2.9.1", target_version: "2.9.1", container: { name: "ems-influxdb", running: true, found: true, image: "influxdb:2.9.1" } };
    const plans = {
      slow: { ...base, state: "busy", slow: true, live: true, last: { ...record, state: "running", finished_at: null }, rollback: null, recheck: null },
      stopped: {
        ...base, state: "current", last: { ...record, state: "failed", finished_at: "2026-11-18T10:40:00Z", message: "Waiting was stopped on request; InfluxDB may still be starting." },
        rollback: { available: true, to_image: "influxdb:2.7", backup: record.backup, since: record.started_at, reason: null }, recheck: { available: true, reason: null },
      },
      done: { ...base, state: "current", last: { ...record, state: "upgraded", finished_at: "2026-11-18T11:00:00Z" }, rollback: { available: true, to_image: "influxdb:2.7", backup: record.backup, since: record.started_at, reason: null }, recheck: null },
    };
    let plan = plans.slow;
    let readsSinceStop = -1;
    const sent: Record<string, unknown>[] = [];
    await page.route("**/api/admin/maintenance/influxdb", (route: Route) => {
      if (readsSinceStop >= 0 && ++readsSinceStop >= 2) {
        plan = plans.stopped;
        readsSinceStop = -1;
      }
      return route.fulfill({ json: plan });
    });
    await page.route("**/api/admin/maintenance/influxdb/stop-waiting", (route: Route) => {
      sent.push({ stop: route.request().postDataJSON() });
      readsSinceStop = 0;
      return route.fulfill({ status: 202, json: { ok: true, status: "stopping" } });
    });
    await page.route("**/api/admin/maintenance/influxdb/recheck", (route: Route) => {
      sent.push({ recheck: route.request().postDataJSON() });
      plan = plans.done;
      return route.fulfill({ json: { ok: true, status: "completed", message: "InfluxDB runs influxdb:2.9.1 with every bucket and task." } });
    });
    await page.goto("/#/updates");
    await page.reload();

    await expect(page.getByTestId("influx-last")).toContainText("has been running since");
    await page.getByTestId("influx-stop-waiting").click();
    const stop = page.getByRole("dialog", { name: "Stop waiting for InfluxDB?" });
    await expect(stop).toContainText("The run ends as not completed.");
    await expect(stop).toContainText("Roll back then restores the backup made first");
    await stop.getByTestId("confirm").click();

    await expect(page.getByTestId("influx-stop-waiting")).toBeDisabled();
    await expect(page.getByTestId("influx-stop-waiting")).toContainText("Stopping the wait");
    await expect(page.getByTestId("update-influxdb")).toContainText("Look at it", { timeout: 15_000 });
    await expect(page.getByTestId("nav-mark-updates")).toHaveClass(/warning/);
    await expect(page.getByTestId("influx-stop-waiting")).toHaveCount(0);
    await expect(page.getByTestId("influx-way-back")).toBeVisible();
    await expect(page.getByTestId("influx-rollback")).toBeHidden();
    await page.getByTestId("influx-recheck").click();

    await expect(page.getByTestId("influx-recheck-outcome")).toContainText("the upgrade is complete");
    await expect(page.getByTestId("update-influxdb")).toContainText("Up to date");
    await expect(page.getByTestId("influx-recheck")).toHaveCount(0);
    await expect(page.getByTestId("nav-mark-updates")).toHaveCount(0);
    expect(sent).toEqual([{ stop: { confirm: true } }, { recheck: {} }]);
  });

  test("a run this page loses hold of is followed from the server, never reported as not completed", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    const record = { from_image: "influxdb:2.7", to_image: "influxdb:2.9.1", backup: "b.tar.gz", started_at: "2026-11-18T10:00:00Z" };
    const base = { ok: true, target_image: "influxdb:2.9.1", target_version: "2.9.1", rollback: null, recheck: null };
    let plan: Record<string, unknown> = { ...base, state: "available", current_image: "influxdb:2.7", current_version: "2.7", last: null };
    await page.route("**/api/admin/maintenance/influxdb", (route: Route) => route.fulfill({ json: plan }));
    await page.route("**/api/admin/maintenance/influxdb/upgrade", (route: Route) => {
      plan = { ...base, state: "busy", live: true, slow: false, current_image: "influxdb:2.9.1", current_version: "2.9.1", last: { ...record, state: "running", finished_at: null } };
      return route.fulfill({ status: 202, json: { ok: true, job_id: "gone", status: "running", steps: [{ key: "preflight", label: "Check", state: "running", message: null }] } });
    });
    await page.route("**/api/admin/maintenance/influxdb/jobs/gone", (route: Route) => route.fulfill({ status: 404, json: { ok: false, error: "job not found" } }));
    await page.goto("/#/updates");
    await page.reload();

    await page.getByTestId("influx-upgrade").click();
    await page.getByRole("dialog", { name: "Upgrade InfluxDB to 2.9.1?" }).getByTestId("confirm").click();

    await expect(page.getByTestId("influx-last")).toContainText("has been running since");
    await expect(page.getByTestId("influx-detached")).toContainText("the run goes on on the server");
    await expect(page.getByTestId("influx-lost")).toHaveCount(0);
    await expect(page.getByTestId("influx-outcome")).toHaveCount(0);
    plan = { ...base, state: "current", current_image: "influxdb:2.9.1", current_version: "2.9.1", last: { ...record, state: "upgraded", finished_at: "2026-11-18T11:00:00Z" } };
    await page.getByTestId("influx-state").locator("xpath=ancestor::section[1]").getByRole("button", { name: "Refresh" }).click();
    await expect(page.getByTestId("influx-last")).toContainText("Upgraded from 2.7 to 2.9.1");
    await expect(page.getByTestId("update-influxdb")).toContainText("Up to date");
    await expect(page.getByTestId("influx-outcome")).toHaveCount(0);
    await expect(page.getByTestId("influx-detached")).toHaveCount(0);
  });

  test("stopping a way back that waits long says the way back ends and InfluxDB is put back", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    await page.route("**/api/admin/maintenance/influxdb", (route: Route) => route.fulfill({ json: {
      ok: true, state: "busy", slow: true, live: true, current_image: "influxdb:2.7", target_image: "influxdb:2.9.1",
      last: { state: "rolling_back", from_image: "influxdb:2.7", to_image: "influxdb:2.9.1", backup: "b.tar.gz", started_at: "2026-11-01T10:00:00Z", finished_at: "2026-11-01T10:20:00Z", rollback_started_at: "2026-11-18T09:00:00Z" },
      rollback: null, recheck: null,
    } }));
    await page.goto("/#/updates");
    await page.reload();

    await expect(page.getByTestId("influx-last")).toContainText("The way back to 2.7 has been running since");
    await page.getByTestId("influx-stop-waiting").click();
    const stop = page.getByRole("dialog", { name: "Stop waiting for InfluxDB?" });
    await expect(stop).toContainText("The way back ends as not completed.");
    await expect(stop).toContainText("The way back then puts InfluxDB back as it was before it.");
    await stop.getByRole("button", { name: "Cancel" }).click();
    await expect(stop).toHaveCount(0);
  });

  test("the services page leaves the InfluxDB version to the Updates page", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    await page.goto("/#/services");
    await page.reload();
    await expect(page.locator('[data-service="influxdb"]')).toBeVisible();
    await expect(page.getByTestId("influx-upgrade")).toHaveCount(0);
    await expect(page.getByTestId("update-influxdb")).toHaveCount(0);
  });

  test("an installation without the bundled InfluxDB lists no InfluxDB under Updates", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/updates");
    await expect(page.getByTestId("update-release")).toBeVisible();
    await expect(page.getByTestId("update-influxdb")).toHaveCount(0);
    await expect(page.getByTestId("influx-state")).toHaveCount(0);
  });

  test("the settings edit the devices here, with the network search beside them and no way to Classic", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    await expect(page.getByTestId("settings-features")).toContainText("Winter mode");
    await page.getByRole("button", { name: "Devices", exact: true }).click();
    const editor = page.getByTestId("devices-editor");
    await expect(editor.locator("[data-device^='inverter-'], [data-device^='mqtt-']")).toHaveCount(3);
    await expect(editor).toContainText("Zendure via the Zendure cloud");
    await expect(editor.locator('[data-device="zendure-broker"]')).toContainText("read only");
    await expect(page.getByTestId("discovery-start")).toBeVisible();
    await expect(page.locator(".content a[href^='/#']")).toHaveCount(0);
  });

  test("the checks say plainly when there is no EMS to check", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/diagnostics");
    await page.getByTestId("run-checks").click();
    await expect(page.getByTestId("diagnostics-summary")).toContainText("Not available");
    await expect(page.getByText("No running EMS container and no emsctl.py were found")).toBeVisible();
  });

  test("the system page lists the files and stays quiet about a workflow that is idle", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/system");
    await expect(page.getByText("Settings file", { exact: true })).toBeVisible();
    await expect(page.getByText("local_mixed")).toBeVisible();
    await expect(page.getByTestId("recovery-summary")).toHaveCount(0);
  });
});

test.describe("Modern Admin: settings", { tag: ["@smoke"] }, () => {
  test("the settings catalogue and its choices are said in the reader's language", async ({ page, seedAdminScenario }) => {
    await page.addInitScript(() => window.localStorage.setItem("ems-modern.lang", "de"));
    await seededAt(page, seedAdminScenario, "#/settings/expert");
    const expert = page.getByTestId("settings-expert");
    await expert.getByRole("button", { name: /Diagnose & Protokoll/ }).click();
    const level = expert.locator('[data-path="diagnostics.log_level"]');
    await expect(level).toContainText("Protokollstufe");
    await expect(level).toContainText("Legt fest, wie ausführlich das EMS protokolliert.");
    await expect(level.locator("option")).toContainText(["Debug", "Info", "Warnung", "Fehler"]);
    await expect(level.locator(".label")).not.toHaveAttribute("lang", "en");
    await page.getByTestId("settings-search").fill("Schleifenintervall");
    await expect(expert.locator('[data-path="system.loop_interval"]')).toBeVisible();
    await expect(expert.locator('[data-path="diagnostics.log_level"]')).toHaveCount(0);
    await page.getByTestId("settings-search").fill("");
    await page.goto("/#/settings/safety");
    await expect(page.getByTestId("settings-safety")).toContainText("Was das EMS ändern darf");

    await page.goto("/#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await expect(editor).toContainText("Ältere Zendure-Hub-/Hyper-Generation");
    await expect(editor).not.toContainText("Older Zendure Hub / Hyper generation");
    const meter = editor.locator('[data-device="grid-meter"]');
    await meter.getByRole("button", { name: /Netzzähler/ }).click();
    await editor.locator("#grid-type").selectOption("e3dc_modbus");
    await expect(meter).toContainText("E3/DC-Speichersystem über Modbus TCP");
    const port = editor.locator('[data-path="grid_meter.port"]');
    await expect(port.locator(".desc")).toHaveText("Modbus-TCP-Port. Beim E3/DC standardmäßig 502.");
    await expect(port.locator(".label")).not.toHaveAttribute("lang", "en");
  });

  test("a feature is switched on, checked and saved, and the saved settings say so", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    const winter = page.locator('[data-section="winter"]');
    const toggle = winter.getByRole("switch", { name: "Winter mode on or off" });
    const before = await toggle.isChecked();
    await toggle.click();
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");

    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("winter.enabled");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toContainText("Saved, with a backup of the previous settings:");

    await page.reload();
    await expect(page.locator('[data-section="winter"]').getByRole("switch", { name: "Winter mode on or off" })).toBeChecked({ checked: !before });
    await expect(page.getByTestId("settings-changes")).toHaveCount(0);
  });

  test("an opened feature leads to its chapter of the user guide, and Help to the page's", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    const winter = page.locator('[data-section="winter"]');
    await expect(winter.locator(".summary")).toHaveAttribute("aria-expanded", "false");
    await winter.locator(".summary").click();
    const guide = winter.getByTestId("guide-feature.winter");
    await expect(guide).toHaveText("Read about this in the guide");
    await expect(guide).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/winter-mode.html");
    await expect(guide).toHaveAttribute("target", "_blank");
    await page.getByTestId("help-button").click();
    const help = page.getByTestId("help-panel").getByTestId("help-page");
    await expect(help).toContainText("Settings & devices in the user guide");
    await expect(help).toHaveAttribute("href", "https://basecubedev.github.io/ems-solarflow-api-control/user/admin/maintenance.html#3--change-settings");
  });

  test("the frost recorder is a system feature that names where it writes, logging keeps its values open, and Storage places the trace in its card", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/expert");
    const section = (id) => page.locator(`[data-section="${id}"]`);
    await section("diagnostics").locator(".summary").click();
    await expect(section("diagnostics").locator(".summary .name")).toHaveText("Diagnostics & logging");
    await expect(section("diagnostics").locator("details.level")).toHaveCount(0);
    for (const path of ["diagnostics.log_level", "diagnostics.log_buffer_lines", "diagnostics.log_redaction"]) {
      await expect(section("diagnostics").locator(`[data-path="${path}"]`)).toBeVisible();
    }
    await expect(section("diagnostics").locator('[data-path="diagnostics.frost_recorder"]')).toHaveCount(0);
    await expect(section("diagnostics").getByTestId("writes-to")).toHaveCount(0);

    await page.goto("/#/settings/features");
    const features = page.getByTestId("settings-features");
    await expect(features.locator("[data-feature-group]")).toHaveText([/Control features/, /System features/]);
    await expect(features.locator('[data-feature-group="system"] ~ [data-section="frost_recorder"]')).toHaveCount(1);
    await expect(features.locator('[data-feature-group="control"] + [data-section="winter"]')).toHaveCount(1);
    const recorder = section("frost_recorder");
    await expect(recorder.getByRole("switch", { name: "Frost recorder on or off" })).toBeChecked();
    await recorder.locator(".summary").click();
    const line = recorder.getByTestId("writes-to");
    await expect(line).toContainText("Writes to");
    await line.getByRole("link", { name: "Change under Settings → Storage" }).click();

    await expect(page).toHaveURL(/#\/settings\/expert\/storage$/);
    const overview = section("storage").getByTestId("storage-overview");
    await expect(overview).toBeVisible();
    await expect(overview.locator("[data-target]")).toHaveCount(5);
    await expect(overview.locator('[data-target="live_dir"]')).toContainText("Live files");
    await expect(overview.locator('[data-target="frost_trace_dir"]')).toContainText("Frost trace");
    await expect(overview.locator("[data-group]")).toHaveCount(2);
    await expect(overview.locator('[data-group="ram"] [data-target]')).toHaveCount(2);
    await expect(section("storage").locator("details.level")).toHaveCount(0);
    for (const key of ["runtime_state_path", "state_database_path", "history_database_path"]) {
      await expect(overview.locator(`[data-target="${key}"]`).getByTestId(`config-only-${key}`)).toHaveText(`Set in config.json only: storage.${key}`);
    }
    const live = overview.locator('[data-target="live_dir"]');
    await expect(live.locator('[data-path="storage.live_dir"]')).toHaveCount(0);
    await live.getByTestId("change-path-live_dir").click();
    await expect(live.locator('[data-path="storage.live_dir"]')).toBeVisible();
    await expect(overview.locator('[data-path="storage.frost_trace_dir"]')).toHaveCount(0);
    const place = overview.locator('[data-target="frost_trace_dir"] [data-path="storage.frost_trace_location"]');
    await expect(place.getByRole("button")).toHaveText(["RAM", "Data folder (data/diagnostics)", "Own path"]);
    await expect(place.getByRole("button", { name: "RAM" })).toHaveAttribute("aria-pressed", "true");

    await place.getByRole("button", { name: "Own path" }).click();
    await expect(overview.locator('[data-target="frost_trace_dir"] [data-path="storage.frost_trace_dir"]')).toBeVisible();
    await place.getByRole("button", { name: "Data folder (data/diagnostics)" }).click();
    await expect(overview.locator('[data-path="storage.frost_trace_dir"]')).toHaveCount(0);
    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("storage.frost_trace_location");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toContainText("Saved");

    await page.reload();
    await expect(section("storage").locator('[data-path="storage.frost_trace_location"]').getByRole("button", { name: "Data folder (data/diagnostics)" })).toHaveAttribute("aria-pressed", "true");
  });

  test("the Updates page says the automatic update is off and leads to its settings; switched on and saved, it names the next run", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/updates");
    const line = page.getByTestId("auto-update");
    await expect(line).toHaveAttribute("data-state", "off");
    await expect(line.getByTestId("auto-update-off")).toBeVisible();
    await line.getByRole("link", { name: "Set up automatic update" }).click();

    await expect(page).toHaveURL(/#\/settings\/features\/auto_update$/);
    const features = page.getByTestId("settings-features");
    await expect(features.locator('[data-feature-group="system"] ~ [data-section="auto_update"]')).toHaveCount(1);
    const section = page.locator('[data-section="auto_update"]');
    await expect(section.locator(".summary .name")).toHaveText("Automatic update");
    await expect(section.getByTestId("auto-update")).toHaveAttribute("data-state", "off");
    const toggle = section.getByRole("switch", { name: "Automatic update on or off" });
    await expect(toggle).not.toBeChecked();
    await toggle.click();
    for (const path of ["auto_update.channel", "auto_update.stable_releases", "auto_update.frequency", "auto_update.day", "auto_update.window_start", "auto_update.window_end"]) {
      await expect(section.locator(`[data-path="${path}"]`)).toBeVisible();
    }

    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("auto_update.enabled");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toContainText("Saved");
    await expect(section.getByTestId("auto-update")).toHaveAttribute("data-state", "on");
    await expect(section.getByTestId("auto-update-next")).toContainText(/Next run: .+ · stable releases/);

    await page.getByRole("link", { name: "Updates", exact: true }).first().click();
    await expect(page).toHaveURL(/#\/updates$/);
    await expect(line).toHaveAttribute("data-state", "on");
    await expect(line.getByTestId("auto-update-next")).toContainText(/Next run: .+ · stable releases/);
    await expect(line.getByRole("link", { name: "Settings" })).toHaveAttribute("href", /#\/settings\/features\/auto_update$/);
  });

  test("Storage keeps its fields where the EMS does not answer where it writes, at first or once more", async ({ page, seedAdminScenario }) => {
    let answers = false;
    await page.route("**/api/storage", (route) => (answers ? route.fallback() : route.fulfill({ status: 503, contentType: "application/json", body: "{}" })));
    await seededAt(page, seedAdminScenario, "#/settings/expert/storage");
    const storage = page.locator('[data-section="storage"]');
    await expect(storage.getByTestId("storage-overview")).toContainText("The EMS does not answer");
    await expect(storage.locator("[data-target]")).toHaveCount(0);
    await expect(storage.locator('[data-path="storage.frost_trace_location"]')).toBeVisible();

    answers = true;
    await page.goto("/#/settings/features");
    await page.goto("/#/settings/expert/storage");
    await expect(storage.locator("[data-target]")).toHaveCount(5);
    await expect(storage.locator('[data-target="frost_trace_dir"] [data-path="storage.frost_trace_location"]')).toBeVisible();

    answers = false;
    await page.goto("/#/settings/features");
    await page.goto("/#/settings/expert/storage");
    await expect(storage.getByTestId("storage-overview")).toContainText("The EMS does not answer");
    await expect(storage.locator("[data-target]")).toHaveCount(0);
    await expect(storage.locator('[data-path="storage.frost_trace_location"]')).toBeVisible();
    for (const path of ["storage.frost_trace_dir", "storage.live_dir"]) await expect(storage.locator(`[data-path="${path}"]`)).toHaveCount(1);
  });

  test("Saved shows only once the saved settings have been read back", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    await page.locator('[data-section="winter"]').getByRole("switch", { name: "Winter mode on or off" }).click();
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    let release;
    const held = new Promise((resolve) => (release = resolve));
    let readBack;
    const reading = new Promise((resolve) => (readBack = resolve));
    let answered = false;
    page.on("response", (response) => {
      if (response.url().endsWith("/api/admin/maintenance/config/apply")) answered = true;
    });
    const config = /\/api\/admin\/maintenance\/config(\?.*)?$/;
    const hold = async (route) => {
      if (route.request().method() === "GET") {
        if (answered) readBack();
        await held;
      }
      await route.fallback();
    };
    await page.route(config, hold);
    try {
      await page.getByTestId("apply").click();
      await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
      await reading;
      await expect(page.getByTestId("apply")).toHaveText(/Saving…/);
      await expect(page.getByTestId("settings-applied")).toHaveCount(0);
    } finally {
      release();
    }
    await expect(page.getByTestId("settings-applied")).toContainText("Saved, with a backup of the previous settings:");
    await page.unroute(config, hold);
  });

  test("battery care is a feature right after winter mode, with its own name, mark, switch and every setting in view", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    const care = page.locator('[data-section="battery_care"]');
    await expect(care).toBeVisible();
    const sections = await page.locator("[data-section]").evaluateAll((nodes) => nodes.map((node) => node.getAttribute("data-section")));
    expect(sections.indexOf("battery_care")).toBe(sections.indexOf("winter") + 1);
    await expect(care.getByRole("switch", { name: "Battery care on or off" })).toBeVisible();
    await expect(care.locator(".summary .name")).toHaveText("Battery care");
    await expect(care.locator(".summary .icon-tile use")).toHaveAttribute("href", "#i-battery-low");

    await care.locator(".summary").click();
    for (const [key, shipped] of [["summer_full_points", "3"], ["winter_full_points", "4"], ["pv_only_points", "1"], ["min_discharge_w", "50"], ["pv_margin_percent", "20"], ["pv_margin_min_w", "35"]]) {
      const input = care.locator(`[data-path="battery_care.${key}"] input`);
      await expect(input).toBeVisible();
      await expect(input).toHaveValue(shipped);
    }
    await expect(care.locator("details.level")).toHaveCount(0);
  });

  test("the forecast's place is found by name, and the place picked fills latitude and longitude for the save and stays named in the draft", async ({ page, seedAdminScenario }) => {
    const asked: unknown[] = [];
    await page.route("**/api/admin/forecast/places", async (route: Route) => {
      asked.push(route.request().postDataJSON());
      await route.fulfill({ json: { places: [
        { name: "Potsdam", region: "Brandenburg", country_code: "DE", latitude: 52.3989, longitude: 13.0657 },
        { name: "Potsdam", region: "New York", country_code: "US", latitude: 44.6698, longitude: -74.9813 },
      ], attribution: "Place search by Open-Meteo.com, CC BY 4.0", attribution_url: "https://open-meteo.com/" } });
    });
    await seededAt(page, seedAdminScenario, "#/settings");
    const forecast = page.locator('[data-section="forecast"]');
    await forecast.locator(".summary").click();
    await expect(forecast.getByRole("searchbox")).toHaveClass(/\binput\b/);
    await expect(forecast.locator(".privacy")).toContainText("a postal code goes instead to OpenStreetMap's Nominatim, with the language and the country (without one chosen, the countries of the language, then worldwide). Type only a town or a postal code, no street and no name.");
    await forecast.getByRole("searchbox").fill("Potsdam");
    await forecast.getByRole("button", { name: "Search", exact: true }).click();
    const results = forecast.getByRole("list", { name: "Places found" });
    await expect(results.getByRole("button")).toHaveCount(2);
    await expect(forecast.getByText("Click your place to use it:")).toBeVisible();
    await expect(results.getByRole("button", { name: /Brandenburg/ })).toContainText("Use");

    await expect(forecast.getByTestId("place-country")).toHaveValue("");
    await expect(forecast.getByTestId("place-attribution").getByRole("link")).toHaveText("Place search by Open-Meteo.com, CC BY 4.0");
    await results.getByRole("button", { name: /Brandenburg/ }).click();

    await expect(forecast.getByTestId("place-change")).toBeFocused();
    await expect(forecast.locator('[data-path="forecast.latitude"] input')).toHaveValue("52.3989");
    await expect(forecast.locator('[data-path="forecast.longitude"] input')).toHaveValue("13.0657");
    await expect(results).toHaveCount(0);
    await expect(forecast.getByTestId("place-current")).toContainText("Potsdam, Brandenburg, DE");
    await expect(forecast.getByText("Click your place to use it:")).toHaveCount(0);
    await expect(forecast.getByRole("searchbox")).toHaveCount(0);
    await expect(forecast.getByTestId("place-manual")).not.toHaveAttribute("open", "");
    expect(asked).toEqual([{ name: "Potsdam", language: "en" }]);

    await forecast.getByTestId("place-change").click();
    await expect(forecast.getByRole("searchbox")).toBeFocused();
    await forecast.getByTestId("place-country").selectOption("DE");
    await forecast.getByRole("searchbox").fill("14467");
    await forecast.getByRole("button", { name: "Search", exact: true }).click();
    await expect(results.getByRole("button")).toHaveCount(2);
    expect(asked[1]).toEqual({ name: "14467", language: "en", country: "DE" });
    await page.reload();
    await forecast.locator(".summary").click();
    await expect(forecast.getByTestId("place-current")).toContainText("Potsdam, Brandenburg, DE");
    await forecast.getByTestId("place-change").click();
    await expect(forecast.getByTestId("place-country")).toHaveValue("DE");
    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("forecast.latitude");
    await expect(review).toContainText("forecast.longitude");
    await expect(review).toContainText("forecast.place_name");
  });

  test("a coordinate entered by hand clears the name of the place the search picked", async ({ page, seedAdminScenario }) => {
    await page.route("**/api/admin/forecast/places", (route: Route) => route.fulfill({ json: { places: [
      { name: "Paris", region: "Île-de-France", country_code: "FR", latitude: 48.8534, longitude: 2.3488 },
    ] } }));
    await seededAt(page, seedAdminScenario, "#/settings");
    const forecast = page.locator('[data-section="forecast"]');
    await forecast.locator(".summary").click();
    await forecast.getByRole("searchbox").fill("75001 Paris");
    await forecast.getByRole("button", { name: "Search", exact: true }).click();
    await forecast.getByRole("list", { name: "Places found" }).getByRole("button", { name: /Île-de-France/ }).click();
    await expect(forecast.getByTestId("place-current")).toContainText("Paris, Île-de-France, FR");
    await forecast.getByTestId("place-change").click();
    await forecast.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(forecast.getByTestId("place-change")).toBeFocused();
    await expect(forecast.getByRole("searchbox")).toHaveCount(0);

    await forecast.getByTestId("place-manual").locator("summary").click();
    const latitude = forecast.locator('[data-path="forecast.latitude"] input');
    await latitude.click();
    await latitude.press("ControlOrMeta+a");
    await latitude.press("Backspace");
    await expect(forecast.getByTestId("place-manual")).toHaveAttribute("open", "");
    await expect(latitude).toBeFocused();
    await latitude.pressSequentially("48.9");
    await latitude.blur();

    await expect(forecast.getByTestId("place-current")).not.toContainText("Paris");
    await expect(forecast.getByTestId("place-current")).toContainText("Coordinates entered by hand");
    await expect(forecast.getByTestId("place-current")).toContainText("48.9");
    await expect(forecast.getByTestId("place-manual")).toHaveAttribute("open", "");
  });

  test("the forecast publishes to a broker chosen from the ones the EMS knows, and says when there is none", async ({ page, seedAdminScenario }) => {
    let brokers = [
      { ref: "ems-mqtt", address: "ems-mqtt:1883", builtin: true },
      { ref: "garage", address: "192.168.1.10:1883", builtin: false },
    ];
    let builtin = { on: true, refs: ["ems-mqtt"] };
    await page.route("**/api/admin/maintenance/config", async (route: Route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), forecast_brokers: brokers, builtin_broker: builtin } });
    });
    await seededAt(page, seedAdminScenario, "#/settings");
    const forecast = page.locator('[data-section="forecast"]');
    await forecast.locator(".summary").click();
    const broker = forecast.locator('[data-path="forecast.publish.broker"] select');
    await expect(broker.locator("option")).toHaveText(["—", "Built-in MQTT broker", "garage (192.168.1.10:1883)"]);
    await expect(forecast.getByTestId("forecast-publish-note")).toHaveCount(0);
    await forecast.locator('[data-path="forecast.publish.enabled"]').getByRole("switch").click();
    await expect(forecast.getByTestId("forecast-publish-note")).toHaveText("Choose the broker to publish to.");
    await broker.selectOption("garage");
    await expect(forecast.getByTestId("forecast-publish-note")).toHaveCount(0);
    await expect(broker).toHaveValue("garage");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("no broker 'garage' with an address is set up");

    brokers = [];
    builtin = { on: false, refs: ["ems-mqtt"] };
    await page.reload();
    await forecast.locator(".summary").click();
    const held = forecast.locator('[data-path="forecast.publish.broker"] select');
    await expect(held).toBeDisabled();
    await expect(held.locator("option:checked")).toHaveText("garage (not available)");
    await expect(forecast.getByTestId("forecast-publish-note")).toContainText("No broker the forecast can publish to is set up. Switch on the built-in MQTT broker under Add-ons, or use a broker that is switched on and that a device or the grid meter reads from, or one that needs no stored account.");
    await forecast.getByTestId("forecast-publish-addons").click();
    await expect(page).toHaveURL(/#\/settings\/addons$/);
    await expect(page.getByRole("heading", { name: "Built-in MQTT broker" })).toBeVisible();
  });

  test("the forecast switched on without its place opens on the place, and names it missing until one is picked", async ({ page, seedAdminScenario }) => {
    await page.route("**/api/admin/forecast/places", (route: Route) => route.fulfill({ json: { places: [
      { name: "Potsdam", region: "Brandenburg", country_code: "DE", latitude: 52.3989, longitude: 13.0657 },
    ] } }));
    await seededAt(page, seedAdminScenario, "#/settings");
    const forecast = page.locator('[data-section="forecast"]');
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByTestId("section-missing-forecast")).toHaveCount(0);

    await forecast.locator(".head").getByRole("switch").check();
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("section-missing-forecast")).toHaveText("Place missing");
    await expect(page.getByTestId("section-needs-forecast")).toContainText("needs the installation's place");

    await forecast.getByRole("searchbox").fill("Potsdam");
    await forecast.getByRole("button", { name: "Search", exact: true }).click();
    await forecast.getByRole("list", { name: "Places found" }).getByRole("button", { name: /Brandenburg/ }).click();
    await expect(page.getByTestId("section-missing-forecast")).toHaveCount(0);
    await expect(page.getByTestId("section-needs-forecast")).toHaveCount(0);
  });

  test("the forecast and Analytics hold each other's switch, each naming why and the way to the other", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    const forecast = page.locator('[data-section="forecast"]');
    const influx = page.locator('[data-section="influxdb"]');
    const forecastSwitch = forecast.locator(".head").getByRole("switch");
    const influxSwitch = influx.locator(".head").getByRole("switch");
    await expect(influxSwitch).toBeChecked();
    await expect(influxSwitch).toBeEnabled();

    await forecastSwitch.check();
    await expect(influxSwitch).toBeDisabled();
    await expect(page.getByTestId("section-lock-influxdb")).toHaveText("In use by Forecast");
    await influx.locator(".summary").click();
    await expect(page.getByTestId("section-locked-influxdb")).toContainText("Forecast runs only with Analytics: switch Forecast off first.");
    await expect(influxSwitch).toHaveAccessibleDescription(/switch Forecast off first/);
    await page.getByTestId("section-locked-influxdb").getByRole("link", { name: "Open Forecast" }).click();
    await expect(page).toHaveURL(/#\/settings\/features\/forecast$/);
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "true");

    await forecastSwitch.uncheck();
    await expect(influxSwitch).toBeEnabled();
    await influxSwitch.uncheck();
    await expect(forecastSwitch).toBeDisabled();
    await expect(page.getByTestId("section-lock-forecast")).toHaveText("Needs Analytics");
    await expect(page.getByTestId("section-locked-forecast")).toContainText("Forecast runs only with Analytics: switch on Analytics first.");

    await page.evaluate(() => { location.hash = "#/settings/features/influxdb"; });
    await page.evaluate(() => { location.hash = "#/settings/features/forecast"; });
    await expect(page.getByTestId("section-locked-forecast").getByRole("link", { name: "Open Analytics" })).toBeFocused();
  });

  test("a section opened by its address is opened, scrolled to and focused again after a tab change, a folded one too", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/features/forecast");
    const forecast = page.locator('[data-section="forecast"]');
    await expect(forecast.locator(".head").getByRole("switch")).toBeFocused();

    await page.getByRole("button", { name: "Expert", exact: true }).click();
    await page.getByRole("button", { name: "Features", exact: true }).click();
    await page.evaluate(() => { location.hash = "#/settings/features/influxdb"; });
    const influx = page.locator('[data-section="influxdb"]');
    await expect(influx.locator(".summary")).toHaveAttribute("aria-expanded", "true");
    await expect(influx.locator(".summary")).toBeFocused();

    await forecast.locator(".summary").click();
    await forecast.locator(".summary").click();
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "false");
    await page.evaluate(() => { location.hash = "#/settings/features/forecast"; });
    await expect(forecast.locator(".summary")).toHaveAttribute("aria-expanded", "true");
    await expect(forecast.locator(".head").getByRole("switch")).toBeFocused();
  });

  test("a value outside its range is named under its field as it is typed, and the review refuses it", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/safety");
    const minimum = page.locator('[data-path="system.min_output_limit"]');
    const input = minimum.locator("input");
    await input.fill("6000");
    await expect(minimum.getByTestId("value-problem")).toHaveText("Allowed: 0 to 5,000");
    await expect(input).toHaveAttribute("aria-invalid", "true");

    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText(/system\.min_output_limit: .*must be between 0 and/);
    await expect(page.getByTestId("apply")).toHaveCount(0);

    await input.fill("40");
    await expect(minimum.getByTestId("value-problem")).toHaveCount(0);
    await expect(input).not.toHaveAttribute("aria-invalid", "true");
  });

  test("a value away from its default names the default beside it, and an emptied one names it grey in the field", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/safety");
    const minimum = page.locator('[data-path="system.min_output_limit"]');
    const input = minimum.locator("input");
    await input.fill("40");
    await expect(minimum.getByRole("tooltip")).toHaveText("Default: 10 W");
    await expect(minimum.getByRole("tooltip")).toHaveCSS("opacity", "1");
    await expect(input).toHaveAccessibleDescription("Default: 10 W");
    await input.pressSequentially("e");
    await expect(minimum.locator(".form-error")).toHaveText("Enter a whole number");
    await expect(minimum.getByRole("tooltip")).toHaveText("Default: 10 W");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("unreadable-number")).toBeVisible();
    await expect(page.getByTestId("settings-review")).toHaveCount(0);
    await input.fill("");
    await expect(input).toHaveAttribute("placeholder", "10");
    await expect(minimum.getByText("(default)", { exact: true })).toBeVisible();
    await expect(minimum.locator(".badge.default")).toHaveCount(0);
    await input.fill("10");
    await expect(minimum.locator(".badge.default")).toHaveCount(0);

    await page.goto("/#/settings/expert");
    const diagnostics = page.locator('[data-section="diagnostics"]');
    await diagnostics.locator(".summary").click();
    const level = diagnostics.locator('[data-path="diagnostics.log_level"]');
    await level.locator("select").selectOption("debug");
    await expect(level.locator('option[value="info"]')).toHaveText(/\(default\)$/);
    await expect(level.locator("option", { hasText: "(default)" })).toHaveCount(1);
    await expect(level.locator(".badge.default")).toHaveText(/^Default: /);
  });

  test("an emptied value is saved as the value it named grey, on a setting and on a device", async ({ page, seedAdminScenario }) => {
    const save = async () => {
      await page.getByTestId("review").click();
      await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
      await page.getByTestId("apply").click();
      await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
      await expect(page.getByTestId("settings-applied")).toBeVisible();
      await page.reload();
    };
    await seededAt(page, seedAdminScenario, "#/settings/safety");
    const minimum = page.locator('[data-path="system.min_output_limit"]');
    await minimum.locator("input").fill("40");
    await page.goto("/#/settings/devices");
    const inverter = page.getByTestId("devices-editor").locator('[data-device="inverter-0"]');
    await inverter.locator(".summary").click();
    await inverter.locator('[data-path="devices[].min_soc"] input').fill("20");
    await inverter.locator('[data-path="devices[].max_power"] input').fill("700");
    await save();

    await inverter.locator(".summary").click();
    const soc = inverter.locator('[data-path="devices[].min_soc"] input');
    const ceiling = inverter.locator('[data-path="devices[].max_power"] input');
    await expect(soc).toHaveValue("20");
    await expect(ceiling).toHaveValue("700");
    await soc.fill("");
    await expect(soc).toHaveAttribute("placeholder", "15");
    await expect(inverter.locator('[data-path="devices[].min_soc"]').getByText("(default)", { exact: true })).toBeVisible();
    await ceiling.fill("");
    await expect(ceiling).toHaveAttribute("placeholder", "800");
    await expect(inverter.locator('[data-path="devices[].max_power"]').getByText("(default)", { exact: true })).toBeVisible();
    await page.goto("/#/settings/safety");
    await expect(minimum.getByRole("tooltip")).toHaveText("Default: 10 W");
    await minimum.locator("input").fill("");
    await expect(minimum.locator("input")).toHaveAttribute("placeholder", "10");
    await expect(minimum.getByText("(default)", { exact: true })).toBeVisible();
    await save();

    await expect(minimum.locator("input")).toHaveValue("10");
    await expect(minimum.locator(".badge.default")).toHaveCount(0);
    await page.goto("/#/settings/devices");
    await inverter.locator(".summary").click();
    await expect(soc).toHaveValue("15");
    await expect(ceiling).toHaveValue("800");
  });

  test("a power limit names the operating value below it, and lowering the limit lowers it at once", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/safety");
    const total = page.locator('[data-path="system.max_total_power"]');
    await expect(total.getByTestId("operating-value")).toHaveText(/^Operating value: /);
    await expect(page.getByTestId("reset-overrides")).toHaveCount(0);

    await total.locator("input").fill("500");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    await expect(total.locator("input")).toHaveValue("500");
    await expect(total.getByTestId("operating-value")).toHaveText(/^Operating value: 500\sW$/);
  });

  test("in Midnight the operating value stays readable on its badge", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/safety");
    await page.getByTestId("appearance-button").click();
    await page.getByTestId("appearance").getByRole("button", { name: "Midnight", exact: true }).click();
    await page.keyboard.press("Escape");
    await expect(page.locator("html")).toHaveAttribute("data-m-theme", "midnight");

    const badge = page.locator('[data-path="system.max_total_power"]').getByTestId("operating-value");
    await expect(badge).toHaveText(/^Operating value: /);
    const ratio = await badge.evaluate((node) => {
      const luminance = (colour: string) => {
        const channels = (colour.match(/\d+(\.\d+)?/g) ?? []).slice(0, 3).map((part) => Number(part) / 255);
        const linear = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
      };
      const style = getComputedStyle(node);
      const [high, low] = [luminance(style.color), luminance(style.backgroundColor)].sort((a, b) => b - a);
      return (high + 0.05) / (low + 0.05);
    });
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });

  test("the Customized tab lists each saved value away from its default and leads to where it is set", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/defaults");
    await expect(page.getByRole("button", { name: "Customized (0)", exact: true })).toBeVisible();
    await expect(page.getByText("Every setting follows its default.")).toBeVisible();

    await page.goto("/#/settings/safety");
    await page.locator('[data-path="system.min_output_limit"] input').fill("40");
    await page.getByRole("button", { name: "Customized (0)", exact: true }).click();
    await expect(page.getByTestId("defaults-unsaved")).toBeVisible();
    await expect(page.getByTestId("settings-defaults")).toHaveCount(0);
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const row = page.getByTestId("settings-defaults").locator('[data-path="system.min_output_limit"]');
    await expect(page.getByRole("button", { name: "Customized (1)", exact: true })).toBeVisible();
    await expect(row.locator(".badge.saved")).toHaveText("Saved: 40");
    await expect(row.locator(".badge.default")).toHaveText("Default: 10");
    await expect(row.locator(".badge.live")).toHaveCount(0);
    await expect(page.getByTestId("defaults-unsaved")).toHaveCount(0);

    await row.getByRole("button", { name: "Show" }).click();
    await expect(page).toHaveURL(/#\/settings\/safety$/);
    await expect(page.getByTestId("settings-search")).toHaveValue("system.min_output_limit");
    await expect(page.locator('[data-path="system.min_output_limit"] input')).toHaveValue("40");
  });

  test("Show on a device's departure opens that device's card at the field, folded group included, after an unsaved removal too", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    const field = '[data-path="devices[].pv_priority_factor"]';
    const hyper = editor.locator('[data-device="mqtt-1"]');
    await hyper.locator(".summary").click();
    await hyper.locator("details.level", { has: page.locator(field) }).locator("summary").click();
    await hyper.locator(`${field} input`).fill("2");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    await expect(page.getByRole("button", { name: "Customized (1)", exact: true })).toBeVisible();
    await editor.locator('[data-device="inverter-0"]').getByTestId("device-remove").click();
    await expect(page.getByTestId("change-count")).toContainText("unsaved change");
    await expect(editor.locator('[data-device="mqtt-0"]')).toContainText("Local MQTT inverter");
    await page.getByRole("button", { name: "Customized (1)", exact: true }).click();
    const group = page.getByTestId("settings-defaults").locator('[data-group="device:1"]');
    await expect(group.locator("h3")).toContainText("Local MQTT inverter");
    const row = group.locator(`${field}`);
    await expect(row.locator(".badge.saved")).toHaveText("Saved: 2");
    await expect(row.locator(".badge.default")).toHaveText("Default: 1");
    await page.getByTestId("settings-search").fill("local mqtt");
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: /^Show / }).click();

    await expect(page).toHaveURL(/#\/settings\/devices$/);
    const moved = editor.locator(`[data-device="mqtt-0"] ${field} input`);
    await expect(moved).toBeVisible();
    await expect(moved).toHaveValue("2");
    await expect(moved).toBeFocused();
    await expect(editor.locator(`[data-device="mqtt-1"] ${field}`)).toBeHidden();
  });

  test("the overview's Control & safety card opens the safety settings", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/status");
    await page.getByRole("link", { name: "Change", exact: true }).click();
    await expect(page).toHaveURL(/#\/settings\/safety$/);
    await expect(page.getByTestId("settings-safety")).toContainText("Allow hardware writes");
  });

  test("Add a device offers every kind in three groups, closes without adding on Esc, and on a phone stands on the bottom edge", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    const cards = editor.locator("[data-device]");
    await expect(editor.locator('[data-device="inverter-0"]')).toBeVisible();
    const before = await cards.count();
    await page.getByTestId("add-device").click();
    const dialog = page.getByTestId("add-device-dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog.locator("h3")).toHaveText(["Zendure", "Batteries of other makers", "PV inverters and systems, read only"]);
    await expect(dialog.locator("button.entry .name")).toHaveText([
      "Zendure over the local API", "Zendure over MQTT", "Marstek Venus", "Anker SOLIX", "SunSpec inverter",
      "OpenDTU", "AhoyDTU", "APsystems EZ1", "Huawei SUN2000", "Sungrow SG or SH", "Victron GX", "E3/DC",
    ]);
    await expect(dialog.locator("button.entry").filter({ has: page.locator(".pill") }).locator(".name")).toHaveText(["Marstek Venus", "Anker SOLIX"]);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(cards).toHaveCount(before);

    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTestId("add-device").click();
    await expect(dialog).toBeVisible();
    const box = await page.locator("dialog.modal.bottom").boundingBox();
    expect(Math.round(box.y + box.height)).toBe(844);
    expect(Math.round(box.width)).toBe(390);
    await dialog.getByTestId("add-anker").click();
    await expect(dialog).toBeHidden();
    await expect(cards).toHaveCount(before + 1);
  });

  test("a device is changed, another added, both checked and saved", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    const first = editor.locator('[data-device="inverter-0"]');
    await first.locator(".summary").click();
    await first.locator('[data-path="devices[].max_power"] input').fill("700");
    await addDevice(page, "e3dc");
    const e3dc = editor.locator('[data-device="e3dc-3"]');
    await expect(e3dc).toContainText("E3DC");
    await e3dc.locator('[data-path="e3dcHost"] input').fill("192.168.50.30");
    await expect(page.getByTestId("change-count")).toHaveText("2 unsaved changes");

    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("devices");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    await page.reload();
    await expect(editor.locator('[data-device="inverter-0"]')).toContainText("700 W");
    await expect(editor.locator('[data-device="e3dc-3"]')).toContainText("192.168.50.30");
  });

  test("an inverter an OpenDTU reads is added read only, checked and saved into the config", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await addDevice(page, "opendtu");
    const card = editor.locator('[data-device="opendtu-3"]');
    await expect(card).toContainText("Inverter read by an OpenDTU");
    await expect(card).toContainText("OpenDTU, read only");
    await expect(card.locator('[data-path="name"] input')).toHaveValue("OpenDTU");
    await expect(card.locator('[data-path="opendtuPort"] input')).toHaveAttribute("placeholder", "80 (default)");
    await expect(card.locator('[data-path="opendtuMaxAge"] input')).toHaveAttribute("placeholder", "60 (default)");
    await card.locator('[data-path="name"] input').fill("Balcony");
    await card.locator('[data-path="opendtuHost"] input').fill("192.168.50.70");
    await card.locator('[data-path="opendtuSerial"] input').fill("116491234567");
    await card.locator('[data-path="opendtuMaxAge"] input').fill("90");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    expect(written.devices.filter((device: { type?: string }) => device.type === "opendtu_http")).toEqual([
      { name: "Balcony", type: "opendtu_http", ip: "192.168.50.70", serial: "116491234567", max_age_seconds: 90, enabled: true },
    ]);
    await page.reload();
    await expect(editor.locator('[data-device="opendtu-3"]')).toContainText("Balcony · 192.168.50.70 · SN 116491234567 · read only");
  });

  test("a Huawei, a Sungrow and a Victron GX are added read only from Add a device and saved with their defaults left out", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    const kinds = [
      { add: "huawei", key: "huawei", model: "Huawei SUN2000 inverter", unit: "1 (default)", ip: "192.168.50.20" },
      { add: "sungrow", key: "sungrow", model: "Sungrow inverter (SG or SH)", unit: "1 (default)", ip: "192.168.50.30" },
      { add: "victron", key: "victron", model: "PV of a Victron system (GX)", unit: "100 (default)", ip: "192.168.50.40" },
    ];
    for (const [offset, kind] of kinds.entries()) {
      await addDevice(page, kind.add);
      const card = editor.locator(`[data-device="${kind.key}-${3 + offset}"]`);
      await expect(card).toContainText(kind.model);
      await expect(card.locator(`[data-path="${kind.key}Port"] input`)).toHaveAttribute("placeholder", "502 (default)");
      await expect(card.locator(`[data-path="${kind.key}Unit"] input`)).toHaveAttribute("placeholder", kind.unit);
      await card.locator(`[data-path="${kind.key}Host"] input`).fill(kind.ip);
    }

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8")).devices.filter((device: { type?: string }) => (device.type || "").endsWith("_modbus") && device.type !== "e3dc_modbus" && device.type !== "sunspec_modbus");
    expect(written).toEqual([
      { name: "Huawei", type: "huawei_sun2000_modbus", ip: "192.168.50.20", enabled: true },
      { name: "Sungrow", type: "sungrow_modbus", ip: "192.168.50.30", enabled: true },
      { name: "Victron", type: "victron_gx_modbus", ip: "192.168.50.40", enabled: true },
    ]);
  });

  test("every kind of device and the grid meter take a web page under Advanced, and one with a password is refused as it is typed", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    const advanced = (card) => card.locator("details.level > summary", { hasText: "Advanced" }).click();

    const inverter = editor.locator('[data-device="inverter-0"]');
    await inverter.locator(".summary").click();
    await advanced(inverter);
    const link = inverter.locator('[data-path="devices[].link"]');
    await link.locator("input").fill("http://admin:pw@192.168.50.10/");
    await expect(link).toContainText("with a host and no user name or password");
    await link.locator("input").fill("http://192.168.50.10/");
    await expect(link).not.toContainText("with a host and no user name or password");
    const scope = inverter.locator('[data-path="devices[].link_scope"]');
    await expect(scope.getByRole("button", { name: "Inverter and battery" })).toHaveAttribute("aria-pressed", "true");
    await scope.getByRole("button", { name: "Inverter only" }).click();
    await inverter.locator('[data-path="devices[].battery_link"] input').fill("https://bms.local/");

    await addDevice(page, "opendtu");
    const dtu = editor.locator('[data-device="opendtu-3"]');
    await dtu.locator('[data-path="opendtuHost"] input').fill("192.168.50.70");
    await dtu.locator('[data-path="opendtuSerial"] input').fill("116491234567");
    await advanced(dtu);
    await dtu.locator('[data-path="devices[].link"] input').fill("http://192.168.50.70/");
    await expect(dtu.locator('[data-path="devices[].link_scope"], [data-path="devices[].battery_link"]')).toHaveCount(0);

    await addDevice(page, "marstek");
    const marstek = editor.locator('[data-device="marstek-4"]');
    await marstek.locator('[data-path="batteryHost"] input').fill("192.168.50.60");
    await advanced(marstek);
    await marstek.locator('[data-path="devices[].link_scope"]').getByRole("button", { name: "Battery only" }).click();
    await marstek.locator('[data-path="devices[].link"] input').fill("http://192.168.50.60/");

    const meter = editor.locator('[data-device="grid-meter"]');
    await meter.locator(".summary").click();
    await advanced(meter);
    await meter.locator('[data-path="grid_meter.link"] input').fill("http://192.168.50.2/");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    const pages = (device) => ({ link: device.link, link_scope: device.link_scope, battery_link: device.battery_link });
    expect(pages(written.devices[0])).toEqual({ link: "http://192.168.50.10/", link_scope: "inverter", battery_link: "https://bms.local/" });
    expect(pages(written.devices.find((device) => device.type === "opendtu_http"))).toEqual({ link: "http://192.168.50.70/", link_scope: undefined, battery_link: undefined });
    expect(pages(written.devices.find((device) => device.type === "marstek_venus"))).toEqual({ link: "http://192.168.50.60/", link_scope: "battery", battery_link: undefined });
    expect(written.grid_meter.link).toBe("http://192.168.50.2/");
  });

  test("a Marstek Venus is added from Add a device, read only until its control is switched on, and saved as a Marstek entry", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await addDevice(page, "marstek");
    const card = editor.locator('[data-device="marstek-3"]');
    await expect(card).toContainText("Marstek Venus battery");
    await expect(card).toContainText("read only");
    await expect(card.locator('[data-path="marstekPort"] input')).toHaveAttribute("placeholder", "30000 (default)");
    await expect(card.locator('[data-path="marstekPoll"] input')).toHaveAttribute("placeholder", "60 (default)");
    await card.locator('[data-path="batteryHost"] input').fill("192.168.50.60");
    await card.locator('[data-path="marstekControl"] input').check();
    await expect(card).toContainText("controlled (experimental)");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8")).devices.filter((device: { type?: string }) => device.type === "marstek_venus");
    expect(written).toEqual([{ name: "Marstek", type: "marstek_venus", ip: "192.168.50.60", capabilities: { write_output_limit: true }, enabled: true }]);
  });

  test("an Anker SOLIX battery is added from Add a device, read only until its control is switched on, and saved as an Anker entry", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await addDevice(page, "anker");
    const card = editor.locator('[data-device="anker-3"]');
    await expect(card).toContainText("Anker SOLIX battery");
    await expect(card).toContainText("read only");
    await expect(card.locator('[data-path="ankerPort"] input')).toHaveAttribute("placeholder", "502 (default)");
    await expect(card.locator('[data-path="ankerUnit"] input')).toHaveAttribute("placeholder", "1 (default)");
    await expect(card.locator('[data-path="ankerPoll"] input')).toHaveAttribute("placeholder", "5 (default)");
    await card.locator('[data-path="batteryHost"] input').fill("192.168.50.61");
    await card.locator('[data-path="ankerControl"] input').check();
    await expect(card).toContainText("controlled (experimental)");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8")).devices.filter((device: { type?: string }) => device.type === "anker_solix");
    expect(written).toEqual([{ name: "Anker", type: "anker_solix", ip: "192.168.50.61", capabilities: { write_output_limit: true }, enabled: true }]);
  });

  test("an AhoyDTU inverter and an APsystems EZ1 are added read only from Add a device and saved into the config", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await addDevice(page, "ahoydtu");
    const ahoy = editor.locator('[data-device="ahoydtu-3"]');
    await expect(ahoy).toContainText("Inverter read by an AhoyDTU");
    await expect(ahoy).toContainText("AhoyDTU, read only");
    await expect(ahoy.locator('[data-path="ahoydtuPort"] input')).toHaveAttribute("placeholder", "80 (default)");
    await ahoy.locator('[data-path="ahoydtuHost"] input').fill("192.168.50.80");
    await ahoy.locator('[data-path="ahoydtuSerial"] input').fill("114182937283");
    await addDevice(page, "ez1");
    const ez1 = editor.locator('[data-device="ez1-4"]');
    await expect(ez1).toContainText("APsystems EZ1 microinverter");
    await expect(ez1.locator('[data-path="ez1Port"] input')).toHaveAttribute("placeholder", "8050 (default)");
    await ez1.locator('[data-path="ez1Host"] input').fill("192.168.50.90");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8")).devices.filter((device: { type?: string }) => ["ahoydtu_http", "apsystems_ez1"].includes(device.type || ""));
    expect(written).toEqual([
      { name: "AhoyDTU", type: "ahoydtu_http", ip: "192.168.50.80", serial: "114182937283", enabled: true },
      { name: "EZ1", type: "apsystems_ez1", ip: "192.168.50.90", enabled: true },
    ]);
    await page.reload();
    await expect(editor.locator('[data-device="ez1-4"]')).toContainText("EZ1 · 192.168.50.90 · read only");
  });

  test("a PV inverter read over SunSpec is added read only, checked, saved into the config and removed again", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await addDevice(page, "sunspec");
    const card = editor.locator('[data-device="sunspec-3"]');
    await expect(card).toContainText("PV inverter read over SunSpec");
    await expect(card).toContainText("SunSpec, read only");
    await expect(card.locator('[data-path="name"] input')).toHaveValue("SunSpec");
    await expect(card.locator('[data-path="sunspecPort"] input')).toHaveAttribute("placeholder", "502 (default)");
    await expect(card.locator('[data-path="sunspecUnit"] input')).toHaveAttribute("placeholder", "1 (default)");
    await card.locator('[data-path="name"] input').fill("Kostal");
    await card.locator('[data-path="sunspecHost"] input').fill("192.168.50.71");
    await card.locator('[data-path="sunspecPort"] input').fill("1502");
    await card.locator('[data-path="sunspecUnit"] input').fill("71");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = () => JSON.parse(readFileSync(saved.config_path, "utf8")).devices.filter((device: { type?: string }) => device.type === "sunspec_modbus");
    expect(written()).toEqual([{ name: "Kostal", type: "sunspec_modbus", ip: "192.168.50.71", port: 1502, unit_id: 71, enabled: true }]);
    await page.reload();
    const stored = editor.locator('[data-device="sunspec-3"]');
    await expect(stored).toContainText("Kostal · 192.168.50.71:1502 · read only");

    await stored.getByTestId("device-remove").click();
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    expect(written()).toEqual([]);
  });

  test("an input the EMS saw dark for days is marked empty from its hint, another by its box, checked and saved", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await seedAdminScenario("ems_started_pv_hint");
    await page.goto("/#/settings/devices");
    await page.reload();
    const card = page.getByTestId("devices-editor").locator('[data-device="inverter-0"]');
    await expect(card.locator(".side")).toContainText("Check PV inputs");
    await card.locator(".summary").click();
    const hint = card.getByTestId("pv-hint");
    await expect(hint).toContainText("PV 1 has delivered nothing for 3 days while the other inputs did.");

    await hint.getByTestId("pv-hint-apply").click();
    await expect(card.getByTestId("pv-hint")).toHaveCount(0);
    await expect(card.locator(".side")).not.toContainText("Check PV inputs");
    await card.locator("details.level").filter({ hasText: "Advanced settings" }).locator("summary").click();
    await expect(card.getByTestId("pv-input-1")).not.toBeChecked();
    await expect(card.getByTestId("pv-input-4")).toBeChecked();
    await card.getByTestId("pv-input-4").uncheck();

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    expect(written.devices[0].unused_pv_inputs).toEqual([1, 4]);
    await page.reload();
    await expect(card.locator(".side")).not.toContainText("Check PV inputs");
  });

  test("the grid meter's type changes its fields, and removing it leaves none", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const meter = page.getByTestId("devices-editor").locator('[data-device="grid-meter"]');
    await meter.locator(".summary").click();
    await expect(meter.locator('[data-path="grid_meter.ip"] input')).toHaveValue("192.168.50.2");
    await page.getByTestId("grid-type").selectOption("zendure_smartmeter_d0");
    await expect(meter.locator('[data-path="d0Serial"]')).toBeVisible();
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");
    await meter.getByTestId("device-remove").click();
    await expect(meter).toContainText("No grid meter configured");
  });

  test("another grid meter keeps the old one switched off and greyed, and switching it on swaps them back", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const editor = page.getByTestId("devices-editor");
    await editor.getByTestId("grid-meter-add").click();
    const kept = editor.locator('[data-device="grid-meter-off-0"]');
    await expect(kept).toHaveClass(/\boff\b/);
    await expect(kept).toContainText("Grid meter, switched off");
    await expect(kept).toContainText("192.168.50.2");
    await expect(kept.getByRole("switch")).not.toBeChecked();
    const meter = editor.locator('[data-device="grid-meter"]');
    await meter.locator(".summary").click();
    await page.getByTestId("grid-type").selectOption("ecotracker");
    await meter.locator('[data-path="grid_meter.ip"] input').fill("192.168.50.3");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    expect([written.grid_meter.type, written.grid_meter.ip]).toEqual(["ecotracker", "192.168.50.3"]);
    expect(written.grid_meter_alternatives.map((item: { type: string; ip: string }) => [item.type, item.ip])).toEqual([["shelly", "192.168.50.2"]]);

    await page.reload();
    await editor.locator('[data-device="grid-meter-off-0"]').getByRole("switch").click();
    await expect(editor.locator('[data-device="grid-meter"]')).toContainText("192.168.50.2");
    await expect(editor.locator('[data-device="grid-meter-off-0"]')).toContainText("192.168.50.3");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
  });

  test("the grid meter becomes a paired HomeWizard P1 Meter at the same address, checked and saved", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const meter = page.getByTestId("devices-editor").locator('[data-device="grid-meter"]');
    await meter.locator(".summary").click();
    await page.getByTestId("grid-type").selectOption("homewizard_p1");
    await expect(meter).toContainText("HomeWizard P1 Meter");
    await expect(meter.locator('[data-path="grid_meter.ip"] input')).toHaveValue("192.168.50.2");
    const pairing = meter.getByTestId("homewizard-pairing");
    await expect(pairing.getByTestId("homewizard-state")).toHaveText("Not paired yet: the EMS reads the meter only after pairing.");

    await pairing.getByTestId("homewizard-pair").click();
    await expect(pairing).toContainText("Press the button on the P1 Meter now.");
    await expect(pairing.getByTestId("homewizard-state")).toHaveText("Paired with P1 Meter 0a1b2c3d4e5f. Save the settings to keep the pairing.");

    await page.getByTestId("review").click();
    const review = page.getByTestId("settings-review");
    await expect(review).toContainText("Settings are valid");
    await expect(review).toContainText("grid_meter");
    await expect(review).not.toContainText("0123456789ABCDEF0123456789ABCDEF");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    await page.reload();
    await expect(page.getByTestId("grid-type")).toHaveValue("homewizard_p1");
    await expect(page.getByTestId("homewizard-state")).toHaveText("Paired with P1 Meter 0a1b2c3d4e5f.");
    await expect(page.getByTestId("settings-changes")).toHaveCount(0);

    await meter.locator(".summary").click();
    await page.getByTestId("homewizard-pair").click();
    await expect(page.getByTestId("homewizard-pairing")).toContainText("Pairing again ends the current pairing at once");
    await page.getByTestId("homewizard-pairing").getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByTestId("homewizard-state")).toHaveText("Paired with P1 Meter 0a1b2c3d4e5f.");
  });

  test("an edit survives a reload, the search finds it, and discard leaves the file alone", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    await page.getByRole("button", { name: "Expert", exact: true }).click();
    await page.getByTestId("settings-search").fill("loop interval");
    const field = page.locator('[data-path="system.loop_interval"] input');
    await expect(field).toBeVisible();
    await field.fill("7");
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");

    await page.reload();
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");
    await page.getByTestId("discard").click();
    await expect(page.getByTestId("settings-changes")).toHaveCount(0);
    await page.getByRole("button", { name: "Expert", exact: true }).click();
    await page.getByTestId("settings-search").fill("loop interval");
    await expect(page.locator('[data-path="system.loop_interval"] input')).not.toHaveValue("7");
  });
});

test.describe("Modern Admin: a page an update made out of date", { tag: ["@smoke"] }, () => {
  const first = { version: "dev-feat-reload", revision: "a".repeat(40), build_id: "1", build_serial: 1, channel: "dev" };
  const next = { ...first, revision: "b".repeat(40), build_id: "2" };
  const WAIT_MS = 1_000;
  type Served = { build: object };

  async function onOldBuild(page: Page, seedAdminScenario: (scenario: string) => Promise<void>): Promise<Served> {
    const current: Served = { build: first };
    await page.route("**/build.json", (route) => route.fulfill({ json: current.build, headers: { "cache-control": "no-store" } }));
    await page.clock.install();
    await seededAt(page, seedAdminScenario, "#/settings");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    return current;
  }

  async function paused(page: Page) {
    await page.evaluate(() => {
      (globalThis as { oldPage?: boolean }).oldPage = true;
    });
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 60_000));
  }

  async function stillOldAfter(page: Page, ms: number) {
    await page.clock.runFor(ms);
    return page.evaluate(() => (globalThis as { oldPage?: boolean }).oldPage === true);
  }

  async function editedSettings(page: Page) {
    await page.locator('[data-section="winter"]').getByRole("switch", { name: "Winter mode on or off" }).click();
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  }

  async function newBuildSeen(page: Page, current: Served) {
    current.build = next;
    await Promise.all([page.waitForResponse("**/build.json"), page.evaluate(() => globalThis.dispatchEvent(new Event("focus")))]);
    await expect(page.locator("header.topbar").getByTestId("update-notice")).toHaveText("New version");
  }

  test("a click on New version in the top bar loads again at once while settings hold unsaved changes", async ({ page, seedAdminScenario }) => {
    const current = await onOldBuild(page, seedAdminScenario);
    await editedSettings(page);
    await paused(page);
    await newBuildSeen(page, current);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);
    await Promise.all([page.waitForEvent("load"), page.getByTestId("update-notice").click()]);
    await expect(page.getByTestId("nav-version")).toHaveText(/bbbbbbb$/);
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");
  });

  test("waits while settings hold unsaved changes, says so, and loads again once they are gone", async ({ page, seedAdminScenario }) => {
    const current = await onOldBuild(page, seedAdminScenario);
    await editedSettings(page);
    await paused(page);
    await newBuildSeen(page, current);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);
    await Promise.all([
      page.waitForEvent("load"),
      (async () => {
        await page.getByTestId("discard").click();
        await page.clock.runFor(WAIT_MS);
      })(),
    ]);
    await expect(page.getByTestId("nav-version")).toHaveText(/bbbbbbb$/);
    await expect(page.getByTestId("update-notice")).toHaveCount(0);
  });

  test("waits while a restore is being prepared, and loads again once the panel is closed", async ({ page, seedAdminScenario }) => {
    const current: Served = { build: first };
    await page.route("**/build.json", (route) => route.fulfill({ json: current.build, headers: { "cache-control": "no-store" } }));
    await page.clock.install();
    await seededAt(page, seedAdminScenario, "#/backups");
    await expect(page.getByTestId("nav-version")).toHaveText(/aaaaaaa$/);
    const names = page.getByTestId("backup-list").locator(".name");
    await expect(page.getByTestId("create-backup")).toBeEnabled();
    const before = new Set(await names.allTextContents());
    await page.locator('[data-scope="config"]').click();
    await page.getByTestId("create-backup").click();
    await expect(names).toHaveCount(before.size + 1);
    const created = (await names.allTextContents()).find((name) => !before.has(name)) as string;
    await page.getByTestId("backup-list").locator("li").filter({ hasText: created }).getByTestId("restore-open").click();
    await expect(page.getByTestId("restore-summary")).toBeVisible();
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await paused(page);
    await newBuildSeen(page, current);
    expect(await stillOldAfter(page, 3 * WAIT_MS)).toBe(true);

    await Promise.all([
      page.waitForEvent("load"),
      (async () => {
        await page.getByRole("button", { name: "Cancel" }).click();
        await page.clock.runFor(WAIT_MS);
      })(),
    ]);
    await expect(page.getByTestId("nav-version")).toHaveText(/bbbbbbb$/);
  });
});

test.describe("Modern Admin: older MQTT setup", { tag: ["@smoke"] }, () => {
  test("the migration is reviewed and applied here, without showing a secret", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.goto("/#/system");
    await page.reload();
    await expect(page.getByTestId("migration-devices").locator("li").first()).toBeVisible();
    await expect(page.locator("body")).not.toContainText("e2e-super-secret-broker-password");
    await expect(page.getByTestId("migration-backup")).toBeChecked();
    const request = page.waitForRequest((req) => req.url().endsWith("/zendure-mqtt/migration-apply"));
    const devices = await page.getByTestId("migration-devices").locator("li").count();
    await page.getByTestId("migration-apply").click();
    const dialog = page.getByRole("dialog", { name: "Apply the migration?" });
    await expect(dialog).toContainText(devices === 1 ? "1 device is set up anew." : `${devices} devices are set up anew.`);
    await expect(dialog).toContainText("A backup of the current settings is made first.");
    await dialog.getByTestId("confirm").click();
    const sent = await request;
    expect(sent.headers()["x-csrf-token"]).toBeTruthy();
    expect(sent.postDataJSON()).toMatchObject({ confirm: true, backup: true });
    await expect(page.getByTestId("migration-result")).toHaveText("The MQTT setup is up to date.");
    await expect(page.getByTestId("migration-apply")).toHaveCount(0);
  });
});

const EXTERNAL = "E2EMODERN0001";

function externalBroker() {
  const host = "192.168.100.72";
  return {
    host,
    port: 1883,
    devices: [
      {
        broker_id: `mqtt:${host}:1883`,
        broker_host: host,
        broker_port: 1883,
        source_type: "local_mqtt",
        topic_family: "ems_solarflow",
        device_id: EXTERNAL,
        serial_number: null,
        display_name: "External device",
        metrics_seen: ["electricLevel", "outputHomePower"],
        topics_seen: [`ems-solarflow/${EXTERNAL}/inverterPower`, `ems-solarflow/${EXTERNAL}/batterySoc`],
      },
    ],
  };
}

async function quietNetwork(page: Page) {
  const reply = (body: unknown) => (route: import("@playwright/test").Route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/discovery/networks**", reply({ networks: [] }));
  await page.route("**/api/discovery/scan**", reply({ scan_id: "e2e-scan" }));
  await page.route("**/api/discovery/result/**", reply({ status: "complete", devices: [] }));
  await page.route("**/api/discovery/mqtt-brokers/refresh**", reply({ ok: true }));
  await page.route("**/api/discovery/zendure-cloud-mqtt/settings**", reply({ token_saved: false, tls_mode: "system_ca" }));
}

async function searched(page: Page, seedAdminScenario: (scenario: string) => Promise<void>, seedDiscoveryState: (state: object) => Promise<void>) {
  await quietNetwork(page);
  await openModern(page);
  await seedAdminScenario("mixed_transports");
  await seedDiscoveryState({ local_api_devices: [apiInverter("E2ENEWINV01", "192.168.50.41"), E3DC_SYSTEM], local_mqtt_brokers: [externalBroker()] });
  await page.goto("/#/settings/devices");
  await page.reload();
  await page.getByTestId("discovery-start").click();
  await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
  return page.getByTestId("discovery-items");
}

test.describe("Modern Admin: network search", { tag: ["@smoke"] }, () => {
  test("found devices are added from the search, checked and saved", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    const items = await searched(page, seedAdminScenario, seedDiscoveryState);
    const inverter = items.locator("li").filter({ hasText: "192.168.50.41" });
    await inverter.getByRole("button", { name: "Add inverter" }).click();
    await expect(inverter.getByRole("button", { name: "Added" })).toBeDisabled();
    await items.locator('li[data-role="read_only_device"]').getByRole("button", { name: "Add as read-only device" }).click();
    await items.locator("li").filter({ hasText: EXTERNAL }).getByRole("button", { name: "Add inverter" }).click();
    await expect(items.locator('li[data-role="read_only_device"]').getByRole("button", { name: "Added" })).toBeDisabled();
    const editor = page.getByTestId("devices-editor");
    await expect(editor).toContainText("192.168.50.41");
    await expect(editor).toContainText(`${E3DC_SYSTEM.ip}:502`);
    await expect(editor).toContainText("added from discovery");
    await expect(page.getByTestId("change-count")).toHaveText("3 unsaved changes");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("devices-editor")).toContainText("192.168.50.41");
    await expect(page.getByTestId("devices-editor")).toContainText(`${E3DC_SYSTEM.ip}:502`);
  });

  test("a meter the search finds asks whether to keep the active one switched off", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    await quietNetwork(page);
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await seedDiscoveryState({ local_api_devices: [SHELLY_METER] });
    await page.goto("/#/settings/devices");
    await page.reload();
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    await page.getByTestId("discovery-items").locator("li").filter({ hasText: SHELLY_METER.ip }).getByRole("button", { name: "Use as grid meter" }).click();
    await page.getByRole("dialog", { name: "Use this grid meter?" }).getByTestId("confirm").click();
    const editor = page.getByTestId("devices-editor");
    await expect(editor.locator('[data-device="grid-meter"]')).toContainText(SHELLY_METER.ip);
    await expect(editor.locator('[data-device="grid-meter-off-0"]')).toContainText("192.168.50.2");
  });

  test("a second connection keeps the one it leaves switched off, and switching that on moves the inverter back", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    await quietNetwork(page);
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await seedDiscoveryState({ local_api_devices: [apiInverter("LOCAL-MQTT-SERIAL", "192.168.50.31")] });
    await page.goto("/#/settings/devices");
    await page.reload();
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    const found = page.getByTestId("discovery-items").locator("li").filter({ hasText: "192.168.50.31" });
    await found.getByRole("button", { name: /Use this connection|Replace the control connection/ }).click();
    const ask = page.getByRole("dialog", { name: "Use this connection?" });
    await ask.getByTestId("confirm").click();
    const editor = page.getByTestId("devices-editor");
    await expect(editor.getByTestId("device-note")).toContainText("the connection it leaves stays beside it, switched off");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    const paths = written.devices.filter((device: { name: string }) => device.name.startsWith("Local MQTT inverter"));
    expect(paths.map((device: { name: string; type?: string; enabled: boolean }) => [device.name, device.type ?? "local_api", device.enabled])).toEqual([
      ["Local MQTT inverter", "local_api", true],
      ["Local MQTT inverter (MQTT)", "zendure_mqtt", false],
    ]);

    await page.reload();
    const keptCard = editor.locator("[data-device]").filter({ hasText: "Another connection of Local MQTT inverter, switched off" });
    await expect(keptCard).toHaveClass(/\boff\b/);
    await keptCard.getByRole("switch").click();
    await expect(editor.locator("[data-device]").filter({ hasText: "Another connection of Local MQTT inverter, switched off" })).toContainText("192.168.50.31");
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
  });

  test("an inverter an OpenDTU reads is found, added read only with its serial, saved and found in the settings", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    await quietNetwork(page);
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await seedDiscoveryState({ local_api_devices: [OPENDTU_INVERTER] });
    await page.goto("/#/settings/devices");
    await page.reload();
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    const found = page.getByTestId("discovery-items").locator("li").filter({ hasText: `SN ${OPENDTU_INVERTER.serial}` });
    await expect(found).toHaveAttribute("data-role", "read_only_device");
    await expect(found).toContainText("an inverter this OpenDTU reads");
    await expect(found.getByRole("button", { name: "Add inverter" })).toHaveCount(0);
    await found.getByRole("button", { name: "Add as read-only device" }).click();
    await expect(found.getByRole("button", { name: "Added" })).toBeDisabled();
    const editor = page.getByTestId("devices-editor");
    await expect(editor).toContainText(`SN ${OPENDTU_INVERTER.serial}`);
    await expect(editor).toContainText(OPENDTU_INVERTER.ip);
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("devices-editor")).toContainText(`SN ${OPENDTU_INVERTER.serial}`);
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    const again = page.getByTestId("discovery-items").locator("li").filter({ hasText: `SN ${OPENDTU_INVERTER.serial}` });
    await expect(again.getByRole("button", { name: "In the settings" })).toBeDisabled();
  });

  test("a PV inverter that serves SunSpec is found, added read only by its maker with its port, saved and found in the settings", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    await quietNetwork(page);
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await seedDiscoveryState({ local_api_devices: [SUNSPEC_INVERTER] });
    await page.goto("/#/settings/devices");
    await page.reload();
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    const found = page.getByTestId("discovery-items").locator("li").filter({ hasText: SUNSPEC_INVERTER.ip });
    await expect(found).toHaveAttribute("data-role", "read_only_device");
    await expect(found).toContainText("a PV inverter that serves SunSpec over Modbus TCP");
    await expect(found.getByRole("button", { name: "Add inverter" })).toHaveCount(0);
    await found.getByRole("button", { name: "Add as read-only device" }).click();
    await expect(found.getByRole("button", { name: "Added" })).toBeDisabled();
    const editor = page.getByTestId("devices-editor");
    await expect(editor).toContainText(`SolarEdge · ${SUNSPEC_INVERTER.ip}:1502 · read only`);

    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
    const saved = await (await page.request.get("/api/admin/maintenance/config")).json();
    const written = JSON.parse(readFileSync(saved.config_path, "utf8"));
    expect(written.devices.filter((device: { type?: string }) => device.type === "sunspec_modbus")).toEqual([
      { name: "SolarEdge", type: "sunspec_modbus", ip: SUNSPEC_INVERTER.ip, port: 1502, enabled: true },
    ]);
    await page.reload();
    await page.getByTestId("discovery-start").click();
    await expect(page.getByTestId("discovery-outcome")).toContainText("The search finished");
    const again = page.getByTestId("discovery-items").locator("li").filter({ hasText: SUNSPEC_INVERTER.ip });
    await expect(again.getByRole("button", { name: "In the settings" })).toBeDisabled();
  });

  test("a found device is ignored for this search, and clearing leaves the changes alone", async ({ page, seedAdminScenario, seedDiscoveryState }) => {
    test.setTimeout(120_000);
    const items = await searched(page, seedAdminScenario, seedDiscoveryState);
    const inverter = items.locator("li").filter({ hasText: "192.168.50.41" });
    await inverter.getByTestId("discovery-ignore").click();
    await expect(inverter.getByRole("button", { name: "Ignored" })).toBeDisabled();
    await items.locator('li[data-role="read_only_device"]').getByRole("button", { name: "Add as read-only device" }).click();
    await page.getByTestId("discovery-clear").click();
    await expect(page.getByTestId("discovery-items")).toHaveCount(0);
    await expect(page.getByTestId("discovery-outcome")).toContainText("Results cleared");
    await expect(page.getByTestId("change-count")).toHaveText("1 unsaved change");
  });
});

test.describe("Modern Admin: what the search may use", { tag: ["@smoke"] }, () => {
  test("a broker credential is saved and removed, and the password never comes back", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    await page.getByTestId("credential-label").fill("garage broker");
    await page.getByTestId("credential-username").fill("garage-user");
    await page.getByTestId("credential-password").fill("e2e-modern-secret");
    await page.getByTestId("credential-save").click();
    const list = page.getByTestId("credentials");
    await expect(list).toContainText("garage broker");
    await expect(page.getByTestId("credential-password")).toHaveValue("");
    await expect(page.locator("body")).not.toContainText("e2e-modern-secret");
    await list.locator("li").filter({ hasText: "garage broker" }).getByRole("button", { name: "Remove" }).click();
    await page.getByRole("dialog", { name: "Remove this credential?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("sources-message")).toContainText("Credential removed.");
    await expect(page.getByTestId("search-sources")).not.toContainText("garage broker");
  });

  test("a Tibber bridge password is saved by name, the grid meter picks it, and the password in use stays", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    const bridges = page.getByTestId("bridge-passwords");
    await page.getByTestId("bridge-label").fill("basement bridge");
    await page.getByTestId("bridge-password").fill("E2E1-TIBR");
    await page.getByTestId("bridge-save").click();
    await expect(bridges).toContainText("basement bridge");
    await expect(page.getByTestId("bridge-password")).toHaveValue("");
    await expect(page.locator("body")).not.toContainText("E2E1-TIBR");

    const meter = page.getByTestId("devices-editor").locator('[data-device="grid-meter"]');
    await meter.locator(".summary").click();
    await page.getByTestId("grid-type").selectOption("tibber_pulse_bridge");
    await meter.locator('[data-path="grid_meter.ip"] input').fill("192.168.50.70");
    await meter.locator('[data-path="grid_meter.credentials_ref"] select').selectOption({ label: "basement bridge" });
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();

    await page.reload();
    await meter.locator(".summary").click();
    await expect(meter.locator('[data-path="grid_meter.credentials_ref"] select')).toHaveValue("basement-bridge");
    await bridges.locator("li").filter({ hasText: "basement bridge" }).getByRole("button", { name: "Remove" }).click();
    await page.getByRole("dialog", { name: "Remove this bridge password?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("sources-message")).toContainText("The bridge password could not be removed.");
    await expect(bridges).toContainText("basement bridge");
  });

  test("the Zendure cloud key is saved, tested, used and forgotten", async ({ page, seedAdminScenario }) => {
    let saved = false;
    const sent: string[] = [];
    const reply = (route: import("@playwright/test").Route, body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    await page.route("**/api/discovery/zendure-cloud-mqtt/**", async (route) => {
      const url = route.request().url();
      const method = route.request().method();
      sent.push(`${method} ${url.replace(/^.*zendure-cloud-mqtt/, "")}`);
      if (url.endsWith("/settings")) return reply(route, { token_saved: saved, tls_mode: "system_ca", last_broker: saved ? "mqtt.zen-iot.com" : "", last_status: saved ? "ok" : "" });
      if (url.endsWith("/token") && method === "POST") {
        saved = true;
        return reply(route, { ok: true });
      }
      if (url.endsWith("/token") && method === "DELETE") {
        saved = false;
        return reply(route, { ok: true });
      }
      if (url.endsWith("/test")) return reply(route, { ok: true, devices_found: 2, broker: "mqtt.zen-iot.com", tls_mode: "system_ca" });
      return reply(route, { ok: true, candidates: [{ display_name: "SolarFlow 800 Pro 2", serial_number: "CLOUDSN1" }], device_list_count: 1, mqtt_observed_count: 1 });
    });
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    await expect(page.getByTestId("cloud-key-state")).toHaveText("Not saved");
    await page.getByTestId("cloud-key").fill("e2e-cloud-key");
    await page.getByTestId("cloud-save").click();
    await expect(page.getByTestId("cloud-key-state")).toHaveText("Saved");
    await page.getByTestId("cloud-test").click();
    await expect(page.getByTestId("sources-message")).toContainText("The key works: 2 devices via mqtt.zen-iot.com");
    await page.getByTestId("cloud-refresh").click();
    await expect(page.getByTestId("search-sources")).toContainText("CLOUDSN1");
    await page.getByTestId("cloud-forget").click();
    await page.getByRole("dialog", { name: "Forget the Zendure cloud key?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("cloud-key-state")).toHaveText("Not saved");
    expect(sent).toEqual(expect.arrayContaining(["POST /token", "POST /test", "POST /refresh", "DELETE /token"]));
  });

  test("an inverter over MQTT is added by hand on a typed local broker, its password kept out of the draft", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings/devices");
    await addDevice(page, "mqtt");
    const form = page.getByTestId("mqtt-form");
    await form.locator('[data-path="broker.name"] input').fill("garage");
    await form.locator('[data-path="host"] input').fill("192.168.50.60");
    await form.locator('[data-path="username"] input').fill("garage-user");
    await page.getByTestId("mqtt-form-add").click();
    await expect(form).toContainText("Enter both a username and a password, or neither.");
    await form.locator('[data-path="broker.password"] input').fill("e2e-broker-secret");
    await page.getByTestId("mqtt-form-add").click();
    await expect(form).toHaveCount(0);
    await expect(page.getByTestId("devices-editor").locator('[data-device="mqtt-3"]')).toBeVisible();
    await expect(page.getByTestId("credentials")).toContainText("local_mqtt_garage");
    const stored = await page.evaluate(() => sessionStorage.getItem("ems-admin.settings-hardware") || "");
    expect(stored).toContain("local_mqtt_garage");
    expect(stored).not.toContain("e2e-broker-secret");
  });
});

test.describe("Modern Admin: backups", { tag: ["@smoke"] }, () => {
  test("several backups are chosen by hand or by kind and deleted behind one confirmation", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    const list = page.getByTestId("backup-list");
    const names = list.locator(".name");
    await expect(page.getByTestId("create-backup")).toBeEnabled();
    await page.locator('[data-scope="config"]').click();
    for (let made = 0; made < 2; made += 1) {
      const before = await names.count();
      await page.getByTestId("create-backup").click();
      await expect(names).toHaveCount(before + 1);
    }
    await page.locator('[data-scope="databases"]').click();
    const before = await names.count();
    await page.getByTestId("create-backup").click();
    await expect(names).toHaveCount(before + 1);
    await page.locator('[data-scope="system"]').click();
    const beforeFull = await list.locator('li[data-kind="set"]').count();
    await page.getByTestId("create-backup").click();
    await expect(list.locator('li[data-kind="set"]')).toHaveCount(beforeFull + 1);
    const settings = list.locator('li[data-type="config"]');
    const kept = await list.locator('li:not([data-type="config"])').count();
    const ownSettings = (await settings.count()) - (beforeFull + 1);
    await expect(page.getByTestId("delete-selected")).toHaveCount(0);

    await page.getByTestId("select-config").click();
    await expect(page.getByTestId("delete-selected")).toHaveText(`Delete selected (${ownSettings})`);
    await list.locator('li[data-type="databases"]').first().getByTestId("backup-pick").check();
    await list.locator('li[data-type="databases"]').first().getByTestId("backup-pick").uncheck();
    await page.getByTestId("delete-selected").click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(`× Settings`);
    await expect(dialog).not.toContainText("Local databases");
    await dialog.getByTestId("confirm").click();

    await expect(page.getByTestId("list-status")).toContainText("Deleted");
    await expect(settings).toHaveCount(beforeFull + 1);
    await expect(list.locator('li[data-kind="set"]')).toHaveCount(beforeFull + 1);
    await expect(list.locator('li[data-kind="set"]').first()).toContainText("Settings, Local databases");
    await expect(list.locator('li[data-kind="set"]').first()).not.toContainText("Incomplete");
    await expect(list.locator("li")).toHaveCount(kept + beforeFull + 1);
    await expect(page.getByTestId("delete-selected")).toHaveCount(0);

    await list.locator('li[data-kind="set"]').first().getByTestId("backup-pick").check();
    await page.getByTestId("delete-selected").click();
    await expect(page.getByRole("dialog")).toContainText("A full backup is deleted with its archive files.");
    await page.getByRole("dialog").getByTestId("confirm").click();
    await expect(list.locator('li[data-kind="set"]')).toHaveCount(beforeFull);
    await expect(settings).toHaveCount(beforeFull);
  });

  test("a backup is created, inspected, restored and deleted from the console", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    const names = page.getByTestId("backup-list").locator(".name");
    await expect(page.getByTestId("create-backup")).toBeEnabled();
    const before = new Set(await names.allTextContents());

    await page.locator('[data-scope="config"]').click();
    await page.getByTestId("create-backup").click();
    await expect(page.getByTestId("create-outcome")).toHaveText("The backup was created and verified.");
    await expect(names).toHaveCount(before.size + 1);
    const created = (await names.allTextContents()).find((name) => !before.has(name)) as string;
    expect(created).toMatch(/^ems-config-manual-/);
    const row = page.getByTestId("backup-list").locator("li").filter({ hasText: created });
    await expect(row).toContainText("Settings");

    await row.getByRole("button", { name: "Details" }).click();
    const details = page.getByRole("dialog");
    await expect(details).toContainText("config/config.json");
    await expect(details).toContainText("This backup holds passwords or keys.");
    await details.getByRole("button", { name: "Close" }).click();
    await expect(details).toBeHidden();

    const exported = page.waitForRequest((request) => request.url().endsWith("/api/admin/maintenance/backups/export"));
    const downloaded = page.waitForEvent("download");
    await row.getByRole("button", { name: `Download ${created}` }).click();
    const request = await exported;
    expect(request.method()).toBe("POST");
    expect(request.headers()["x-csrf-token"]).toBeTruthy();
    expect((await downloaded).suggestedFilename()).toBe(created);

    await row.getByTestId("restore-open").click();
    await expect(page.getByTestId("restore-summary")).toContainText("Files unchanged");
    await page.getByTestId("restore-execute").click();
    const settingsReread = page.waitForResponse((response) => response.url().endsWith("/api/admin/maintenance/config") && response.request().method() === "GET");
    await page.getByRole("dialog").getByTestId("confirm").click();
    await expect(page.getByTestId("restore-outcome")).toHaveText("Restored. Restart EMS so it uses the restored files.");
    expect((await settingsReread).ok()).toBeTruthy();
    await expect(names.filter({ hasText: /^ems-config-rollback-/ })).not.toHaveCount(0);

    const count = await names.count();
    await row.getByRole("button", { name: `Delete ${created}` }).click();
    await page.getByRole("dialog").getByTestId("confirm").click();
    await expect(names).toHaveCount(count - 1);
    await expect(page.getByTestId("backup-list").locator("li").filter({ hasText: created })).toHaveCount(0);
  });

  test("an encrypted archive asks for its password before the server previews its restore", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    await page.locator('[data-scope="config"]').click();
    await page.getByTestId("create-backup").click();
    await expect(page.getByTestId("create-outcome")).toHaveText("The backup was created and verified.");
    await page.route("**/api/admin/maintenance/backups", async (route: Route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, backups: (body.backups || []).map((backup: Record<string, unknown>) => ({ ...backup, locked: true })) } });
    });
    const previews: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/api/admin/maintenance/backups/restore/preview")) previews.push(request.url());
    });
    await page.reload();
    await page.getByTestId("backup-list").locator('li[data-kind="archive"]').first().getByTestId("restore-open").click();
    await expect(page.locator("form.unlock")).toBeVisible();
    await expect(page.getByTestId("restore-summary")).toHaveCount(0);
    expect(previews).toHaveLength(0);
  });

  test("a restore the server's preview blocks cannot be started", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    await page.locator('[data-scope="config"]').click();
    await page.getByTestId("create-backup").click();
    await expect(page.getByTestId("create-outcome")).toHaveText("The backup was created and verified.");
    await page.route("**/api/admin/maintenance/backups/restore/preview", async (route: Route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), blocked: true, block_reason: "restore_blocked" } });
    });
    await page.getByTestId("backup-list").locator('li[data-kind="archive"]').first().getByTestId("restore-open").click();
    await expect(page.getByTestId("restore-summary")).toBeVisible();
    await expect(page.getByTestId("restore-execute")).toBeDisabled();
  });

  test("a restore whose preview was used up elsewhere is refused, and a fresh preview takes its place", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    await page.locator('[data-scope="config"]').click();
    await page.getByTestId("create-backup").click();
    await expect(page.getByTestId("create-outcome")).toHaveText("The backup was created and verified.");

    const previewed = page.waitForResponse((response) => response.url().endsWith("/api/admin/maintenance/backups/restore/preview"));
    await page.getByTestId("backup-list").locator('li[data-kind="archive"]').first().getByTestId("restore-open").click();
    const plan = await (await previewed).json();
    await expect(page.getByTestId("restore-summary")).toBeVisible();

    const used = await post(page, "/api/admin/maintenance/backups/restore/execute", { plan_id: plan.plan_id, confirm: true });
    expect(used.status, JSON.stringify(used.body)).toBeLessThan(300);
    await expect
      .poll(async () => (await (await page.request.get(`/api/admin/maintenance/backups/jobs/${used.body.job_id}`)).json()).status)
      .not.toBe("running");

    await page.getByTestId("restore-execute").click();
    await page.getByRole("dialog").getByTestId("confirm").click();
    await expect(page.getByTestId("restore-refused")).toContainText("The restore did not start. This preview has expired.");
    await expect(page.getByTestId("restore-summary")).toBeVisible();
    await expect(page.getByTestId("restore-execute")).toBeEnabled();
    await expect(page.getByTestId("restore-outcome")).toHaveCount(0);
  });
});

// A guided workflow that can no longer finish, put in place by the gated seed
// hook the Classic recovery tests use, then resolved from Modern's System page.
async function stuckAt(page: Page, scenarios: string[]) {
  await openModern(page);
  for (const scenario of scenarios) {
    const seeded = await post(page, "/api/admin/test/seed", { scenario });
    expect(seeded.status, JSON.stringify(seeded.body)).toBe(200);
  }
  await page.goto("/#/system");
  await page.reload();
  await expect(page.locator(".app")).toBeVisible();
}

const lifecycle = async (page: Page) => (await page.request.get("/api/admin/workflow-lifecycle")).json();

test.describe("Modern Admin: an unfinished workflow", { tag: ["@smoke", "@workflow"] }, () => {
  test("is named on every page and reset from the System page after one confirmation", async ({ page }) => {
    await stuckAt(page, ["setup_cleanup_pending"]);
    const banner = page.getByTestId("workflow-banner");
    await expect(banner).toContainText("Guided setup is in progress.");
    await expect(banner.getByTestId("workflow-continue")).toHaveAttribute("href", "#/setup");
    await expect(page.getByTestId("recovery-summary")).toContainText("Guided setup is stuck: Cleanup unfinished.");

    const executed = page.waitForResponse((response) => response.url().endsWith("/api/admin/workflow-lifecycle/recovery") && response.request().method() === "POST");
    await page.getByTestId("recovery-safe").click();
    await page.getByRole("dialog").getByTestId("confirm").click();
    expect((await executed).ok()).toBeTruthy();
    await expect(page.getByText("The unfinished workflow was cancelled.")).toBeVisible();
    expect((await lifecycle(page)).switchable).toBe(true);
    await expect(banner).toBeHidden();
  });

  test("leftover records are cleared only after a second, last confirmation", async ({ page }) => {
    await stuckAt(page, ["installed_system_artifacts", "workflow_state_corrupt"]);
    await expect(page.getByTestId("recovery-summary")).toBeVisible();
    await page.getByRole("button", { name: "Force-clear leftover records" }).click();
    await page.getByRole("dialog").getByTestId("confirm").click();
    const last = page.getByRole("dialog", { name: "This is the last confirmation" });
    await expect(last).toBeVisible();
    await last.getByTestId("confirm").click();
    await expect(page.getByText("The leftover records were backed up and removed.")).toBeVisible();
    expect((await lifecycle(page)).state).toBe("idle");
  });

  test("a state that changed after the confirmation is refused, not acted on", async ({ page }) => {
    await stuckAt(page, ["installed_system_artifacts", "setup_cleanup_pending"]);
    await page.getByTestId("recovery-safe").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    const changed = await post(page, "/api/admin/test/seed", { scenario: "workflow_state_corrupt" });
    expect(changed.status, JSON.stringify(changed.body)).toBe(200);
    const executed = page.waitForResponse((response) => response.url().endsWith("/api/admin/workflow-lifecycle/recovery") && response.request().method() === "POST");
    await page.getByRole("dialog").getByTestId("confirm").click();
    expect((await executed).ok()).toBe(false);
    await expect(page.locator(".recovery .outcome.fault")).toHaveText("The workflow changed since this page read it. Look again, then decide.");
    expect((await lifecycle(page)).state).not.toBe("idle");
  });
});

test.describe("Modern Admin: on a phone", { tag: ["@smoke"] }, () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("the versions are grouped stable first, and with no newer stable release nothing is proposed", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.goto("/#/updates");
    await page.reload();
    const groups = page.getByTestId("releases").locator("[data-group]");
    await expect(groups.first()).toHaveAttribute("data-group", "stable");
    await expect(page.locator('[data-group="latest"] [data-tag="latest"]')).toBeVisible();
    await expect(page.locator('[data-group="stable"] .choice.recommended')).toHaveCount(1);
    await expect(page.getByTestId("start-upgrade")).toBeVisible();

    await page.route("**/api/setup/releases?flow=upgrade", async (route: Route) => {
      const response = await route.fetch();
      const body = await response.json();
      const releases = body.releases.map((release: { tag: string; selectable: boolean; active: boolean }) => (release.tag === "v9.9.11" ? { ...release, active: true, selectable: false } : release));
      await route.fulfill({ response, json: { ...body, releases, default_release: null, latest_stable: null } });
    });
    await page.reload();
    await expect(page.getByTestId("releases")).toBeVisible();
    await expect(page.getByTestId("no-recommendation")).toContainText("You run a stable release");
    await expect(page.getByTestId("start-upgrade")).toHaveCount(0);
    await expect(page.locator(".choice.recommended")).toHaveCount(0);
  });

  test("on the rolling build nothing is proposed at the top, and latest is still chosen by hand", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.route("**/api/setup/releases?flow=upgrade", async (route: Route) => {
      const response = await route.fetch();
      const body = await response.json();
      const releases = body.releases.map((release: { active: boolean }) => ({ ...release, active: false }));
      await route.fulfill({ response, json: { ...body, releases, active_release: null, running_rolling: true, default_release: null } });
    });
    await page.goto("/#/updates");
    await page.reload();

    await expect(page.getByTestId("rolling-no-recommendation")).toContainText("Only stable releases are suggested here");
    await expect(page.getByTestId("start-upgrade")).toHaveCount(0);
    await expect(page.locator(".choice.recommended")).toHaveCount(0);
    await expect(page.locator('[data-group="latest"] [data-tag="latest"] [data-testid="choose-release"]')).toBeEnabled();
  });

  test("a rolling build is named by its build number, commit and build time, and the newest one is not offered again", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    const build = { digest: `sha256:${"a".repeat(64)}`, revision: "4aa9d7afe1473bdbbf9acdba02a58147e5cac68c", build_serial: 388, created_at: "2026-12-12T11:16:30Z", contains_release: "v0.11.4" };
    const listing = (running: object, latest: object) => async (route: Route) => {
      const response = await route.fetch();
      const body = await response.json();
      const releases = body.releases.map((release: { tag: string }) => (release.tag === "latest" ? { ...release, ...latest, build } : { ...release, active: false }));
      await route.fulfill({ response, json: { ...body, releases, active_release: null, running_rolling: true, running_build: running, default_release: null } });
    };
    await page.route("**/api/setup/releases?flow=upgrade", listing({ revision: "b".repeat(40), build_serial: 370, created_at: "2026-12-05T03:10:00Z" }, { upgrade_state: "upgrade_available", selectable: true }));
    await page.goto("/#/updates");
    await page.reload();

    await expect(page.getByTestId("running-build")).toContainText("build 370 · bbbbbbb");
    const latest = page.locator('[data-group="latest"] [data-tag="latest"]');
    await expect(latest.getByTestId("release-build")).toContainText("build 388 · 4aa9d7a");
    await expect(latest).toContainText("Newer");
    await expect(page.getByTestId("rolling-no-recommendation")).toBeVisible();

    await page.unroute("**/api/setup/releases?flow=upgrade");
    await page.route("**/api/setup/releases?flow=upgrade", listing({ revision: build.revision, build_serial: 388, created_at: build.created_at }, { upgrade_state: "already_current", selectable: false, reason: "Already running this EMS build." }));
    await page.reload();

    await expect(page.getByTestId("running-build")).toContainText("build 388 · 4aa9d7a");
    await expect(page.getByTestId("rolling-current")).toContainText("You run the newest rolling build");
    await expect(page.getByTestId("rolling-no-recommendation")).toHaveCount(0);
    await expect(latest).toHaveCount(0);
    await page.getByTestId("show-all-releases").click();
    await expect(latest).toContainText("Already installed");
    await expect(latest.getByTestId("release-build")).toContainText("build 388 · 4aa9d7a");
    await expect(latest.getByTestId("choose-release")).toHaveCount(0);
  });

  test("the channel filter shows one channel at a time, says when none of it can be installed, and is remembered", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.route("**/api/setup/releases?flow=upgrade", async (route: Route) => {
      const response = await route.fetch();
      const body = await response.json();
      const candidate = { tag: "v9.9.12-rc1", name: "v9.9.12-rc1", channel: "rc", selectable: false, upgrade_state: "downgrade_blocked" };
      await route.fulfill({ response, json: { ...body, releases: [...body.releases, candidate] } });
    });
    await page.goto("/#/updates");
    await page.reload();
    const filter = page.getByTestId("release-filter");
    const groups = page.getByTestId("releases").locator("[data-group]");
    await expect(filter.getByRole("button", { name: /^All \(\d+\)$/ })).toHaveAttribute("aria-pressed", "true");
    await expect(groups.first()).toHaveAttribute("data-group", "stable");

    await filter.getByRole("button", { name: /^Rolling/ }).click();
    await expect(groups).toHaveCount(1);
    await expect(groups.first()).toHaveAttribute("data-group", "latest");
    expect(await page.evaluate(() => localStorage.getItem("ems-admin.releaseChannel"))).toBe("latest");

    await filter.getByRole("button", { name: "Release candidate (0)" }).click();
    await expect(groups).toHaveCount(0);
    await expect(page.getByTestId("none-in-channel")).toHaveText("No version in this channel can be installed right now.");
    await page.getByTestId("show-all-releases").click();
    await expect(page.locator('[data-group="rc"] [data-tag="v9.9.12-rc1"]')).toBeVisible();
    await expect(page.getByTestId("none-in-channel")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    await page.reload();
    await expect(filter.getByRole("button", { name: "Release candidate (0)" })).toHaveAttribute("aria-pressed", "true");
    await filter.getByRole("button", { name: /^All/ }).click();
    await expect(groups.first()).toHaveAttribute("data-group", "stable");
    expect(await page.evaluate(() => localStorage.getItem("ems-admin.releaseChannel"))).toBe("all");
  });

  test("under All the development builds sit closed with their number, open once one of them is chosen, and only the operator closes them", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.goto("/#/updates");
    await page.reload();
    await page.evaluate(() => localStorage.removeItem("ems-admin.releaseChannel"));
    await page.reload();
    const fold = page.getByTestId("development-builds");
    const builds = page.locator('[data-group="development"] [data-testid="choose-release"]');
    await expect(fold.locator("summary")).toHaveText("Development builds (2)");
    await expect(fold).not.toHaveAttribute("open", "");
    await expect(builds.first()).toBeHidden();
    await expect(page.locator('[data-group="stable"] [data-testid="choose-release"]').first()).toBeVisible();
    await fold.locator("summary").click();
    await expect(builds).toHaveCount(2);
    await expect(builds.first()).toBeVisible();
    await page.reload();
    await expect(builds.first()).toBeHidden();

    const filter = page.getByTestId("release-filter");
    await filter.getByRole("button", { name: /^Development/ }).click();
    await expect(fold).toHaveCount(0);
    await expect(builds.first()).toBeVisible();
    await builds.first().click();
    await expect(page.getByTestId("upgrade")).not.toHaveAttribute("data-stage", "idle");
    await filter.getByRole("button", { name: /^All/ }).click();
    await expect(fold).toHaveAttribute("open", "");
    await expect(builds.first()).toBeVisible();
    await page.getByTestId("upgrade-close").click();
    await expect(page.getByTestId("upgrade")).toHaveCount(0);
    await expect(fold).toHaveAttribute("open", "");
    await fold.locator("summary").click();
    await expect(builds.first()).toBeHidden();
  });

  test("a version tapped in the list opens the guided upgrade here and verifies it", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mqtt_migration");
    await page.goto("/#/updates");
    await page.reload();
    await expect(page.getByTestId("releases")).toBeVisible();
    const validated = page.waitForResponse((response) => response.url().endsWith("/api/admin/maintenance/upgrade/validate"));
    await page.locator('[data-tag="v9.9.10"]').getByTestId("choose-release").click();
    expect((await validated).ok()).toBeTruthy();
    await expect(page.getByTestId("upgrade")).toHaveAttribute("data-stage", "ready");
    await expect(page).toHaveURL(/\/#\/updates$/);
    await expect(page.getByRole("heading", { name: "Update to v9.9.10" })).toBeInViewport();
    await expect(page.getByTestId("upgrade-migration")).toContainText("format. 1 device loses");
  });

  test("with nothing set up the bar and More hold only the console's pages, and return the dashboard's once it is", async ({ page, seedAdminScenario }) => {
    await openModern(page, "#/status");
    const bar = page.locator(".bottom-nav");
    await expect(bar.locator("a .slot-label")).toHaveText(["Status", "Assistant", "Updates", "Settings"]);
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await expect(sheet.getByRole("link", { name: "Services", exact: true })).toBeVisible();
    await expect(sheet.getByRole("link", { name: "Overview", exact: true })).toHaveCount(0);
    await expect(sheet.getByRole("link", { name: "Energy", exact: true })).toHaveCount(0);
    await expect(sheet.getByTestId("customize-bar")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await page.goto("/#/overview");
    await expect(page.getByTestId("ems-unavailable")).toHaveAttribute("data-state", "ems_not_configured");
    await expect(bar.getByRole("button", { name: /Overview/ })).toBeVisible();
    await page.getByTestId("nav-more").click();
    await expect(sheet.locator("a.tile").first()).toBeFocused();
    await page.keyboard.press("Escape");
    await seedAdminScenario("mixed_transports");
    await page.reload();
    await page.goto("/#/overview");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    await expect(bar.locator("a .slot-label")).toHaveText(["Overview", "Devices", "Energy", "Status"]);
    await page.getByTestId("nav-more").click();
    await expect(sheet.getByRole("link", { name: "Consumers", exact: true })).toBeVisible();
    await expect(sheet.getByTestId("customize-bar")).toBeVisible();
  });

  test("the bar holds four pages and More holds the rest", async ({ page, seedAdminScenario }) => {
    await openModern(page);
    await seedAdminScenario("mixed_transports");
    await page.reload();
    await page.goto("/#/overview");
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    const bar = page.locator(".bottom-nav");
    await expect(bar).toBeVisible();
    await expect(bar.locator("a")).toHaveCount(4);
    await expect(bar.locator("a .slot-label")).toHaveText(["Overview", "Devices", "Energy", "Status"]);
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await expect(sheet.getByRole("link", { name: "Diagnostics" })).toBeVisible();
    await sheet.getByRole("link", { name: "System" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("System");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });

  test("with Updates under More, a waiting update marks More and its tile in the sheet", async ({ page, seedAdminScenario }) => {
    await page.addInitScript(() => localStorage.setItem("ems-modern.mobilePages", "overview,devices,energy,assistant"));
    await openModern(page);
    await seedAdminScenario("influxdb_upgrade_available");
    await page.goto("/#/overview");
    await page.reload();
    await expect(page.getByTestId("energy-flow")).toBeVisible();
    const bar = page.locator(".bottom-nav");
    await expect(bar.locator("a .slot-label")).toHaveText(["Overview", "Devices", "Energy", "Assistant"]);
    await expect(page.getByTestId("nav-more-mark")).toHaveClass(/\binfo\b/);
    await page.getByTestId("nav-more").click();
    const sheet = page.getByRole("dialog", { name: "More" });
    await expect(sheet.getByRole("link", { name: "Updates, needs attention" })).toBeVisible();
  });
});

test.describe("Modern Admin: settings in the old place", { tag: ["@smoke"] }, () => {
  test("are moved to config/config.json after a confirmation, and a different one there is replaced only after a second", async ({ page }) => {
    let moved = false;
    await page.route("**/api/admin/maintenance/overview", async (route: Route) => {
      const data = await route
        .fetch()
        .then((response) => response.json())
        .catch(() => null);
      if (!data) return;
      data.install_state = { ...(data.install_state || {}), state: moved ? "configured" : "legacy_root_config", legacy_migration_available: !moved, paths: { legacy_config: "/srv/ems/config.json", standard_config: "/srv/ems/config/config.json" } };
      await route.fulfill({ json: data }).catch(() => undefined);
    });
    const asked: unknown[] = [];
    await page.route("**/api/admin/config/migrate-legacy", async (route: Route) => {
      const body = route.request().postDataJSON();
      asked.push(body);
      if (!body.overwrite) return route.fulfill({ status: 409, json: { ok: false, reason: "target_exists", message: "config/config.json already exists and differs from the legacy config. Confirm the overwrite to replace it." } });
      moved = true;
      return route.fulfill({ json: { ok: true, migrated: true, backup_path: "/srv/ems/data/admin/backups/config/root-config-legacy.json", backups: ["/srv/ems/data/admin/backups/config/root-config-legacy.json", "/srv/ems/data/admin/backups/config/standard-config-before-migrate.json"] } });
    });
    await openModern(page, "#/system");
    const legacy = page.getByTestId("legacy-config");
    await expect(legacy).toContainText("/srv/ems/config.json");
    await legacy.getByTestId("legacy-move").click();
    await page.getByRole("dialog", { name: "Move the settings to config/config.json?" }).getByTestId("confirm").click();
    await expect(legacy).toContainText("The file there already exists and differs. Confirm to replace it.");
    await legacy.getByTestId("legacy-replace").click();
    await page.getByRole("dialog", { name: "Replace the existing config/config.json?" }).getByTestId("confirm").click();
    await expect(legacy).toContainText("The settings were moved to config/config.json.");
    await expect(legacy).toContainText("standard-config-before-migrate.json");
    await expect(legacy).not.toContainText("still in the old place");
    await expect(legacy.getByTestId("legacy-move")).toHaveCount(0);
    expect(asked).toEqual([{}, { overwrite: true }]);
  });
});

test.describe("Modern Admin: About & licenses", () => {
  test("the sign-in screen opens the same page without a password", async ({ page }) => {
    await page.goto("/#/status");
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
    await page.getByTestId("sign-in-about").click();
    const dialog = page.getByTestId("about-dialog");
    await expect(dialog.getByTestId("about-community")).toContainText("it is not a Zendure product");
    await expect(dialog.getByTestId("about-notice").filter({ hasText: "svelte" })).toHaveCount(1);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(page.getByTestId("sign-in-screen")).toBeVisible();
  });

  test("the page names the license, the community notice and every component it is built from", async ({ page }) => {
    await openModern(page, "#/status");
    await page.getByTestId("nav-about").click();
    await expect(page).toHaveURL(/#\/about$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("About & licenses");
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
    const notices = page.getByTestId("about-notices");
    for (const name of ["clsx", "svelte", "Inter", "Lucide", "Vite"]) {
      await expect(notices.getByTestId("about-notice").filter({ hasText: name })).toHaveCount(1);
    }
    await expect(page.getByText("could not be read")).toHaveCount(0);
    await notices.getByTestId("about-notice").filter({ hasText: "Vite" }).click();
    await expect(notices.locator("details[open] pre")).toContainText("VoidZero Inc. and Vite contributors");
  });
});

test.describe("Modern Admin: the running build where the menu ends", { tag: ["@smoke"] }, () => {
  const COMMIT = "9168b7a2b2896524c554039547e75e7b4d88fb8a";

  test("a latest build is named by its number and commit, in the menu and in More on a phone", async ({ page }) => {
    await page.route("**/build.json", (route: Route) => route.fulfill({ json: { version: "latest", revision: COMMIT, build_id: `latest-${COMMIT.slice(0, 12)}-1-1`, build_serial: "812", channel: "latest" } }));
    await openModern(page, "#/status");

    await expect(page.getByTestId("nav-version")).toHaveText("latest · build 812 · 9168b7a");

    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTestId("nav-more").click();
    await expect(page.getByRole("dialog", { name: "More" }).getByTestId("sheet-version")).toHaveText("latest · build 812 · 9168b7a");
  });

  test("a release is named by its version, as on the About page", async ({ page }) => {
    await page.route("**/build.json", (route: Route) => route.fulfill({ json: { version: "v0.10.9", revision: COMMIT, build_id: `v0.10.9-${COMMIT.slice(0, 12)}-1-1`, build_serial: "812", channel: "stable" } }));
    await openModern(page, "#/status");

    await expect(page.getByTestId("nav-version")).toHaveText("v0.10.9");
    await page.getByTestId("nav-about").click();
    await expect(page.locator(".fact").filter({ hasText: "Version" })).toContainText("v0.10.9");
    await expect(page.locator(".fact").filter({ hasText: "Commit" })).toContainText(COMMIT.slice(0, 12));
  });

  test("a build file that failed to load is read again by the next page that asks", async ({ page }) => {
    let calls = 0;
    let serving = false;
    await page.route("**/build.json", (route: Route) => {
      calls += 1;
      return serving
        ? route.fulfill({ json: { version: "v0.10.9", revision: COMMIT, build_id: `v0.10.9-${COMMIT.slice(0, 12)}-1-1`, build_serial: "812", channel: "stable" } })
        : route.fulfill({ status: 503, body: "" });
    });
    await openModern(page, "#/status");
    await expect(page.locator(".app")).toBeVisible();
    await expect.poll(() => calls).toBeGreaterThan(0);
    await expect(page.getByTestId("nav-version")).toHaveCount(0);

    const failed = calls;
    serving = true;
    await page.getByTestId("nav-about").click();
    await expect(page.getByTestId("nav-version")).toHaveText("v0.10.9");
    expect(calls).toBeGreaterThan(failed);
  });

  test("a local build, which names no version, leaves the line out", async ({ page }) => {
    await page.route("**/build.json", (route: Route) => route.fulfill({ json: { version: "local", revision: "0".repeat(40), build_id: "local-0000000", build_serial: "0", channel: "development" } }));
    await openModern(page);

    await expect(page.locator(".app")).toBeVisible();
    await expect(page.getByTestId("nav-version")).toHaveCount(0);
  });
});

test.describe("Modern Admin: notices", { tag: ["@smoke"] }, () => {
  async function saveWinterChange(page: Page) {
    await page.locator('[data-section="winter"]').getByRole("switch", { name: "Winter mode on or off" }).click();
    await page.getByTestId("review").click();
    await expect(page.getByTestId("settings-review")).toContainText("Settings are valid");
    await page.getByTestId("apply").click();
    await page.getByRole("dialog", { name: "Save the checked changes?" }).getByTestId("confirm").click();
    await expect(page.getByTestId("settings-applied")).toBeVisible();
  }

  async function chooseInAppearance(page: Page, row: string, option: string) {
    await page.getByTestId("appearance-button").click();
    const menu = page.getByTestId("appearance");
    await menu.getByRole("group", { name: row, exact: true }).getByRole("button", { name: option, exact: true }).click();
    await page.keyboard.press("Escape");
  }

  test("a saved change is confirmed by a notice that leaves by itself, and pointing at it holds it", async ({ page, seedAdminScenario }) => {
    await page.clock.install();
    await seededAt(page, seedAdminScenario, "#/settings");
    const region = page.getByTestId("notices");
    await expect(region).toHaveAttribute("aria-live", "polite");
    await expect(region.getByTestId("notice")).toHaveCount(0);

    await saveWinterChange(page);
    const notice = region.getByTestId("notice");
    await expect(notice).toHaveCount(1);
    await expect(notice).toContainText("Settings saved");
    await expect(notice).toHaveAttribute("data-tone", "ok");
    await expect(notice).toHaveAttribute("data-important", "false");

    await notice.hover();
    await page.clock.fastForward(10_000);
    await expect(notice).toHaveCount(1);
    await page.mouse.move(5, 5);
    await page.clock.fastForward(3_500);
    await expect(region.getByTestId("notice")).toHaveCount(0);
  });

  test("closing a notice from the keyboard lets the next one leave by itself", async ({ page, seedAdminScenario }) => {
    await page.clock.install();
    await seededAt(page, seedAdminScenario, "#/settings");
    await saveWinterChange(page);
    const close = page.getByTestId("notice").getByRole("button", { name: "Close notice" });
    await close.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("notice")).toHaveCount(0);
    await saveWinterChange(page);
    await expect(page.getByTestId("notice")).toHaveCount(1);
    await page.clock.fastForward(4_000);
    await expect(page.getByTestId("notice")).toHaveCount(0);
  });

  test("a backup is confirmed only when it was made: a refused one fails, one without an answer is not called failed", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/backups");
    const create = page.getByTestId("create-backup");
    const outcome = page.getByTestId("create-outcome");
    const notices = page.getByTestId("notices").getByTestId("notice");
    await page.locator('[data-scope="config"]').click();

    await page.route("**/api/admin/maintenance/backups/create", (route: Route) => route.abort("failed"));
    await expect(create).toBeEnabled();
    await create.click();
    await expect(outcome).toHaveClass(/unknown/);
    await expect(notices).toHaveCount(0);

    await page.unroute("**/api/admin/maintenance/backups/create");
    await page.route("**/api/admin/maintenance/backups/create", (route: Route) => route.fulfill({ json: { job_id: "job-refused", steps: [] } }));
    await page.route("**/api/admin/maintenance/backups/jobs/job-refused", (route: Route) => route.fulfill({ json: { job_id: "job-refused", status: "failed", steps: [], result: { ok: false, message: "No space left on the device." } } }));
    await expect(create).toBeEnabled();
    await create.click();
    await expect(outcome).toHaveClass(/fault/);
    await expect(notices).toHaveCount(1);
    await expect(notices).toHaveAttribute("data-tone", "fault");
    await expect(notices).toContainText("The backup did not finish");

    await page.unroute("**/api/admin/maintenance/backups/create");
    await expect(create).toBeEnabled();
    await create.click();
    await expect(outcome).toHaveClass(/ok/);
    await expect(notices.filter({ hasText: "Backup created" })).toHaveAttribute("data-tone", "ok");
  });

  test("the close button takes a notice away at once", async ({ page, seedAdminScenario }) => {
    await seededAt(page, seedAdminScenario, "#/settings");
    await saveWinterChange(page);
    const notice = page.getByTestId("notice");
    await expect(notice).toHaveCount(1);
    await notice.getByRole("button", { name: "Close notice" }).click();
    await expect(page.getByTestId("notice")).toHaveCount(0);
  });

  test("the reader sets how long a confirmation stays, and can switch confirmations or all notices off", async ({ page, seedAdminScenario }) => {
    await page.clock.install();
    await seededAt(page, seedAdminScenario, "#/settings");
    await chooseInAppearance(page, "Confirmations", "8 s");
    await saveWinterChange(page);
    await expect(page.getByTestId("notice")).toHaveCount(1);
    await page.clock.fastForward(6_000);
    await expect(page.getByTestId("notice")).toHaveCount(1);
    await page.clock.fastForward(2_500);
    await expect(page.getByTestId("notice")).toHaveCount(0);

    await chooseInAppearance(page, "Notices", "Important");
    await expect(page.getByTestId("appearance").getByRole("group", { name: "Confirmations", exact: true })).toHaveCount(0);
    await saveWinterChange(page);
    await expect(page.getByTestId("notice")).toHaveCount(0);

    await chooseInAppearance(page, "Notices", "Off");
    await expect(page.getByTestId("appearance").getByRole("group", { name: "Important", exact: true })).toHaveCount(0);
    await page.reload();
    await page.getByTestId("appearance-button").click();
    await expect(page.getByTestId("appearance").getByRole("group", { name: "Notices", exact: true }).getByRole("button", { name: "Off", exact: true })).toHaveAttribute("aria-pressed", "true");
  });
});

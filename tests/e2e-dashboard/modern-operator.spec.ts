// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// What an operator does on the Modern dashboard's Control, Schedule,
// Maintenance, Diagnose and Logs pages, checked in the browser against the
// preview server: each action asks what Classic asks before it, sends exactly
// what changed with the CSRF token, and shows the answer. The preview's
// runtime, maintenance and log-level routes only acknowledge a write, and it
// has no support bundle, so a test answers those itself where the page's
// reaction depends on the answer; the schedule routes are the real ones over
// the preview's scratch copy of the runtime state.
//
// Never `waitUntil: "networkidle"`: /api/events stays open.
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const CSRF = "preview-csrf-token";
const SIGNED_IN = {
  auth_configured: true,
  authenticated: true,
  csrf_token: CSRF,
  write_mode_available: true,
  write_mode_active: true,
};

async function openSignedIn(page, hash) {
  await page.route("**/api/auth/status", (route) => route.fulfill({ json: SIGNED_IN }));
  await page.goto(`/${hash}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("ems-state")).toBeVisible();
}

/**
 * The preview's runtime state, kept by the test as the EMS keeps it: a PATCH
 * is recorded and merged in, so the reload after a save shows what was stored.
 */
async function runtimeStore(page, adjust = (runtime) => runtime) {
  const writes = [];
  let stored = null;
  await page.route("**/api/runtime", async (route) => {
    if (!stored) stored = adjust(await (await route.fetch()).json());
    await route.fulfill({ json: stored });
  });
  await page.route(/\/api\/runtime\/(system|winter|ac_charge_control|battery_care|diagnostics|device\/[^/?]+)$/, async (route) => {
    const request = route.request();
    const target = new URL(request.url()).pathname.replace("/api/runtime/", "");
    const body = request.postDataJSON();
    writes.push({ target, method: request.method(), body, csrf: request.headers()["x-csrf-token"] });
    if (target.startsWith("device/")) Object.assign(stored.devices[decodeURIComponent(target.slice("device/".length))], body);
    else Object.assign(stored[target], body);
    await route.fulfill({ json: { updated: true } });
  });
  return writes;
}

const form = (page, endpoint) => page.locator(`form[data-endpoint="${endpoint}"]`);

async function save(page, card) {
  await card.getByRole("button", { name: "Save" }).click();
}

test.describe("Modern dashboard operator: runtime settings @smoke", () => {
  test("the EMS goes off only after its warning, a cancel sends nothing, and it goes on again without one", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    const dialog = page.locator("dialog[open]");
    await system.locator('input[name="enabled"]').uncheck();

    await save(page, system);
    await expect(dialog).toContainText("Turn the EMS off?");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(system.getByRole("status")).toHaveText("Not saved.");
    expect(writes).toEqual([]);

    await save(page, system);
    await dialog.getByTestId("confirm").click();
    await expect.poll(() => writes.length).toBe(1);
    await expect(system.getByRole("status")).toHaveText("Saved");
    await expect(system.locator('input[name="enabled"]')).not.toBeChecked();

    await system.locator('input[name="enabled"]').check();
    await save(page, system);
    await expect.poll(() => writes.length).toBe(2);
    await expect(dialog).toHaveCount(0);
    expect(writes).toEqual([
      { target: "system", method: "PATCH", body: { enabled: false }, csrf: CSRF },
      { target: "system", method: "PATCH", body: { enabled: true }, csrf: CSRF },
    ]);
  });

  test("a total above the installation limit names that limit and where to change it, and sends nothing", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    const total = system.locator('input[name="max_total_power"]');
    const limit = Number(await total.getAttribute("max"));
    expect(limit).toBeGreaterThan(0);
    await expect(system.getByText(/: the installation limit\. Change it in the Admin console under Safety\./)).toBeVisible();
    await expect(system.getByRole("link", { name: "Open Safety" })).toHaveCount(0);

    await total.fill(String(limit + 100));
    await save(page, system);
    await expect(system.getByRole("status")).toContainText(`${(limit + 100).toLocaleString("en")} W is more than Max total power allows.`);
    await expect(system.getByRole("status")).toContainText(`At most ${limit.toLocaleString("en")} W: the installation limit.`);
    await expect(system.getByRole("status")).toContainText("the installation limit. Change it in the Admin console under Safety.");
    expect(writes).toEqual([]);
  });

  test("a device's power above its own limit names that limit, and sends nothing", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    const power = device.locator('input[name="max_power"]');
    const limit = Number(await power.getAttribute("max"));
    await power.fill(String(limit + 1));
    await save(page, device);
    await expect(device.getByRole("status")).toContainText("this device's limit. Change it in the Admin console under Devices.");
    expect(writes).toEqual([]);
  });

  test("each grid target is a direction and watts, says what it means and goes out signed", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    const discharge = system.getByRole("group", { name: "Grid target while discharging" });
    const charge = system.getByRole("group", { name: "Grid target while charging" });
    const meaning = (key) => system.locator(`[data-testid="grid-target-meaning"][data-field="${key}"]`);
    await expect(discharge.getByRole("spinbutton", { name: "Watts" })).toHaveAttribute("max", "200");
    await expect(meaning("grid_target_charge_w")).toHaveText("The meter aims for 0 W.");
    await expect(system.getByText("Whether a charge starts or ends is judged on the surplus itself. A charge target with more export than the stop threshold starts a charge only once the surplus exceeds that export by the charge hysteresis.")).toBeVisible();
    await expect(charge.getByRole("group", { name: "Direction" }).getByRole("button", { name: "Export to the grid" })).toHaveAttribute("aria-pressed", "true");
    await charge.getByRole("spinbutton", { name: "Watts" }).fill("10");
    await expect(meaning("grid_target_charge_w")).toHaveText("While charging, the meter settles on 10 W of export: a margin so the battery does not charge from the grid.");
    await discharge.getByRole("spinbutton", { name: "Watts" }).fill("15");
    await expect(meaning("grid_target_discharge_w")).toHaveText("While discharging, the meter settles on 15 W of import: a margin so the battery does not feed the grid.");
    await discharge.getByRole("group", { name: "Direction" }).getByRole("button", { name: "Export to the grid" }).click();
    await expect(meaning("grid_target_discharge_w")).toHaveText("While discharging, the meter settles on 15 W of export: the battery feeds that much into the grid.");
    await save(page, system);
    await expect.poll(() => writes).toEqual([
      { target: "system", method: "PATCH", body: { grid_target_discharge_w: -15, grid_target_charge_w: -10 }, csrf: CSRF },
    ]);
    await expect(system.getByRole("status")).toHaveText("Saved");
    await expect(discharge.getByRole("group", { name: "Direction" }).getByRole("button", { name: "Export to the grid" })).toHaveAttribute("aria-pressed", "true");
    await expect(discharge.getByRole("spinbutton", { name: "Watts" })).toHaveValue("15");
  });

  test("the minimum output goes out as a number, and once stored a second Save sends nothing", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    await system.locator('input[name="min_output_limit"]').fill("120");
    await save(page, system);
    await expect.poll(() => writes).toEqual([{ target: "system", method: "PATCH", body: { min_output_limit: 120 }, csrf: CSRF }]);
    await expect(system.getByRole("status")).toHaveText("Saved");
    await expect(system.locator('input[name="min_output_limit"]')).toHaveValue("120");

    await save(page, system);
    await expect(system.getByRole("status")).toHaveText("Nothing to save: no value was changed.");
    expect(writes).toHaveLength(1);
  });

  test("an emptied minimum output names its default grey, and a Save sends that default", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    const minimum = system.locator('input[name="min_output_limit"]');
    await minimum.fill("");
    await expect(minimum).toHaveAttribute("placeholder", "10");
    await expect(minimum.locator("xpath=..")).toContainText("(default)");
    await expect(system.locator('input[name="loop_interval"]')).toHaveAttribute("placeholder", "5");
    await save(page, system);
    await expect.poll(() => writes).toEqual([{ target: "system", method: "PATCH", body: { min_output_limit: 10 }, csrf: CSRF }]);
    await expect(minimum).toHaveValue("10");

    const device = form(page, "/api/runtime/device/WR1");
    await expect(device.locator('input[name="max_power"]')).toHaveAttribute("placeholder", "");
    await expect(device.locator('input[name="pv_priority_factor"]')).toHaveAttribute("placeholder", "1");
  });

  test("a device's AC charging, max power and AC charge power go out as one write, and AC charging is forbidden again", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    await device.locator('input[name="ac_charge_enabled"]').check();
    await device.locator('input[name="max_power"]').fill("600");
    await device.locator('input[name="ac_charge_power_w"]').fill("400");
    const powerField = device.locator('label:has(> input[name="ac_charge_power_w"])');
    await expect(powerField).toHaveClass(/\bmeter\b/);
    await expect(powerField).toHaveAttribute("style", /--to:\s*0\.1666/);
    await save(page, device);
    await expect.poll(() => writes.length).toBe(1);
    await expect(page.locator("dialog[open]")).toHaveCount(0);
    await expect(device.getByRole("status")).toHaveText("Saved");

    await device.locator('input[name="ac_charge_enabled"]').uncheck();
    await save(page, device);
    await expect.poll(() => writes.length).toBe(2);
    expect(writes).toEqual([
      { target: "device/WR1", method: "PATCH", body: { ac_charge_enabled: true, max_power: 600, ac_charge_power_w: 400 }, csrf: CSRF },
      { target: "device/WR1", method: "PATCH", body: { ac_charge_enabled: false }, csrf: CSRF },
    ]);
    await expect(device.locator('input[name="max_power"]')).toHaveValue("600");
  });

  test("a device's AC discharging goes off and on again on its own, and AC charging stays as it was", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    const discharging = device.locator('input[name="ac_discharge_enabled"]');
    await expect(discharging).toBeChecked();
    await expect(device.getByText("may still charge from surplus")).toBeVisible();

    await discharging.uncheck();
    await save(page, device);
    await expect.poll(() => writes.length).toBe(1);
    await expect(device.getByRole("status")).toHaveText("Saved");
    await discharging.check();
    await save(page, device);
    await expect.poll(() => writes.length).toBe(2);

    expect(writes).toEqual([
      { target: "device/WR1", method: "PATCH", body: { ac_discharge_enabled: false }, csrf: CSRF },
      { target: "device/WR1", method: "PATCH", body: { ac_discharge_enabled: true }, csrf: CSRF },
    ]);
    await expect(device.locator('input[name="ac_charge_enabled"]')).not.toBeChecked();
  });

  test("switching a device to AC charging asks first; back to output it does not while the EMS and the device are on", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    const dialog = page.locator("dialog[open]");
    const role = device.getByRole("group", { name: "AC role" });
    await role.getByRole("button", { name: "AC charging (input)" }).click();
    await save(page, device);
    await expect(dialog).toContainText("Switch WR1 to AC charging?");
    await dialog.getByTestId("confirm").click();
    await expect.poll(() => writes.length).toBe(1);
    await expect(role.getByRole("button", { name: "AC charging (input)" })).toHaveAttribute("aria-pressed", "true");

    await role.getByRole("button", { name: "Output (EMS regulates)" }).click();
    await save(page, device);
    await expect.poll(() => writes.length).toBe(2);
    await expect(dialog).toHaveCount(0);
    expect(writes.map((write) => write.body)).toEqual([{ runtime_role: "ac_input" }, { runtime_role: "ac_output" }]);
  });

  test("light, fan, buzzer and battery heating are asked about, sent as their words, and handed back to the device", async ({ page }) => {
    const writes = await runtimeStore(page, (runtime) => {
      runtime._limits.device_settings_offered.WR1 = ["light", "fan", "buzzer", "auto_heat"];
      return runtime;
    });
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    const dialog = page.locator("dialog[open]");
    await device.getByRole("group", { name: "Light" }).getByRole("button", { name: "Off" }).click();
    await device.locator('select[name="fan"]').selectOption("2");
    await device.getByRole("group", { name: "Buzzer" }).getByRole("button", { name: "On" }).click();
    await device.getByRole("group", { name: "Battery heating" }).getByRole("button", { name: "Off" }).click();
    await save(page, device);
    await expect(dialog).toContainText("Change Light, Fan, Buzzer, Battery heating of WR1?");
    await expect(dialog).toContainText("The EMS writes Light, Fan, Buzzer, Battery heating to the inverter and keeps them there.");
    await expect(dialog).toContainText("With battery heating off, the battery does not warm itself in the cold.");
    await dialog.getByTestId("confirm").click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0]).toEqual({ target: "device/WR1", method: "PATCH", body: { light: "off", fan: "2", buzzer: "on", auto_heat: "off" }, csrf: CSRF });
    await expect(device.locator('select[name="fan"]')).toHaveValue("2");

    await device.getByRole("group", { name: "Light" }).getByRole("button", { name: "Device decides" }).click();
    await save(page, device);
    await expect(dialog).toContainText("Change Light of WR1?");
    await expect(dialog).toContainText("The EMS writes nothing for Light from now on");
    await dialog.getByTestId("confirm").click();
    await expect.poll(() => writes.length).toBe(2);
    expect(writes[1].body).toEqual({ light: "unmanaged" });
  });

  test("winter mode and AC charging for the whole system are switched on their own cards", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const winter = form(page, "/api/runtime/winter");
    const charging = form(page, "/api/runtime/ac_charge_control");
    await winter.locator('input[name="enabled"]').check();
    await save(page, winter);
    await expect.poll(() => writes.length).toBe(1);
    await charging.locator('input[name="enabled"]').check();
    await save(page, charging);
    await expect.poll(() => writes.length).toBe(2);
    await expect(page.locator("dialog[open]")).toHaveCount(0);
    expect(writes).toEqual([
      { target: "winter", method: "PATCH", body: { enabled: true }, csrf: CSRF },
      { target: "ac_charge_control", method: "PATCH", body: { enabled: true }, csrf: CSRF },
    ]);
    await expect(winter.locator('input[name="enabled"]')).toBeChecked();
    await expect(charging.locator('input[name="enabled"]')).toBeChecked();
  });

  test("the frost recorder beside the support bundle is on until switched off, and names where it writes and where that is chosen", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/diagnose");
    const card = form(page, "/api/runtime/diagnostics");
    const recorder = card.locator('input[name="frost_recorder"]');
    await expect(recorder).toBeChecked();
    await expect(card.getByRole("group", { name: "Recorder location" })).toHaveCount(0);
    const line = page.getByTestId("frost-recorder").getByTestId("writes-to");
    await expect(line).toContainText("Writes to");
    await expect(line).toContainText("ems-solarflow-");
    await expect(line).toContainText("Change it in the Admin console under Settings → Storage");
    await recorder.uncheck();
    await save(page, card);
    await expect.poll(() => writes.length).toBe(1);
    expect(writes).toEqual([{ target: "diagnostics", method: "PATCH", body: { frost_recorder: false }, csrf: CSRF }]);
    await expect(recorder).not.toBeChecked();
  });

  test("a frost recorder switch the EMS cannot read shows on, as the EMS runs it", async ({ page }) => {
    await runtimeStore(page, (runtime) => ({ ...runtime, diagnostics: { frost_recorder: null } }));
    await openSignedIn(page, "#/diagnose");
    await expect(form(page, "/api/runtime/diagnostics").locator('input[name="frost_recorder"]')).toBeChecked();
  });

  test("emptying the AC charge power of a charging device asks first and goes back to its maximum; an unreadable number saves nothing", async ({ page }) => {
    const writes = await runtimeStore(page, (runtime) => {
      Object.assign(runtime.devices.WR1, { runtime_role: "ac_input", ac_charge_power_w: 400 });
      return runtime;
    });
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    const power = device.locator('input[name="ac_charge_power_w"]');
    const dialog = page.locator("dialog[open]");
    await expect(power).toHaveValue("400");

    await power.fill("");
    await power.pressSequentially("4e");
    await save(page, device);
    await expect(device.getByRole("status")).toHaveText("AC charge power is not a number; nothing was saved.");
    await expect(dialog).toHaveCount(0);

    await power.fill("");
    const powerField = device.locator('label:has(> input[name="ac_charge_power_w"])');
    await expect(powerField).toHaveClass(/\bstandard\b/);
    await expect(powerField).toHaveAttribute("style", /--to:\s*1(?![\d.])/);
    await save(page, device);
    await expect(dialog).toContainText("Charge WR1 at its maximum?");
    await dialog.getByTestId("confirm").click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes).toEqual([{ target: "device/WR1", method: "PATCH", body: { ac_charge_power_w: null }, csrf: CSRF }]);
    await expect(power).toHaveValue("");
  });

  test("battery care's minimum discharge goes out in watts on its own card", async ({ page }) => {
    const care = { enabled: true, summer_full_points: 3, winter_full_points: 4, pv_only_points: 1, min_discharge_w: 50, pv_margin_percent: 20, pv_margin_min_w: 35 };
    const writes = await runtimeStore(page, (runtime) => ({ ...runtime, battery_care: care }));
    await openSignedIn(page, "#/control");
    const card = form(page, "/api/runtime/battery_care");
    await expect(card.getByLabel("Minimum discharge")).toHaveValue("50");
    await card.getByLabel("Minimum discharge").fill("80");
    await save(page, card);
    await expect.poll(() => writes).toEqual([{ target: "battery_care", method: "PATCH", body: { min_discharge_w: 80 }, csrf: CSRF }]);
    await expect(card.getByRole("status")).toHaveText("Saved");
    await expect(card.getByLabel("Minimum discharge")).toHaveValue("80");
  });

  test("battery care's margin above PV goes out in percent and watts on its own card", async ({ page }) => {
    const care = { enabled: true, summer_full_points: 3, winter_full_points: 4, pv_only_points: 1, min_discharge_w: 50, pv_margin_percent: 20, pv_margin_min_w: 35 };
    const writes = await runtimeStore(page, (runtime) => ({ ...runtime, battery_care: care }));
    await openSignedIn(page, "#/control");
    const card = form(page, "/api/runtime/battery_care");
    const percent = card.getByRole("spinbutton", { name: "Above PV %", exact: true });
    const watts = card.getByRole("spinbutton", { name: "Above PV, at least W", exact: true });
    await expect(percent).toHaveValue("20");
    await expect(watts).toHaveValue("35");
    await percent.fill("25");
    await watts.fill("40");
    await save(page, card);
    await expect.poll(() => writes).toEqual([{ target: "battery_care", method: "PATCH", body: { pv_margin_percent: 25, pv_margin_min_w: 40 }, csrf: CSRF }]);
    await expect(card.getByRole("status")).toHaveText("Saved");
  });

  test("a number that does not fit is named under its field as it is typed, and Save sends nothing", async ({ page }) => {
    const writes = await runtimeStore(page);
    await openSignedIn(page, "#/control");
    const system = form(page, "/api/runtime/system");
    const loop = system.locator('input[name="loop_interval"]');
    const row = system.locator('.row:has(input[name="loop_interval"])');

    await loop.fill("2.5");
    await expect(row.getByTestId("value-problem")).toHaveText("Enter a whole number");
    await expect(loop).toHaveAttribute("aria-invalid", "true");
    await loop.fill("0");
    await expect(row.getByTestId("value-problem")).toHaveText("Allowed: 1 to 3,600");
    await save(page, system);
    await expect(system.getByRole("status")).toHaveText("Loop interval: Allowed: 1 to 3,600");
    expect(writes).toEqual([]);

    await loop.fill("7");
    await expect(row.getByTestId("value-problem")).toHaveCount(0);
    await save(page, system);
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0].body).toEqual({ loop_interval: 7 });
  });

  test("a value within the page's bound that the EMS refuses is said in the field's own words and the edit stays", async ({ page }) => {
    await page.route("**/api/runtime/device/WR1", (route) =>
      route.fulfill({ status: 400, json: { error: "invalid_runtime_update", message: "max_power must be between 0 and 600" } }));
    await openSignedIn(page, "#/control");
    const device = form(page, "/api/runtime/device/WR1");
    await device.locator('input[name="max_power"]').fill("700");
    await save(page, device);
    await expect(device.getByRole("status")).toHaveText("Max power must be between 0 and 600");
    await expect(device.getByRole("status")).toHaveClass(/form-error/);
    await expect(device.locator('input[name="max_power"]')).toHaveValue("700");
  });
});

const WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

async function clearScheduleRules(request) {
  const overview = await (await request.get("/api/schedule")).json();
  for (const rule of overview.rules || []) {
    const revision = rule.revision ? `?revision=${encodeURIComponent(rule.revision)}` : "";
    await request.delete(`/api/schedule/rules/${encodeURIComponent(rule.id)}${revision}`, { headers: { "X-CSRF-Token": CSRF } });
  }
}

function tomorrow() {
  const day = new Date(Date.now() + 86_400_000);
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
}

async function addRule(request, name, value = 600, time = "06:00") {
  const created = await request.post("/api/schedule/rules", {
    headers: { "X-CSRF-Token": CSRF },
    data: {
      rule: {
        name,
        target: { scope: "system" },
        action: { id: "total_output_limit", value },
        when: { start: `${tomorrow()}T${time}`, repeat: { freq: "daily" } },
      },
    },
  });
  expect(created.status()).toBe(201);
}

async function storedRule(request, name) {
  const overview = await (await request.get("/api/schedule")).json();
  return (overview.rules || []).find((rule) => rule.name === name);
}

const ruleCard = (page, name) => page.locator("[data-rule]").filter({ hasText: name });

test.describe("Modern dashboard operator: schedule @smoke", () => {
  test.beforeEach(async ({ request }) => {
    await clearScheduleRules(request);
    await request.patch("/api/schedule", { headers: { "X-CSRF-Token": CSRF }, data: { enabled: true } });
  });

  test("a schedule that cannot be read says so, and Try again reads it", async ({ page }) => {
    let failing = true;
    await page.route("**/api/schedule", (route) => {
      if (failing && route.request().method() === "GET") {
        failing = false;
        return route.fulfill({ status: 500, json: { error: "internal_error" } });
      }
      return route.fallback();
    });
    await openSignedIn(page, "#/schedule");
    await expect(page.getByText("Something went wrong (internal_error).")).toBeVisible();
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("Schedules on")).toBeVisible();
    await expect(page.getByText("No rules yet.", { exact: false })).toBeVisible();
  });

  test("a rule is switched off and on again from its card", async ({ page, request }) => {
    await addRule(request, "Morning cap");
    await openSignedIn(page, "#/schedule");
    const card = ruleCard(page, "Morning cap");
    await expect(card).toContainText("Waiting");
    const [off] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === "PUT" && sent.url().includes("/api/schedule/rules/")),
      card.getByRole("button", { name: "Switch off" }).click(),
    ]);
    expect(off.postDataJSON().rule.enabled).toBe(false);
    expect(off.headers()["x-csrf-token"]).toBe(CSRF);
    await expect(card).toContainText("Paused");
    await expect(card.getByRole("button", { name: "Apply now" })).toBeDisabled();
    await card.getByRole("button", { name: "Switch on" }).click();
    await expect(card).toContainText("Waiting");
    expect((await storedRule(request, "Morning cap")).enabled).toBe(true);
  });

  test("Skip next moves the rule's next switch point to the day after", async ({ page, request }) => {
    await addRule(request, "Morning cap");
    const before = (await storedRule(request, "Morning cap")).next.at;
    await openSignedIn(page, "#/schedule");
    const card = ruleCard(page, "Morning cap");
    const next = card.getByText(/^Next: /);
    await expect(next).toBeVisible();
    const shown = await next.textContent();
    const [skip] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === "POST" && sent.url().endsWith("/skip")),
      card.getByRole("button", { name: "Skip next" }).click(),
    ]);
    expect(Object.keys(skip.postDataJSON())).toEqual(["revision"]);
    const [year, month, day] = before.slice(0, 10).split("-").map(Number);
    const dayAfter = new Date(Date.UTC(year, month - 1, day + 1)).toISOString().slice(0, 10);
    await expect.poll(async () => (await storedRule(request, "Morning cap")).next.at.slice(0, 10)).toBe(dayAfter);
    await expect(next).not.toHaveText(shown);
  });

  test("Apply now sets the rule's value at once and says what it set", async ({ page, request }) => {
    await addRule(request, "Morning cap", 650);
    await openSignedIn(page, "#/schedule");
    const [apply] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === "POST" && sent.url().endsWith("/apply-now")),
      ruleCard(page, "Morning cap").getByRole("button", { name: "Apply now" }).click(),
    ]);
    expect(apply.headers()["x-csrf-token"]).toBe(CSRF);
    await expect(page.locator(".message[role=status]")).toContainText(/^Set to .*650/);
  });

  test("rules move down and up in the list, and the first cannot move up", async ({ page, request }) => {
    await addRule(request, "First cap", 600);
    await addRule(request, "Second cap", 700);
    await openSignedIn(page, "#/schedule");
    const names = page.locator("[data-rule] .rule-name");
    await expect(names).toHaveText(["First cap", "Second cap"]);
    await expect(page.getByRole("button", { name: "Move First cap up" })).toBeDisabled();
    await page.getByRole("button", { name: "Move First cap down" }).click();
    await expect(names).toHaveText(["Second cap", "First cap"]);
    await page.getByRole("button", { name: "Move First cap up" }).click();
    await expect(names).toHaveText(["First cap", "Second cap"]);
  });

  test("a rule is deleted only after its question, and a cancel keeps it", async ({ page, request }) => {
    await addRule(request, "Morning cap");
    await openSignedIn(page, "#/schedule");
    const card = ruleCard(page, "Morning cap");
    const dialog = page.locator("dialog[open]");
    await card.getByRole("button", { name: "Delete" }).click();
    await expect(dialog).toContainText("Delete “Morning cap”?");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(card).toBeVisible();
    await card.getByRole("button", { name: "Delete" }).click();
    const [removed] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === "DELETE"),
      dialog.getByTestId("confirm").click(),
    ]);
    expect(new URL(removed.url()).searchParams.get("revision")).toBeTruthy();
    await expect(card).toHaveCount(0);
    expect(await storedRule(request, "Morning cap")).toBeUndefined();
  });

  test("an unreadable entry offers only Delete and is deleted without a revision", async ({ page }) => {
    let listed = true;
    await page.route("**/api/schedule", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const overview = await (await route.fetch()).json();
      if (listed) overview.rules = [...(overview.rules || []), { id: "rule-unreadable", status: "broken", message: "repeat: unknown frequency 'hourly'" }];
      return route.fulfill({ json: overview });
    });
    const deletes = [];
    await page.route("**/api/schedule/rules/rule-unreadable*", (route) => {
      deletes.push(route.request().url());
      listed = false;
      return route.fulfill({ json: { deleted: true } });
    });
    await openSignedIn(page, "#/schedule");
    const card = page.locator('[data-rule="rule-unreadable"]');
    await expect(card).toContainText("rule-unreadable");
    await expect(card).toContainText("Broken");
    await expect(card).toContainText("unknown frequency");
    await expect(card.getByRole("button")).toHaveText(["Delete"]);
    await card.getByRole("button", { name: "Delete" }).click();
    await page.locator("dialog[open]").getByTestId("confirm").click();
    await expect(card).toHaveCount(0);
    expect(deletes.map((url) => new URL(url).search)).toEqual([""]);
  });

  test("Pause all stops every rule until Resume", async ({ page, request }) => {
    await addRule(request, "Morning cap");
    await openSignedIn(page, "#/schedule");
    const [pause] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === "PATCH" && sent.url().endsWith("/api/schedule")),
      page.getByRole("button", { name: "Pause all" }).click(),
    ]);
    expect(pause.postDataJSON()).toEqual({ enabled: false });
    await expect(page.locator("main").getByText("Schedules paused")).toBeVisible();
    await expect(page.getByTestId("notices").getByTestId("notice")).toHaveText(/Schedules paused/);
    expect((await (await request.get("/api/schedule")).json()).enabled).toBe(false);
    await page.getByRole("button", { name: "Resume" }).click();
    await expect(page.locator("main").getByText("Schedules on")).toBeVisible();
    await expect(page.getByTestId("notices").getByTestId("notice").last()).toHaveText(/Schedules on/);
    expect((await (await request.get("/api/schedule")).json()).enabled).toBe(true);
  });

  test.describe("in a browser west of UTC", () => {
    test.use({ timezoneId: "America/New_York" });

    test("Next seven days lists the coming switch points in time order, each on its own day with its rule and what it sets", async ({ page, request }) => {
      await openSignedIn(page, "#/schedule");
      const next = page.getByRole("region", { name: "Next seven days" }).locator("li");
      await expect(next).toHaveText(["Nothing in the next seven days."]);

      await addRule(request, "Morning cap", 600, "06:00");
      await addRule(request, "Evening cap", 300, "20:00");
      const points = (await (await request.get("/api/schedule")).json()).next;
      expect(points.length).toBeGreaterThan(2);
      await page.reload({ waitUntil: "domcontentloaded" });
      await expect(next).toHaveCount(points.length);
      for (const [index, point] of points.entries()) {
        const [year, month, day] = point.at.slice(0, 10).split("-").map(Number);
        const weekday = WEEKDAY_NAMES[new Date(Date.UTC(year, month - 1, day)).getUTCDay()];
        await expect(next.nth(index).locator(".when")).toHaveText(new RegExp(`^${weekday}\\s.*\\b${day}\\b.*\\s${point.at.slice(11, 16)}$`));
        await expect(next.nth(index)).toContainText(point.name);
        await expect(next.nth(index).locator(".muted")).toHaveText(`→ ${point.text}`);
      }
      const times = points.map((point) => Date.parse(point.at));
      expect(times).toEqual([...times].sort((a, b) => a - b));
      expect(points.map((point) => point.name).slice(0, 2)).toEqual(["Morning cap", "Evening cap"]);
    });

    test("rule times are named as the EMS's when the browser's clock is in another zone", async ({ page }) => {
      await openSignedIn(page, "#/schedule");
      await expect(page.locator(".note").filter({ hasText: "rule times are the EMS's" })).toHaveText(
        /The EMS runs on Europe\/Berlin \(UTC\+0[12]:00\), this browser on UTC−0[45]:00: rule times are the EMS's/,
      );
    });

    test("a one-time night window edited into an evening one ends the same evening", async ({ page, request }) => {
      const day = new Date(Date.now() + 2 * 86_400_000).toISOString().slice(0, 10);
      const next = new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10);
      const created = await request.post("/api/schedule/rules", {
        headers: { "X-CSRF-Token": CSRF },
        data: { rule: { name: "Night", target: { scope: "device", device: "WR1" }, action: { id: "offgrid_socket", value: "standard", end_value: "off" }, when: { start: `${day}T22:00`, end: `${next}T02:00` } } },
      });
      expect(created.status()).toBe(201);
      const rule = await created.json();
      await openSignedIn(page, "#/schedule");
      await page.locator("[data-rule]").filter({ hasText: "Night" }).getByRole("button", { name: "Edit" }).click();
      await expect(page.getByLabel("Until date")).toHaveValue(day);
      await page.getByRole("textbox", { name: "From", exact: true }).fill("20:00");
      await page.getByRole("textbox", { name: "To", exact: true }).fill("23:00");
      await expect(page.getByTestId("schedule-preview")).not.toContainText("Checking");
      await Promise.all([
        page.waitForResponse((response) => response.url().includes(`/api/schedule/rules/${rule.id}`)),
        page.getByTestId("schedule-save").click(),
      ]);
      const saved = await (await request.get("/api/schedule")).json();
      expect(saved.rules[0].when).toMatchObject({ start: `${day}T20:00`, end: `${day}T23:00` });
    });
  });

  test.describe("in a browser in the EMS's zone", () => {
    test.use({ timezoneId: "Europe/Berlin" });

    test("no time zone difference is named when there is none", async ({ page }) => {
      await openSignedIn(page, "#/schedule");
      await expect(page.getByText("Schedules on")).toBeVisible();
      await expect(page.locator(".content")).toContainText("Europe/Berlin");
      await expect(page.locator(".content")).not.toContainText("this browser on");
    });
  });

  test("a value the installation does not take keeps Save off and says why", async ({ page }) => {
    await openSignedIn(page, "#/schedule");
    await page.getByRole("button", { name: "New rule" }).click();
    await page.getByLabel("Name").fill("Too much");
    await page.getByLabel("Action").selectOption("device_output_limit");
    await page.getByRole("spinbutton", { name: "Set to", exact: true }).fill("900");
    await page.getByRole("spinbutton", { name: "Then set to" }).fill("0");
    const preview = page.getByTestId("schedule-preview");
    await expect(preview).toContainText("Cannot be saved");
    await expect(preview).toContainText("max_power must be between 0 and 800");
    await expect(page.getByTestId("schedule-save")).toBeDisabled();
    await page.getByRole("spinbutton", { name: "Set to", exact: true }).fill("400");
    await expect(preview).toContainText("400 W");
    await expect(page.getByTestId("schedule-save")).toBeEnabled();
  });

  test("a grid target rule is a direction and watts, and keeps export as a negative value", async ({ page, request }) => {
    await openSignedIn(page, "#/schedule");
    await page.getByRole("button", { name: "New rule" }).click();
    await page.getByLabel("Name").fill("Evening margin");
    await page.getByLabel("Action").selectOption("grid_target_charge");
    await expect(page.getByRole("combobox", { name: "Set to: Direction", exact: true })).toHaveValue("export");
    await page.getByRole("spinbutton", { name: "Set to", exact: true }).fill("10");
    await page.getByRole("combobox", { name: "Then set to: Direction" }).selectOption("import");
    await page.getByRole("spinbutton", { name: "Then set to" }).fill("5");
    const preview = page.getByTestId("schedule-preview");
    await expect(page.getByTestId("grid-target-meaning").first()).toHaveText("While charging, the meter settles on 10 W of export: a margin so the battery does not charge from the grid.");
    await expect(page.getByText("as import or export: 10 W of export is a margin", { exact: false })).toBeVisible();
    await expect(preview).toContainText("10 W export");
    await expect(preview).toContainText("5 W import");
    await page.getByTestId("schedule-save").click();
    await expect.poll(async () => (await storedRule(request, "Evening margin"))?.action).toEqual(
      expect.objectContaining({ id: "grid_target_charge", value: -10, end_value: 5 }),
    );
  });

  test("a rule on a device no longer offered keeps it in the editor instead of moving to another", async ({ page, request }) => {
    const created = await request.post("/api/schedule/rules", {
      headers: { "X-CSRF-Token": CSRF },
      data: { rule: { name: "Old inverter", enabled: false, target: { scope: "device", device: "Gone" }, action: { id: "offgrid_socket", value: "standard" }, when: { start: "2027-01-01T06:00", repeat: { freq: "daily" } } } },
    });
    expect(created.status()).toBe(201);
    await openSignedIn(page, "#/schedule");
    await page.locator("[data-rule]").filter({ hasText: "Old inverter" }).getByRole("button", { name: "Edit" }).click();
    await page.getByLabel("Name").fill("Old inverter, renamed");
    const device = page.getByLabel("Applies to");
    await expect(device).toHaveValue("Gone");
    await expect(device.locator('option[value="Gone"]')).toHaveText("Gone (not available)");
  });
});

test.describe("Modern dashboard operator: maintenance @smoke", () => {
  test("the status names the built-in MQTT broker as the EMS reads it, read-only", async ({ page }) => {
    await page.route("**/api/maintenance/status", (route) => route.fulfill({ json: {
      config_path: "config/config.json", backup_dir: "data/backups", backup_types: ["config"],
      influxdb: { enabled: false }, restore_available_in_dashboard: true,
      builtin_mqtt_broker: { state: "connected", enabled: true, users: ["Balkon"], ems_connected: true, mapped_devices: 1, publishing_devices: 1 },
    } }));
    await openSignedIn(page, "#/maintenance");
    const line = page.getByTestId("maint-mqtt-broker");
    await expect(line).toHaveAttribute("data-state", "connected");
    await expect(line).toContainText("On, EMS connected · used by Balkon · 1 of 1 mapped devices published");
    await expect(line.locator("button, input, select")).toHaveCount(0);
  });

  test("the page names the config, the backup folder and the backup types, and lists every backup", async ({ page }) => {
    await openSignedIn(page, "#/maintenance");
    const status = page.getByRole("region", { name: "Maintenance status" });
    await expect(status).toContainText("config/config.json");
    await expect(status).toContainText("data/backups");
    await expect(status).toContainText("Config + state, Local SQLite databases, Analytics (InfluxDB)");
    await expect(status).toContainText("bundled");
    await expect(status).toContainText("available");
    const rows = page.locator("table.data tbody tr");
    await expect(rows).toHaveCount(3);
    await expect(rows.nth(0)).toContainText("ems-config-manual-2026-06-29-201500.tar.gz");
    await expect(rows.nth(0).locator("td").nth(2)).toHaveText(/\d{2}:\d{2}/);
    await expect(rows.nth(0)).toContainText("12 KiB");
    await expect(rows.nth(0)).toContainText("0.6.0");
    await expect(rows.nth(1)).toContainText("Local SQLite databases");
    await expect(rows.nth(1)).toContainText("375 KiB");
    await expect(rows.nth(2)).toContainText("encrypted");
    await expect(page.getByRole("region", { name: "Safety notes" }).locator("li")).toHaveCount(4);
  });

  test("with no backups the list says so and the restore has nothing to pick", async ({ page }) => {
    await page.route("**/api/maintenance/backups", (route) => route.fulfill({ json: { items: [] } }));
    await openSignedIn(page, "#/maintenance");
    await expect(page.getByText("No backups yet.")).toBeVisible();
    await expect(page.locator("table.data")).toHaveCount(0);
    const restoreCard = page.getByRole("region", { name: "Restore", exact: true });
    await expect(restoreCard.locator("select option")).toHaveText(["Select a backup…"]);
    await expect(restoreCard.getByRole("button", { name: "Preview restore" })).toBeDisabled();
  });

  test("each backup type is created by its own button, and the list is read again after each", async ({ page }) => {
    const created = [];
    await page.route("**/api/maintenance/backups/create", (route) => {
      const { type } = route.request().postDataJSON();
      created.push({ type, csrf: route.request().headers()["x-csrf-token"] });
      return route.fulfill({ json: { created: true, backup: { name: `ems-${type}-manual.tar.gz`, backup_type: type } } });
    });
    let listings = 0;
    page.on("request", (sent) => {
      if (sent.method() === "GET" && sent.url().endsWith("/api/maintenance/backups")) listings += 1;
    });
    await openSignedIn(page, "#/maintenance");
    await expect.poll(() => listings).toBe(1);
    const message = page.locator(".message[role=status]");
    for (const [label, type] of [["Config + state", "config"], ["Local SQLite databases", "databases"], ["Analytics (InfluxDB)", "influxdb"]]) {
      await page.getByRole("button", { name: `Back up ${label}` }).click();
      await expect(message).toHaveText(`Created ems-${type}-manual.tar.gz.`);
    }
    expect(created).toEqual(["config", "databases", "influxdb"].map((type) => ({ type, csrf: CSRF })));
    await expect.poll(() => listings).toBe(4);
  });

  test("a backup the EMS cannot start because another is running says so", async ({ page }) => {
    await page.route("**/api/maintenance/backups/create", (route) => route.fulfill({ status: 429, json: { error: "maintenance_busy" } }));
    await openSignedIn(page, "#/maintenance");
    await page.getByRole("button", { name: "Back up Config + state" }).click();
    await expect(page.locator(".message[role=status]")).toHaveText(/^Another backup, restore or config upgrade is still running/);
    await expect(page.getByRole("button", { name: "Back up Config + state" })).toBeEnabled();
  });

  test("a backup's details show its provenance and contents, and an encrypted one stays locked", async ({ page }) => {
    await openSignedIn(page, "#/maintenance");
    const rows = page.locator("table.data tbody tr");
    const [inspect] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/maintenance/backups/inspect")),
      rows.nth(0).getByRole("button", { name: "Details" }).click(),
    ]);
    expect(inspect.postDataJSON()).toEqual({ file: "ems-config-manual-2026-06-29-201500.tar.gz" });
    const detail = page.locator(".detail");
    await expect(detail).toContainText("Provenance of ems-config-manual-2026-06-29-201500.tar.gz");
    await expect(detail).toContainText("main @ b87add4324ea");
    await expect(detail).toContainText("Archive contents (3)");
    await expect(detail.locator(".files li")).toHaveCount(3);
    await expect(detail).toContainText("dashboard-auth.json");

    await rows.nth(1).getByRole("button", { name: "Details" }).click();
    await expect(detail).toContainText("Archive contents (2)");
    await expect(detail).toContainText("data/ems_dashboard.sqlite");
    await expect(detail).not.toContainText("config.json");

    await rows.nth(2).getByRole("button", { name: "Details" }).click();
    await expect(detail).toContainText("The details of an encrypted backup are locked.");
  });

  test("a restore is previewed, its plan dropped when the backup changes, and run only after its question", async ({ page }) => {
    await openSignedIn(page, "#/maintenance");
    const restoreCard = page.getByRole("region", { name: "Restore", exact: true });
    const pick = restoreCard.locator("select");
    const confirmButton = restoreCard.getByRole("button", { name: "Confirm restore" });
    const plan = page.getByTestId("restore-plan");
    await expect(restoreCard.getByRole("button", { name: "Preview restore" })).toBeDisabled();
    await expect(confirmButton).toBeDisabled();

    await pick.selectOption("ems-config-manual-2026-06-20-070000.tar.gz.enc");
    await restoreCard.locator('input[type="password"]').fill("backup secret");
    const [planned] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/maintenance/backups/restore-plan")),
      restoreCard.getByRole("button", { name: "Preview restore" }).click(),
    ]);
    expect(planned.postDataJSON()).toEqual({ file: "ems-config-manual-2026-06-20-070000.tar.gz.enc", password: "backup secret" });
    await expect(plan).toContainText("Preview for ems-config-manual-2026-06-20-070000.tar.gz.enc (Config + state)");
    await expect(plan).toContainText("would_replace_conflict");
    await expect(plan).toContainText("A restart is required after the restore.");
    await expect(page.locator(".message[role=status]")).toHaveText("Preview ready. Check the plan, then confirm.");
    await expect(confirmButton).toBeEnabled();

    await pick.selectOption("ems-config-manual-2026-06-29-201500.tar.gz");
    await expect(plan).toHaveCount(0);
    await expect(confirmButton).toBeDisabled();
    await pick.selectOption("ems-config-manual-2026-06-20-070000.tar.gz.enc");
    await restoreCard.getByRole("button", { name: "Preview restore" }).click();
    await expect(plan).toBeVisible();

    const dialog = page.locator("dialog[open]");
    await confirmButton.click();
    await expect(dialog).toContainText("Restore ems-config-manual-2026-06-20-070000.tar.gz.enc?");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(plan).toBeVisible();

    await confirmButton.click();
    const [restored] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/maintenance/backups/restore")),
      dialog.getByTestId("confirm").click(),
    ]);
    expect(restored.postDataJSON()).toEqual({
      file: "ems-config-manual-2026-06-20-070000.tar.gz.enc",
      password: "backup secret",
      confirm_preview: true,
      confirm_restore: true,
      confirm_replace: true,
    });
    expect(restored.headers()["x-csrf-token"]).toBe(CSRF);
    const message = page.locator(".message[role=status]");
    await expect(message).toContainText("Restore completed (preview only — nothing was written).");
    await expect(message).toContainText("Restart the EMS. You may need to sign in again.");
    await expect(plan).toHaveCount(0);
    await expect(restoreCard.locator('input[type="password"]')).toHaveValue("");
    await expect(confirmButton).toBeDisabled();
  });

  test("the config upgrade names every planned change, and Check config reads it again", async ({ page }) => {
    let checks = 0;
    await page.route("**/api/maintenance/config-upgrade", (route) => {
      checks += 1;
      return checks === 1 ? route.continue() : route.fulfill({ json: { changed: false, apply_available: false } });
    });
    await openSignedIn(page, "#/maintenance");
    const upgradeCard = page.getByRole("region", { name: "Config upgrade" });
    await expect(upgradeCard).toContainText("5 config value change(s) planned.");
    await expect(upgradeCard.locator("h3")).toHaveText(["Added keys", "Migrated values", "Old defaults moved to today's", "New explanatory comments", "Comment refresh"]);
    await expect(upgradeCard.locator("li", { hasText: "max_total_charge_power_w" })).toHaveText("ac_charge_control.max_total_charge_power_w: 1200 → null");
    await expect(upgradeCard.locator("li", { hasText: "config_upgrade.on_startup" })).toHaveText('config_upgrade.on_startup = "check"');
    await expect(upgradeCard.locator("li", { hasText: "config_schema_version" })).toHaveText("config_schema_version: 2 → 3");
    await expect(upgradeCard.locator("li", { hasText: "dashboard._comment" })).toHaveCount(1);
    await expect(upgradeCard).toContainText("21 explanatory comments can be refreshed from the template.");
    await expect(upgradeCard).toContainText("config.json will be rewritten in the template layout.");
    await expect(upgradeCard.getByRole("button", { name: "Apply with backup" })).toBeEnabled();

    await upgradeCard.getByRole("button", { name: "Check config" }).click();
    await expect(upgradeCard).toContainText("Config is up to date.");
    await expect(upgradeCard).not.toContainText("config_schema_version");
    await expect(upgradeCard.getByRole("button", { name: "Apply with backup" })).toBeDisabled();
    expect(checks).toBe(2);
  });

  test("the config upgrade is applied with a backup only after its question", async ({ page }) => {
    let applies = 0;
    page.on("request", (sent) => {
      if (sent.url().endsWith("/api/maintenance/config-upgrade/apply")) applies += 1;
    });
    await openSignedIn(page, "#/maintenance");
    const upgradeCard = page.getByRole("region", { name: "Config upgrade" });
    const dialog = page.locator("dialog[open]");
    await upgradeCard.getByRole("button", { name: "Apply with backup" }).click();
    await expect(dialog).toContainText("Apply the config changes shown? A backup is created first.");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    expect(applies).toBe(0);

    await upgradeCard.getByRole("button", { name: "Apply with backup" }).click();
    const [applied] = await Promise.all([
      page.waitForRequest((sent) => sent.url().endsWith("/api/maintenance/config-upgrade/apply")),
      dialog.getByTestId("confirm").click(),
    ]);
    expect(applied.postDataJSON()).toEqual({ refresh_comments: true, confirm_apply: true, plan_id: "preview-config-upgrade-plan" });
    expect(applied.headers()["x-csrf-token"]).toBe(CSRF);
    await expect(page.locator(".message[role=status]")).toContainText("Backup: ems-config-manual-2026-06-30-120000.tar.gz. Restart the EMS.");
  });

  test("an upgrade that only refreshes comments says so on its button", async ({ page }) => {
    await page.route("**/api/maintenance/config-upgrade", (route) =>
      route.fulfill({
        json: {
          changed: true, apply_available: true, plan_id: "comments-only", format_changed: false,
          add_count: 0, migration_count: 0, comment_add_count: 0, comment_refresh_count: 2,
          items: [{ kind: "comment_refresh", path: "system._comment" }],
        },
      }));
    await openSignedIn(page, "#/maintenance");
    const upgradeCard = page.getByRole("region", { name: "Config upgrade" });
    await expect(upgradeCard.getByRole("button", { name: "Refresh comments with backup" })).toBeEnabled();
    await expect(upgradeCard).toContainText("system._comment");
  });
});

const PROFILES = [["install", "Installation"], ["deep", "Deep"], ["hardware", "Hardware"], ["control", "Control"], ["control_quality", "Control quality"]];
const REPORT_STATUS = { ok: "OK", warning: "Warning", error: "Error" };
const isDiagnosis = (response) => new URL(response.url()).pathname === "/api/diagnose";
const profileButton = (page, profile) => page.locator(`button[data-profile="${profile}"]`);

test.describe("Modern dashboard operator: diagnose @smoke", () => {
  test("each profile asks the EMS for its own report and shows it under the profile's name", async ({ page }) => {
    await openSignedIn(page, "#/diagnose");
    for (const [profile, name] of PROFILES) {
      const [answer] = await Promise.all([page.waitForResponse(isDiagnosis), profileButton(page, profile).click()]);
      expect(new URL(answer.url()).searchParams.get("profile")).toBe(profile);
      const { diagnosis } = await answer.json();
      const report = page.getByRole("region", { name, exact: true });
      await expect(report.locator(".card-head .status")).toHaveText(REPORT_STATUS[diagnosis.status]);
      const { ok, warning, error, devices } = diagnosis.metrics;
      await expect(report.locator(".fact-value")).toHaveText([ok, warning, error, devices].map(String));
      await expect(report.locator("details.section > summary .ellipsis")).toHaveText(diagnosis.sections.map((section) => section.title));
      await expect(page.locator("details.section")).toHaveCount(diagnosis.sections.length);
    }
  });

  test("while one diagnosis runs every profile waits, and the running one says so", async ({ page }) => {
    let release;
    const held = new Promise((resolve) => (release = resolve));
    await page.route(/\/api\/diagnose\?/, async (route) => {
      await held;
      await route.continue();
    });
    await openSignedIn(page, "#/diagnose");
    await profileButton(page, "hardware").click();
    const buttons = page.locator("button[data-profile]");
    await expect(buttons).toHaveCount(PROFILES.length);
    for (const [profile] of PROFILES) await expect(profileButton(page, profile)).toBeDisabled();
    await expect(profileButton(page, "hardware")).toHaveAttribute("aria-busy", "true");
    await expect(profileButton(page, "hardware")).toContainText("Running…");
    await expect(profileButton(page, "install")).toHaveAttribute("aria-busy", "false");

    release();
    await expect(page.getByRole("region", { name: "Hardware", exact: true })).toBeVisible();
    for (const [profile] of PROFILES) await expect(profileButton(page, profile)).toBeEnabled();
    await expect(profileButton(page, "hardware")).toContainText("Run");
    await expect(profileButton(page, "hardware")).toHaveAttribute("aria-busy", "false");
  });

  test("a report with findings shows its root causes with the next check, the errors and warnings, and opens only the sections that are not OK", async ({ page, baseURL }) => {
    await page.context().addCookies([{ name: "ems-preview-scenario", value: "offline-device", url: baseURL }]);
    await openSignedIn(page, "#/diagnose");
    await profileButton(page, "hardware").click();
    const report = page.getByRole("region", { name: "Hardware", exact: true });
    await expect(report.locator(".card-head .status")).toHaveText("Error");
    await expect(report.locator(".fact-value")).toHaveText(["18", "2", "1", "2"]);

    const causes = report.locator(".cause");
    await expect(causes).toHaveCount(2);
    await expect(causes.nth(0).locator(".status")).toHaveText("Error");
    await expect(causes.nth(0).locator(".cause-title")).toHaveText("Device offline");
    await expect(causes.nth(0)).toContainText("WR2 did not respond to the read-only telemetry probe.");
    await expect(causes.nth(0).locator(".hint")).toHaveText("Verify WR2 power, network, and local HTTP API access.");
    await expect(causes.nth(1).locator(".status")).toHaveText("Warning");
    await expect(causes.nth(1).locator(".cause-title")).toHaveText("Dashboard data gap");

    await expect(report.locator("ul.lines.error li")).toHaveText(["Zendure device WR2 is offline."]);
    await expect(report.locator("ul.lines.warning li")).toHaveText([
      "Dashboard database has no recent energy rows.",
      "WR2 read-only probe returned a transient timeout.",
    ]);

    const sections = report.locator("details.section");
    await expect(sections.locator("> summary .ellipsis")).toHaveText(["Environment", "Config", "Hardware", "Dashboard"]);
    await expect(sections.nth(0)).not.toHaveAttribute("open");
    await expect(sections.nth(0)).toContainText("No findings.");
    await expect(sections.nth(1)).not.toHaveAttribute("open");
    await expect(sections.nth(2)).toHaveAttribute("open");
    await expect(sections.nth(2).locator("li")).toHaveText([
      "Error · Zendure device WR2 is offline (no telemetry).",
      "Warning · Zendure device WR2 read-only probe failed: TimeoutError",
    ]);
    await expect(sections.nth(3)).toHaveAttribute("open");
  });

  test("a diagnosis the EMS refuses because another runs says so and shows no report", async ({ page }) => {
    await page.route(/\/api\/diagnose\?/, (route) => route.fulfill({ status: 429, json: { error: "diagnose_busy" } }));
    await openSignedIn(page, "#/diagnose");
    await profileButton(page, "deep").click();
    const run = page.getByRole("region", { name: "Run a diagnosis" });
    await expect(run.getByRole("status")).toHaveText("A diagnosis is already running. Try again in a moment.");
    await expect(page.locator("details.section")).toHaveCount(0);
    await expect(profileButton(page, "deep")).toBeEnabled();
  });

  test("Copy JSON puts the report shown on the clipboard, and a refused clipboard says so", async ({ page }) => {
    await page.addInitScript(() => {
      window.copied = [];
      window.clipboardRefuses = false;
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: (text) => {
            if (window.clipboardRefuses) return Promise.reject(new Error("denied"));
            window.copied.push(text);
            return Promise.resolve();
          },
        },
      });
    });
    await openSignedIn(page, "#/diagnose");
    const run = page.getByRole("region", { name: "Run a diagnosis" });
    await expect(run.getByRole("button", { name: "Copy JSON" })).toHaveCount(0);
    const [answer] = await Promise.all([page.waitForResponse(isDiagnosis), profileButton(page, "control").click()]);
    const shown = await answer.json();

    await run.getByRole("button", { name: "Copy JSON" }).click();
    await expect(run.getByRole("status")).toHaveText("Copied the report JSON.");
    const copied = await page.evaluate(() => window.copied);
    expect(copied).toHaveLength(1);
    expect(JSON.parse(copied[0])).toEqual(shown);

    await page.evaluate(() => (window.clipboardRefuses = true));
    await run.getByRole("button", { name: "Copy JSON" }).click();
    await expect(run.getByRole("status")).toHaveText("Could not copy to the clipboard.");
  });

  test("the support bundle is saved as ems-support-bundle.zip, and a refused one says why", async ({ page }) => {
    const archive = Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
    let refuse = false;
    await page.route("**/api/diagnose/support-bundle", (route) =>
      refuse
        ? route.fulfill({ status: 429, json: { error: "diagnose_busy" } })
        : route.fulfill({ status: 200, contentType: "application/zip", body: archive }));
    await openSignedIn(page, "#/diagnose");
    const run = page.getByRole("region", { name: "Run a diagnosis" });
    const [download] = await Promise.all([page.waitForEvent("download"), run.getByRole("button", { name: "Support bundle" }).click()]);
    expect(download.suggestedFilename()).toBe("ems-support-bundle.zip");
    expect(await readFile(await download.path())).toEqual(archive);
    await expect(run.getByRole("status")).toHaveCount(0);

    refuse = true;
    await run.getByRole("button", { name: "Support bundle" }).click();
    await expect(run.getByRole("status")).toHaveText("Support bundle failed (429).");
  });
});

const LOG_LEVELS = { DEBUG: 10, INFO: 20, WARNING: 30, ERROR: 40, CRITICAL: 50 };
const isLogRead = (url) => new URL(url).pathname === "/api/logs";

test.describe("Modern dashboard operator: logs @smoke", () => {
  test("the level filter reads the log again from its start for that level and shows only what comes back", async ({ page }) => {
    await page.route(/\/api\/logs\?/, async (route) => {
      const floor = LOG_LEVELS[new URL(route.request().url()).searchParams.get("level")] ?? 0;
      const answer = await (await route.fetch()).json();
      await route.fulfill({ json: { ...answer, lines: answer.lines.filter((line) => LOG_LEVELS[line.level] >= floor) } });
    });
    await openSignedIn(page, "#/logs");
    const output = page.getByTestId("logs-output");
    const levels = output.locator(".level");
    const filter = page.getByRole("group", { name: "Level" });
    await expect(levels).toHaveText(["INFO", "INFO", "INFO", "DEBUG", "DEBUG", "WARNING", "INFO", "INFO", "INFO", "INFO"]);
    await expect(filter.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");

    for (const [level, shown] of [["WARNING", ["WARNING"]], ["INFO", ["INFO", "INFO", "INFO", "WARNING", "INFO", "INFO", "INFO", "INFO"]]]) {
      const [asked] = await Promise.all([
        page.waitForRequest((sent) => isLogRead(sent.url()) && new URL(sent.url()).searchParams.get("level") === level),
        filter.getByRole("button", { name: level }).click(),
      ]);
      expect(new URL(asked.url()).searchParams.get("after")).toBe("0");
      await expect(levels).toHaveText(shown);
      await expect(filter.getByRole("button", { name: level })).toHaveAttribute("aria-pressed", "true");
    }

    const [errorsOnly] = await Promise.all([
      page.waitForResponse((answer) => isLogRead(answer.url()) && new URL(answer.url()).searchParams.get("level") === "ERROR"),
      filter.getByRole("button", { name: "ERROR" }).click(),
    ]);
    expect(new URL(errorsOnly.url()).searchParams.get("after")).toBe("0");
    expect((await errorsOnly.json()).lines).toEqual([]);
    await expect(output).toHaveText("No log lines yet.");
    const [all] = await Promise.all([
      page.waitForRequest((sent) => isLogRead(sent.url()) && new URL(sent.url()).searchParams.get("after") === "0"),
      filter.getByRole("button", { name: "All" }).click(),
    ]);
    expect(new URL(all.url()).searchParams.has("level")).toBe(false);
    await expect(levels).toHaveCount(10);
  });

  test("Follow keeps the newest line in view, and without it the view stays where the operator left it", async ({ page }) => {
    let pending = 80;
    await page.route(/\/api\/logs\?/, (route) => {
      const after = Number(new URL(route.request().url()).searchParams.get("after"));
      const lines = Array.from({ length: pending }, (_, index) => ({
        seq: after + index + 1,
        ts: 1_790_000_000 + after + index,
        level: "INFO",
        logger: "ems",
        message: `line ${after + index + 1}`,
      }));
      pending = 0;
      return route.fulfill({ json: { lines, cursor: after + lines.length, dropped: false, service_level: "INFO" } });
    });
    await openSignedIn(page, "#/logs");
    const output = page.getByTestId("logs-output");
    const atBottom = () => output.evaluate((node) => node.scrollHeight - node.scrollTop - node.clientHeight < 2);
    await expect(output).toContainText("line 80");
    expect(await output.evaluate((node) => node.scrollHeight > 2 * node.clientHeight)).toBe(true);
    await expect.poll(atBottom).toBe(true);

    await page.getByLabel("Follow").uncheck();
    await output.evaluate((node) => (node.scrollTop = 0));
    pending = 20;
    await expect(output).toContainText("line 100");
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    expect(await output.evaluate((node) => node.scrollTop)).toBe(0);

    await page.getByLabel("Follow").check();
    await expect.poll(atBottom).toBe(true);
    await output.evaluate((node) => (node.scrollTop = 0));
    pending = 20;
    await expect(output).toContainText("line 120");
    await expect.poll(atBottom).toBe(true);
  });

  test("the service level shows the EMS's own, is changed with the CSRF token, and a refused change shows the EMS's level again", async ({ page }) => {
    let serviceLevel = "INFO";
    let refuse = false;
    const sent = [];
    await page.route(/\/api\/logs\?/, async (route) => {
      const answer = await (await route.fetch()).json();
      await route.fulfill({ json: { ...answer, service_level: serviceLevel } });
    });
    await page.route("**/api/logs/level", (route) => {
      const request = route.request();
      sent.push({ body: request.postDataJSON(), csrf: request.headers()["x-csrf-token"] });
      if (refuse) return route.fulfill({ status: 403, json: { error: "csrf_failed" } });
      serviceLevel = request.postDataJSON().level;
      return route.fulfill({ json: { service_level: serviceLevel } });
    });
    await openSignedIn(page, "#/logs");
    const select = page.getByLabel("Service level");
    const note = page.locator(".note[role=status]");
    await expect(select).toHaveValue("INFO");

    await select.selectOption("WARNING");
    await expect(note).toHaveText("Service log level set to WARNING.");
    expect(sent).toEqual([{ body: { level: "WARNING" }, csrf: CSRF }]);
    await expect(select).toHaveValue("WARNING");

    refuse = true;
    await select.selectOption("ERROR");
    await expect(note).toHaveText("Your session has ended. Reload the page and sign in again.");
    expect(sent.at(-1)).toEqual({ body: { level: "ERROR" }, csrf: CSRF });
    await expect(select).toHaveValue("WARNING");
    expect(serviceLevel).toBe("WARNING");
  });
});

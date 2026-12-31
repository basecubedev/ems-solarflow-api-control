// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// What the Modern dashboard shows and how a reader moves through it, checked in
// the browser against the preview server: the device cards' firmware and
// settings blocks, how the Control page explains a cycle, the history and
// analytics charts' periods, devices, overlays and zoom, and the density and
// animation the page follows. Where the preview's own data could not tell a
// right answer from a wrong one, a test shapes the live snapshot or the series
// itself.
//
// Never `waitUntil: "networkidle"`: /api/events stays open.
import { expect, test } from "@playwright/test";
import { DOCS_SHOT_TIME, pinTheDay } from "./pin-the-day";

async function openModern(page, hash) {
  await page.goto(`/${hash}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("ems-state")).toBeVisible();
}

/**
 * The live snapshot as the preview sends it, changed by ``shape``; the event
 * stream stays shut, so every snapshot the page reads is this one.
 */
async function shapeLive(page, shape) {
  await page.route("**/api/events", (route) => route.abort());
  await page.route("**/api/live", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    shape(body);
    await route.fulfill({ response, json: body });
  });
}

/** WR1 offline with its last state of charge still in the snapshot, and WR2 reporting its battery power but not its charge. */
function withoutBatteryFigures(body) {
  body.devices.WR1.online = false;
  body.devices.WR2.soc_reported = false;
}

/** Every period, month and year of the preview with energy charged from AC, so the AC charging row is listed too. */
function withAcCharging(body) {
  const periods = Object.values(body.energy_stats || {}).flatMap((entry) => (Array.isArray(entry) ? entry : [entry]));
  const isPeriod = (entry) => entry && typeof entry === "object" && ("inverter_output_kwh" in entry || "inverter_output_wh" in entry);
  for (const period of periods.filter(isPeriod)) period.ac_charge_kwh = 2.4;
}

const deviceCard = (page, name) => page.locator(`[data-testid="device-card"][data-device="${name}"]`);
/** A card's **More values**, opened as a reader opens it. */
async function moreValues(card) {
  const fold = card.getByTestId("device-more");
  await fold.locator("summary").click();
  await expect(fold).toHaveAttribute("open", "");
  return fold;
}
const block = (card, title) => card.locator("details.more").filter({ has: card.page().getByText(title, { exact: true }) });
const seriesRead = (path, check = () => true) => (sent) => new URL(sent.url()).pathname === path && check(new URL(sent.url()).searchParams);

test.describe("Modern dashboard views: device cards @smoke", () => {
  test("the firmware status block names each firmware value, an unknown one by its number", async ({ page }) => {
    await shapeLive(page, (body) => {
      Object.assign(body.devices.WR1, { ac_mode: 1, ac_status: 2, soc_limit: 1, pack_state: 2, dc_status: 2, grid_state: 0, soc_status: 1 });
      Object.assign(body.devices.WR2, { ac_mode: 2, ac_status: 0, soc_limit: 7, pack_state: 0, dc_status: 0, grid_state: 1, soc_status: null });
    });
    await openModern(page, "#/devices");
    const first = block(deviceCard(page, "WR1"), "Firmware status");
    await first.locator("summary").click();
    await expect(first.locator(".fact-label")).toHaveText(["AC path", "SoC guard", "Battery state", "DC path", "Grid", "SoC calibration"]);
    await expect(first.locator(".fact-value")).toHaveText(["AC charge active", "Max SoC reached", "Discharging", "DC battery output path", "Grid disconnected", "Calibration running"]);
    const second = block(deviceCard(page, "WR2"), "Firmware status");
    await second.locator("summary").click();
    await expect(second.locator(".fact-label")).toHaveText(["AC path", "SoC guard", "Battery state", "DC path", "Grid"]);
    await expect(second.locator(".fact-value")).toHaveText(["AC output standby", "Unknown (value 7)", "Standby", "DC standby", "Grid connected"]);
  });

  test("the device settings block shows what the device reports, and what the EMS wants instead after an arrow", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.devices.WR1.settings = {
        light: { label: "Light", reported: "On", desired: "Off", reported_value: "on", desired_value: "off" },
        fan: { label: "Fan", reported: "Auto", desired: null, reported_value: "auto", desired_value: null },
        buzzer: { label: "Buzzer", reported: "Off", desired: "On", reported_value: "off", desired_value: "on" },
      };
      body.devices.WR2.settings = {};
    });
    await openModern(page, "#/devices");
    const settings = block(deviceCard(page, "WR1"), "Device settings");
    await settings.locator("summary").click();
    await expect(settings.locator(".fact-label")).toHaveText(["Light", "Fan", "Buzzer"]);
    await expect(settings.locator(".fact-value")).toHaveText(["On → Off", "Auto", "Off → On"]);
    await expect(block(deviceCard(page, "WR2"), "Device settings")).toHaveCount(0);
  });

  test("the grid meter names this year's import and export beside today's, and leaves them out before the year has any", async ({ page }) => {
    await pinTheDay(page, DOCS_SHOT_TIME);
    let withYear = true;
    await shapeLive(page, (body) => {
      const year = body.energy_stats.yearly.find((entry) => entry.year === 2026);
      year.channels.grid_import = { ...year.channels.grid_import, kwh: 1840, wh: 1840000 };
      year.channels.grid_export = { ...year.channels.grid_export, kwh: 210, wh: 210000 };
      if (!withYear) body.energy_stats.yearly = body.energy_stats.yearly.filter((entry) => entry.year !== 2026);
    });
    await openModern(page, "#/devices");
    const meter = page.getByTestId("grid-meter");
    await expect(meter.locator(".fact-label")).toHaveText(["Grid", "Home use", "Grid import today", "Grid export today", "Grid import 2026", "Grid export 2026"]);
    await expect(meter.locator(".fact").filter({ hasText: "Grid import 2026" }).locator(".fact-value")).toHaveText(/^1,840\skWh$/);
    await expect(meter.locator(".fact").filter({ hasText: "Grid export 2026" }).locator(".fact-value")).toHaveText(/^210\.0\skWh$/);
    withYear = false;
    await page.goto("about:blank");
    await openModern(page, "#/devices");
    await expect(meter.locator(".fact-label")).toHaveText(["Grid", "Home use", "Grid import today", "Grid export today"]);
  });

  test("a card keeps its key figures in view and the rest under More values, which says how many it holds", async ({ page }) => {
    await openModern(page, "#/devices");
    const card = deviceCard(page, "WR2");
    await expect(card.locator(".facts.main .fact-label")).toHaveText(["Solar", "Output", "Battery", "Target"]);
    const fold = card.getByTestId("device-more");
    await expect(fold.locator("summary")).toHaveText("More values · 3");
    await expect(fold.locator(".fact").first()).toBeHidden();
    await moreValues(card);
    await expect(fold.locator(".fact-label")).toHaveText(["Limit", "Packs", "Inverter temperature"]);
  });

  test("a full-charge assist folds under its state, and stands open while it charges", async ({ page }) => {
    let status = "active";
    await shapeLive(page, (body) => {
      body.devices.WR1.battery_full_charge_assist = { enabled: true, has_battery: true, status, days_until_due: 0, next_due_at: "2026-10-30T08:00:00Z" };
    });
    await openModern(page, "#/devices");
    const fold = deviceCard(page, "WR1").getByTestId("device-assist");
    await expect(fold.getByTestId("assist-state")).toHaveText(" · Assist active");
    await expect(fold).toHaveAttribute("open", "");
    await expect(fold.getByTestId("assist-facts")).toBeVisible();
    status = "window";
    await expect(fold.getByTestId("assist-state")).toHaveText(" · Assist window active", { timeout: 10_000 });
    await expect(fold).not.toHaveAttribute("open", "");
    await expect(fold.getByTestId("assist-facts")).toBeHidden();
  });

  test("with the dashboard remembering, a browser finds the sections it opened open on its next visit; without, every visit starts folded", async ({ page }) => {
    let remember: boolean | null = true;
    await page.route("**/api/ui-config", async (route) => {
      if (remember === null) return route.abort();
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), remember_open_sections: remember } });
    });
    await shapeLive(page, (body) => {
      body.devices.WR1.battery_full_charge_assist = { enabled: true, has_battery: true, status: "active", days_until_due: 0, next_due_at: "2026-10-30T08:00:00Z" };
    });
    const firmware = (name) => block(deviceCard(page, name), "Firmware status");
    const more = (name) => deviceCard(page, name).getByTestId("device-more");
    const kept = () => page.evaluate(() => JSON.parse(localStorage.getItem("ems-modern.openSections") ?? "null"));
    const nextVisit = async () => {
      await page.goto("about:blank");
      await openModern(page, "#/devices");
      await expect(firmware("WR2")).toBeVisible();
    };
    await openModern(page, "#/devices");
    await expect(deviceCard(page, "WR1").getByTestId("device-assist")).toHaveAttribute("open", "");
    await moreValues(deviceCard(page, "WR1"));
    await firmware("WR2").locator("summary").click();
    await expect(firmware("WR2")).toHaveAttribute("open", "");
    await expect.poll(kept).toEqual({ WR1: { values: true }, WR2: { firmware: true } });

    await nextVisit();
    await expect(more("WR1")).toHaveAttribute("open", "");
    await expect(firmware("WR2")).toHaveAttribute("open", "");
    await expect(firmware("WR1")).not.toHaveAttribute("open", "");
    await expect(more("WR2")).not.toHaveAttribute("open", "");
    await more("WR1").locator("summary").click();
    await expect(more("WR1")).not.toHaveAttribute("open", "");
    await expect.poll(kept).toEqual({ WR1: { values: false }, WR2: { firmware: true } });

    await nextVisit();
    await expect(firmware("WR2")).toHaveAttribute("open", "");
    await expect(more("WR1")).not.toHaveAttribute("open", "");

    remember = null;
    await nextVisit();
    await expect(firmware("WR2")).not.toHaveAttribute("open", "");
    expect(await kept()).toEqual({ WR1: { values: false }, WR2: { firmware: true } });

    remember = false;
    await nextVisit();
    await expect.poll(kept).toBeNull();
    await expect(firmware("WR2")).not.toHaveAttribute("open", "");
    await moreValues(deviceCard(page, "WR1"));

    remember = true;
    await nextVisit();
    await expect(more("WR1")).not.toHaveAttribute("open", "");
    await expect(firmware("WR2")).not.toHaveAttribute("open", "");
    expect(await kept()).toBeNull();
  });

  test("a browser that blocks site data still shows the devices and opens their sections, remembering or not", async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(window, "localStorage", { configurable: true, get() { throw new DOMException("The operation is insecure.", "SecurityError"); } });
    });
    let remember = false;
    await page.route("**/api/ui-config", async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), remember_open_sections: remember } });
    });
    for (const value of [false, true]) {
      remember = value;
      await page.goto("about:blank");
      await openModern(page, "#/devices");
      await expect(page.getByTestId("device-card")).toHaveCount(2);
      await moreValues(deviceCard(page, "WR1"));
    }
  });
});

/** One control cycle whose figures all differ, so each place on the page can be told apart. */
function distinctCycle(body) {
  Object.assign(body.control_explain, {
    filtered_load_w: 777,
    requested_total_w: 790,
    effective_target_total_w: 780,
    allocated_target_total_w: 760,
    commanded_total_w: 770,
    max_total_power_w: 900,
    deadband_w: 15,
    min_output_limit_w: 50,
    undistributed_target_w: 10,
    limits: [
      { name: "max_total_power", active: true, value: 900, reason: "requested total was clamped to the configured maximum" },
      { name: "night_min_soc_idle", active: false },
    ],
    notes: ["a note the EMS adds in its own words"],
  });
}

test.describe("Modern dashboard views: energy flow @smoke", () => {
  test("a battery in the per-device flow that is offline or reports no charge shows no figure", async ({ page }) => {
    await shapeLive(page, withoutBatteryFigures);
    await openModern(page, "#/devices");
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator('[data-node="bat0"] .soc-value')).toHaveText("—");
    await expect(flow.locator('[data-node="bat0"] .bar')).toHaveClass(/unknown/);
    await expect(flow.locator('[data-node="bat1"] .soc-value')).toHaveText("not reported");
    await expect(flow.locator('[data-node="bat1"] .bar')).toHaveCount(0);
    await expect(flow).toHaveAttribute("aria-label", /; WR1 state of charge Offline; WR2 state of charge not reported$/);
  });

  test("the grid in the flow names today's export under today's import, in the flow for the system and per device", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.energy_stats.today.channels.grid_import = { ...body.energy_stats.today.channels.grid_import, kwh: 2.6, wh: 2600 };
      body.energy_stats.today.channels.grid_export = { ...body.energy_stats.today.channels.grid_export, kwh: 0.1, wh: 100 };
    });
    for (const hash of ["#/overview", "#/devices"]) {
      await openModern(page, hash);
      const grid = page.getByTestId("energy-flow").locator('[data-node="grid"]');
      await expect(grid.getByTestId("grid-imported-today")).toHaveText(/^Grid import today\s*2\.6\skWh$/);
      await expect(grid.getByTestId("grid-exported-today")).toHaveText(/^Grid export today\s*100\sWh$/);
    }
  });
});

const BATTERY_ONLY = { pv: false, battery: true };
const PV_ONLY = { pv: true, battery: false };

/** Each device given the parts ``partsOf`` names for it, with figures that fit: no PV reads 0 W, no battery reads no packs, and a battery without PV discharges 150 W. */
function withHardware(partsOf) {
  return (body) => {
    for (const [name, device] of Object.entries(body.devices)) {
      device.hardware = partsOf(name);
      if (!device.hardware.pv) Object.assign(device, { pv_input_w: 0, pv_inputs_w: [0, 0, 0, 0] });
      if (!device.hardware.battery) Object.assign(device, { battery_power_w: 0, pack_input_w: 0, pack_output_w: 0, pack_num: 0, soc_reported: false });
      else if (!device.hardware.pv) Object.assign(device, { battery_power_w: -150, pack_input_w: 150, pack_output_w: 0 });
    }
    const devices = Object.values(body.devices);
    body.pv_total_w = devices.reduce((sum, device) => sum + device.pv_input_w, 0);
    body.battery_power_w = devices.reduce((sum, device) => sum + device.battery_power_w, 0);
  };
}

const middle = (box) => box.y + box.height / 2;
const STRAIGHT = /^M[\d.]+,[\d.]+ L[\d.]+,[\d.]+$/;

test.describe("Modern dashboard views: AC switches on the Overview @smoke", () => {
  test("the Overview shows at once whether AC charging and AC discharging are on, for which devices, and leads to the Control page", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.ac_switches = { devices: ["WR1", "WR2"], charge: { enabled: true, devices: ["WR1"] }, discharge: { devices: ["WR1", "WR2"] } };
    });
    await openModern(page, "#/overview");
    const switches = page.getByRole("region", { name: "Active rules" }).getByTestId("ac-switches");

    await expect(switches.locator('[data-switch="charge"]')).toBeVisible();
    await expect(switches.locator('[data-switch="charge"]')).toContainText("AC charging");
    await expect(switches.locator('[data-switch="charge"]').getByTestId("switch-state")).toHaveText("On · WR1");
    await expect(switches.locator('[data-switch="discharge"]')).toContainText("AC discharging");
    await expect(switches.locator('[data-switch="discharge"]').getByTestId("switch-state")).toHaveText("On");

    await switches.locator('[data-switch="charge"]').click();
    await expect(page).toHaveURL(/#\/control$/);
  });

  test("an AC switch reads like the rules below it: its name on one line, its state and devices underneath", async ({ page }) => {
    const devices = ["SolarFlow 800 Pro 2", "Hyper 2000", "SolarFlow 2400 AC"];
    await shapeLive(page, (body) => {
      body.ac_switches = { devices, charge: { enabled: true, devices: devices.slice(0, 2) }, discharge: { devices } };
    });
    await openModern(page, "#/overview");
    const card = page.getByRole("region", { name: "Active rules" });
    const rule = card.getByTestId("active-rules").locator(".rule").filter({ has: page.locator(".rule-reason") }).first();
    const ruleRow = await rule.boundingBox();
    const ruleName = await rule.locator(".rule-name").boundingBox();
    const looks = (locator) => locator.evaluate((element) => {
      const style = getComputedStyle(element);
      return { fontSize: style.fontSize, fontWeight: style.fontWeight, color: style.color };
    });
    const ruleReason = await looks(rule.locator(".rule-reason"));

    for (const key of ["charge", "discharge"]) {
      const item = card.getByTestId("ac-switches").locator(`[data-switch="${key}"]`);
      const row = await item.boundingBox();
      const name = await item.locator(".rule-name").boundingBox();
      const state = await item.getByTestId("switch-state").boundingBox();
      expect(row.width).toBe(ruleRow.width);
      expect(name.height).toBe(ruleName.height);
      expect(name.x).toBe(ruleName.x);
      expect(state.x).toBe(name.x);
      expect(state.y).toBeGreaterThanOrEqual(name.y + name.height);
      expect(await looks(item.getByTestId("switch-state"))).toEqual(ruleReason);
    }
    await expect(card.locator('[data-switch="charge"]').getByTestId("switch-state")).toHaveText("On · SolarFlow 800 Pro 2, Hyper 2000");
  });

  test("AC charging switched off reads Off, whatever the devices' own switches say", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.ac_switches = { devices: ["WR1", "WR2"], charge: { enabled: false, devices: ["WR1", "WR2"] }, discharge: { devices: [] } };
    });
    await openModern(page, "#/overview");
    const switches = page.getByTestId("ac-switches");

    await expect(switches.locator('[data-switch="charge"]').getByTestId("switch-state")).toHaveText("Off");
    await expect(switches.locator('[data-switch="discharge"]').getByTestId("switch-state")).toHaveText("Off");
    await expect(switches.locator('[data-switch="charge"]')).toHaveAttribute("data-state", "off");
  });
});

test.describe("Modern dashboard views: links behind the energy flow @smoke", () => {
  /** /api/ui-config as the EMS sends it, with the operator's ``dashboard.flow_links``. */
  async function withFlowLinks(page, flowLinks) {
    await page.route("**/api/ui-config", (route) => route.fulfill({ json: { animation_mode: "normal", console_operator: true, flow_links: flowLinks } }));
  }

  test("a node with a link opens it beside the dashboard; one without, or with no web address, stays plain", async ({ page }) => {
    await withFlowLinks(page, { solar: "http://192.168.1.50/", battery: "", grid: "javascript:alert(1)", home: "https://home.example/" });
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");

    const solar = flow.locator("[data-node=pv]");
    await expect(solar).toHaveAttribute("href", "http://192.168.1.50/");
    await expect(solar).toHaveAttribute("target", "_blank");
    await expect(solar).toHaveAttribute("rel", "noopener noreferrer");
    await expect(solar).toHaveAttribute("title", "Opens http://192.168.1.50/");
    await expect(flow.locator("[data-node=home]")).toHaveAttribute("href", "https://home.example/");
    for (const node of ["grid", "bat", "hub"]) {
      await expect(flow.locator(`[data-node=${node}]`)).not.toHaveAttribute("href");
      expect(await flow.locator(`[data-node=${node}]`).evaluate((element) => element.tagName)).toBe("DIV");
    }
  });

  test("per device, home use and grid keep their links and no device's solar or battery takes the installation's", async ({ page }) => {
    await withFlowLinks(page, { solar: "http://192.168.1.50/", battery: "http://192.168.1.60/", grid: "http://192.168.1.40/", home: "https://home.example/" });
    await openModern(page, "#/overview");
    await page.getByRole("button", { name: "Per device" }).click();
    const flow = page.getByTestId("energy-flow");

    await expect(flow.locator("[data-node=grid]")).toHaveAttribute("href", "http://192.168.1.40/");
    await expect(flow.locator("[data-node=home]")).toHaveAttribute("href", "https://home.example/");
    await expect(flow.locator("[data-node=pv0]")).toBeVisible();
    await expect(flow.locator("a[data-node^=pv], a[data-node^=bat]")).toHaveCount(0);
  });
});

test.describe("Modern dashboard views: each device's own web page @smoke", () => {
  /** /api/ui-config as the EMS sends it to a visitor who is not signed in, with the devices' and the grid meter's pages. */
  async function withDeviceLinks(page, deviceLinks) {
    await page.route("**/api/ui-config", (route) => route.fulfill({ json: { animation_mode: "normal", console_operator: false, flow_links: {}, device_links: deviceLinks } }));
  }

  const LINKS = {
    devices: { WR1: { inverter: "http://192.168.1.100/", battery: "https://bms.local/" }, WR2: { inverter: "javascript:alert(1)", battery: "http://admin:pw@192.168.1.5/" } },
    grid: "http://192.168.1.3/",
  };

  test("a card opens its inverter's page from its head, its battery's own page from the battery, and the grid meter its own", async ({ page }) => {
    await withDeviceLinks(page, LINKS);
    await openModern(page, "#/devices");
    const wr1 = page.locator('[data-testid="device-card"][data-device="WR1"]');

    const head = wr1.getByRole("link", { name: "Open the web page of WR1" });
    await expect(head).toHaveAttribute("href", "http://192.168.1.100/");
    await expect(head).toHaveAttribute("target", "_blank");
    await expect(head).toHaveAttribute("rel", "noopener noreferrer");
    await expect(head).toHaveAttribute("title", "Opens http://192.168.1.100/");
    const battery = wr1.getByRole("link", { name: "Open the battery web page of WR1" });
    await expect(battery).toHaveAttribute("href", "https://bms.local/");
    await expect(battery).toHaveAttribute("rel", "noopener noreferrer");
    const wr2 = page.locator('[data-testid="device-card"][data-device="WR2"]');
    await expect(wr2.getByTestId("device-link")).toHaveCount(0);
    await expect(wr2.getByTestId("device-battery-link")).toHaveCount(0);
    await expect(page.getByTestId("grid-meter").getByRole("link", { name: "Open the grid meter's web page" })).toHaveAttribute("href", "http://192.168.1.3/");
  });

  test("one page for inverter and battery is opened from the head alone, and no page means no link", async ({ page }) => {
    await withDeviceLinks(page, { devices: { WR1: { inverter: "http://192.168.1.100/", battery: "http://192.168.1.100/" } }, grid: "" });
    await openModern(page, "#/devices");
    const wr1 = page.locator('[data-testid="device-card"][data-device="WR1"]');

    await expect(wr1.getByTestId("device-link")).toHaveAttribute("href", "http://192.168.1.100/");
    await expect(wr1.getByTestId("device-battery-link")).toHaveCount(0);
    await expect(page.getByTestId("grid-meter-link")).toHaveCount(0);
  });

  test("on the Overview each device's solar and battery open its pages per device, and grid the grid meter's in both views", async ({ page }) => {
    await withDeviceLinks(page, LINKS);
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");

    await expect(flow.locator("[data-node=grid]")).toHaveAttribute("href", "http://192.168.1.3/");
    for (const node of ["pv", "bat"]) await expect(flow.locator(`[data-node=${node}]`)).not.toHaveAttribute("href");
    await page.getByRole("button", { name: "Per device" }).click();
    await expect(flow.locator("[data-node=pv0]")).toContainText("WR1");
    await expect(flow.locator("[data-node=pv0]")).toHaveAttribute("href", "http://192.168.1.100/");
    await expect(flow.locator("[data-node=pv0]")).toHaveAttribute("rel", "noopener noreferrer");
    await expect(flow.locator("[data-node=bat0]")).toHaveAttribute("href", "https://bms.local/");
    await expect(flow.locator("a[data-node=pv1], a[data-node=bat1]")).toHaveCount(0);
    await expect(flow.locator("[data-node=grid]")).toHaveAttribute("href", "http://192.168.1.3/");
  });

  test("in the System view a node without a link of its own opens the page of the one device behind it", async ({ page }) => {
    await shapeLive(page, withHardware((name) => (name === "WR1" ? { pv: true, battery: true } : BATTERY_ONLY)));
    await withDeviceLinks(page, LINKS);
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");

    await expect(flow.locator("[data-node=pv]")).toHaveAttribute("href", "http://192.168.1.100/");
    await expect(flow.locator("[data-node=bat]")).not.toHaveAttribute("href");
  });

  test("on a phone the link sits in the card's head beside the name and the status", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await withDeviceLinks(page, LINKS);
    await openModern(page, "#/devices");
    const wr1 = page.locator('[data-testid="device-card"][data-device="WR1"]');
    await expect(wr1.getByTestId("device-link")).toBeVisible();

    const [card, name, link, status] = await Promise.all([
      wr1.boundingBox(),
      wr1.locator(".head .name").boundingBox(),
      wr1.getByTestId("device-link").boundingBox(),
      wr1.locator(".head > :last-child").boundingBox(),
    ]);
    expect(link.x).toBeGreaterThanOrEqual(name.x + name.width);
    expect(status.x).toBeGreaterThanOrEqual(link.x + link.width);
    expect(status.x + status.width).toBeLessThanOrEqual(card.x + card.width);
    expect(Math.abs(middle(link) - middle(status))).toBeLessThan(2);
    expect(name.width).toBeGreaterThan(20);
  });
});

test.describe("Modern dashboard views: only the parts a system has @smoke", () => {
  test("batteries without PV: no solar in the flow, the figures, the day or the chart, and the battery level with the inverter", async ({ page }) => {
    await shapeLive(page, withHardware(() => BATTERY_ONLY));
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator("[data-node=bat]")).toBeVisible();
    await expect(flow.locator("[data-node=pv]")).toHaveCount(0);
    await expect(flow.locator('[data-wire="pv"]')).toHaveCount(0);
    await expect(flow).toHaveAttribute("aria-label", /^Battery [^,]+, Home use [^,]+, Grid [^,]+$/);
    await expect(async () => {
      const [bat, hub] = await Promise.all(["[data-node=bat]", "[data-node=hub]"].map((selector) => flow.locator(selector).boundingBox()));
      expect(Math.abs(middle(bat) - middle(hub))).toBeLessThan(1);
    }).toPass();
    await expect(flow.locator('[data-wire="bat"]')).toHaveAttribute("d", STRAIGHT);
    await expect(page.getByTestId("kpi-solar")).toHaveCount(0);
    const battery = page.getByTestId("kpi-battery");
    await expect(battery.locator(".kpi-label")).toHaveText("Battery");
    await expect(battery.locator(".kpi-value")).toHaveText(/^\d+%$/);
    await expect(battery.locator(".kpi-meta")).toHaveText(/^Discharging 300\sW$/);
    await expect(page.getByRole("region", { name: "Batteries" })).toBeVisible();
    await expect(page.getByTestId("today-tiles").locator("section .head")).toHaveText(["Home use today", "Battery net today", "Grid import today"]);
    await expect(page.locator(".legend-item")).toHaveText([/^Home use/, /^Battery/, /^Grid/]);
  });

  test("PV without a battery: no battery in the flow, the side column, the day or the chart, and the solar level with the inverter", async ({ page }) => {
    await shapeLive(page, withHardware(() => PV_ONLY));
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator("[data-node=pv]")).toBeVisible();
    await expect(flow.locator("[data-node=bat]")).toHaveCount(0);
    await expect(flow.locator('[data-wire="bat"]')).toHaveCount(0);
    await expect(flow).toHaveAttribute("aria-label", /^Solar [^,]+, Home use [^,]+, Grid [^,]+$/);
    await expect(async () => {
      const [pv, hub] = await Promise.all(["[data-node=pv]", "[data-node=hub]"].map((selector) => flow.locator(selector).boundingBox()));
      expect(Math.abs(middle(pv) - middle(hub))).toBeLessThan(1);
    }).toPass();
    await expect(flow.locator('[data-wire="pv"]')).toHaveAttribute("d", STRAIGHT);
    await expect(page.getByTestId("kpi-solar")).toBeVisible();
    await expect(page.getByTestId("kpi-battery")).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Batteries" })).toHaveCount(0);
    const [rules, side] = await Promise.all([page.getByRole("region", { name: "Active rules" }).boundingBox(), page.locator(".side").boundingBox()]);
    expect(Math.abs(rules.width - side.width)).toBeLessThan(1);
    await expect(page.getByTestId("today-tiles").locator("section .head")).toHaveText(["Solar today", "Home use today", "Grid import today"]);
    await expect(page.locator(".legend-item")).toHaveText([/^Solar/, /^Home use/, /^Grid/]);
  });

  test("an inverter that reports only its output: no solar and no battery anywhere, three status tiles", async ({ page }) => {
    await shapeLive(page, withHardware(() => ({ pv: false, battery: false })));
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator("[data-node=hub]")).toBeVisible();
    await expect(flow.locator("[data-node=pv], [data-node=bat]")).toHaveCount(0);
    await expect(flow).toHaveAttribute("aria-label", /^Home use [^,]+, Grid [^,]+$/);
    await expect(page.locator(".kpis > section")).toHaveCount(3);
    await expect(page.getByTestId("kpi-solar")).toHaveCount(0);
    await expect(page.getByTestId("kpi-battery")).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Batteries" })).toHaveCount(0);
    await expect(page.getByTestId("today-tiles").locator("section .head")).toHaveText(["Home use today", "Grid import today"]);
    await expect(page.locator(".legend-item")).toHaveText([/^Home use/, /^Grid/]);
  });

  test("a PV inverter beside a battery: each device draws its own part, the system draws both", async ({ page }) => {
    await shapeLive(page, withHardware((name) => (name === "WR1" ? PV_ONLY : BATTERY_ONLY)));
    await openModern(page, "#/devices");
    const facts = (name) => deviceCard(page, name).locator(".facts.main .fact-label");
    await expect(facts("WR1")).toHaveText(["Solar", "Output", "Target"]);
    await expect(facts("WR2")).toHaveText(["Output", "Battery", "Target"]);
    await expect((await moreValues(deviceCard(page, "WR1"))).locator(".fact-label")).toHaveText(["Limit", "Inverter temperature"]);
    await expect((await moreValues(deviceCard(page, "WR2"))).locator(".fact-label")).toHaveText(["Limit", "Packs", "Inverter temperature"]);
    await expect(deviceCard(page, "WR1").locator(".soc")).toHaveCount(0);
    await expect(deviceCard(page, "WR2").locator(".soc")).toBeVisible();
    await expect(deviceCard(page, "WR2").locator("details.more summary", { hasText: "Solar" })).toHaveCount(0);
    await expect(page.locator(".legend-item")).toHaveText([/^Solar/, /^Output/, /^Battery/]);
    await page.locator("select.input").selectOption("WR1");
    await expect(page.locator(".legend-item")).toHaveText([/^Solar/, /^Output/]);
    await page.locator("select.input").selectOption("WR2");
    await expect(page.locator(".legend-item")).toHaveText([/^Output/, /^Battery/]);
    const flow = page.getByTestId("energy-flow");
    await expect(flow.locator("[data-node=pv0]")).toBeVisible();
    await expect(flow.locator("[data-node=bat1]")).toBeVisible();
    await expect(flow.locator("[data-node=bat0]")).toHaveCount(0);
    await expect(flow.locator("[data-node=pv1]")).toHaveCount(0);
    await expect(flow).toHaveAttribute("aria-label", /, Grid [^;]+; WR2 state of charge \d+%$/);
    await expect(async () => {
      const box = (selector) => flow.locator(selector).boundingBox();
      const [pv0, hub0, bat1, hub1] = await Promise.all(["[data-node=pv0]", "[data-node=hub0]", "[data-node=bat1]", "[data-node=hub1]"].map(box));
      expect(Math.abs(middle(pv0) - middle(hub0))).toBeLessThan(1);
      expect(Math.abs(middle(bat1) - middle(hub1))).toBeLessThan(1);
    }).toPass();
    await openModern(page, "#/overview");
    await expect(page.getByTestId("energy-flow").locator("[data-node=pv]")).toBeVisible();
    await expect(page.getByTestId("energy-flow").locator("[data-node=bat]")).toBeVisible();
    await expect(page.getByTestId("kpi-solar")).toBeVisible();
    await expect(page.getByTestId("today-tiles").locator("section")).toHaveCount(4);
  });

  test("on a phone, batteries without PV sit level with the inverter, the home below them", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await shapeLive(page, withHardware(() => BATTERY_ONLY));
    await openModern(page, "#/overview");
    const flow = page.getByTestId("energy-flow");
    await expect(flow).toHaveAttribute("data-mode", "system");
    await expect(async () => {
      const [bat, hub, home] = await Promise.all(["[data-node=bat]", "[data-node=hub]", "[data-node=home]"].map((selector) => flow.locator(selector).boundingBox()));
      expect(Math.abs(middle(bat) - middle(hub))).toBeLessThan(1);
      expect(home.y).toBeGreaterThan(hub.y + hub.height);
    }).toPass();
    const tiles = page.getByTestId("today-tiles").locator("section");
    const [first, last] = await Promise.all([tiles.first().boundingBox(), tiles.last().boundingBox()]);
    expect(Math.abs(last.width - (await page.getByTestId("today-tiles").boundingBox()).width)).toBeLessThan(1);
    expect(first.width).toBeLessThan(last.width);
  });
});

test.describe("Modern dashboard views: control @smoke", () => {
  test("a start with control off over an unreadable runtime state says so at the top and says what to do", async ({ page }) => {
    await shapeLive(page, (body) => Object.assign(body.controller, { enabled: false, started_control_off: true }));
    await openModern(page, "#/control");

    await expect(page.getByTestId("ems-state")).toHaveText("Control off: settings unreadable");
    await expect(page.getByTestId("ems-state").locator(".dot")).toHaveClass(/fault/);
    const now = page.getByRole("region", { name: "What the EMS is doing now" });
    await expect(now.getByTestId("control-started-off")).toContainText("neither runtime-state.json nor its last good copy could be read");
    await expect(now.getByTestId("control-started-off")).toContainText("then switch control on");
  });

  test("control switched off by hand stays a plain pause", async ({ page }) => {
    await shapeLive(page, (body) => Object.assign(body.controller, { enabled: false, started_control_off: false }));
    await openModern(page, "#/control");

    await expect(page.getByTestId("ems-state")).toHaveText("EMS paused");
    const now = page.getByRole("region", { name: "What the EMS is doing now" });
    await expect(now.getByTestId("control-started-off")).toHaveCount(0);
    await expect(now).toContainText("Control is switched off.");
  });

  test("a cycle that reports no deadband of its own names the one its devices report, as the EMS sends it", async ({ page }) => {
    await shapeLive(page, (body) => {
      delete body.control_explain.deadband_w;
      for (const device of Object.values(body.control_explain.devices) as Record<string, unknown>[]) device.deadband_w = 2;
    });
    await openModern(page, "#/control");
    const now = page.getByRole("region", { name: "What the EMS is doing now" });
    await expect(now.locator(".fact").filter({ hasText: "Deadband" }).locator(".fact-value")).toHaveText("2\u00a0W");
  });

  test("the cycle is said in a sentence with its figures, its active limit and reason, the gates not active, and the EMS's notes", async ({ page }) => {
    await shapeLive(page, distinctCycle);
    await openModern(page, "#/control");
    const now = page.getByRole("region", { name: "What the EMS is doing now" });
    await expect(now.getByTestId("control-sentence")).toHaveText("With a measured load of 777 W it sets a target of 780 W, strategy PV first.");
    await expect(now.locator(".facts .fact-label")).toHaveText(["Measured load", "Requested", "Effective target", "Commanded", "Max total power", "Deadband", "Min output", "Undistributed"]);
    await expect(now.locator(".facts .fact-value")).toHaveText(["777 W", "790 W", "780 W", "770 W", "900 W", "15 W", "50 W", "10 W"]);
    const limits = now.locator(".lists li").filter({ hasText: "Maximum total power" });
    await expect(limits).toContainText("Maximum total power · 900 W");
    await expect(limits).toContainText("requested total was clamped to the configured maximum");
    await expect(now.locator(".inactive-gates")).toHaveText("Not active this cycle: Night idle at minimum SoC");
    const note = now.locator(".lists li", { hasText: "a note the EMS adds" });
    await expect(note).toHaveText("a note the EMS adds in its own words");
    await expect(note).toHaveAttribute("lang", "en");
  });

  test("the pipeline names its six stages in order, each with its own result and figures", async ({ page }) => {
    await shapeLive(page, distinctCycle);
    await openModern(page, "#/control");
    const stages = page.getByRole("region", { name: "How the target is made" }).locator("li.stage");
    await expect(stages.locator(".title")).toHaveText(["Measurements", "Target", "Distribution", "Limits and gates", "Commands", "Result"]);
    await expect(stages.locator(".result")).toHaveText(["777 W", "780 W", "760 W", "770 W", "Send", "780 W"]);
    await expect(stages.nth(2).locator("dd")).toHaveText(/^WR1 400\sW\s+WR2 400\sW$/);
    await expect(stages.nth(3).locator("dd")).toHaveText("Maximum total power");
    await expect(stages.nth(4).locator("dd")).toHaveText(["770 W", "Send 2"]);
    await expect(stages.nth(5).locator("dd")).toHaveText(/^WR1 320\sW\s+WR2 480\sW$/);
    await expect(stages.nth(4)).not.toHaveClass(/blocked/);
  });

  test("each device's decision names its target, its write and why, and opens into its five stages", async ({ page }) => {
    await shapeLive(page, (body) => {
      const devices = body.control_explain.devices;
      Object.assign(devices.WR1, { write_decision: "skip", write_reason: "deadband" });
      devices.WR2.online = false;
      delete devices.WR2.write_decision;
      delete devices.WR2.write_reason;
    });
    await openModern(page, "#/control");
    const cards = page.getByRole("region", { name: "Decision per device" }).locator("details.decision");
    await expect(cards).toHaveCount(2);
    const [first, second] = [cards.filter({ hasText: "WR1" }), cards.filter({ hasText: "WR2" })];
    await expect(first.locator("summary .target")).toHaveText("320 W");
    await expect(first.locator("summary .status")).toHaveText("No write");
    await expect(first.locator("summary .why")).toHaveText("WR1 target is shaped by PV-first allocation and local solar availability.");
    await expect(second.locator("summary .target")).toHaveText("480 W");
    await expect(second.locator("summary .status")).toHaveText("Blocked");

    await first.locator("summary").click();
    const stages = first.locator("ol.stages > li");
    await expect(stages.locator(".stage-head")).toHaveText(["01Inputs", "02Weighting", "03Raw target", "04Adjustments and limits", "05Final target"]);
    await expect(stages.nth(4).locator(".result b")).toHaveText("No write / 320 W");
    await expect(stages.nth(4)).toContainText("Change is inside the deadband");
    await second.locator("summary").click();
    await expect(second.locator("ol.stages > li").first().locator(".result b")).toHaveText("Offline");
    await expect(second.locator("ol.stages > li").first()).toHaveClass(/blocked/);

    const commands = page.getByRole("region", { name: "How the target is made" }).locator("li.stage").nth(4);
    await expect(commands.locator(".result")).toHaveText("Blocked");
    await expect(commands).toHaveClass(/blocked/);
  });
});

test.describe("Modern dashboard views: history @smoke", () => {
  test("the device history reads each period it is set to and titles itself by it", async ({ page }) => {
    await openModern(page, "#/devices");
    const card = page.locator(".card", { has: page.getByTestId("history-source") });
    const periods = card.getByRole("group", { name: "Time range" });
    for (const label of ["1 h", "6 h", "7 d", "24 h"]) {
      const range = label.replace(" ", "");
      const [asked] = await Promise.all([
        page.waitForRequest(seriesRead("/api/history/series", (params) => params.get("range") === range)),
        periods.getByRole("button", { name: label, exact: true }).click(),
      ]);
      const params = new URL(asked.url()).searchParams;
      expect(params.get("series")).toBe("pv,output,battery");
      expect(params.has("devices")).toBe(false);
      await expect(card.locator("h2")).toHaveText(`Power, last ${label}`);
      await expect(periods.getByRole("button", { name: label, exact: true })).toHaveAttribute("aria-pressed", "true");
    }
  });

  test("the device history shows one device's own answer, and all devices again", async ({ page }) => {
    await page.route("**/api/history/series**", (route) => {
      const one = new URL(route.request().url()).searchParams.get("devices");
      const now = Math.floor(Date.now() / 1000);
      const solar = one === "WR2" ? 222 : 999;
      return route.fulfill({ json: { available: true, source: "sqlite", time: [now - 120, now - 60], series: { pv: [solar, solar], output: [0, 0], battery: [0, 0] } } });
    });
    await openModern(page, "#/devices");
    const card = page.locator(".card", { has: page.getByTestId("history-source") });
    await card.getByRole("button", { name: "Table" }).click();
    const firstSolar = card.locator("table.data tbody tr").first().locator("td").nth(1);
    await expect(firstSolar).toHaveText("999 W");
    const pick = card.getByRole("combobox", { name: "Device" });
    const [one] = await Promise.all([page.waitForRequest(seriesRead("/api/history/series", (params) => params.has("devices"))), pick.selectOption("WR2")]);
    expect(new URL(one.url()).searchParams.get("devices")).toBe("WR2");
    await expect(firstSolar).toHaveText("222 W");
    const [all] = await Promise.all([page.waitForRequest(seriesRead("/api/history/series")), pick.selectOption("")]);
    expect(new URL(all.url()).searchParams.has("devices")).toBe(false);
    await expect(firstSolar).toHaveText("999 W");
  });

  test("the overview chart reads each period but today, which it already has, and titles itself by it", async ({ page }) => {
    await openModern(page, "#/overview");
    const card = page.locator(".card", { has: page.getByRole("group", { name: "Time range" }) }).first();
    const periods = card.getByRole("group", { name: "Time range" });
    await expect(card.locator("h2")).toHaveText("Power today");
    for (const label of ["1 h", "6 h", "24 h", "7 d"]) {
      const range = label.replace(" ", "");
      const [asked] = await Promise.all([
        page.waitForRequest(seriesRead("/api/history/series", (params) => params.get("range") === range)),
        periods.getByRole("button", { name: label, exact: true }).click(),
      ]);
      expect(new URL(asked.url()).searchParams.get("series")).toBe("pv,home,battery,grid");
      await expect(card.locator("h2")).toHaveText(`Power, last ${label}`);
    }
    let asked = 0;
    page.on("request", (sent) => {
      if (seriesRead("/api/history/series")(sent)) asked += 1;
    });
    await periods.getByRole("button", { name: "Today", exact: true }).click();
    await expect(card.locator("h2")).toHaveText("Power today");
    await expect(card.locator(".chart .u-over")).toBeVisible();
    expect(asked).toBe(0);
  });

  test("the history chart zooms by button, wheel and drag without asking the server again, and Reset zoom or Escape leave it", async ({ page }) => {
    await openModern(page, "#/devices");
    const card = page.locator(".card", { has: page.getByTestId("history-source") });
    const plot = card.locator(".chart .u-over");
    await expect(plot).toBeVisible();
    await expect(card.locator(".legend-time")).not.toHaveText("");
    let asked = 0;
    page.on("request", (sent) => {
      if (seriesRead("/api/history/series")(sent)) asked += 1;
    });
    const reset = card.getByTestId("chart-zoom-reset");

    await card.getByTestId("chart-zoom-in").click();
    await expect(reset).toBeVisible();
    await card.getByTestId("chart-zoom-out").click();
    await expect(reset).toHaveCount(0);

    const box = await plot.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -200);
    await expect(reset).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(reset).toHaveCount(0);

    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2, { steps: 6 });
    await page.mouse.up();
    await expect(reset).toBeVisible();
    await reset.click();
    await expect(reset).toHaveCount(0);
    expect(asked).toBe(0);
  });
});

test.describe("Modern dashboard views: moving a zoomed chart @smoke", () => {
  test("the earlier and later buttons stop at the ends of today, greyed out there", async ({ page }) => {
    await openModern(page, "#/overview");
    const card = page.locator(".card", { has: page.getByTestId("history-source") }).first();
    await expect(card.locator(".chart .u-over")).toBeVisible();
    await card.getByTestId("chart-zoom-in").click();
    const earlier = card.getByTestId("chart-pan-earlier");
    const later = card.getByTestId("chart-pan-later");
    await expect(earlier).toBeEnabled();
    await expect(later).toBeEnabled();
    for (const [button, other] of [[later, earlier], [earlier, later]]) {
      for (let press = 0; press < 12 && (await button.isEnabled()); press += 1) await button.click();
      await expect(button).toBeDisabled();
      await expect(button).toHaveCSS("cursor", "not-allowed");
      await expect(other).toBeEnabled();
    }
  });
});

test.describe("Modern dashboard views: grid target", () => {
  test("the grid meter and the Control page show an import target beside the reading", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.controller = { ...(body.controller || {}), grid_target_w: 10 };
      body.control_explain = { ...(body.control_explain || {}), grid_target_w: 10 };
    });
    await openModern(page, "#/devices");
    const meter = page.getByTestId("grid-meter");
    await expect(meter.locator(".fact").filter({ hasText: "Grid target" }).locator(".fact-value")).toHaveText("10 W import");
    await openModern(page, "#/control");
    await expect(page.locator(".fact").filter({ hasText: "Grid target" }).locator(".fact-value")).toHaveText("10 W import");
  });

  test("an export target shows as export", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.controller = { ...(body.controller || {}), grid_target_w: -10 };
      body.control_explain = { ...(body.control_explain || {}), grid_target_w: -10 };
    });
    await openModern(page, "#/devices");
    await expect(page.getByTestId("grid-meter").locator(".fact").filter({ hasText: "Grid target" }).locator(".fact-value")).toHaveText("10 W export");
    await openModern(page, "#/control");
    await expect(page.locator(".fact").filter({ hasText: "Grid target" }).locator(".fact-value")).toHaveText("10 W export");
  });

  test("a target of 0 W shows no target", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.controller = { ...(body.controller || {}), grid_target_w: 0 };
      body.control_explain = { ...(body.control_explain || {}), grid_target_w: 0 };
    });
    await openModern(page, "#/devices");
    await expect(page.getByTestId("grid-meter")).toBeVisible();
    await expect(page.getByTestId("grid-meter").locator(".fact").filter({ hasText: "Grid target" })).toHaveCount(0);
    await openModern(page, "#/control");
    await expect(page.getByTestId("control-sentence")).toBeVisible();
    await expect(page.locator(".fact").filter({ hasText: "Grid target" })).toHaveCount(0);
  });
});

/** WR1 with one pack, WR2 with two, each pack's cells apart from the others'. */
function withCells(body) {
  body.devices.WR1.battery_packs = [{ pack: 1, cell_min_v: 3.17, cell_max_v: 3.18 }];
  body.devices.WR2.battery_packs = [
    { pack: 1, cell_min_v: 3.2, cell_max_v: 3.22 },
    { pack: 2, cell_min_v: 3.3, cell_max_v: 3.33 },
  ];
}

/** The states over the two points: heating for the second, too cold for both, the EMS's states off, the error flag never reported. */
const LANE_POINTS = { heat_state: [0, 1], low_temp: [1, 1], ac_input: [0, 0], winter_hold: [0, 0], derate: [0, 0], error_flag: [null, null] };

/**
 * Each requested cell series reads a voltage of its own: pack n's lowest cell 3.n0 V, its highest 3.n5 V, WR2's a volt above.
 * Pack n's temperature reads 2 + n °C, WR2's ten degrees above; its charge 20·n %, WR2's five points above.
 */
async function cellSeries(page, path, values = {}) {
  await page.route(`**${path}**`, (route) => {
    const params = new URL(route.request().url()).searchParams;
    const ids = (params.get("series") || "").split(",").filter(Boolean);
    const offset = params.get("devices") === "WR2" ? 1 : 0;
    const now = Math.floor(Date.now() / 1000);
    const value = (id) => {
      const match = /^cell_(min|max):(\d+)$/.exec(id);
      const temp = /^pack_temp:(\d+)$/.exec(id);
      if (temp) return offset * 10 + 2 + Number(temp[1]);
      const charge = /^pack_soc:(\d+)$/.exec(id);
      if (charge) return 20 * Number(charge[1]) + offset * 5;
      const electric = /^pack_(power|voltage|current):(\d+)$/.exec(id);
      const first = electric && electric[2] === "1";
      if (electric) return { power: first ? 300 : -100, voltage: 47.5 + Number(electric[2]) / 10, current: first ? 6.2 : -2.1 }[electric[1]];
      const spread = /^cell_spread:(\d+)$/.exec(id);
      if (spread) return 0.012 + offset * 0.01;
      if (id === "device_temp") return 9 + offset;
      if (id === "device_voltage") return 47.8;
      if (id in values) return values[id];
      if (!match) return 50;
      return offset + 3 + Number(match[2]) / 10 + (match[1] === "max" ? 0.05 : 0);
    };
    const points = (id) => (id in LANE_POINTS ? LANE_POINTS[id] : [value(id), value(id)]);
    const series = Object.fromEntries(ids.map((id) => [id, points(id)]));
    return route.fulfill({ json: { available: true, source: "sqlite", time: [now - 120, now - 60], series, meta: {} } });
  });
}

const cellsRead = (path, check = () => true) => seriesRead(path, (params) => /cell_/.test(params.get("series") || "") && check(params));
const batteryRead = (check = () => true) => seriesRead("/api/analytics/series", (params) => /pack_(temp|soc|power|voltage|current):|charge_avail/.test(params.get("series") || "") && check(params));

/** Opens the battery view on one device's measure; the request that reads it. */
async function oneDevice(page, device = "WR1", measure = "Temperature", check = () => true) {
  const asked = page.waitForRequest(seriesRead("/api/analytics/series", (params) => params.get("devices") === device && check(params)));
  await page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button", { name: "Battery", exact: true }).click();
  await page.getByRole("group", { name: "Measure" }).getByRole("button", { name: measure, exact: true }).click();
  await page.getByTestId("battery-device").selectOption(device);
  return asked;
}

test.describe("Modern dashboard views: cell voltage @smoke", () => {
  test("a device card's Diagnosis names the states on in its title and only what the device reports", async ({ page }) => {
    await shapeLive(page, (body) => {
      Object.assign(body.devices.WR2, {
        heat_state: 1, low_temp: 0, derate: null, error_flag: null, voltage_v: 47.88, battery_power_w: -120,
        remain_minutes: 95, rssi: -61, charge_avail_w: 0, discharge_avail_w: 1200,
      });
      body.devices.WR2.battery_packs = [
        { pack: 1, cell_min_v: 3.2, cell_max_v: 3.22, voltage_v: 47.6, current_a: -1.2 },
        { pack: 2, cell_min_v: 3.3, cell_max_v: 3.33, voltage_v: 47.95, current_a: -1.3 },
      ];
      Object.assign(body.devices.WR1, {
        heat_state: null, low_temp: null, derate: null, error_flag: null, voltage_v: null,
        remain_minutes: 0, rssi: 0, charge_avail_w: null, discharge_avail_w: null,
      });
    });
    await openModern(page, "#/devices");
    await expect(deviceCard(page, "WR1").getByTestId("device-diagnosis")).toHaveCount(0);
    const two = deviceCard(page, "WR2");
    const fold = two.getByTestId("device-diagnosis");
    await expect(fold.locator("summary")).toHaveText("Diagnosis · Heating");
    await expect(fold.locator(".fact").first()).toBeHidden();
    await fold.locator("summary").click();
    await expect(fold.getByRole("group", { name: "Battery notices" }).locator(".pill")).toHaveText(["Heating"]);
    await expect(fold.locator(".fact-label")).toHaveText(["Battery voltage", "Battery current", "Time left", "Wi-Fi signal"]);
    await expect(fold.locator(".fact-value")).toHaveText(["47.88 V", "−2.5 A", "1 h 35 min", "−61 dBm"]);
    const packs = two.getByTestId("device-cells");
    await packs.locator("summary").click();
    await expect(packs.locator(".fact-note")).toHaveText(["47.60 V · −1.2 A", "47.95 V · −1.3 A"]);
  });

  test("a device card names its cells' voltage, and each pack's when it has several", async ({ page }) => {
    await shapeLive(page, withCells);
    await openModern(page, "#/devices");
    const one = deviceCard(page, "WR1");
    await expect((await moreValues(one)).locator(".fact").filter({ hasText: "Cell voltage" }).locator(".fact-value")).toHaveText("3.17–3.18 V");
    await expect(one.getByTestId("device-cells")).toHaveCount(0);
    const two = deviceCard(page, "WR2");
    await expect((await moreValues(two)).locator(".fact").filter({ hasText: "Cell voltage" }).locator(".fact-value")).toHaveText("3.20–3.33 V");
    const packs = two.getByTestId("device-cells");
    await packs.locator("summary").click();
    await expect(packs.locator(".fact-label")).toHaveText(["Pack 1", "Pack 2"]);
    await expect(packs.locator(".fact-value")).toHaveText(["3.20–3.22 V", "3.30–3.33 V"]);
    await expect(page.locator(".fact").filter({ hasText: "Pack power" })).toHaveCount(0);
  });

  test("a device card names the power its packs report, signed by the direction they report", async ({ page }) => {
    await shapeLive(page, (body) => {
      withCells(body);
      body.devices.WR1.battery_packs[0] = { ...body.devices.WR1.battery_packs[0], power_w: 4, state: 2 };
      body.devices.WR2.battery_packs[0] = { ...body.devices.WR2.battery_packs[0], power_w: 30, state: 1 };
      body.devices.WR2.battery_packs[1] = { ...body.devices.WR2.battery_packs[1], power_w: 10, state: 2 };
    });
    await openModern(page, "#/devices");
    const fact = (card) => card.getByTestId("device-more").locator(".fact").filter({ hasText: "Pack power" }).locator(".fact-value");
    await moreValues(deviceCard(page, "WR1"));
    await expect(fact(deviceCard(page, "WR1"))).toHaveText("−4 W");
    const two = deviceCard(page, "WR2");
    await moreValues(two);
    await expect(fact(two)).toHaveText("+20 W");
    const packs = two.getByTestId("device-cells");
    await packs.locator("summary").click();
    await expect(packs.locator(".fact-value")).toHaveText(["3.20–3.22 V · +30 W", "3.30–3.33 V · −10 W"]);
  });

  test("a device card names its inverter's and its packs' temperature, and leaves out one it does not report", async ({ page }) => {
    await shapeLive(page, (body) => {
      withCells(body);
      body.devices.WR1.temperature_c = 31.5;
      body.devices.WR1.battery_packs[0] = { ...body.devices.WR1.battery_packs[0], temp_c: 13 };
      body.devices.WR2.temperature_c = null;
      body.devices.WR2.battery_packs[0] = { ...body.devices.WR2.battery_packs[0], temp_c: 25 };
      body.devices.WR2.battery_packs[1] = { ...body.devices.WR2.battery_packs[1], temp_c: 13.4 };
    });
    await openModern(page, "#/devices");
    const fact = (card, label) => card.getByTestId("device-more").locator(".fact").filter({ hasText: label }).locator(".fact-value");
    const one = deviceCard(page, "WR1");
    await moreValues(one);
    await expect(fact(one, "Inverter temperature")).toHaveText("31.5 °C");
    await expect(fact(one, "Pack temperature")).toHaveText("13.0 °C");
    const two = deviceCard(page, "WR2");
    await expect(two.locator(".fact").filter({ hasText: "Inverter temperature" })).toHaveCount(0);
    await moreValues(two);
    await expect(fact(two, "Pack temperature")).toHaveText("13.4–25.0 °C");
    const packs = two.getByTestId("device-cells");
    await packs.locator("summary").click();
    await expect(packs.locator(".fact-value")).toHaveText(["3.20–3.22 V · 25.0 °C", "3.30–3.33 V · 13.4 °C"]);
  });

  test("a device card names its packs' charge, the emptiest to the fullest, and each pack's own in the list", async ({ page }) => {
    await shapeLive(page, (body) => {
      withCells(body);
      body.devices.WR1.battery_packs[0] = { ...body.devices.WR1.battery_packs[0], soc: 61 };
      body.devices.WR2.battery_packs[0] = { ...body.devices.WR2.battery_packs[0], soc: 30 };
      body.devices.WR2.battery_packs[1] = { ...body.devices.WR2.battery_packs[1], soc: 70 };
    });
    await openModern(page, "#/devices");
    const one = deviceCard(page, "WR1");
    await expect(one.locator(".fact").filter({ hasText: "Pack state of charge" })).toHaveCount(0);
    const two = deviceCard(page, "WR2");
    await expect((await moreValues(two)).locator(".fact").filter({ hasText: "Pack state of charge" }).locator(".fact-value")).toHaveText("30–70%");
    const packs = two.getByTestId("device-cells");
    await packs.locator("summary").click();
    await expect(packs.locator(".fact-label")).toHaveText(["Pack 1 · 30%", "Pack 2 · 70%"]);
    await expect(packs.locator(".fact-value")).toHaveText(["3.20–3.22 V", "3.30–3.33 V"]);
  });

  test("a device without cell readings shows no cell voltage and no cell chart", async ({ page }) => {
    await openModern(page, "#/devices");
    await expect(page.getByTestId("device-card")).not.toHaveCount(0);
    await expect(page.locator(".fact").filter({ hasText: "Cell voltage" })).toHaveCount(0);
    await expect(page.getByTestId("cell-history")).toHaveCount(0);
  });

  test("the cell chart on Devices reads one device's pack from the local history, then another device and pack", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/history/series");
    const [first] = await Promise.all([
      page.waitForRequest(cellsRead("/api/history/series")),
      openModern(page, "#/devices"),
    ]);
    expect(new URL(first.url()).searchParams.get("series")).toBe("cell_min:1,cell_max:1");
    expect(new URL(first.url()).searchParams.get("devices")).toBe("WR1");
    const chart = page.getByRole("region", { name: "Cell voltage, last 24 h", exact: true });
    await expect(chart.locator(".legend-item")).toHaveText(["Lowest cell3.10 V", "Highest cell3.15 V"]);
    await expect(chart.getByRole("group", { name: "Pack" })).toHaveCount(0);
    const [other] = await Promise.all([
      page.waitForRequest(cellsRead("/api/history/series", (params) => params.get("devices") === "WR2")),
      chart.getByRole("combobox", { name: "Device" }).selectOption("WR2"),
    ]);
    expect(new URL(other.url()).searchParams.get("series")).toBe("cell_min:1,cell_max:1");
    await expect(chart.locator(".legend-item")).toHaveText(["Lowest cell4.10 V", "Highest cell4.15 V"]);
    const [second] = await Promise.all([
      page.waitForRequest(cellsRead("/api/history/series", (params) => params.get("series") === "cell_min:2,cell_max:2")),
      chart.getByRole("group", { name: "Pack" }).getByRole("button", { name: "Pack 2", exact: true }).click(),
    ]);
    expect(new URL(second.url()).searchParams.get("devices")).toBe("WR2");
    await expect(chart.locator(".legend-item")).toHaveText(["Lowest cell4.20 V", "Highest cell4.25 V"]);
  });

  test("the analytics batteries view draws every pack's temperature beside the inverter's, then one pack's cells on a volt axis, with the state of charge as an overlay", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/analytics/series");
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const asked = await oneDevice(page);
    expect(new URL(asked.url()).searchParams.get("series")).toBe("pack_temp:1,device_temp,heat_state");
    expect(new URL(asked.url()).searchParams.get("devices")).toBe("WR1");
    const chart = page.getByTestId("analytics-chart");
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 13.0 °C", "Inverter9.0 °C"]);
    await expect(chart.locator(".legend-item i.dash")).toHaveCount(0);
    const temps = page.getByTestId("analytics-temperature-kpi");
    await expect(temps.locator(".kpi-label")).toHaveText(["Coldest pack · 24 h", "Warmest pack · 24 h"]);
    await expect(temps.locator(".kpi-value")).toHaveText(["3.0 °C", "3.0 °C"]);
    const measures = page.getByRole("group", { name: "Measure" });
    await expect(measures.getByRole("button")).toHaveText(["Power", "State of charge", "Temperature", "Cells", "Winter"]);
    const [both] = await Promise.all([
      page.waitForRequest(batteryRead((params) => params.get("devices") === "WR2")),
      page.getByRole("combobox", { name: "Device" }).selectOption("WR2"),
    ]);
    expect(new URL(both.url()).searchParams.get("series")).toBe("pack_temp:1,pack_temp:2,device_temp,heat_state");
    await expect(page.getByRole("group", { name: "Pack" })).toHaveCount(0);
    await expect(temps.locator(".kpi-value")).toHaveText(["13.0 °C", "14.0 °C"]);
    await page.getByRole("combobox", { name: "Device" }).selectOption("WR1");

    const [cells] = await Promise.all([
      page.waitForRequest(cellsRead("/api/analytics/series")),
      measures.getByRole("button", { name: "Cells", exact: true }).click(),
    ]);
    expect(new URL(cells.url()).searchParams.get("series")).toBe("cell_min:1,cell_max:1,cell_spread:1,heat_state");
    await expect(chart.locator(".legend-item")).toHaveText(["Lowest cell3.10 V", "Highest cell3.15 V"]);
    await expect(page.getByTestId("analytics-temperature-kpi")).toHaveCount(0);
    await expect(page.getByTestId("analytics-cells-kpi").locator(".kpi-label")).toHaveText(["Lowest cell · 24 h", "Highest cell · 24 h", "Widest cell spread · 24 h"]);
    await expect(page.getByTestId("analytics-cells-kpi").locator(".kpi-value")).toHaveText(["3.10 V", "3.15 V", "12 mV"]);
    await expect(page.getByRole("combobox", { name: "Device" }).locator("option")).toHaveText(["All devices", "WR1", "WR2"]);
    const overlays = page.getByRole("group", { name: "Overlays" });
    await expect(overlays.getByRole("button")).toHaveText(["State of charge"]);
    const [withSoc] = await Promise.all([
      page.waitForRequest(cellsRead("/api/analytics/series", (params) => params.get("series") === "cell_min:1,cell_max:1,soc,cell_spread:1,heat_state")),
      overlays.getByRole("button", { name: "State of charge" }).click(),
    ]);
    expect(new URL(withSoc.url()).searchParams.get("devices")).toBe("WR1");
    const [packTwo] = await Promise.all([
      page.waitForRequest(cellsRead("/api/analytics/series", (params) => params.get("series") === "cell_min:2,cell_max:2,soc,cell_spread:2,heat_state")),
      (async () => {
        await page.getByRole("combobox", { name: "Device" }).selectOption("WR2");
        await page.getByRole("group", { name: "Pack" }).getByRole("button", { name: "Pack 2", exact: true }).click();
      })(),
    ]);
    expect(new URL(packTwo.url()).searchParams.get("devices")).toBe("WR2");
    await expect(page.getByTestId("analytics-cells-kpi").locator(".kpi-value")).toHaveText(["4.20 V", "4.25 V", "22 mV"]);
  });

  test("the batteries view draws each pack's own state of charge on one percent axis with the emptiest and the fullest pack", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/analytics/series");
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const both = await oneDevice(page, "WR2");
    expect(new URL(both.url()).searchParams.get("series")).toBe("pack_temp:1,pack_temp:2,device_temp,heat_state");
    const [charge] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").startsWith("pack_soc:"))),
      page.getByRole("group", { name: "Measure" }).getByRole("button", { name: "State of charge", exact: true }).click(),
    ]);
    expect(new URL(charge.url()).searchParams.get("series")).toBe("pack_soc:1,pack_soc:2,heat_state");
    const chart = page.getByTestId("analytics-chart");
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 125%", "Pack 245%"]);
    const kpis = page.getByTestId("analytics-charge-kpi");
    await expect(kpis.locator(".kpi-label")).toHaveText(["Emptiest pack · 24 h", "Fullest pack · 24 h"]);
    await expect(kpis.locator(".kpi-value")).toHaveText(["25%", "45%"]);
    const overlays = page.getByRole("group", { name: "Overlays" });
    await expect(overlays.getByRole("button")).toHaveText(["State of charge"]);
    await Promise.all([
      page.waitForRequest(batteryRead((params) => params.get("series") === "pack_soc:1,pack_soc:2,soc,heat_state")),
      overlays.getByRole("button", { name: "State of charge" }).click(),
    ]);
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 125%", "Pack 245%", "State of charge50%"]);
    await expect(chart.locator(".u-axis"), "the overlay reads on the packs' own percent axis, not a second one").toHaveCount(2);
  });

  test("the batteries view's states open at first and fold to a summary; Expert adds the limits, the winter overlays and what the EMS decided", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/analytics/series");
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    await oneDevice(page);
    const states = page.getByTestId("battery-states");
    const fold = states.getByRole("button", { name: "States" });
    const lanes = states.getByTestId("state-lanes").locator("[data-lane]");
    await expect(fold).toHaveAttribute("aria-expanded", "true");
    await expect(lanes).toHaveText([/^Heating.*1 min on$/]);
    await expect(states.locator(".card-summary")).toHaveCount(0);
    await fold.click();
    await expect(fold).toHaveAttribute("aria-expanded", "false");
    await expect(states.locator(".card-summary")).toHaveText("Heating 1 min");
    await expect(states.getByTestId("state-lanes")).toBeHidden();
    await fold.click();
    await expect(lanes).toHaveText([/^Heating.*1 min on$/]);

    const detail = page.getByRole("group", { name: "Detail" });
    const [expert] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").includes("error_flag"))),
      detail.getByRole("button", { name: "Expert", exact: true }).click(),
    ]);
    expect(new URL(expert.url()).searchParams.get("series")).toBe("pack_temp:1,device_temp,heat_state,low_temp,ac_input,winter_hold,derate,error_flag");
    await expect(lanes).toHaveText([/^Heating.*1 min on$/, /^Too cold.*2 min on$/, /^AC charging role.*never on$/, /^Battery first.*never on$/, /^Derating.*never on$/, /^Error flag.*not reported$/]);
    await expect(lanes.locator(".source")).toHaveText(["Device", "Device", "EMS", "EMS", "Device", "Device"]);
    await expect(lanes.filter({ hasText: "Battery first" }).locator(".source")).toHaveAttribute("title", "Decided by the EMS");
    await expect(page.getByRole("group", { name: "Overlays" }).getByRole("button")).toHaveText(["State of charge", "Minimum SoC", "Winter target"]);
    const measures = page.getByRole("group", { name: "Measure" });
    await expect(measures.getByRole("button")).toHaveText(["Power", "State of charge", "Temperature", "Cells", "Winter", "Voltage", "Current", "Limits"]);
    const [limits] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").startsWith("charge_avail"))),
      measures.getByRole("button", { name: "Limits", exact: true }).click(),
    ]);
    expect(new URL(limits.url()).searchParams.get("series")).toBe("charge_avail,discharge_avail,input_limit,heat_state,low_temp,ac_input,winter_hold,derate,error_flag");
    await expect(page.getByTestId("analytics-chart").locator(".legend-item")).toHaveText(["Charge accepted50 W", "Discharge accepted50 W", "AC charge limit50 W"]);
    await expect(page.getByRole("group", { name: "Overlays" }).getByRole("button")).toHaveText(["State of charge", "Minimum SoC", "Winter target"]);

    await page.reload();
    await page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button", { name: "Battery", exact: true }).click();
    await expect(page.getByRole("group", { name: "Detail" }).getByRole("button", { name: "Expert", exact: true })).toHaveAttribute("aria-pressed", "true");
    const [basic] = await Promise.all([
      page.waitForRequest(seriesRead("/api/analytics/series", (params) => params.get("series") === "battery@WR1,battery@WR2,heat_state@WR1,heat_state@WR2")),
      (async () => {
        await page.getByRole("group", { name: "Measure" }).getByRole("button", { name: "Limits", exact: true }).click();
        await page.getByRole("group", { name: "Detail" }).getByRole("button", { name: "Basic", exact: true }).click();
      })(),
    ]);
    expect(new URL(basic.url()).searchParams.has("devices")).toBe(false);
    await expect(page.getByRole("group", { name: "Measure" }).getByRole("button")).toHaveText(["Power", "State of charge", "Temperature", "Cells", "Winter"]);
  });

  test("the limits leave out a charge accepted the device never reported above 0 W, and keep what it did report", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/analytics/series", { charge_avail: 0 });
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    await oneDevice(page);
    await page.getByRole("group", { name: "Detail" }).getByRole("button", { name: "Expert", exact: true }).click();
    const [limits] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").startsWith("charge_avail"))),
      page.getByRole("group", { name: "Measure" }).getByRole("button", { name: "Limits", exact: true }).click(),
    ]);
    expect(new URL(limits.url()).searchParams.get("series")).toContain("charge_avail");
    await expect(page.getByTestId("analytics-chart").locator(".legend-item")).toHaveText(["Discharge accepted50 W", "AC charge limit50 W"]);
  });

  test("the batteries view's winter measure draws what charged the battery and where its power went over the packs' temperatures, both charts at one moment and one zoom", async ({ page }) => {
    await shapeLive(page, withCells);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const winter = await oneDevice(page, "WR1", "Winter", (params) => (params.get("series") || "").startsWith("pv,"));
    expect(new URL(winter.url()).searchParams.get("series")).toBe("pv,ac_charge,battery,output,soc,min_soc,winter_target,pack_temp:1,device_temp,heat_state,ac_input,winter_hold");
    expect(new URL(winter.url()).searchParams.get("devices")).toBe("WR1");
    const power = page.getByTestId("analytics-chart");
    const temperature = page.getByRole("region", { name: "Temperature", exact: true });
    await expect(power.locator(".legend-item")).toHaveText([/^Solar\d/, /^AC charging\d+\sW$/, /^Battery(Charge \d|Discharge \d|0\sW)/, /^Output\d/, /^State of charge\d+%$/, /^Minimum SoC15%$/, /^Winter target25%$/]);
    await expect(power.locator(".card-sub")).toHaveText("From InfluxDB · what charged the battery, where its power went, and its charge");
    await expect(temperature.locator(".legend-item")).toHaveText([/^Pack 1.*°C$/, /^Inverter.*°C$/]);
    await expect(page.getByRole("group", { name: "Overlays" })).toHaveCount(0);
    const states = page.getByTestId("battery-states");
    await expect(states.locator(".card-sub").first()).toHaveText("As the device reports them, and what the EMS decided");
    await expect(states.locator("[data-lane] .source")).toHaveText(["Device", "EMS", "EMS"]);
    await expect(states.getByTestId("state-lanes")).toMatchAriaSnapshot(`
      - list "States":
        - listitem: /^Heating \\(Reported by the device\\) (up to|never|\\d)/
        - listitem: /^AC charging role \\(Decided by the EMS\\) (up to|never|\\d)/
        - listitem: /^Battery first \\(Decided by the EMS\\) (up to|never|\\d)/
    `);

    const latest = await power.locator(".legend-time").textContent();
    await power.locator(".u-over").scrollIntoViewIfNeeded();
    const box = await power.locator(".u-over").boundingBox();
    const under = await temperature.locator(".u-over").boundingBox();
    expect(Math.abs(under.x - box.x)).toBeLessThan(1);
    expect(Math.abs(under.width - box.width)).toBeLessThan(1);
    await page.mouse.move(box.x + box.width * 0.25, box.y + box.height / 2);
    const moment = power.locator(".legend-time");
    await expect(moment).not.toHaveText(latest || "");
    await expect(temperature.locator(".legend-time")).toHaveText((await moment.textContent()) || "");

    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height / 2, { steps: 6 });
    const selected = (chart) => chart.locator(".u-select").evaluate((node) => node.getBoundingClientRect().width);
    await expect.poll(() => selected(power)).toBeGreaterThan(0);
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    expect(await selected(temperature)).toBe(0);
    await page.mouse.up();
    await expect(power.getByTestId("chart-zoom-reset")).toBeVisible();
    await expect(temperature.getByTestId("chart-zoom-reset")).toBeVisible();
    await power.getByTestId("chart-zoom-reset").click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);

    await page.mouse.move(box.x + box.width * 0.5, box.y - 40);
    await power.getByTestId("chart-zoom-in").click();
    await expect(power.getByTestId("chart-zoom-reset")).toBeVisible();
    await expect(temperature.getByTestId("chart-zoom-reset")).toBeVisible();
    await temperature.getByTestId("chart-zoom-reset").click();
    await expect(page.getByTestId("chart-zoom-reset")).toHaveCount(0);
  });

  test("the batteries view's states lie on the chart's time axis, under its cursor and its zoom", async ({ page }) => {
    const errors = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    await shapeLive(page, withCells);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    await page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button", { name: "Battery", exact: true }).click();
    await page.getByRole("group", { name: "Measure" }).getByRole("button", { name: "Winter", exact: true }).click();
    const power = page.getByTestId("analytics-chart");
    const temperature = page.getByRole("region", { name: "Temperature", exact: true });
    const states = page.getByTestId("battery-states");
    await expect(power.locator(".legend-item")).toHaveCount(7);
    await expect(states.locator("[data-lane]")).toHaveCount(3);
    const plot = power.locator(".u-over");
    const tracks = states.locator("[data-lane] .track");
    const scale = states.locator(".scale span");
    const misplaced = async () => {
      const chart = await plot.boundingBox();
      const lanes = await tracks.evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect()).map((box) => [box.left, box.right]));
      return lanes.some(([left, right]) => Math.abs(left - chart.x) > 1 || Math.abs(right - (chart.x + chart.width)) > 1);
    };
    const cursorOff = async (share) => {
      const chart = await plot.boundingBox();
      const x = chart.x + chart.width * share;
      await page.mouse.move(x, chart.y + chart.height / 2);
      const marks = states.getByTestId("lane-cursor");
      await expect(marks).toHaveCount(3);
      const centres = await marks.evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect()).map((box) => box.left + box.width / 2));
      return Math.max(...centres.map((centre) => Math.abs(centre - x)));
    };
    const minutes = (text) => {
      const [, hours, mins] = /(\d{2}):(\d{2})(?::\d{2})?$/.exec(text.trim()) || [];
      return Number(hours) * 60 + Number(mins);
    };
    const theChartsLabels = async () => {
      const texts = await scale.allTextContents();
      expect(texts.length).toBeGreaterThan(2);
      for (const text of texts) expect(minutes(text) % 5, text).toBe(0);
      const label = scale.nth(1);
      const box = await label.boundingBox();
      const chart = await plot.boundingBox();
      await page.mouse.move(box.x + box.width / 2, chart.y + chart.height / 2);
      const named = minutes((await label.textContent()) || "");
      await expect.poll(async () => {
        const gap = Math.abs(minutes((await power.locator(".legend-time").textContent()) || "") - named) % 1440;
        return Math.min(gap, 1440 - gap);
      }).toBeLessThanOrEqual(15);
      expect(await tracks.first().locator(".grid").count()).toBeGreaterThanOrEqual(texts.length);
      return texts;
    };

    await page.setViewportSize({ width: 1280, height: 2000 });
    await expect.poll(misplaced).toBe(false);
    const head = await states.locator("[data-lane] .head").first().boundingBox();
    const bar = await tracks.first().boundingBox();
    expect(bar.x - head.x).toBeGreaterThan(20);
    expect(head.x + head.width - (bar.x + bar.width)).toBeGreaterThan(20);
    const wide = await theChartsLabels();
    expect(await cursorOff(0.3)).toBeLessThan(1.5);
    const below = await temperature.locator(".u-over").boundingBox();
    await page.mouse.move(below.x + below.width * 0.7, below.y + below.height / 2);
    await expect(states.getByTestId("lane-cursor")).toHaveCount(3);
    const marks = await states.getByTestId("lane-cursor").evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().left + 0.5));
    for (const centre of marks) expect(Math.abs(centre - (below.x + below.width * 0.7))).toBeLessThan(1.5);
    await page.mouse.move(below.x + below.width * 0.5, below.y - 60);
    await expect(states.getByTestId("lane-cursor")).toHaveCount(0);

    await power.getByTestId("chart-zoom-in").click();
    await power.getByTestId("chart-zoom-in").click();
    await expect(power.getByTestId("chart-zoom-reset")).toBeVisible();
    await expect.poll(() => scale.allTextContents()).not.toEqual(wide);
    await expect.poll(misplaced).toBe(false);
    await theChartsLabels();
    expect(await cursorOff(0.6)).toBeLessThan(1.5);

    await power.getByTestId("chart-zoom-reset").click();
    await expect.poll(() => scale.allTextContents()).toEqual(wide);
    await page.setViewportSize({ width: 900, height: 2000 });
    await expect.poll(misplaced).toBe(false);
    expect(errors).toEqual([]);
  });

  test("the batteries view's states follow the temperature chart when the chart above it has nothing to draw, and the loaded data when neither has", async ({ page }) => {
    await shapeLive(page, withCells);
    let neither = false;
    await page.route("**/api/analytics/series**", async (route) => {
      const response = await route.fetch();
      const answer = await response.json();
      const empty = ["pv", "ac_charge", "battery", "output", "soc", "min_soc", "winter_target", ...(neither ? ["pack_temp:1", "pack_temp:2", "device_temp"] : [])];
      for (const id of empty) {
        if (Array.isArray(answer.series?.[id])) answer.series[id] = answer.series[id].map(() => null);
      }
      await route.fulfill({ response, json: answer });
    });
    await openModern(page, "#/analytics");
    await page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button", { name: "Battery", exact: true }).click();
    await page.getByRole("group", { name: "Measure" }).getByRole("button", { name: "Winter", exact: true }).click();
    const temperature = page.getByRole("region", { name: "Temperature", exact: true });
    await expect(temperature.locator(".u-over")).toBeVisible();
    await expect(page.getByTestId("analytics-chart").locator(".u-over")).toHaveCount(0);
    const states = page.getByTestId("battery-states");
    await expect(states.locator("[data-lane]")).toHaveCount(3);
    const misplaced = async () => {
      const chart = await temperature.locator(".u-over").boundingBox();
      const lanes = await states.locator("[data-lane] .track").evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect()).map((box) => [box.left, box.right]));
      return lanes.some(([left, right]) => Math.abs(left - chart.x) > 1 || Math.abs(right - (chart.x + chart.width)) > 1);
    };
    await expect.poll(misplaced).toBe(false);

    neither = true;
    await page.getByRole("button", { name: "6 h", exact: true }).click();
    await expect(temperature.locator(".u-over")).toHaveCount(0);
    await expect(states.locator("[data-lane]")).toHaveCount(3);
    const spansTheCard = async () => {
      const head = await states.locator("[data-lane] .head").first().boundingBox();
      const bar = await states.locator("[data-lane] .track").first().boundingBox();
      return Math.abs(bar.x - head.x) < 1 && Math.abs(bar.x + bar.width - (head.x + head.width)) < 1;
    };
    await expect.poll(spansTheCard).toBe(true);
  });

  test("the battery view shows every device at once, a line and a lane each, and one device when picked", async ({ page }) => {
    await shapeLive(page, withCells);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const views = page.getByTestId("analytics-view-block").locator(".seg").first();
    await expect(views.getByRole("button")).toHaveText(["Overview", "Grid", "Solar", "Consumers", "Battery"]);
    const [every] = await Promise.all([
      page.waitForRequest(seriesRead("/api/analytics/series", (params) => (params.get("series") || "").includes("@"))),
      views.getByRole("button", { name: "Battery", exact: true }).click(),
    ]);
    const asked = new URL(every.url()).searchParams;
    expect(asked.get("series")).toBe("battery@WR1,battery@WR2,heat_state@WR1,heat_state@WR2");
    expect(asked.has("devices")).toBe(false);
    const device = page.getByTestId("battery-device");
    await expect(device).toHaveValue("");
    await expect(device.locator("option")).toHaveText(["All devices", "WR1", "WR2"]);
    const chart = page.getByTestId("analytics-chart");
    await expect(chart.locator(".card-title")).toHaveText("Battery · Power");
    await expect(chart.locator(".card-sub")).toHaveText("From InfluxDB · each device's battery power, below zero while it charges");
    await expect(chart.locator(".legend-item")).toHaveText([/^WR1(Charge|Discharge|0)/, /^WR2(Charge|Discharge|0)/]);
    await expect(page.getByTestId("analytics-power-kpi").locator(".kpi-label")).toHaveText(["Battery charged · 24 h", "Battery discharged · 24 h"]);
    await expect(page.getByTestId("analytics-power-kpi").locator(".kpi-value")).toHaveText([/^\d+(\.\d+)?\s?kWh$/, /^\d+(\.\d+)?\s?kWh$/]);
    await expect(page.getByTestId("analytics-power-kpi").locator(".kpi-value").first()).not.toHaveText(/^0(\.0)?\s?kWh$/);
    const states = page.getByTestId("battery-states");
    await expect(states.getByTestId("state-lanes")).toBeVisible();
    await expect(states.locator("[data-lane] .name")).toHaveText([/^Heating · WR1/, /^Heating · WR2/]);

    const measures = page.getByRole("group", { name: "Measure" });
    const [warmest] = await Promise.all([
      page.waitForRequest(seriesRead("/api/analytics/series", (params) => (params.get("series") || "").startsWith("pack_temp_max@"))),
      measures.getByRole("button", { name: "Temperature", exact: true }).click(),
    ]);
    expect(new URL(warmest.url()).searchParams.get("series")).toBe("pack_temp_max@WR1,pack_temp_max@WR2,heat_state@WR1,heat_state@WR2");
    await expect(chart.locator(".legend-item")).toHaveText([/^WR1.*°C$/, /^WR2.*°C$/]);
    await expect(page.getByTestId("analytics-temperature-kpi").locator(".kpi-label")).toHaveText(["Warmest pack · 24 h"]);
    await expect(page.getByTestId("analytics-temperature-kpi").locator(".kpi-value")).toHaveText(/^-?\d+\.\d\s°C$/);
    const [charge] = await Promise.all([
      page.waitForRequest(seriesRead("/api/analytics/series", (params) => (params.get("series") || "").startsWith("soc@"))),
      measures.getByRole("button", { name: "State of charge", exact: true }).click(),
    ]);
    expect(new URL(charge.url()).searchParams.get("series")).toMatch(/^soc@WR1,soc@WR2,/);
    await expect(page.getByTestId("analytics-charge-kpi").locator(".kpi-label")).toHaveText(["Emptiest device · 24 h", "Fullest device · 24 h"]);
    await measures.getByRole("button", { name: "Temperature", exact: true }).click();
    await page.getByRole("group", { name: "Detail" }).getByRole("button", { name: "Expert", exact: true }).click();
    await expect(page.getByRole("group", { name: "Overlays" }).getByRole("button")).toHaveText(["State of charge"]);

    await measures.getByRole("button", { name: "Winter", exact: true }).click();
    await expect(device.locator("option")).toHaveText(["WR1", "WR2"]);
    await expect(device).toHaveValue("WR1");
    await measures.getByRole("button", { name: "Power", exact: true }).click();
    await expect(device).toHaveValue("");

    const [one] = await Promise.all([
      page.waitForRequest(seriesRead("/api/analytics/series", (params) => params.get("devices") === "WR2")),
      device.selectOption("WR2"),
    ]);
    expect(new URL(one.url()).searchParams.get("series")).toMatch(/^pack_power:1,pack_power:2,battery,/);
    await expect(chart.locator(".legend-item").last()).toHaveText(/^Battery/);
  });

  test("the batteries view draws each pack's power below zero while it charges, as the battery, and in Expert its voltage beside the device's and its current", async ({ page }) => {
    await shapeLive(page, withCells);
    await cellSeries(page, "/api/analytics/series");
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const measures = page.getByRole("group", { name: "Measure" });
    const chart = page.getByTestId("analytics-chart");
    const kpis = (id) => page.getByTestId(`analytics-${id}-kpi`);
    const power = await oneDevice(page, "WR2", "Power", (params) => (params.get("series") || "").startsWith("pack_power"));
    expect(new URL(power.url()).searchParams.get("series")).toBe("pack_power:1,pack_power:2,battery,heat_state");
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 1Charge 300 W", "Pack 2Discharge 100 W", "BatteryCharge 50 W"]);
    await expect(chart.locator(".card-title")).toHaveText("Battery · Power");
    await expect(page.locator(".card-sub").filter({ hasText: "each pack's" })).toHaveText("From InfluxDB · the battery's power and each pack's, below zero while it charges");
    await expect(kpis("power").locator(".kpi-label")).toHaveText(["Battery charged · 24 h", "Battery discharged · 24 h"]);

    await page.getByRole("group", { name: "Detail" }).getByRole("button", { name: "Expert", exact: true }).click();
    const [voltage] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").startsWith("pack_voltage"))),
      measures.getByRole("button", { name: "Voltage", exact: true }).click(),
    ]);
    expect(new URL(voltage.url()).searchParams.get("series")).toBe("pack_voltage:1,pack_voltage:2,device_voltage,heat_state,low_temp,ac_input,winter_hold,derate,error_flag");
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 147.60 V", "Pack 247.70 V", "Device47.80 V"]);
    await expect(kpis("voltage").locator(".kpi-label")).toHaveText(["Lowest pack voltage · 24 h", "Highest pack voltage · 24 h"]);
    await expect(kpis("voltage").locator(".kpi-value")).toHaveText(["47.60 V", "47.70 V"]);

    const [current] = await Promise.all([
      page.waitForRequest(batteryRead((params) => (params.get("series") || "").startsWith("pack_current"))),
      measures.getByRole("button", { name: "Current", exact: true }).click(),
    ]);
    expect(new URL(current.url()).searchParams.get("series")).toBe("pack_current:1,pack_current:2,heat_state,low_temp,ac_input,winter_hold,derate,error_flag");
    await expect(chart.locator(".legend-item")).toHaveText(["Pack 1Charge 6.2 A", "Pack 2Discharge 2.1 A"]);
    await expect(kpis("current").locator(".kpi-value")).toHaveText(["2.1 A", "6.2 A"]);
    await expect(kpis("power")).toHaveCount(0);
  });
});

const ANALYTICS_VIEWS = [
  { label: "Grid", series: ["grid", "home", "ac_charge"], legend: ["Grid", "Home use", "AC charging"], kpis: ["Grid import", "Grid export", "Home use", "AC charging"] },
  { label: "Solar", series: ["pv", "output"], legend: ["Solar", "Output"], kpis: ["Solar", "Solar peak", "Output"] },
  { label: "Overview", series: ["pv", "output", "battery"], legend: ["Solar", "Output", "Battery"], kpis: ["Solar", "Output", "Battery charged", "Battery discharged"] },
];
const analyticsRead = (check = () => true) => seriesRead("/api/analytics/series", check);
const startsWith = (labels) => labels.map((label) => new RegExp(`^${label}`));

test.describe("Modern dashboard views: analytics @smoke", () => {
  const spanning = (page, answers) => page.route("**/api/analytics/series**", (route) => {
    answers.count += 1;
    const params = new URL(route.request().url()).searchParams;
    const ids = (params.get("series") || "").split(",").filter(Boolean);
    const now = Math.floor(Date.now() / 1000) + answers.count;
    const start = params.has("start") ? Number(params.get("start")) : now - 86400;
    const end = params.has("end") ? Number(params.get("end")) : now;
    const iso = (seconds) => new Date(seconds * 1000).toISOString();
    const series = Object.fromEntries(ids.map((id) => [id, [answers.count, answers.count]]));
    return route.fulfill({ json: { available: true, source: "influxdb", start: iso(start), end: iso(end), time: [now - 120, now - 60], series, meta: {} } });
  });

  test("the chart spans the range the answer names, so zooming in reads a window inside it rather than inside the data", async ({ page }) => {
    const answers = { count: 0 };
    await spanning(page, answers);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const [zoomed] = await Promise.all([
      page.waitForRequest(analyticsRead((params) => params.has("start"))),
      page.getByRole("button", { name: "Zoom in" }).first().click(),
    ]);
    const params = new URL(zoomed.url()).searchParams;
    expect(Number(params.get("end")) - Number(params.get("start"))).toBeGreaterThan(3600);
    expect(Number(params.get("start"))).toBeLessThan(Date.now() / 1000 - 3600);
  });

  test("a browser clock behind the server's still shows the latest point the answer holds", async ({ page }) => {
    await page.clock.install({ time: Date.now() - 3_600_000 });
    const answers = { count: 0 };
    await spanning(page, answers);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    await expect(page.getByRole("region", { name: "Overview", exact: true }).locator(".legend-item").first()).toContainText(new RegExp(`${answers.count}\\sW`));
  });

  test("a refresh draws into the same chart, though every answer names a later end", async ({ page }) => {
    await page.clock.install();
    const answers = { count: 0 };
    await spanning(page, answers);
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const plot = await page.locator(".chart .uplot").first().elementHandle();
    const before = answers.count;
    await page.clock.fastForward(31_000);
    await expect.poll(() => answers.count).toBeGreaterThan(before);
    await expect(page.getByRole("region", { name: "Overview", exact: true }).locator(".legend-item").first()).toContainText(new RegExp(`${answers.count}\\sW`));
    expect(await plot.evaluate((element) => element.isConnected)).toBe(true);
  });

  test("each view reads its own series and names its chart, legend and tiles", async ({ page }) => {
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const views = page.getByTestId("analytics-view-block").locator(".seg");
    for (const view of ANALYTICS_VIEWS) {
      const [asked] = await Promise.all([
        page.waitForRequest(analyticsRead((params) => params.get("series") === view.series.join(","))),
        views.getByRole("button", { name: view.label, exact: true }).click(),
      ]);
      expect(new URL(asked.url()).searchParams.get("range")).toBe("24h");
      const chart = page.getByRole("region", { name: view.label, exact: true });
      await expect(chart.locator(".legend-item")).toHaveText(startsWith(view.legend));
      await expect(page.locator(".kpi-label")).toHaveText([...view.kpis.map((kpi) => `${kpi} · 24 h`), "Current state of charge", "Runtime role"]);
      await expect(views.getByRole("button", { name: view.label, exact: true })).toHaveAttribute("aria-pressed", "true");
    }
  });

  test("one device's analytics are asked for that device, with its own state of charge, and all devices again", async ({ page }) => {
    await page.route("**/api/analytics/series**", (route) => {
      const one = new URL(route.request().url()).searchParams.get("devices");
      const now = Math.floor(Date.now() / 1000);
      const solar = one === "WR1" ? 111 : 888;
      return route.fulfill({ json: { available: true, time: [now - 120, now - 60], series: { pv: [solar, solar], output: [0, 0], battery: [0, 0] } } });
    });
    await openModern(page, "#/analytics");
    await page.getByRole("button", { name: "Table" }).click();
    const firstSolar = page.locator("table.data tbody tr").first().locator("td").nth(1);
    const soc = page.locator(".kpi").filter({ hasText: "Current state of charge" }).locator(".kpi-value");
    await expect(firstSolar).toHaveText("888 W");
    await expect(soc).toHaveText("60%");
    const pick = page.getByRole("combobox", { name: "Device" });
    const [one] = await Promise.all([page.waitForRequest(analyticsRead((params) => params.has("devices"))), pick.selectOption("WR1")]);
    expect(new URL(one.url()).searchParams.get("devices")).toBe("WR1");
    await expect(firstSolar).toHaveText("111 W");
    await expect(soc).toHaveText("62%");
    const [all] = await Promise.all([page.waitForRequest(analyticsRead()), pick.selectOption("")]);
    expect(new URL(all.url()).searchParams.has("devices")).toBe(false);
    await expect(firstSolar).toHaveText("888 W");
    await expect(soc).toHaveText("60%");
  });

  test("an overlay is asked for with the view's series, drawn dashed in the legend, and dropped again", async ({ page }) => {
    await openModern(page, "#/analytics");
    await expect(page.locator(".chart .u-over")).toBeVisible();
    const overlays = page.getByRole("group", { name: "Overlays" });
    const legend = page.locator(".legend-item");
    let series = ["pv", "output", "battery"];
    for (const [label, id] of [["EMS target", "target"], ["Grid", "grid"], ["AC charging", "ac_charge"]]) {
      series = [...series, id];
      const [asked] = await Promise.all([
        page.waitForRequest(analyticsRead((params) => params.get("series") === series.join(","))),
        overlays.getByRole("button", { name: label, exact: true }).click(),
      ]);
      expect(new URL(asked.url()).searchParams.get("range")).toBe("24h");
      await expect(overlays.getByRole("button", { name: label, exact: true })).toHaveAttribute("aria-pressed", "true");
      await expect(legend.filter({ hasText: label }).locator("i")).toHaveClass(/dash/);
    }
    await expect(legend.filter({ hasText: "Solar" }).locator("i")).not.toHaveClass(/dash/);

    await page.getByTestId("analytics-view-block").locator(".seg").getByRole("button", { name: "Grid", exact: true }).click();
    await expect(page.getByRole("region", { name: "Grid", exact: true })).toBeVisible();
    await expect(legend.filter({ hasText: /^Grid/ }).locator("i")).not.toHaveClass(/dash/);
    await expect(legend.filter({ hasText: "EMS target" }).locator("i")).toHaveClass(/dash/);
    await page.getByTestId("analytics-view-block").locator(".seg").getByRole("button", { name: "Overview", exact: true }).click();

    const [dropped] = await Promise.all([
      page.waitForRequest(analyticsRead((params) => params.get("series") === "pv,output,battery,grid,ac_charge")),
      overlays.getByRole("button", { name: "EMS target", exact: true }).click(),
    ]);
    expect(new URL(dropped.url()).searchParams.get("series")).not.toContain("target");
    await expect(legend.filter({ hasText: "EMS target" })).toHaveCount(0);
    await expect(overlays.getByRole("button", { name: "EMS target", exact: true })).toHaveAttribute("aria-pressed", "false");
  });

  test.describe("in a browser in Berlin", () => {
    test.use({ timezoneId: "Europe/Berlin" });

    test("a custom range is read from its start to its end in the browser's own time, and a range button reads that range again", async ({ page }) => {
      await openModern(page, "#/analytics");
      await expect(page.locator(".chart .u-over")).toBeVisible();
      const from = "2026-10-19T00:00";
      const to = "2026-10-22T12:00";
      await page.getByRole("textbox", { name: "From", exact: true }).fill(from);
      await page.getByRole("textbox", { name: "To", exact: true }).fill(to);
      const [custom] = await Promise.all([
        page.waitForRequest(analyticsRead((params) => params.has("start"))),
        page.getByRole("button", { name: "Apply", exact: true }).click(),
      ]);
      const params = new URL(custom.url()).searchParams;
      expect([Number(params.get("start")), Number(params.get("end"))]).toEqual([Date.UTC(2026, 9, 18, 22) / 1000, Date.UTC(2026, 9, 22, 10) / 1000]);
      expect(params.has("range")).toBe(false);
      const ranges = page.getByTestId("analytics-range-block").locator(".seg").getByRole("button");
      for (const button of await ranges.all()) await expect(button).toHaveAttribute("aria-pressed", "false");

      const [back] = await Promise.all([
        page.waitForRequest(analyticsRead((params) => params.get("range") === "7d")),
        page.getByRole("button", { name: "7 d", exact: true }).click(),
      ]);
      expect(new URL(back.url()).searchParams.has("start")).toBe(false);
      await expect(page.getByRole("button", { name: "7 d", exact: true })).toHaveAttribute("aria-pressed", "true");
    });
  });
});

test.describe("Modern dashboard views: energy @smoke", () => {
  test("Basic lists savings, self-sufficiency, solar and home use, and Expert goes on from there with AC charging", async ({ page }) => {
    await shapeLive(page, (body) => {
      withAcCharging(body);
      const stats = body.energy_stats;
      for (const month of stats.monthly_current_year || []) month.ratios = { self_sufficiency: 0.5 };
      Object.assign(stats.today, { ratios: { self_sufficiency: 0.54 }, channels: { pv_yield: { kwh: 4.4 }, home_consumption: { kwh: 5.7 } }, coverage: {} });
      stats.best_day = {
        ...stats.best_day,
        ratios: { self_sufficiency: null },
        channels: { pv_yield: { kwh: 3.1 }, home_consumption: { kwh: 0 } },
        coverage: { home_consumption: "none" },
      };
    });
    await pinTheDay(page, DOCS_SHOT_TIME);
    await openModern(page, "#/energy");
    const today = page.getByTestId("energy-periods").getByRole("region", { name: "Today" }).locator(".energy-facts dt");
    const basic = ["Savings", "Self-sufficiency", "Solar", "Home use"];
    await expect(today).toHaveText(basic);
    await expect(page.getByTestId("month-detail").locator(".energy-facts dt").first()).toHaveText("Savings");
    await expect(page.locator(".energy-facts dt", { hasText: "AC charging" })).toHaveCount(0);
    const bestDay = page.getByTestId("energy-periods").getByRole("region", { name: "Best day" }).locator(".energy-facts dt");
    await expect(bestDay).toHaveText(["Savings", "Solar"]);
    await page.getByRole("button", { name: "Table" }).click();
    await expect(page.locator("table.data thead th")).toHaveText(["Month", "Output", ...basic, "Data"]);

    await page.getByRole("button", { name: "Expert" }).click();
    await expect(today.nth(basic.length)).toHaveText("AC charging");
    for (const [index, label] of basic.entries()) {
      await expect(today.nth(index)).toHaveText(label);
      await expect(bestDay.nth(index)).toHaveText(label);
    }
    await page.locator('aside.sidebar a[data-page="analytics"]').click();
    await page.locator('aside.sidebar a[data-page="energy"]').click();
    await expect(today.nth(basic.length)).toHaveText("AC charging");
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(today.nth(basic.length)).toHaveText("AC charging");
    await expect(page.getByRole("button", { name: "Expert" })).toHaveAttribute("aria-pressed", "true");
  });
});

test.describe("Modern dashboard views: density and animation @smoke", () => {
  test("Compact tightens the page, and the choice survives a reload", async ({ page }) => {
    await openModern(page, "#/overview");
    const root = page.locator("html");
    const card = page.locator(".card").first();
    const padding = () => card.evaluate((node) => parseFloat(getComputedStyle(node).paddingTop));
    await expect(root).toHaveAttribute("data-density", "normal");
    const roomy = await padding();
    await page.getByTestId("appearance-button").first().click();
    const density = page.getByTestId("appearance").getByRole("group", { name: "Density" });
    await density.getByRole("button", { name: "Compact", exact: true }).click();
    await expect(root).toHaveAttribute("data-density", "compact");
    await expect.poll(padding).toBeLessThan(roomy);

    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(root).toHaveAttribute("data-density", "compact");
    await expect.poll(padding).toBeLessThan(roomy);
  });

  test("the flow moves at the installation's animation mode: reduced at half the speed, off not at all, nor where the reader asks for less motion", async ({ page }) => {
    let mode = "normal";
    await page.route("**/api/ui-config", async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), animation_mode: mode } });
    });
    await shapeLive(page, () => {});
    const rates = () =>
      page.getByTestId("energy-flow").locator("[data-run]").evaluateAll((runs) =>
        Object.fromEntries(
          runs.flatMap((run, runIndex) =>
            [...run.querySelectorAll(".dashes")].map((dash, index) => [`${runIndex}:${run.dataset.run}:${index}`, dash.getAnimations()[0]?.playbackRate ?? null]),
          ),
        ),
      );
    const moving = async () => {
      const values = Object.values(await rates());
      return values.length > 0 && values.every((rate) => rate > 0);
    };
    const still = async () => Object.values(await rates()).every((rate) => rate === null);

    await openModern(page, "#/overview");
    await expect.poll(moving).toBe(true);
    const normal = await rates();
    await expect(page.locator("html")).toHaveAttribute("data-motion", "on");

    mode = "reduced";
    await page.reload({ waitUntil: "domcontentloaded" });
    const halved = Object.fromEntries(Object.keys(normal).map((key) => [key, 2]));
    await expect
      .poll(async () => {
        const now = await rates();
        return Object.fromEntries(Object.keys({ ...normal, ...now }).map((key) => [key, now[key] > 0 && normal[key] > 0 ? Number((normal[key] / now[key]).toFixed(3)) : null]));
      })
      .toEqual(halved);

    mode = "off";
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("data-motion", "off");
    await expect(page.getByTestId("energy-flow").locator("[data-run] .dashes").first()).toBeAttached();
    await expect.poll(still).toBe(true);
    await page.getByTestId("appearance-button").first().click();
    await expect(page.getByTestId("appearance")).toContainText("Animation is switched off for this installation.");

    mode = "normal";
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("data-motion", "off");
    await expect(page.getByTestId("energy-flow").locator("[data-run] .dashes").first()).toBeAttached();
    await expect.poll(still).toBe(true);
  });
});

/**
 * The energy labels fit where they stand, in every language and at the widths
 * where the cards change their columns and just beside them: a fact row keeps
 * its label and its value on one line, an Analytics KPI label stays on one
 * line, and the status tiles, device cards, grid meter and flow keep every
 * line whole: not cut off, and not broken onto a second line.
 */
test.describe("Modern dashboard views: labels fit @smoke", () => {
  const LANGUAGES = ["en", "de", "nl", "fr"];
  const WIDTHS = [1920, 1440, 1300, 1225, 960, 905, 640, 632, 390, 360];

  async function inLanguage(page, hash, lang) {
    await openModern(page, hash);
    await page.evaluate((code) => {
      localStorage.setItem("ems-modern.lang", code);
      localStorage.setItem("ems-modern.energyDetail", "expert");
    }, lang);
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("lang", lang);
  }

  const brokenFacts = (page) => page.locator(".energy-facts > div").evaluateAll((rows) => rows.flatMap((row) => {
    const [label, value] = [row.querySelector("dt"), row.querySelector("dd")];
    const line = parseFloat(getComputedStyle(label).fontSize) * 1.7;
    const end = row.getBoundingClientRect().right;
    const fits = label.getBoundingClientRect().height <= line && value.getBoundingClientRect().height <= line && value.getBoundingClientRect().right <= end + 0.5;
    return fits ? [] : [label.textContent.trim()];
  }));
  const broken = (locator) => locator.evaluateAll((elements) => elements.flatMap((element) => {
    let lines = 1;
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const range = document.createRange();
      range.selectNodeContents(node);
      const tops = [...range.getClientRects()].filter((rect) => rect.width > 0).map((rect) => rect.top).sort((a, b) => a - b);
      lines = Math.max(lines, tops.filter((top, index) => index === 0 || top - tops[index - 1] > 4).length);
    }
    return lines > 1 || element.scrollWidth > element.clientWidth + 1 ? [element.textContent.trim()] : [];
  }));

  test("every energy fact keeps its label and its value on one line", async ({ page }) => {
    await shapeLive(page, withAcCharging);
    for (const lang of LANGUAGES) {
      await inLanguage(page, "#/energy", lang);
      await expect(page.getByTestId("energy-periods").locator(".energy-facts > div")).not.toHaveCount(0);
      await expect(page.locator(".energy-facts dt .c-grid").first()).toBeVisible();
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 900 });
        expect(await brokenFacts(page), `${lang} at ${width} px`).toEqual([]);
      }
    }
  });

  for (const lang of LANGUAGES) {
    test(`every Analytics KPI label stays on one line: ${lang}`, async ({ page }) => {
      test.slow();
      await inLanguage(page, "#/analytics", lang);
      const views = page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button");
      await expect(views).toHaveCount(5);
      for (let index = 0; index < await views.count(); index += 1) {
        await views.nth(index).click();
        await expect(page.locator(".kpi-label").first()).toBeVisible();
        if (await page.getByTestId("battery-controls").count()) continue;
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 900 });
          expect(await broken(page.locator(".kpi-label")), `${lang}, view ${index}, at ${width} px`).toEqual([]);
        }
      }
    });

    test(`every batteries KPI label stays on one line, Expert's measures too: ${lang}`, async ({ page }) => {
      test.slow();
      await shapeLive(page, withCells);
      await cellSeries(page, "/api/analytics/series");
      await inLanguage(page, "#/analytics", lang);
      await expect(page.locator(".kpi-label").first()).toBeVisible();
      await page.getByTestId("analytics-view-block").locator(".seg").first().getByRole("button").last().click();
      const controls = page.getByTestId("battery-controls");
      await expect(controls).toBeVisible();
      await controls.locator(".detail").getByRole("button").last().click();
      const measures = controls.locator(".seg").first().getByRole("button");
      await expect(measures).toHaveCount(8);
      for (let measure = 0; measure < await measures.count(); measure += 1) {
        await measures.nth(measure).click();
        await expect(page.locator(".kpi-label").first()).toBeVisible();
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 900 });
          expect(await broken(page.locator(".kpi-label")), `${lang}, measure ${measure}, at ${width} px`).toEqual([]);
        }
      }
    });
  }

  const offline = (count) => (body) => {
    Object.values(body.devices || {}).slice(0, count).forEach((device) => { device.online = false; });
  };
  const STATES = {
    "all normal": { level: "ok", shape: () => {} },
    "control off": { level: "paused", shape: (body) => { body.controller = { ...body.controller, enabled: false }; } },
    "grid meter offline": { level: "fault", shape: (body) => { body.grid_power_valid = false; } },
    "every device offline": { level: "fault", shape: offline(Infinity) },
    "device power not valid": { level: "attention", shape: (body) => { body.device_power_valid = false; } },
    "one device offline": { level: "attention", shape: offline(1) },
  };
  test("with the control off a fault still says so: the grid meter offline, and Control off beneath it", async ({ page }) => {
    await shapeLive(page, (body) => {
      body.grid_power_valid = false;
      body.controller = { ...body.controller, enabled: false };
    });
    await inLanguage(page, "#/overview", "en");
    const tile = page.getByTestId("kpi-status");
    await expect(tile).toHaveAttribute("data-level", "fault");
    await expect(tile.locator(".kpi-value")).toHaveText("Grid meter offline");
    await expect(tile.locator(".kpi-meta")).toContainText("Control off");
    await expect(tile.locator(".kpi-meta")).not.toContainText("EMS regulating");
  });

  for (const [state, { level, shape }] of Object.entries(STATES)) {
    test(`the status tiles and the energy flow keep every line whole: ${state}`, async ({ page }) => {
      await shapeLive(page, shape);
      for (const lang of LANGUAGES) {
        await inLanguage(page, "#/overview", lang);
        await expect(page.getByTestId("kpi-status")).toHaveAttribute("data-level", level);
        await expect(page.locator('[data-testid="energy-flow"] [data-node="grid"] .node-label')).toHaveText(/^\S+ · \S/);
        const lines = page.locator('[data-testid^="kpi-"] :is(.kpi-label, .kpi-value, .kpi-meta), [data-testid="energy-flow"] :is(.node-label, .hub-label)');
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 900 });
          expect(await broken(lines), `${lang} at ${width} px`).toEqual([]);
        }
      }
    });
  }

  test("the per-device flow keeps a battery without a figure on one line", async ({ page }) => {
    await shapeLive(page, withoutBatteryFigures);
    for (const lang of LANGUAGES) {
      await inLanguage(page, "#/devices", lang);
      const lines = page.locator('[data-testid="energy-flow"] :is(.node-label, .soc-value)');
      await expect(lines.filter({ hasText: "—" })).toHaveCount(1);
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 900 });
        expect(await broken(lines), `${lang} at ${width} px`).toEqual([]);
      }
    }
  });

  test("a device card with several packs keeps every pack figure and its diagnosis whole", async ({ page }) => {
    test.slow();
    await shapeLive(page, (body) => {
      body.devices.WR1.battery_packs = [{ pack: 1, soc: 61, cell_min_v: 3.17, cell_max_v: 3.18, power_w: 30, state: 1, temp_c: 13 }];
      body.devices.WR2.battery_packs = [
        { pack: 1, soc: 30, cell_min_v: 3.2, cell_max_v: 3.22, power_w: 30, state: 1, temp_c: -1.5, voltage_v: 47.6, current_a: 0.6 },
        { pack: 2, soc: 70, cell_min_v: 3.3, cell_max_v: 3.33, power_w: 10, state: 2, temp_c: 25, voltage_v: 47.95, current_a: -12.5 },
      ];
      Object.assign(body.devices.WR2, {
        heat_state: 1, low_temp: 1, derate: 1, error_flag: 1, voltage_v: 47.88, battery_power_w: -1250,
        remain_minutes: 2950, rssi: -61, charge_avail_w: 1200, discharge_avail_w: 1200,
      });
    });
    for (const lang of LANGUAGES) {
      await inLanguage(page, "#/devices", lang);
      await expect(page.getByTestId("device-cells")).toHaveCount(1);
      await expect(page.getByTestId("device-diagnosis")).not.toHaveCount(0);
      await expect(page.locator('[data-device="WR2"] [data-testid="device-diagnosis"] summary .warn')).toHaveText(/ · 2 /);
      await page.locator('[data-testid="device-card"] details').evaluateAll((blocks) => blocks.forEach((block) => { block.open = true; }));
      const lines = page.locator('[data-testid="device-card"] :is(.fact-label .ellipsis, .fact-value, .fact-note, summary, .states .pill)');
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 900 });
        expect(await broken(lines), `${lang} at ${width} px`).toEqual([]);
      }
    }
  });

  for (const scenario of ["ac-charging", "firmware-status"]) {
    test(`the device cards, the grid meter and the flow keep every line whole: ${scenario}`, async ({ page, baseURL }) => {
      await page.context().addCookies([{ name: "ems-preview-scenario", value: scenario, url: baseURL }]);
      for (const lang of LANGUAGES) {
        await inLanguage(page, "#/devices", lang);
        await expect(page.getByTestId("device-card")).not.toHaveCount(0);
        await page.locator('[data-testid="device-card"] details').evaluateAll((blocks) => blocks.forEach((block) => { block.open = true; }));
        const lines = page.locator('[data-testid="device-card"] :is(.fact-label .ellipsis, .fact-value), [data-testid="grid-meter"] :is(.name, .fact-label .ellipsis, .fact-value), [data-testid="energy-flow"] :is(.node-label, .hub-label, .soc-value)');
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 900 });
          expect(await broken(lines), `${lang} at ${width} px`).toEqual([]);
        }
      }
    });
  }
});

/**
 * The zoom buttons sit in the legend row above a chart. uPlot paints the y
 * axis on the canvas, so the buttons are clear of its labels exactly when they
 * end above the canvas -- zoomed or not, with Reset zoom beside them.
 */
async function zoomButtonsEndAboveTheChart(card) {
  const boxes = await card.evaluate((element) => {
    const zoom = element.querySelector(".legend .zoom").getBoundingClientRect();
    const canvas = element.querySelector(".chart canvas").getBoundingClientRect();
    return { zoomBottom: zoom.bottom, canvasTop: canvas.top };
  });
  expect(boxes.zoomBottom, JSON.stringify(boxes)).toBeLessThanOrEqual(boxes.canvasTop);
}

test.describe("Modern dashboard views: chart controls keep clear of the axis @smoke", () => {
  for (const [name, hash] of [
    ["analytics", "#/analytics"],
    ["history", "#/devices"],
  ]) {
    test(`the ${name} chart's zoom buttons end above its canvas, zoomed or not`, async ({ page }) => {
      await openModern(page, hash);
      const card = page.locator(".card", { has: page.getByTestId("chart-zoom-in") }).first();
      await expect(card.locator(".chart canvas").first()).toBeVisible();
      await zoomButtonsEndAboveTheChart(card);
      await card.getByTestId("chart-zoom-in").click();
      await expect(card.getByTestId("chart-zoom-reset")).toBeVisible();
      await zoomButtonsEndAboveTheChart(card);
    });
  }
});

test.describe("Modern dashboard views: energy cards in one row @smoke", () => {
  test("cards side by side start their facts at the same height in Expert, however many facts each has", async ({ page }) => {
    await shapeLive(page, (body) => {
      withAcCharging(body);
      const stats = body.energy_stats;
      stats.best_day = { ...stats.best_day, ratios: { self_sufficiency: null }, channels: { pv_yield: { kwh: 3.1 }, home_consumption: { kwh: 0 } }, coverage: { home_consumption: "none" } };
    });
    await pinTheDay(page, DOCS_SHOT_TIME);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await openModern(page, "#/energy");
    await page.getByRole("button", { name: "Expert" }).click();
    const regions = page.getByTestId("energy-periods").getByRole("region");
    await expect(regions.first().locator(".energy-facts dt").first()).toBeVisible();
    const cards = await regions.evaluateAll((elements) =>
      elements.map((element) => ({
        top: Math.round(element.getBoundingClientRect().top),
        facts: element.querySelector(".energy-facts")?.getBoundingClientRect().top ?? -1,
        count: element.querySelectorAll(".energy-facts dt").length,
      })),
    );
    const rows = new Map();
    for (const card of cards) rows.set(card.top, [...(rows.get(card.top) || []), card]);
    const shared = [...rows.values()].filter((row) => row.length > 1 && new Set(row.map((card) => card.count)).size > 1);
    expect(shared.length, JSON.stringify(cards)).toBeGreaterThan(0);
    for (const row of shared) {
      const starts = row.map((card) => card.facts);
      expect(Math.max(...starts) - Math.min(...starts), JSON.stringify(row)).toBeLessThan(4);
    }
  });
});

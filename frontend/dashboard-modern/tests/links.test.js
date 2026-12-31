// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { cardLinks, deviceLinks } from "../src/lib/links.js";

test("only a web page with a host and no password becomes a device's link", () => {
  const links = deviceLinks({
    devices: {
      WR1: { inverter: " http://192.168.1.100/ ", battery: "javascript:alert(1)" },
      Venus: { inverter: "", battery: "https://192.168.1.80:8443/" },
      Secret: { inverter: "http://admin:pw@192.168.1.5/", battery: "ftp://192.168.1.5/" },
      Odd: "http://192.168.1.7/",
    },
    grid: "HTTP://192.168.1.3/",
  });

  assert.deepEqual({ ...links.devices }, {
    WR1: { inverter: "http://192.168.1.100/", battery: "" },
    Venus: { inverter: "", battery: "https://192.168.1.80:8443/" },
  });
  assert.equal(links.grid, "HTTP://192.168.1.3/");
  assert.equal(Object.getPrototypeOf(links.devices), null);
  const named = deviceLinks(JSON.parse('{"devices": {"__proto__": {"inverter": "http://192.168.1.9/"}}}'));
  assert.deepEqual(Object.getOwnPropertyDescriptor(named.devices, "__proto__").value, { inverter: "http://192.168.1.9/", battery: "" });
  assert.equal(Object.getPrototypeOf(named.devices), null);
  assert.deepEqual({ ...deviceLinks(undefined).devices }, {});
  assert.equal(deviceLinks({ devices: [], grid: 5 }).grid, "");
});

test("a card opens the inverter's page from its head and the battery's from its battery part", () => {
  const both = { inverter: "http://a/", battery: "http://a/" };
  const own = { inverter: "http://a/", battery: "http://b/" };
  const batteryOnly = { inverter: "", battery: "http://b/" };

  assert.deepEqual(cardLinks(both, true), { head: "http://a/", battery: "" });
  assert.deepEqual(cardLinks(own, true), { head: "http://a/", battery: "http://b/" });
  assert.deepEqual(cardLinks(batteryOnly, true), { head: "", battery: "http://b/" });
  assert.deepEqual(cardLinks(batteryOnly, false), { head: "http://b/", battery: "" });
  assert.deepEqual(cardLinks(own, false), { head: "http://a/", battery: "" });
  assert.deepEqual(cardLinks(undefined, true), { head: "", battery: "" });
});

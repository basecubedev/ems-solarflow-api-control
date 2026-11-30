// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared drivers for the appliance browser suites. Kept out of a spec file so
// importing them does not register that file's tests as well.
import { expect, APIRequestContext } from "@playwright/test";

export const PASSWORD = "appliance-secret-1";
export const PUBLIC_KEY =
  "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIl8UiJHP3y4t+H+uVmVWcN/BNvqHg2f6urH8+puRXdf " +
  "appliance-test@example.invalid";

export async function resetAppliance(request: APIRequestContext, options: object = {}) {
  const response = await request.post("/api/test/reset", { data: options });
  expect(response.ok()).toBeTruthy();
}

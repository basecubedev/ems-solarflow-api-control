// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { installDemo, showFailure } from "./demo.js";

installDemo().then(
  () => import("../dashboard-modern/src/main.js"),
  () => showFailure(),
);

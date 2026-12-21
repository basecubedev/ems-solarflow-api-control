// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { createPageSet } from "../../../shared/shell/pages.js";

export { swapPinned } from "../../../shared/shell/pages.js";

/** The fixed navigation; "guide" names each page's chapter of the user guide (shared/lib/guides.js), which Help in the top bar opens. */
export const PAGES = Object.freeze([
  { id: "overview", icon: "layout-dashboard", group: "main", guide: "dashboard.overview" },
  { id: "devices", icon: "cpu", group: "main", guide: "dashboard.devices" },
  { id: "consumers", icon: "plug-zap", group: "main", guide: "dashboard.consumers" },
  { id: "energy", icon: "chart-column", group: "main", guide: "dashboard.energy" },
  { id: "analytics", icon: "chart-spline", group: "main", guide: "dashboard.analytics" },
  { id: "forecast", icon: "cloud-sun", group: "main", guide: "dashboard.forecast" },
  { id: "control", icon: "sliders-horizontal", group: "main", guide: "dashboard.control" },
  { id: "schedule", icon: "calendar-clock", group: "main", operator: true, guide: "dashboard.schedule" },
  { id: "diagnose", icon: "stethoscope", group: "system", operator: true, guide: "dashboard.diagnose" },
  { id: "logs", icon: "scroll-text", group: "system", operator: true, guide: "dashboard.logs" },
  { id: "maintenance", icon: "wrench", group: "system", operator: true, guide: "dashboard.maintenance" },
  { id: "about", icon: "info", group: "system", shortLabel: "nav.about.short", guide: "dashboard.about", hidden: true },
]);

/** The four pages a phone's bar holds until the reader picks their own. */
export const MOBILE_PAGES = Object.freeze(["overview", "devices", "energy", "control"]);

export const pageSet = createPageSet({
  pages: PAGES,
  groups: [{ id: "main" }, { id: "system", label: "nav.system" }],
  mobile: MOBILE_PAGES,
});

export const { pinnedPages, pageById } = pageSet;

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { DOCS_SITE } from "./about.js";

/**
 * Where the user guide explains a part of the app: one topic to one page of
 * docs/, with the heading's anchor where a section of a page is meant. A page
 * of each app names its topic in its ``guide`` field, a card in its ``guide``
 * prop, a feature of the settings by its id. tests/test_docs_in_app_guides.py
 * holds every path to a page of the published site and every anchor to one of
 * its headings; frontend/shared/tests/guides.test.js holds every topic to a
 * user of it. Pure, so the node tests can walk it.
 */
export const GUIDES = Object.freeze({
  "dashboard.overview": "user/dashboard/overview.md",
  "dashboard.devices": "user/dashboard/devices.md",
  "dashboard.consumers": "user/dashboard/consumers.md",
  "dashboard.energy": "user/dashboard/energy.md#the-energy-page",
  "dashboard.analytics": "user/dashboard/energy.md#the-analytics-page",
  "dashboard.forecast": "user/dashboard/forecast.md",
  "dashboard.control": "user/dashboard/control.md",
  "dashboard.schedule": "user/dashboard/runtime-settings.md#schedules",
  "dashboard.diagnose": "user/dashboard/diagnostics.md#diagnose",
  "dashboard.logs": "user/dashboard/diagnostics.md#logs",
  "dashboard.maintenance": "user/dashboard/diagnostics.md#maintenance",
  "dashboard.about": "user/dashboard/index.md#the-pages",
  "admin.status": "user/admin/maintenance.md#1--read-the-status-page",
  "admin.assistant": "user/admin/assistant.md",
  "admin.updates": "user/admin/guided-upgrade.md",
  "admin.settings": "user/admin/maintenance.md#3--change-settings",
  "admin.services": "user/admin/maintenance.md#2--restart-ems-or-repair-analytics",
  "admin.backups": "user/admin/backup-restore.md",
  "admin.diagnostics": "user/admin/diagnostics-recovery.md",
  "admin.system": "user/admin/maintenance.md#6--look-at-the-systems-files",
  "admin.setup": "user/admin/guided-setup.md",
  "admin.welcome": "user/admin/automatic-setup.md",
  "admin.about": "user/admin/index.md#the-pages",
  "appliance.overview": "user/appliance/overview.md",
  "appliance.assistant": "user/appliance/assistant.md",
  "appliance.updates": "user/appliance/updates.md",
  "appliance.admin": "user/appliance/recovery.md#ems-admin-or-the-ems-is-not-running",
  "appliance.network": "user/appliance/network.md",
  "appliance.access": "user/appliance/backup.md",
  "appliance.diagnostics": "user/appliance/recovery.md#collect-a-support-archive",
  "appliance.settings": "user/appliance/first-start.md#one-password-for-everything",
  "appliance.about": "user/appliance/index.md#the-pages",
  "dashboard.rules": "user/dashboard/overview.md#4--batteries-and-active-rules",
  "control.pipeline": "user/dashboard/control.md#how-the-target-is-made",
  "control.decisions": "user/dashboard/control.md#decision-per-device",
  "admin.devices": "user/admin/device-management.md",
  "admin.safety": "user/admin/maintenance.md#4--read-the-safety-switches",
  "mqtt.broker": "user/admin/mqtt-mapping.md#switch-the-broker-on",
  "mqtt.mapping": "user/admin/mqtt-mapping.md#map-it",
  "setup.release": "user/admin/guided-setup.md#01--choose-and-verify-the-system-build",
  "setup.devices": "user/admin/guided-setup.md#02--find-your-devices",
  "setup.settings": "user/admin/guided-setup.md#03--check-the-generated-settings",
  "setup.deployment": "user/admin/guided-setup.md#04--prepare-the-deployment",
  "setup.start": "user/admin/guided-setup.md#05--start-ems",
  "feature.zendure_mqtt": "user/admin/mqtt.md#zendure-cloud-mqtt",
  "feature.winter": "winter-mode.md",
  "feature.battery_care": "user/project-overview.md#battery-care",
  "feature.battery_full_charge_assist": "battery-full-charge-assist.md",
  "feature.ac_charge_control": "ac-charging.md",
  "feature.energy_savings": "user/energy-savings.md",
  "feature.dashboard": "dashboard.md#configuration",
  "feature.frost_recorder": "user/dashboard/diagnostics.md#4--frost-recorder",
  "feature.influxdb": "user/dashboard/energy.md#the-analytics-page",
  "feature.forecast": "user/dashboard/forecast.md",
  "feature.auto_update": "user/admin/guided-upgrade.md#automatic-update",
  "feature.cleanup": "user/admin/guided-upgrade.md#cleanup",
  glossary: "user/glossary.md",
});

/** The address of a topic's guide on the documentation site, or "" for a topic it does not know. */
export function guideUrl(topic) {
  const path = Object.hasOwn(GUIDES, topic) ? GUIDES[topic] : "";
  if (!path) return "";
  const [page, anchor] = path.split("#");
  return `${DOCS_SITE}/${page.replace(/\.md$/, ".html")}${anchor ? `#${anchor}` : ""}`;
}

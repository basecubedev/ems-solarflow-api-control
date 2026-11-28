// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import "../../shared/styles/tokens.css";
import "../../shared/styles/base.css";
import { mount } from "svelte";
import App from "./App.svelte";
import { applyDocumentPrefs, watchScreenWidth, watchSystemMotion } from "./state/prefs.svelte.js";
import { auth, loadAuth, watchActivity, watchSession } from "./state/auth.svelte.js";
import { startPolling } from "./state/system.svelte.js";
import { backupJobs, guardLeaving } from "./state/backupJobs.svelte.js";
import { settings } from "./state/settings.svelte.js";
import { holdReload, watchBuild } from "../../shared/state/build.svelte.js";
import { serviceAction } from "./state/services.svelte.js";
import { upgrade, explainSignInDuringUpgrade } from "./state/upgrade.svelte.js";
import { watchHash } from "./app/router.svelte.js";
import { watchEms } from "./state/ems.svelte.js";
import "../../dashboard-modern/src/i18n/i18n.svelte.js";

const ACTIVE_UPGRADE = ["starting", "checking", "replacing", "running", "verifying"];

applyDocumentPrefs();
watchSystemMotion();
watchScreenWidth();
watchHash();
explainSignInDuringUpgrade();
loadAuth();
watchSession();
watchActivity();
startPolling(() => auth.authenticated);
watchEms();
guardLeaving(() => Boolean(serviceAction.busy) || upgrade.stage === "starting" || Boolean(upgrade.recovering));
holdReload(() => settings.changes > 0);
watchBuild(() => backupJobs.busy || backupJobs.uploading || Boolean(serviceAction.busy) || ACTIVE_UPGRADE.includes(upgrade.stage) || Boolean(upgrade.recovering));

mount(App, { target: document.getElementById("app") });

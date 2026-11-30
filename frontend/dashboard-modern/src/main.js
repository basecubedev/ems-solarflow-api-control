// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import "../../shared/styles/tokens.css";
import "../../shared/styles/base.css";
import { mount } from "svelte";
import App from "./App.svelte";
import { getJson } from "../../shared/lib/api.js";
import { applyDocumentPrefs, watchScreenWidth, watchSystemMotion } from "./state/prefs.svelte.js";
import { startLive } from "./state/live.svelte.js";
import { loadAuth, watchActivity, watchSession } from "./state/auth.svelte.js";
import { watchHash } from "./app/router.svelte.js";
import { watchBuild } from "../../shared/state/build.svelte.js";

applyDocumentPrefs();
watchSystemMotion();
watchScreenWidth();

const BOOT_TIMEOUT_MS = 5000;

/** The page starts with its start-up hints from /api/ui-config, or without them once they keep it waiting. */
async function boot() {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), BOOT_TIMEOUT_MS);
  const config = await getJson("/api/ui-config", { signal: abort.signal }).catch(() => null);
  clearTimeout(timer);
  watchHash();
  loadAuth();
  watchSession();
  watchActivity();
  startLive(config);
  watchBuild();
  mount(App, { target: document.getElementById("app") });
}

boot();

// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The dashboard's own choices beside the shared appearance: how the energy
 * flow is drawn, how much the energy pages tell, the order consumers are
 * listed in.
 */
import { readStored, writeStored } from "../../../shared/state/prefs.svelte.js";
import { CONSUMER_ORDERS } from "../lib/consumers.js";

export * from "../../../shared/state/prefs.svelte.js";

export const FLOW_MODES = Object.freeze(["system", "devices"]);
const FLOW_KEY = "ems-modern.flow";

class FlowPref {
  mode = $state(readStored(FLOW_KEY, FLOW_MODES, "system"));
}

export const flowPref = new FlowPref();

export function setFlowMode(value) {
  if (!FLOW_MODES.includes(value)) return;
  flowPref.mode = value;
  writeStored(FLOW_KEY, value);
}

export const ENERGY_DETAILS = Object.freeze(["basic", "expert"]);
const ENERGY_DETAIL_KEY = "ems-modern.energyDetail";

class EnergyDetailPref {
  detail = $state(readStored(ENERGY_DETAIL_KEY, ENERGY_DETAILS, "basic"));
}

/** Basic or Expert, one choice for the Energy and the Consumers page. */
export const energyDetail = new EnergyDetailPref();

export function setEnergyDetail(value) {
  if (!ENERGY_DETAILS.includes(value)) return;
  energyDetail.detail = value;
  writeStored(ENERGY_DETAIL_KEY, value);
}

const ANALYTICS_DETAIL_KEY = "ems-modern.analyticsDetail";

class AnalyticsDetailPref {
  detail = $state(readStored(ANALYTICS_DETAIL_KEY, ENERGY_DETAILS, "basic"));
}

/** Basic or Expert in the Analytics batteries view, apart from the energy pages' choice. */
export const analyticsDetail = new AnalyticsDetailPref();

export function setAnalyticsDetail(value) {
  if (!ENERGY_DETAILS.includes(value)) return;
  analyticsDetail.detail = value;
  writeStored(ANALYTICS_DETAIL_KEY, value);
}

export const FORECAST_VIEW_IDS = Object.freeze(["today", "tomorrow", "week", "weather", "accuracy", "plant", "unused"]);
const FORECAST_VIEW_KEY = "ems-modern.forecastView";

class ForecastViewPref {
  view = $state(readStored(FORECAST_VIEW_KEY, FORECAST_VIEW_IDS, "today"));
}

/** The view the Forecast page opens with: the one last chosen, in this browser. */
export const forecastView = new ForecastViewPref();

export function setForecastView(value) {
  if (!FORECAST_VIEW_IDS.includes(value)) return;
  forecastView.view = value;
  writeStored(FORECAST_VIEW_KEY, value);
}

export { CONSUMER_ORDERS };
const CONSUMER_ORDER_KEY = "ems-modern.consumer-order";

class ConsumerOrderPref {
  order = $state(readStored(CONSUMER_ORDER_KEY, CONSUMER_ORDERS, "rank"));
}

/** How the consumers page lists them: the highest first, or by name. */
export const consumerOrder = new ConsumerOrderPref();

export function setConsumerOrder(value) {
  if (!CONSUMER_ORDERS.includes(value)) return;
  consumerOrder.order = value;
  writeStored(CONSUMER_ORDER_KEY, value);
}

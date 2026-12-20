// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { DOCS_SITE } from "../shared/lib/about.js";
import { NOT_SHIPPED, answer, besidePage, heldDate, indexed, isApi } from "./answers.js";
import "./demo.css";

/** The example the page shows, named in its address so a link can choose one. */
const EXAMPLE_PARAM = "example";
const INSTALL = `${DOCS_SITE}/user/first-day.html`;

const WORDS = Object.freeze({
  en: {
    note: "Demo with sample data. Nothing you change is saved. Only the EMS dashboard is in the demo, not the Admin console.",
    failed: "The demo could not load its sample data. Reload the page to try again.",
    example: "Example",
    install: "Install EMS SolarFlow",
    scenarios: { normal: "A normal day", "ac-charging": "Charging from surplus", "offline-device": "A device offline", consumers: "Household consumers" },
  },
  de: {
    note: "Demo mit Beispieldaten. Was du änderst, wird nicht gespeichert. Die Demo zeigt nur das EMS-Dashboard, nicht die Admin-Konsole.",
    failed: "Die Demo konnte ihre Beispieldaten nicht laden. Lade die Seite neu, um es noch einmal zu versuchen.",
    example: "Beispiel",
    install: "EMS SolarFlow installieren",
    scenarios: { normal: "Ein normaler Tag", "ac-charging": "Laden aus Überschuss", "offline-device": "Ein Gerät offline", consumers: "Verbraucher im Haus" },
  },
  nl: {
    note: "Demo met voorbeeldgegevens. Wat je wijzigt, wordt niet opgeslagen. De demo toont alleen het EMS-dashboard, niet de Admin-console.",
    failed: "De demo kon zijn voorbeeldgegevens niet laden. Laad de pagina opnieuw om het nog eens te proberen.",
    example: "Voorbeeld",
    install: "EMS SolarFlow installeren",
    scenarios: { normal: "Een gewone dag", "ac-charging": "Laden uit overschot", "offline-device": "Een apparaat offline", consumers: "Verbruikers in huis" },
  },
  fr: {
    note: "Démo avec des données d’exemple. Rien de ce que vous modifiez n’est enregistré. La démo ne montre que le tableau de bord EMS, pas la console d’administration.",
    failed: "La démo n’a pas pu charger ses données d’exemple. Rechargez la page pour réessayer.",
    example: "Exemple",
    install: "Installer EMS SolarFlow",
    scenarios: { normal: "Une journée normale", "ac-charging": "Recharge du surplus", "offline-device": "Un appareil hors ligne", consumers: "Consommateurs de la maison" },
  },
});

const words = () => WORDS[document.documentElement.lang] || WORDS.en;

async function readJson(fetcher, url) {
  const response = await fetcher(url, { cache: "no-cache" });
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return response.json();
}

async function bodyOf(request, init) {
  const raw = typeof init.body === "string" ? init.body : request ? await request.clone().text() : null;
  try {
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

/**
 * The note at the top of the page; the layout below it moves down by its
 * height, and the menus the top bar opens by the part of it still in view,
 * all of it where the note stands fixed, less as it scrolls away on a phone.
 */
function noteElement() {
  const note = document.createElement("div");
  note.className = "demo-note";
  note.setAttribute("role", "note");
  note.dataset.testid = "demo-note";
  document.documentElement.classList.add("demo");
  document.body.prepend(note);
  const root = document.documentElement.style;
  const place = () => {
    root.setProperty("--demo-note-height", `${note.offsetHeight}px`);
    root.setProperty("--demo-note-visible", `${Math.max(0, Math.round(note.getBoundingClientRect().bottom))}px`);
  };
  new ResizeObserver(place).observe(note);
  addEventListener("scroll", place, { passive: true });
  addEventListener("resize", place, { passive: true });
  place();
  return note;
}

function showNote(scenarios, scenario) {
  const note = noteElement();
  const message = document.createElement("span");
  message.className = "demo-text";
  const choice = document.createElement("label");
  choice.className = "demo-choice";
  const caption = document.createElement("span");
  const select = document.createElement("select");
  select.dataset.testid = "demo-scenario";
  for (const id of scenarios) select.append(new Option(id, id, false, id === scenario));
  select.addEventListener("change", () => {
    const next = new URL(location.href);
    next.searchParams.set(EXAMPLE_PARAM, select.value);
    location.assign(next);
  });
  choice.append(caption, select);
  const install = document.createElement("a");
  install.href = INSTALL;
  install.target = "_blank";
  install.rel = "noopener";
  install.dataset.testid = "demo-install";
  note.append(message, choice, install);

  const render = () => {
    const now = words();
    message.textContent = now.note;
    caption.textContent = now.example;
    install.textContent = now.install;
    for (const option of select.options) option.textContent = now.scenarios[option.value] || option.value;
  };
  render();
  new MutationObserver(render).observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
}

/** What the page says when its sample data could not be read: the dashboard does not start without it. */
export function showFailure() {
  const note = noteElement();
  note.classList.add("failed");
  note.textContent = words().failed;
}

/**
 * Makes this page the demo before the dashboard starts: its requests to the
 * EMS are answered from the scenario's files on the demo's clock, its live
 * feed is polled rather than streamed, and a note at the top says what the
 * page is and which example it shows.
 */
export async function installDemo() {
  const realFetch = globalThis.fetch.bind(globalThis);
  const base = new URL(".", location.href);
  const index = await readJson(realFetch, new URL("demo-data/index.json", base));
  const asked = new URL(location.href).searchParams.get(EXAMPLE_PARAM);
  const scenario = index.scenarios.includes(asked) ? asked : index.default;
  const data = indexed(await readJson(realFetch, new URL(`demo-data/${scenario}.json`, base)));
  globalThis.Date = heldDate(Date, Date.parse(data.now));
  globalThis.EventSource = undefined;
  globalThis.fetch = async (input, init = {}) => {
    const request = input instanceof Request ? input : null;
    const url = new URL(request ? request.url : String(input), location.href);
    if (isApi(url, location.origin)) {
      const method = init.method || request?.method || "GET";
      const reply = answer(data, { method, url, body: await bodyOf(request, init), nowMs: Date.now(), lang: document.documentElement.lang });
      return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "Content-Type": "application/json" } });
    }
    if (url.origin === location.origin && NOT_SHIPPED.includes(url.pathname)) return new Response(null, { status: 404 });
    const beside = besidePage(url, location.origin, base);
    return beside ? realFetch(beside, init) : realFetch(input, init);
  };
  showNote(index.scenarios, scenario);
}

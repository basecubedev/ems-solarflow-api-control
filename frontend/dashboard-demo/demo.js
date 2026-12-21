// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { DOCS_SITE } from "../shared/lib/about.js";
import { NOT_SHIPPED, answer, besidePage, heldDate, indexed, isApi } from "./answers.js";
import "./demo.css";

const INSTALL = `${DOCS_SITE}/user/first-day.html`;

const WORDS = Object.freeze({
  en: {
    note: "Demo with sample data. Nothing you change is saved. Only the EMS dashboard is in the demo, not the Admin console.",
    failed: "The demo could not load its sample data. Reload the page to try again.",
    install: "Install EMS SolarFlow",
  },
  de: {
    note: "Demo mit Beispieldaten. Was du änderst, wird nicht gespeichert. Die Demo zeigt nur das EMS-Dashboard, nicht die Admin-Konsole.",
    failed: "Die Demo konnte ihre Beispieldaten nicht laden. Lade die Seite neu, um es noch einmal zu versuchen.",
    install: "EMS SolarFlow installieren",
  },
  nl: {
    note: "Demo met voorbeeldgegevens. Wat je wijzigt, wordt niet opgeslagen. De demo toont alleen het EMS-dashboard, niet de Admin-console.",
    failed: "De demo kon zijn voorbeeldgegevens niet laden. Laad de pagina opnieuw om het nog eens te proberen.",
    install: "EMS SolarFlow installeren",
  },
  fr: {
    note: "Démo avec des données d’exemple. Rien de ce que vous modifiez n’est enregistré. La démo ne montre que le tableau de bord EMS, pas la console d’administration.",
    failed: "La démo n’a pas pu charger ses données d’exemple. Rechargez la page pour réessayer.",
    install: "Installer EMS SolarFlow",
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

function showNote() {
  const note = noteElement();
  const message = document.createElement("span");
  message.className = "demo-text";
  const install = document.createElement("a");
  install.href = INSTALL;
  install.target = "_blank";
  install.rel = "noopener";
  install.dataset.testid = "demo-install";
  note.append(message, install);

  const render = () => {
    const now = words();
    message.textContent = now.note;
    install.textContent = now.install;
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
 * EMS are answered from the day's file on the demo's clock, its live feed is
 * polled rather than streamed, and a note at the top says what the page is.
 */
export async function installDemo() {
  const realFetch = globalThis.fetch.bind(globalThis);
  const base = new URL(".", location.href);
  const data = indexed(await readJson(realFetch, new URL("demo-data/day.json", base)));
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
  showNote();
}

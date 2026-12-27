// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { Countdown, LONG_SECONDS, MOST_SHOWN, NOTICE_LEVELS, SHORT_SECONDS, liftOver, noticeOf, noticeTone, shownWith } from "../lib/notices.js";

const ALL = { level: "all", short: "3", long: "8" };

function fakeClock() {
  const clock = {
    now: 0,
    pending: new Map(),
    serial: 0,
    setTimeout(run, ms) {
      clock.serial += 1;
      clock.pending.set(clock.serial, { run, at: clock.now + ms });
      return clock.serial;
    },
    clearTimeout(handle) {
      clock.pending.delete(handle);
    },
    advance(ms) {
      clock.now += ms;
      for (const [handle, entry] of [...clock.pending]) {
        if (entry.at <= clock.now) {
          clock.pending.delete(handle);
          entry.run();
        }
      }
    },
  };
  return clock;
}

test("the reader chooses among three levels and fixed durations, short ones shorter than important ones", () => {
  assert.deepEqual(NOTICE_LEVELS, ["all", "important", "off"]);
  assert.ok(SHORT_SECONDS.includes("3"));
  assert.ok(LONG_SECONDS.includes("8"));
  for (const value of [...SHORT_SECONDS, ...LONG_SECONDS]) assert.ok(Number(value) > 0, value);
});

test("a confirmation lasts the short time and an important notice the long one", () => {
  const done = noticeOf({ title: "Settings saved" }, ALL);
  assert.equal(done.tone, "ok");
  assert.equal(done.important, false);
  assert.equal(done.ms, 3000);
  const ready = noticeOf({ title: "EMS is running", important: true }, ALL);
  assert.equal(ready.important, true);
  assert.equal(ready.ms, 8000);
  assert.equal(noticeOf({ title: "Saved" }, { level: "all", short: "5", long: "30" }).ms, 5000);
  assert.equal(noticeOf({ title: "Ready", important: true }, { level: "all", short: "5", long: "30" }).ms, 30000);
});

test("a warning or a failure always counts as important", () => {
  for (const tone of ["warn", "fault"]) {
    const notice = noticeOf({ tone, title: "Could not save" }, ALL);
    assert.equal(notice.important, true, tone);
    assert.equal(notice.ms, 8000, tone);
  }
  assert.equal(noticeOf({ tone: "info", title: "Checking" }, ALL).important, false);
});

test("important only drops the confirmations, off drops everything", () => {
  const important = { ...ALL, level: "important" };
  assert.equal(noticeOf({ title: "Saved" }, important), null);
  assert.equal(noticeOf({ title: "Running", important: true }, important).title, "Running");
  assert.equal(noticeOf({ tone: "fault", title: "Failed" }, important).tone, "fault");
  const off = { ...ALL, level: "off" };
  assert.equal(noticeOf({ title: "Saved" }, off), null);
  assert.equal(noticeOf({ title: "Running", important: true }, off), null);
  assert.equal(noticeOf({ tone: "fault", title: "Failed" }, off), null);
});

test("a notice without a title is not shown, an unknown tone is a confirmation, a broken duration falls back", () => {
  assert.equal(noticeOf({ title: "  " }, ALL), null);
  assert.equal(noticeOf(null, ALL), null);
  assert.equal(noticeOf({ tone: "party", title: "Saved" }, ALL).tone, "ok");
  assert.equal(noticeOf({ title: "Saved" }, { level: "all", short: "x", long: "8" }).ms, 3000);
  assert.equal(noticeOf({ title: "Ready", important: true }, { level: "all", short: "3", long: "" }).ms, 8000);
  assert.equal(noticeOf({ title: "Saved" }, { level: "loud", short: "3", long: "8" }).title, "Saved");
});

test("a repeat replaces the notice it repeats and moves it last; at most three are shown, the oldest leaves first", () => {
  const one = { ...noticeOf({ title: "One" }, ALL), id: 1 };
  const two = { ...noticeOf({ title: "Two" }, ALL), id: 2 };
  const again = { ...noticeOf({ title: "One" }, ALL), id: 3 };
  assert.deepEqual(shownWith([one, two], again).map((item) => item.id), [2, 3]);
  const other = { ...noticeOf({ title: "One", detail: "Forecast" }, ALL), id: 4 };
  assert.deepEqual(shownWith([one], other).map((item) => item.id), [1, 4]);
  let list = [];
  for (let id = 1; id <= MOST_SHOWN + 2; id += 1) list = shownWith(list, { ...noticeOf({ title: `N${id}` }, ALL), id });
  assert.equal(list.length, MOST_SHOWN);
  assert.deepEqual(list.map((item) => item.id), [3, 4, 5]);
});

test("a countdown ends after its time, and the time a hold lasted is added to it", () => {
  const clock = fakeClock();
  let ended = 0;
  const countdown = new Countdown(3000, () => (ended += 1), clock);
  countdown.start();
  clock.advance(1000);
  countdown.hold();
  clock.advance(10000);
  assert.equal(ended, 0);
  assert.equal(countdown.left, 2000);
  countdown.release();
  clock.advance(1999);
  assert.equal(ended, 0);
  clock.advance(1);
  assert.equal(ended, 1);
});

test("a stopped countdown never ends, not even one closed while held, and holding or releasing twice changes nothing", () => {
  const clock = fakeClock();
  let ended = 0;
  const countdown = new Countdown(3000, () => (ended += 1), clock);
  countdown.start();
  countdown.hold();
  countdown.hold();
  clock.advance(500);
  countdown.release();
  countdown.release();
  assert.equal(clock.pending.size, 1);
  clock.advance(2999);
  assert.equal(ended, 0);
  clock.advance(1);
  assert.equal(ended, 1);
  const stopped = new Countdown(3000, () => (ended += 1), clock);
  stopped.start();
  stopped.stop();
  stopped.release();
  clock.advance(10000);
  assert.equal(ended, 1);
  const closedWhileHeld = new Countdown(3000, () => (ended += 1), clock);
  closedWhileHeld.start();
  closedWhileHeld.hold();
  closedWhileHeld.stop();
  closedWhileHeld.release();
  clock.advance(10000);
  assert.equal(ended, 1);
});

test("a countdown started while held waits for the release", () => {
  const clock = fakeClock();
  let ended = 0;
  const countdown = new Countdown(2000, () => (ended += 1), clock);
  countdown.hold();
  countdown.start();
  clock.advance(5000);
  assert.equal(ended, 0);
  countdown.release();
  clock.advance(2000);
  assert.equal(ended, 1);
});

test("a page's result tone becomes a notice tone: a partial or unknown result warns", () => {
  assert.equal(noticeTone("ok"), "ok");
  assert.equal(noticeTone("partial"), "warn");
  assert.equal(noticeTone("unknown"), "warn");
  assert.equal(noticeTone("fault"), "fault");
  assert.equal(noticeTone("info"), "info");
  assert.equal(noticeTone("something"), "info");
});

test("the notices' class names belong to them alone: no other part of any front end styles or uses them", () => {
  const frontend = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
  const own = new Set(["shared/ui/Notices.svelte", "shared/styles/base.css"]);
  const component = readFileSync(join(frontend, "shared/ui/Notices.svelte"), "utf8");
  const names = [...new Set([...component.matchAll(/class="([^"{]+)/g)].flatMap((match) => match[1].trim().split(/\s+/)))];
  assert.deepEqual(names.sort(), ["toast", "toast-close", "toast-mark", "toast-text", "toast-time", "toasts"]);
  const files = readdirSync(frontend, { recursive: true })
    .map(String)
    .filter((file) => /\.(svelte|css)$/.test(file) && !file.split(/[\\/]/).includes("node_modules"));
  const others = [];
  for (const file of files) {
    const path = relative(frontend, join(frontend, file)).split("\\").join("/");
    if (own.has(path)) continue;
    const text = readFileSync(join(frontend, file), "utf8");
    for (const name of names) {
      if (new RegExp(`(\\.|class="[^"]*\\b|class:)${name}(?![\\w-])`).test(text)) others.push(`${path}: ${name}`);
    }
  }
  assert.deepEqual(others, []);
});

test("the notices rise above a bar of actions held to the bottom of the screen, and only such a bar", () => {
  assert.equal(liftOver([], 800), 0);
  assert.equal(liftOver([{ top: 730, bottom: 800, height: 70 }], 800), 70);
  assert.equal(liftOver([{ top: 650.4, bottom: 738, height: 87.6 }], 800), 150);
  assert.equal(liftOver([{ top: 730, bottom: 800, height: 70 }, { top: 600, bottom: 700, height: 100 }], 800), 200);
  assert.equal(liftOver([{ top: 600, bottom: 700, height: 100 }, { top: 730, bottom: 800, height: 70 }], 800), 200);
  assert.equal(liftOver([{ top: 200, bottom: 300, height: 100 }], 800), 0);
  assert.equal(liftOver([{ top: 900, bottom: 970, height: 70 }], 800), 0);
  assert.equal(liftOver([{ top: 0, bottom: 0, height: 0 }], 800), 0);
  assert.equal(liftOver([null, { top: 760, bottom: 800, height: 40 }], 800), 40);
});

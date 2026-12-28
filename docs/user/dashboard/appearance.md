# Appearance and language

## Purpose

Make the dashboard read well where it is used: in your language, in the colour
scheme and density that suit the screen, with the side menu as wide as you
want it.

## When to use this workflow

- You want the dashboard in German, Dutch or French.
- You set up a screen in one room and want it to look the same every time.
- A tablet should fit more on the screen at once.

## Prerequisites

- The dashboard open. No sign-in needed: these are choices of your browser, not
  settings of the EMS.

## Step-by-step instructions

### 1 — Open the Appearance menu

![Overview with the Appearance menu open at the top right: colour scheme, language, density, side menu, motion and notices](../../assets/screenshots/dashboard/dashboard-appearance-menu.png)

**What you select:** the settings button at the right end of the top bar.

**What you see:** **Appearance** with six choices. On a phone, the language
and the colour scheme are also under **More → Quick settings**.

| Choice | Values |
| --- | --- |
| **Colour scheme** | **Graphite** (the default, neutral near-black) or **Midnight** (deep navy) |
| **Language** | **EN**, **DE**, **NL**, **FR** — numbers and dates follow the language |
| **Density** | **Normal** or **Compact** |
| **Side menu** | **Auto** (text beside the icons on a desktop, icons only below 1024 px), **With text** or **Icons** |
| **Motion** | The moving dashes in the energy flow, and on a phone the sheet sliding in, **On** or **Off** |
| **Notices** | Short notices that confirm what you did, **All**, **Important** or **Off**; below it, how long they stay |

**Hide menu text** at the foot of the side menu switches the text beside the
icons as well, and the choice is kept like the one in the menu.

### 2 — Choose a colour scheme

![The same Overview twice, side by side: on the left in Graphite, on the right in Midnight](../../assets/screenshots/dashboard/dashboard-appearance-themes.png)

Left **Graphite**, right **Midnight**. Only the surfaces and the accent colour
change; nothing moves.
The colours of the energy types are the same in both, and the same as in the
Admin Console: solar is the warm one, battery the green one, output the cyan
one and grid the violet one, and a blocked write stays red. The charts follow
the scheme at once.

### 3 — Choose a density

![The same Devices page twice, side by side: on the left at Normal density, on the right at Compact, where the cards take less room](../../assets/screenshots/dashboard/dashboard-appearance-density.png)

Left **Normal**, right **Compact**. Compact takes less room around and between
everything, so more fits on the screen at once — a tablet is the usual place
for it. Colour and text size stay the same.

### 4 — Choose a language

Select **DE**, **NL** or **FR**. Every page, menu and message changes at once,
and so do numbers and dates (`1,85 kW` in German). Values the EMS writes itself,
such as log lines and the diagnosis texts, stay in English.

### 5 — Choose how notices show

After a save or another action, a short notice rises in at the bottom right,
above the bar on a phone: a frosted card with a coloured edge, the result in a
line or two, and a thin line that runs down its time. It leaves by itself;
nothing waits for a click. Pointing at the notices or moving the focus onto one
holds them, and **×** takes one away at once. The page still shows its result
in its own place; a notice only repeats it where you look.

| Notice | Examples | Stays |
| --- | --- | --- |
| Confirmation | A runtime setting saved, a schedule saved, switched on or off, skipped or deleted, a backup created, the log level changed | **Confirmations**: 2, **3** (the default), 5 or 8 s |
| Important | A backup restored, the configuration upgraded, and every warning or failure | **Important**: 5, **8** (the default), 15 or 30 s |

**Notices** sets which appear: **All**, **Important** (no confirmations) or
**Off** (none). Below it, **Confirmations** sets how long a confirmation stays
and **Important** how long an important notice stays; each row shows only while
its notices are on. Without motion a notice comes and goes without moving, and
the line that runs down its time is left out.

## What happens in the background

- Each choice is stored by the browser you made it in, under the dashboard's
  address. A tablet in the hall and a laptop at the desk can each have their
  own. They are not installation state and change nothing on the EMS.
- The Admin Console is a separate address, so its choices are separate too.
- If the installation has animation switched off (`dashboard.animation_mode`),
  **Motion** cannot turn it back on, and the menu says *Animation is switched
  off for this installation.* A system that asks for reduced motion gets none
  either.

## Expected result

The dashboard opens in your language, colour scheme, density and menu width
every time, in this browser.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| Another browser shows the default again | The choices belong to the browser they were made in | Choose them there too |
| No notice after a save | **Notices** is **Important** or **Off** | Check **Appearance → Notices** |
| The dashes in the flow do not move | **Motion** is off, the installation has animation switched off, or the system asks for reduced motion | Check **Appearance → Motion** |
| A page says the browser is too old | The dashboard needs Chrome or Edge 114, Firefox 125 or Safari 17 or newer | See [Browsers and old addresses](index.md#browsers-and-old-addresses) |

## Recovery or next steps

- The pages and the menu → [Overview and navigation](overview.md)
- The bar at the bottom on a phone → [On a phone](overview.md#on-a-phone)
- The installation-wide animation setting →
  [Configuration](../../technical/configuration.md)

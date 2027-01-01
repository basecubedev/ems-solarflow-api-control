# Overview and navigation

## Purpose

Read the whole system at a glance: what is being produced, used, stored and
exchanged with the grid right now, how today compares with yesterday, and which
EMS behaviours are active.

## When to use this workflow

Every day. **Overview** is the page to leave open.

## Prerequisites

- The EMS running, and the app reachable at `http://<host>:8090`. The EMS's
  own copy of the dashboard answers at port 8080 on the host itself, see
  [EMS Dashboard](index.md).
- No sign-in needed for this page.

## What you see

![Overview page with the side menu, the four status tiles, the energy flow from solar and battery through the inverters to home and grid, the batteries card and the active rules](../../assets/screenshots/dashboard/dashboard-overview.png)

### 1 — The top bar

| Element | Meaning |
| --- | --- |
| Page title and subtitle | Here **Overview** — *Your energy system right now* |
| **EMS active** / **EMS paused** | Whether the control loop is switched on; *Waiting for data* before the first snapshot; **Control off: settings unreadable** after a start that could read neither `runtime-state.json` nor its last good copy, until control is switched on again |
| **Live · updated 4 s ago** | How the values arrive and how old the newest is. **Live** is the event stream; **Polling** a fallback that asks every 2 s; **Reconnecting**, **Offline** or **Stale** mean the values are not current |
| **All good**, signed in | In one word how the installation is; it leads to the Admin's **Status**, see [Admin console](../admin-console.md). When EMS itself reports something worse, such as *Grid meter offline*, the pill names that instead and leads to the **Overview** |
| **Sign in** / **Sign out** | Starts or ends the app's one session, for the Dashboard and the Admin pages; the Dashboard pages stay readable either way, see [Runtime settings](runtime-settings.md#1--sign-in) |
| **Help** | *Need help?*: the community chat, **How this page works** (the page's chapter of the user guide), a question in the Discussions, a problem report, the documentation, the glossary and the **Support bundle** on the **Diagnostics** page (in the EMS's own copy on port 8080: **Diagnose**), see [Community chat](../community-chat.md) |
| The settings button at the right end | The **Appearance** menu, see [Appearance and language](appearance.md) |

The EMS's own copy on port 8080 shows a **Read-only** / **Write mode** pill
in place of **All good**.

### 2 — The four status tiles

| Tile | What it shows |
| --- | --- |
| **System status** | *All normal* and *EMS regulating · 2 of 2 devices online*, or what is wrong: *EMS paused*, *No new data*, *Grid meter offline*, *All devices offline*, *1 device(s) offline*. With the control switched off the line beneath says *Control off*, under a fault or a warning too, so a fault never reads as regulating |
| **Self-sufficiency today** | The share *of home use from own energy* so far today |
| **Solar now** | The solar power of all inverters, and today's solar energy underneath |
| **Battery** | In place of *Solar now* on an installation without PV: the state of charge, and whether the batteries are charging, discharging or idle |
| **Savings today** | The estimated savings, *at €0.35 per kWh delivered* (the configured price; see [Energy savings](../energy-savings.md)) |

While today is only partly measured, the self-sufficiency figure says so
in its tooltip and to a screen reader.

An installation with neither PV nor a battery — an external inverter that
reports only its output — shows the other three tiles.

### 3 — Energy flow

A live diagram of where the power goes: **Solar** and **Battery** into the
inverters, **Output** to **Home use**, and **Grid** meeting the home on its
own, the way the meter sees the house. Each box carries its power and a figure
for today, the grid two: **Grid import today** and **Grid export today**; the
battery says *charging*, *discharging* or *idle*, the grid *importing*,
*exporting* or *balanced*.

The lines are glowing pipes in the colour of their energy. A pipe grows
thicker with the power on it, and the moving dashes show its direction. An
inverter that charges from the grid turns its line the grid's colour and runs
it from the home back to the inverter; in **System** that line carries the
inverters' output minus their charge, so it turns round once the charge is the
larger and rests while the two are about even.

The diagram draws only what the installation has. A SolarFlow 800 without a
battery draws **Solar** and no **Battery**, because it reports no battery
packs. A battery-only unit such as a SolarFlow 2400 AC draws **Battery** into the
inverter and no **Solar**: it names its model, and the EMS knows that model
has no PV inputs. For a model the EMS does not know, set its PV size to 0
(`pv_kwp: 0`), because a dark array reads exactly like none. Without PV the
**Battery** status tile replaces **Solar now**; without a battery the
**Batteries** card is left out, and **today's tiles** and the **Power today**
chart leave out the solar or battery figures in either case.

With [consumers](consumers.md) in the EMS, **Home use** has a line to them:
**System** draws one **Consumers** block with what they all draw now and their
energy today; **Per device** names the two drawing most and gives the rest of
the house to **Other**, so the three add up to the home use. Each of them opens
the **Consumers** page.

**Solar**, **Battery**, **Grid** and **Home use** can each open a web page of
your own in a new tab, for example your OpenDTU behind **Solar** or your Shelly
behind **Grid**: set it in the Admin console under **Settings** → **Dashboard**
(*Link behind solar* and the three beside it; `dashboard.flow_links`, see
[configuration](../../technical/configuration.md)). A box with a link names its
address when you point at it. **Per device** keeps the links of **Home use**
and **Grid**, and each device's solar and battery open that device's own web
page, set on its card in the Admin console (see [devices](devices.md)). A box
without a link of its own opens the page of the one device behind it — **Solar**
the inverter's page of the only device with solar, **Battery** the battery's
page of the only device with a battery — and **Grid** the grid meter's page.

The switch above the diagram chooses how it is drawn, and the browser
remembers the choice:

- **System** — one box each for solar, battery, home and grid, totalled over
  all devices.
- **Per device** — one row per inverter with its own solar, battery and output,
  each only if that device has it. The inverters' lines join into one line into
  the home.

![Overview in the Midnight colour scheme with the energy flow drawn per device: solar and battery for WR1 and WR2, each inverter's output joining into the home](../../assets/screenshots/dashboard/dashboard-overview-per-device.png)

### 4 — Batteries and Active rules

**Batteries** lists the battery of each device with its state of charge and
whether it is charging, discharging or idle.

**Active rules** first shows the two switches of the **Control** page that
decide a direction, without opening anything: **AC charging** and **AC
discharging**, each *On*, *Off*, or *On* with the devices it applies to when it
applies to some of them only. AC charging is *Off* while its own switch is off,
whatever the devices' switches say, and counts only a device whose model can
charge from AC; a device with control switched off is not counted. Each leads to
the **Control** page, where they are changed.

Below them it lists the EMS behaviours that shape the control right now,
each with a one-line reason. The rules that are off fold away under
*"7 rules inactive"*; open it to see them with their reasons. Each row leads to
where its rule is changed: the **Control** page (control on or off, winter,
battery care, a device's PV priority, the minimum output), the **Devices**
page (offline devices), or, signed in to the Admin console, its settings (the
SoC limits under **Devices**, the full-charge assist, the battery balance
under **Expert › System**); in the EMS's own copy on port 8080 those rows
stay text.

A note above the status tiles appears only while the EMS keeps its hours in
UTC because no time zone is set (the host's own zone may be UTC); it names your
browser's zone and leads to the setting ([Configuration](../../technical/configuration.md)).
After a zone is set it names the zone the next EMS start takes.

| Rule | Active means |
| --- | --- |
| EMS enabled | The control loop is running |
| SoC limit | A device reports a SoC limit that constrains it |
| Output limit | A device output limit is present |
| Winter mode | The configured winter month and the runtime winter switch are both on |
| Battery care | Battery care is holding back a battery close to its minSoc — it names which |
| Full-charge assist | A device is in full-charge assist |
| PV priority | A per-device PV priority factor differs from 1.0 |
| Battery balance | A device's effective target differs from its allocated share |
| Night idle | All controllable devices are parked at the minimum output floor |
| Offline devices | At least one configured device is offline — it names which |

This card is the fastest way to explain unexpected behaviour: if output is
capped, one of these says why.

### 5 — Today and the power chart

![Overview scrolled down to the four today tiles, each with an hourly bar chart and a comparison with yesterday, and the Power today chart with its range buttons](../../assets/screenshots/dashboard/dashboard-overview-today.png)

The four tiles **Solar today**, **Home use today**, **Battery net today** and
**Grid import today** show today's energy so far, hour by hour, and compare it
with **yesterday up to the same time of day**: at two in the afternoon, today's
solar is compared with yesterday's until two in the afternoon. The comparison
is green where today is better and red where it is worse. Each bar is one hour;
the dashed line is the figure written above it. Without a history for
yesterday the tile says *no comparison yet*.

**Power today** charts solar, home use, battery and grid from midnight. The badge
names the source, **SQLite**, the local history that is always there. The
buttons choose **1 h**, **6 h**, **Today**, **24 h** or **7 d**; **Table**
lists the values instead. The battery is drawn below zero while charging and
above zero while discharging into the inverter; the legend and the table say **Charge** or **Discharge** with the power. Grid is positive while
importing. Hatched areas are periods without samples; they stay gaps and are
never shown as zero.

Drag across the chart to zoom, turn the mouse wheel over it, or use the zoom
buttons; **Reset zoom** or **Esc** brings the whole range back. The today chart
zooms within today. Longer-range history is on [Analytics](energy.md#the-analytics-page).

## On a phone

![Overview on a phone: the four status tiles in one column, each with its icon beside its text, the start of the energy flow, and the bar at the bottom with Overview, Devices, Energy, Status and More](../../assets/screenshots/dashboard/dashboard-overview-narrow.png)

On a narrow screen the side menu gives way to a bar at the bottom with four
pages — **Overview**, **Devices**, **Energy** and **Status** until you choose
others — and **More** for the rest. A page under **More** that needs
attention, such as **Updates** when an update waits, marks **More** as well.
The status tiles stack in one column, each with its icon beside its text, so
the energy flow begins on the first screen. In
the energy flow the home and the grid sit side by side at the bottom, and the
inverters' line runs down into the home. Nothing is left out.

![The More sheet on a phone: the other pages as tiles with a lock on those that need a sign-in, the language and colour scheme, and the sign-in](../../assets/screenshots/dashboard/dashboard-phone-more.png)

1. Tap **More**. A sheet opens from the bottom with the other pages, the
   **Quick settings** (language, colour scheme, sign in or out). A lock marks
   the pages that need a sign-in.
2. On a page that is not in the bar, the fifth button shows that page's name,
   so the bar always says where you are.
3. To change the bar, tap **Choose the pages in the bar** and tap two pages to
   swap them: a page under **More** takes the place of one in the bar, and two
   pages in the bar change their order. **Default pages** brings back the
   original four, **Done** closes the editor. The browser remembers the choice.
4. Tap outside the sheet, swipe its handle down, or press Esc to close it.

## What happens in the background

- The dashboard receives a telemetry snapshot from the EMS over an event stream
  and falls back to asking every 2 s if the stream fails. It computes no
  control decision itself — everything shown comes from the EMS.
- The today tiles and the power chart read the local history once a minute
  while the page is visible.
- Reading the dashboard never writes anything.

## Expected result

Within a few seconds you can tell: is solar producing, is the house covered,
is the battery charging or discharging, is anything imported, and is a rule
limiting the system.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| The pill reads **Stale** and **System status** *No new data* | No new snapshot for three loop intervals (at least 30 s) | Check the EMS is running; see [Diagnostics](diagnostics.md) |
| **System status** reads *Grid meter offline* | The grid meter did not answer; the EMS holds its target, and the flow marks the grid *meter offline* | [Troubleshooting](../troubleshooting.md) |
| A device is missing from the flow | Offline or disabled | [Devices](devices.md) |
| Grid import stays high | The EMS is not covering the load | The [Control pipeline](control.md) says which stage capped it |
| **Active rules** lists *Offline devices* | A configured device is not reporting | [Devices](devices.md#offline-and-stale-devices) |
| A tile says *no comparison yet* | There is no history for yesterday up to this time | It fills in after a day of history |
| The dashes in the flow do not move | Motion is off here, the installation has animation switched off, or the system asks for reduced motion | [Appearance and language](appearance.md) |

## Recovery or next steps

- Per-device detail → [Devices](devices.md)
- Why the EMS chose that output → [Control pipeline](control.md)
- Totals over time → [Energy and analytics](energy.md)
- Change a live value → [Runtime settings](runtime-settings.md)

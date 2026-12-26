# Energy and analytics

## Purpose

See how much energy was actually delivered over time, and — if you set up
long-range analytics — look further back than the local history keeps.

## When to use this workflow

- "How much did the system deliver today?"
- Comparing days, weeks, months or years.
- Checking whether a change actually improved anything.

## Prerequisites

- The EMS running and the dashboard open. No sign-in needed.
- For the **Analytics** page only: InfluxDB configured. Everything else works
  without it.

## Two different history sources

This distinction matters, because the pages answer different questions.

| | Source | Always available | Range | Where |
| --- | --- | --- | --- | --- |
| **Operational history** | Local SQLite | **Yes** | Short — `1 h` to `7 d`, and what the store keeps | The power charts on **Overview** and **Devices** |
| **Long-range analytics** | InfluxDB | **Only if configured** | Up to `365 d` | **Analytics** |

The **Energy** page sums up delivered energy from the local statistics and does
not depend on InfluxDB.

Details: [Two history sources](../../dashboard.md#two-history-sources-sqlite-operational-vs-influxdb-analytics).

## The Energy page

![Energy page in Basic: six period cards from Today to Best day with energy, savings, self-sufficiency, solar and home use, the context strip, the 2026 by month bars with the running month hatched, and the years and lifetime card](../../assets/screenshots/dashboard/dashboard-energy.png)

**What you see:** *Based on measured inverter output.* above six period cards —
**Today** (*in progress*), **Yesterday**, **Last 7 days**, **Last 4 weeks**,
**Last 12 months** and **Best day** — then a strip with the currency, how many
months of this year have data, the years, the best day and the lifetime total.
Below it, **2026 by month** draws each month as a bar, and **Years and
lifetime** lists each year and the lifetime total.

**What it means:** this is **delivered AC energy, measured at the inverter
output**. It is not a modelled or estimated figure, and it is not a utility
bill. The figures are for the whole installation, not per device.

**What it changes:** nothing. Reading is read-only.

**If it differs:**

- **A period reads zero or is missing** → the EMS was not running, or telemetry
  was not arriving, for that period. Gaps stay gaps; nothing is interpolated.
- **Numbers look lower than your meter** → this counts inverter output only. It
  does not include what your solar fed to the house through another path. Grid
  import and export are their own figures, see below.

### Months

Each month of the year is a bar. The running month is hatched; a month without
data is only outlined, because it is not zero. Click a bar, or select it with
the keyboard, to see that month underneath: its energy, savings,
self-sufficiency, solar and home use, and in **Expert** AC charging and the
other channels. **Table** lists all twelve months with the same figures as
columns, a month without one of them showing `—`; a table wider than the screen
scrolls sideways.

### Efficiency

Where the [forecast](forecast.md) runs, the Energy page ends with how well
each device turned energy into energy over the last 30 days, 90 days or year,
measured from its five-minute history: **PV → house**, **PV → battery**,
**Battery → house**, **PV via battery → house** (the battery's round trip) and,
where the device charged from the grid, **Grid via battery → house**; and what
it draws **At rest**. A path's figure is its efficiency at the power it usually
ran at; under it, its best efficiency and the loss it has while running. A
fixed loss weighs most at low power: a battery serving a 150 W night load
converts noticeably worse than at 600 W. The battery's power is the one its
BMS measures; a device without those figures shows only PV → house. In
**Expert** the page says when the forecast is switched off.

### Basic and Expert

The **Basic** / **Expert** switch at the top right decides how much each card
shows. The browser remembers it, and it changes nothing on the system.

| | What a card shows |
| --- | --- |
| **Basic** | Energy and savings, and self-sufficiency, solar and home use where they were measured |
| **Expert** | The same, plus AC charging, grid import and export, battery charged and discharged, the output peak and since when the energy flows are measured |

**Expert** applies everywhere on the page: the period cards, the month detail
and table, each year and the lifetime total carry the same rows in the same
order, and the strip adds **Energy flows since**.

![Energy page in Expert with September selected: the month detail lists energy, savings, self-sufficiency, solar, home use, grid import and export, battery charged and battery discharged, and each year carries the same rows](../../assets/screenshots/dashboard/dashboard-energy-expert.png)

**Grid import** is energy drawn from the grid, **Grid export** energy fed into
it. **Battery charged** and **Battery discharged** are the two directions of
the battery. They are measured separately, so a day with both reports both — a
single netted figure would hide half of what happened.

**Home use** is what the house itself drew. The meter cannot tell a battery
charging from the grid — winter mode, full-charge assist — apart from a washing
machine, so the EMS subtracts that charge power again; the charged energy is the
**AC charging** figure in Expert. Some older days still count it; see
[Energy channels](../../dashboard.md#energy-channels).

In **Expert**, where a period contains energy charged from AC, the card carries
an **AC charging** row. It has no savings attached on purpose: savings price
avoided import, and energy put into a battery has avoided nothing yet — the
discharge that does is already counted.

**Self-sufficiency** is the share of home use the house did not draw from the
grid; what a battery gives it counts as its own. It appears for a period the
channels measured from beginning to end, with no day inside it missing;
otherwise it would divide a half-measured number by a whole one, and the row
shows `—` in **Expert** and is left out of a card in **Basic**. A sample whose
grid meter did not answer counts for nothing: an unreachable meter reads as
0 W, and taking that at face value would report perfect self-sufficiency for a
system that simply lost sight of the grid.

Energy a battery charges from the grid — winter mode, full-charge assist — is
not home use, so a day of charging from the grid is not marked down for it.
When the battery later gives that energy to the house, it counts as the
battery's, so self-sufficiency then reads higher than the share of solar
energy; the rule and its limits are in
[Energy channels](../../dashboard.md#energy-channels).

A single failed read is not a gap. The EMS keeps calculating with a device's
last reading for as long as it is current, and the statistics count it over
exactly the same window (`telemetry_max_age_seconds`), so one network hiccup does
not mark the day — let alone the month and the year that contain it. Commanding
that device stops immediately, on the first failed read; that is a separate
decision, because sending a value and measuring one are not the same risk.

If the grid meter does not answer, or a device has been silent past that window,
every figure on the page stops for as long as that lasts — the delivered energy
and the savings estimate with them. A meter that never answered reads as 0 W and
a silent device keeps reporting its last value, and counting either would be
inventing energy. They stop together on purpose: taking the meter's reading
while ignoring the device's would divide two numbers measured at different
moments. The Overview names an offline device under **Active rules**;
repairing it, removing it, or **disabling** it is what starts the figures
again — a device you have switched off for the season is a decision, not a gap,
so a disabled one does not hold the statistics. While it stays silent it also
drops out of the totals, because a device that is off delivers nothing.

Time inside a period that was not measured — a restart, an outage, a day the
EMS did not run — marks the figures with `◦` instead of hiding the number.
Everything stops and resumes together, so the percentage describes the measured
part of the period. Withholding it for every restart would mean you never see
one for a month, a year or the lifetime.

### Since when a figure exists

Grid and battery energy are measured from the day this version started running.
For periods that begin before that day, the page does not print a zero:

| What you see | What it means |
| --- | --- |
| `78 Wh` | Below a kilowatt-hour the figure is in watt-hours, so a small or freshly started total is readable |
| `28.9 kWh ◦` | The period is only partly measured; the figure covers the measured part |
| `not measured` | In **Expert**: the period lies entirely before the channels existed; **Basic** leaves those rows out |
| **Energy flows since** `12/09/2026` | The first day grid, battery, solar and home use were measured |

The inverter output and the savings estimate are older than the channels, so a
card can show a full year's output next to channels marked `◦`. That is not a
defect: it is the difference between what was measured then and what is
measured now.

### Consumers

With [consumers](consumers.md) in the EMS, the page also shows **Energy and
costs per consumer** for the chosen period: each consumer's energy, its own
supply and grid parts, cost, savings and share of the home use.

### Reading production, consumption, battery and grid

The [Overview](overview.md) gives you the instantaneous picture; the Energy page
gives you the accumulated one.

| Question | Where |
| --- | --- |
| How much am I producing *right now*? | Overview → **Solar now** |
| How much have I delivered *today*? | Energy → **Today** |
| Am I importing or exporting right now? | Overview → the **Grid** box of the energy flow |
| How much did I import or export *today*? | Overview → **Grid import today** and **Grid export today**, or Energy → **Expert** → **Grid import** / **Grid export** |
| How much did I import or export *this year*? | Devices → **Grid meter** → **Grid import** / **Grid export** with the year, or Energy → **Expert** → **Years and lifetime** |
| How much did the battery take and give back? | Energy → **Expert** → **Battery charged** / **Battery discharged** |
| Is the battery charging or discharging? | Overview → **Batteries** |
| How did any of these move over the last day? | Overview → **Power today** |
| How did they move over months? | **Analytics** — needs InfluxDB |

## The Analytics page

![Analytics page with the views Overview, Grid, Solar, Consumers and Battery, the device choice, the overlays with Grid switched on, the range buttons and the custom range, the Overview chart from InfluxDB and the KPI cards underneath](../../assets/screenshots/dashboard/dashboard-analytics.png)

**What you see:** two rows of controls, the chart, and the KPI cards.

1. **View** — **Overview**, **Grid**, **Solar**, **Consumers** or
   **Battery**. Each keeps the one chart and changes its series and the KPI
   cards; in **Grid** the **AC charging**, the part of the grid power the
   battery took, is the dotted line in the grid's colour. **Device** chooses
   one inverter instead of **All devices**.
   **Consumers** stacks the five [consumers](consumers.md) that drew most on
   the rest of the house, with one KPI card for each and one for the rest, and
   has no device choice and no overlays. **Battery** holds everything about the
   batteries, for every device at once or for one, see [Battery](#battery)
   below.
2. **Overlays** — **EMS target**, **Grid**, **AC charging** and **State of
   charge** add a series on top of the view, drawn as a dashed line; the state
   of charge gets its own percent scale on the right. **Battery** has
   overlays of its own.
3. **Range** — **1 h**, **6 h**, **24 h**, **7 d**, **30 d** or **365 d**, or a
   custom range with **From**, **To** and **Apply**.
4. The chart names its source, *From InfluxDB*, and **Table** lists the values.
   The battery is drawn below zero while charging and above zero while
   discharging into the inverter; the legend and the table say
   **Charge** or **Discharge**. The **Battery charged** and **Battery
   discharged** cards are both positive amounts. It zooms like every chart here; on Analytics a zoom
   asks InfluxDB for just the zoomed window, so the detail gets finer the further
   you zoom in, and the page stops refreshing until **Reset zoom** or **Esc**.
   The range only sets how wide the window is: swipe the chart sideways, scroll
   sideways over it or use **Earlier** and **Later** to move it — a day back to
   yesterday with **24 h**, for example — as far back as InfluxDB holds data;
   each stretch is read again in the detail its width allows. A stretch without
   data says so and lets you move on; the cards then name the window's dates
   and times.
5. The KPI cards integrate the energy in the loaded window and name it, for
   example **Solar · 24 h**. **Current state of charge** and **Runtime role**
   come from the live values.

### Battery

![Analytics, Battery view for all devices, measure Temperature: WR1's and WR2's warmest pack over a cold night, on a scale through 0 °C, the measures Power, State of charge, Temperature, Cells and Winter, Basic or Expert, the warmest pack as KPI card, and the States card opened with Heating for each device](../../assets/screenshots/dashboard/dashboard-analytics-batteries.png)

**Battery** shows what the batteries did, for **All devices** at once or for
one: its device choice lists every device with a battery the EMS controls, also
one that is offline now. It answers what a battery did in the cold: how warm
its packs were, whether it heated, how its
packs shared the work, and what the EMS decided for it.

With **All devices** each device gets its own line, named after it, and each
state in **States** a lane per device, for example **Heating · Grill** and
**Heating · Terasse**, so one glance shows which battery heated when. One device
draws its packs instead. **Winter** and, in Expert, **Current** and **Limits**
show one device at a time; picking one of them chooses the first device that
reports its packs, and **Power** goes back to all of them.

- **Measure** — one quantity at a time, each on its own scale:
  - **Power** draws the battery's power in watts, below zero while it
    charges and above while it discharges, as **Overview** draws it: for all
    devices one line per device, for one device its **Battery** beside every
    pack, so packs that do not share the work evenly show. **Battery charged**
    and **Battery discharged** of the period are the KPI cards, for all devices
    the sum of the devices drawn.
  - **Temperature** draws every pack of the device, **Pack 1**, **Pack 2**, …,
    in °C, each pack's warmest reading as the device reports it, and the
    **Inverter**, the device's own temperature, as a line of its own colour;
    for all devices each device's warmest pack. The scale always shows 0 °C,
    the line a battery has to be above before it charges. **Coldest pack** and
    **Warmest pack** of the period are the KPI cards, for all devices the
    warmest pack.
  - **State of charge** draws for all devices each device's state of charge,
    for one device every pack's own state of charge, **Pack
    1**, **Pack 2**, …, from 0 to 100 %. The device's **State of charge**, the
    overlay on the same axis, is one level for all of them, so two packs
    drifting apart show here first. **Emptiest pack** and **Fullest pack** of
    the period are the KPI cards, for all devices **Emptiest device** and
    **Fullest device**.
  - **Cells** draws for one device the lowest and the highest cell of one pack
    on a volt scale, with **Lowest cell** and **Highest cell** of the period as
    KPI cards; **Pack 1**, **Pack 2**, … choose the pack on a device with
    several. For all devices it draws each device's lowest cell, with the
    **Lowest cell** of the period as the KPI card.
    A dip of the lowest cell still shows in a long range, because each point
    keeps the lowest and the highest value of its interval. **Widest cell
    spread** is the largest gap between the two in any one reading, in mV:
    cells that drift apart are what a battery's balancing has to catch up
    with. A long range keeps it too, rather than mixing the lowest and the
    highest cell of different times.
  - **Winter** shows what a cold morning does to the battery in one view: what
    charged it, the sun or the grid, where the device's power went, and how
    warm the packs were meanwhile. Its chart draws the device's **Solar**,
    **AC charging** and **Output** in watts and the **Battery** below zero
    while it charges. **State of charge**, **Minimum SoC** and
    **Winter target** share the percent scale on the right. The
    **Temperature** chart under it draws the packs and the inverter as the
    Temperature measure does. Both charts show the same moment under the
    pointer, zoom together and end their time axes at the same place, and
    the States below add, in Basic too, the **AC charging role** and
    **Battery first**. A winter morning as one device measured it reads from
    left to right: the night took the charge below the minimum and the packs
    to about 0 °C; before sunrise the device turns **Heating** on and draws
    about 80 W from the grid for some 25 minutes, shown as **AC charging**
    and as the battery's charge while its state of charge stays put, until
    the packs are at about 6 °C; the sun rises, **Battery first** starts,
    the device gives the house no more than its minimum output and the sun
    charges the battery, with no **AC charging**; when the charge is back at
    the minimum, **Battery first** ends and the **Output** starts.

    ![Analytics, Battery view, measure Winter: a cold morning with the charge below the minimum, the packs heated from the grid before sunrise, shown as AC charging and the battery's charge, then the sun charging the battery with no AC charging and no output, the output starting when the charge is back at the minimum, the packs' and the inverter's temperature in a second chart under it, and the States card opened with Heating from the device and AC charging role and Battery first from the EMS](../../assets/screenshots/dashboard/dashboard-analytics-batteries-winter.png)
  - **Voltage**, in Expert, draws every pack's voltage across all its cells
    and the **Device**'s battery voltage, with **Lowest pack voltage** and
    **Highest pack voltage** of the period as KPI cards; for all devices each
    device's battery voltage, with **Lowest battery voltage** and **Highest
    battery voltage**.
  - **Current**, in Expert, draws every pack's current in amps, below zero
    while it charges like its power, on a scale that always shows 0 A.
  - **Limits**, in Expert, draws in watts what the battery accepts now,
    **Charge accepted** and **Discharge accepted**, as its battery management
    reports them, and the **AC charge limit** the device is set to. The
    hardware seen so far reports both accepted powers as 0 W, also while the
    battery charges, so they are not yet confirmed to mean what they say; one
    that never rises above 0 W in the range shown is left out, so the chart
    draws no flat line for it.
- **Basic** and **Expert** — Basic shows what a battery in the cold needs,
  how its packs share the work and what a winter morning does; Expert adds **Voltage**, **Current**,
  **Limits**, the winter overlays, the states the EMS keeps and the device's
  states not yet confirmed on hardware (**Too cold**, **Derating**) beside
  its **Error flag**.
  This browser remembers the choice.
- **Overlays** — **State of charge**; Expert adds **Minimum SoC** and **Winter
  target**, the minimum state of charge [winter mode](../../winter-mode.md)
  plans while it is on, both on the percent scale on the right. **Winter**
  draws all three anyway and offers no overlays.
- **States** — under the chart, open when the page opens; its title folds it
  away. Folded, it names the states that were on and for how long, for
  example *Heating 25 min · Battery first 1.4 h*. Open, each state is a lane on
  the chart's time axis with a bar where it was on and how long that was in
  total. The bars start and end where the chart's plot does, carry its grid
  and time labels and follow its zoom, so a moment sits under itself in every
  chart and lane; where the cursor rests on a chart, a line marks that moment
  across the lanes too. Each lane names where it comes from: *Device* for a state the device
  reports, *EMS* for one the EMS decided.
  - **Heating** (Device) — the device reports its battery heating on.
  - In Expert, and with **Winter** in Basic too, also **AC charging role**
    (EMS) — the device was in its AC charging role, charging from the grid
    as the EMS commanded or as the firmware started it; and **Battery
    first** (EMS) — [winter mode](../../winter-mode.md#pv-charges-the-battery-first) held the device's
    power to the house at its minimum output (`min_output_limit`) so that
    its solar power refills a battery the night left below its minimum SoC,
    until the charge is back at the minimum; when it starts and how long it
    may last, winter mode says. It has nothing to do with the temperature or
    with charging from the grid.
  - In Expert also **Too cold** (Device) — the device reports a pack too
    cold; **Derating** (Device) — the device reports reduced power; **Error
    flag** (Device) — the device reports an error. No device has yet been
    seen to report Too cold, nor Derating as anything but off, so what they
    mean is read from their names, not confirmed; Basic leaves them out.

  A state the device never reported in the period reads *not reported*, so it
  is not mistaken for off. Each point keeps whether the state was on at any
  time of its interval, so a short heating still shows in a 30-day range;
  where the points lie further apart than a minute, the time reads *up to*,
  as a whole interval counts for it. The
  states and the temperatures are recorded from this version on; see [A
  battery in the cold](../../technical/influxdb.md#a-battery-in-the-cold).

**What it changes:** nothing.

**If analytics is not configured:** the page shows **Long-range analytics** with
*InfluxDB analytics is not configured* — an explicit empty state, not an error
and not a chart of zeros. *InfluxDB analytics is not reachable* and *The InfluxDB
analytics schema is incomplete* name the other two cases, with the fix the
server suggests; the range buttons stay, so another range can be tried.

> **When analytics is not set up, there is no long-range history to show.** The
> dashboard says so rather than implying data exists. The power charts on the
> Overview and Devices pages keep working, because they come from the local
> SQLite store.

Enabling it: [Analytics / InfluxDB](../../technical/influxdb.md).

## Aggregation intervals

Longer ranges are aggregated into coarser buckets so a chart stays readable. A
7-day view is not sampled at the same resolution as a 1-hour view. Short spikes
visible at `1 h` can be averaged away at `7 d` — that is aggregation, not lost
data. Zooming in on Analytics asks for the finer resolution again.

## Missing or incomplete data

| Cause | What you see | Is it a bug? |
| --- | --- | --- |
| The EMS was stopped | A hatched gap in the chart | No |
| A value recorded only since a recent update, or the EMS started within the range | Analytics hatches the stretch before the first point | No |
| Device silent past `telemetry_max_age_seconds` | Every figure pauses, the period is marked `◦` | No |
| Analytics not configured | Analytics shows its empty state | No |
| InfluxDB configured but unreachable | *InfluxDB analytics is not reachable* | Check the InfluxDB service |
| History retention passed | The chart says *The local history keeps 48 h; older data is in Analytics.* | No — use Analytics for long ranges |

Gaps are shown as gaps. The EMS does not invent data for a period it did not
observe.

## What happens in the background

- Energy figures come from measurements the EMS recorded itself: the inverter
  output, and the grid, battery, solar and home readings integrated over the
  time between samples. They are the EMS's own measurement, not a billing
  figure, and they will not match a utility meter to the digit.
- Operational history is written to a local SQLite store; analytics ingestion
  into InfluxDB is a separate optional path.
- Analytics refreshes every 30 s while it is on screen; reading either never
  writes anything.

## Expected result

You can state how much the system delivered over a period, and you can tell the
difference between "it delivered nothing" and "nothing was recorded".

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| Analytics shows *not configured* | InfluxDB not configured | Expected. [Enable it](../../technical/influxdb.md) if you want long ranges |
| A power chart says *No history in this range yet.* | No operational history yet | Give the EMS time to record |
| Totals seem too low | This is inverter output, not household consumption | Compare with the right figure |
| Two sources disagree slightly | Different resolutions and ingestion paths | Expected at coarse aggregation |

## Recovery or next steps

- Live values → [Overview](overview.md)
- Why output was limited during a period → [Control pipeline](control.md)
- Set up long-range analytics → [Analytics / InfluxDB](../../technical/influxdb.md)

# Device cards

## Purpose

Read one inverter's live state: what it is producing, storing and delivering,
what the EMS wants from it, what its firmware reports, and — if the EMS does
not control it — why not.

## When to use this workflow

- One device behaves differently from the others.
- A device stopped contributing.
- You want to confirm a transport change took effect.
- You want to know whether the EMS may write to a device.

## Prerequisites

- The EMS running and the dashboard open. No sign-in needed to read.

## What you see

![Devices page with the grid meter card first, then a card each for WR1 and WR2 showing battery, solar, output and target with the other values folded under More values, and the energy flow per device below](../../assets/screenshots/dashboard/dashboard-devices.png)

The **Devices** page — *Inverters, batteries and grid meters* — has the grid
meter's card first, then one card per inverter, the energy flow drawn per
device, and a power chart for the last hours.

### 1 — An inverter card's header

The device's EMS name (`WR1`, `INV_1`, …) and a status:

| Status | Meaning |
| --- | --- |
| **Online** | Reporting fresh telemetry |
| **Offline** | Not reporting, or older than the stale threshold |
| **Disabled** | Switched off in the configuration; the EMS does not control it |

A device the EMS only reads carries **Telemetry only** under its name. A
device with a web page of its own carries a button beside its status that
opens the page in a new tab, for everyone who opens the dashboard: set it in
the Admin console on the device's card under **Advanced** (**Web page**).

### 2 — Battery

The state of charge as a large figure and a bar, with *charging +880 W*,
*discharging* or *idle* beside it and the configured **SoC range** underneath.
A read-only device that reports no charge level — an external inverter without
a battery — shows no battery, and the average state of charge leaves it out.
If the battery has a web page of its own (**Battery web page**, or a **Web
page** that belongs to the battery only), a small button beside **Battery**
opens it.

### 3 — The facts

Under the battery, the figures you look at most:

| Fact | Meaning |
| --- | --- |
| **Solar** | Solar input into this inverter |
| **Output** | AC power this inverter delivers |
| **Battery** | `+` charging, `−` discharging |
| **Grid** | The grid power the device measures itself, where it has a meter (an E3/DC, for example) |
| **Target** | What the EMS wants this device to deliver |
| **Charge** | Instead of **Target** while the EMS charges this device from AC |

Everything else the device reports waits folded under **More values**, whose
title says how many it holds, for example *More values · 7*:

| Fact | Meaning |
| --- | --- |
| **AC input limit** | The AC charge limit, where the device reports one |
| **Limit** | The output limit in force |
| **Packs** | The number of battery packs |
| **Pack state of charge** | The emptiest to the fullest pack's own state of charge, for example *30–70 %*, on a device with several packs that report it; the bar above shows the one level the device reports for all of them. The folded section lists each pack's |
| **Cell voltage** | The lowest and the highest cell voltage over the device's packs, for example *3.17–3.18 V*, where the packs report them |
| **Pack power** | What the packs report flowing in or out of themselves, for example *−4 W* while a device at its minimum SoC stands idle and **Battery** reads 0 W; positive while they charge, negative while they discharge, where the packs report it and name its direction. On a device with several packs the folded section lists each pack's |
| **Inverter temperature** | The inverter's own temperature, where the device reports one |
| **Pack temperature** | The coolest to the warmest battery pack, for example *13.0–25.0 °C*, where the packs report it; on a device with several packs the folded section lists each pack's |

A card shows only the parts its device has: a SolarFlow 800 without a battery
has no battery figure and no **Battery** fact, and a battery-only unit such as
a SolarFlow 2400 AC has no **Solar** and no **Solar · 4**. The power chart below
the cards leaves out **Solar** or **Battery** the same way, for the device it
shows or, under *All devices*, for the installation.

**Target against Output** is the useful comparison. They should meet within a
ramp. A lasting gap means something limits the device — the
[Control pipeline](control.md) names which stage.

### 4 — The folded sections

![WR1's card with More values, Diagnosis and Firmware status opened: limit, packs and inverter temperature, then no battery notices, battery voltage, Wi-Fi signal, then AC path, SoC guard and battery state](../../assets/screenshots/dashboard/dashboard-devices-details.png)

Under the facts, sections you open by clicking their name:

- **More values · 7** — the facts of the second table above, those the device
  reports.
- **Solar · 4** — the power on each solar input the inverter reports, **PV 1**
  to **PV 4**, when it reports more than one; an input it does not report, or
  one marked as having no module in the Admin console, is left out, keeping the
  numbers of the others.
- **Diagnosis** — what the battery and the device report beyond the main
  figures, each only where the device reports it, so the section stays short:
  - **Battery notices** — *None*, or each state that is on: **Heating** or
    **Error flag**. A state that is on also shows in the section's title,
    *Diagnosis · Heating* (two by their number), so it is seen folded. An
    offline device shows none, as a state from before is no state now. *Too
    cold*, *Derating* and what the battery accepts now are left out: no
    device has yet shown them to mean something. Analytics shows them in
    Expert.
  - **Battery voltage**, the device's own reading, and **Battery current**, the
    packs' together, negative while discharging, when every pack reports its
    own.
  - **Time left** — while the battery discharges, the device's own estimate,
    for example *1 h 35 min*.
  - **Wi-Fi signal** — in dBm; nearer 0 is stronger.
- **Packs · 2** — each pack, **Pack 1**, **Pack 2**, …, when the device has
  more than one: its charge beside its number, its cells, power and
  temperature, and below them its own voltage and current. The packs are
  numbered in the order of their serial numbers, which need not be the order
  the Zendure app lists them in; adding or removing a pack renumbers the ones
  after it, and the chart of a number goes on with the pack that has it now.
- **Firmware status** — what the device itself reports, translated into words:

  | Field | Example values |
  | --- | --- |
  | **AC path** | `AC output active`, `AC charge active`, `AC output standby` |
  | **SoC guard** | `Normal`, `Max SoC reached`, `Min SoC protection` |
  | **Battery state** | `Charging`, `Discharging`, `Standby` |
  | **DC path** | `DC battery output path`, `DC battery input path`, `DC standby` |
  | **Grid** | `Grid connected`, `Grid disconnected` |
  | **SoC calibration** | `No calibration`, `Calibration running` |

  A value the dashboard does not know is shown as `Unknown (value 9)`.
- **Device settings** — light, fan, buzzer and battery heating as the inverter
  reports them, for each one it has. **On → Off** means the value set in the
  [runtime settings](runtime-settings.md) has not reached the inverter yet. See
  [Device settings](../../technical/runtime-state.md#device-settings).

With [battery full-charge assist](../../battery-full-charge-assist.md) on, a
battery-backed device also carries a folded **Full-charge assist** section
whose title names its state, for example *Full-charge assist · Assist window
active* (*Assist scheduled*, *Assist active*, *Assist overdue*, *Restore
pending*, …). Open, it shows a sentence on what the EMS does next, and **Last
full charge**, **Next due** and the restore steps. While the assist charges the
battery (*Assist active*) the section stands open by itself, and folds again
once the charge is over, unless you opened or closed it yourself. While the
assist charges from the battery's own PV, it shows **PV charging** and **AC
charge from**, the time it may start charging from the grid.

Every visit starts with the sections folded, except a full-charge assist that
is charging. With **Remember open sections** switched on in the Admin console
(**Settings & devices → Features → Dashboard**,
`dashboard.remember_open_sections`, off by default), each browser keeps the
sections it opened and closed, device by device, and finds them so on its next
visit. Switched off again, every browser forgets them at its next visit.

### 5 — The grid meter, flow and history

The **Grid meter** card shows **Grid** (negative while exporting), **Home
use**, **Grid import today** and **Grid export today**, and this year's grid
import and export from the energy statistics, named by the year (*Grid import
2026*), once the year has a figure. If the meter does not answer, its status
reads **Offline** and the card says *The grid meter does not answer.* A
grid meter with a web page (**Web page** under **Advanced** on its card in the
Admin console) carries a button beside its status that opens it.

Below the cards, the **Energy flow** shows each inverter's solar and battery
running into it and its output joining the line into the home. The chart
underneath, **Power, last 24 h**, plots solar, inverter output and battery from
the local SQLite history; **All devices** chooses one device, the buttons
**1 h**, **6 h**, **24 h** or **7 d**, and **Table** lists the values. The battery
is drawn below zero while charging and above zero while discharging, and it
zooms, the same way as the chart on the [Overview](overview.md#5--today-and-the-power-chart).

When a device reports its cell voltages, **Cell voltage, last 24 h** follows:
the lowest cell in green and the highest in grey, for one device and one pack
at a time, on a volt scale that follows the values. Over **7 d** it shows
every few minutes, so a short dip can fall between two points; the
measure **Cells** of the [Battery](energy.md#battery) view on Analytics, which needs InfluxDB, keeps it. The device choice lists the
devices that report cell voltages, **Pack 1**, **Pack 2**, … choose the pack on
a device with several, and the range buttons and **Table** work as on the power
chart. The cell voltage says where a battery stands more directly than its
state of charge, which is the device's own estimate: two batteries at the same
40 % can sit a tenth of a volt apart, and a cell that climbs or sags while the
state of charge stands still shows what the estimate does not.

## Connection and control readiness

Which transport a device uses is configured in the Admin Console — see
[Device management](../admin/device-management.md). It decides what the EMS can
write, and so what changes on the card:

| Transport | What to expect |
| --- | --- |
| **Local API** | Lowest latency; full state reconciliation |
| **Local MQTT** | Low latency, no cloud dependency; power control only |
| **Zendure MQTT (cloud)** | Higher, less predictable latency; power control only |

**MQTT control devices take the power command only** — output, and a charge from
surplus where the model and its **AC charging** switch allow it (see
[AC charging from surplus](../../ac-charging.md)). State reconciliation
(`minSoc`, `socSet`, `smartMode`, `gridOffMode`, full-charge assist), the device
settings and the manual AC role are API-only, so those values do not change for
an MQTT-controlled device.

## Read-only and write-blocked devices

A device can be shown but not written to. The reasons, and where to fix them:

| Reason | What the card shows | Fix |
| --- | --- | --- |
| You are not signed in | Nothing different: the top bar shows **Sign in**; the EMS still controls normally | Nothing — this is display only |
| Device disabled | **Disabled**, *Disabled in the configuration; the EMS does not control it.* | Re-enable in [Device management](../admin/device-management.md) |
| Telemetry stale | **Offline**, *Excluded from regulation until it reports again.* | Restore the transport |
| No output control | **Telemetry only**, *Read-only device: the EMS shows its values and never writes to it.* | [Why a device is read-only](../admin/device-management.md#why-a-device-is-read-only) |
| External device | **Telemetry only**, read over MQTT by design | [External devices over MQTT](../external-devices.md) |
| Write gate off | The [Control pipeline](control.md) shows the write blocked | [MQTT write gates](../admin/mqtt.md#write-safety-gates) |
| Dry run / simulation | The EMS deliberately writes nothing | Configuration choice |

> Signing in or out changes what *your browser* may do, not the EMS. The EMS
> keeps controlling your hardware whether or not you are signed in.

## Offline and stale devices

![Devices page with WR2 offline: its status reads Offline, its values are dashes, the card says it is excluded from regulation, and the grid meter shows 120 W imported](../../assets/screenshots/dashboard/dashboard-devices-offline.png)

**What you see:** the device's status turns **Offline**, its measurements read
`—`, its battery is no longer shown, and the card says *Excluded from regulation
until it reports again.* On the Overview, **System status** reads *1 device(s)
offline* and **Active rules** lists **Offline devices**, naming it.

**What the EMS does:** it does **not** guess. A device whose telemetry is stale
is left out of the write decision instead of being commanded on old data. The
other devices carry the load, so grid import usually rises — in the screenshot
above, **Grid** `+120 W` instead of the usual near-zero.

**What to check, in order:**

1. Is the device powered and on the network?
2. For MQTT: is it still publishing to its broker? See
   [Maintenance → Device telemetry](../admin/mqtt.md#3--check-the-result)
   for age and metric counts.
3. For Local API: is the device's local API still enabled?
4. Run the **Hardware** diagnosis — see [Diagnostics](diagnostics.md).

## Several inverters

With more than one inverter, the EMS **allocates** the system target across
them rather than driving each one on its own:

- **PV first**: a device with its own solar input is preferred, so solar is
  used where it is produced.
- **PV priority** (`pv_priority_factor`) weights that preference.
- **Battery balance** adjusts each device's weight with a charge-balance
  multiplier, which is why **Active rules** may list it.

The split is the **Distribution** stage of the
[Control pipeline](control.md#03--distribution), and **Decision per device**
explains each share. A device contributing less than you expect is usually
correct behaviour, not a fault — check the allocation before changing anything.

## What happens in the background

- All values come from EMS telemetry. The dashboard renders; it does not measure.
- Firmware status is what the device reports, not an EMS interpretation.
- Whether a device may be written to is decided by the EMS write gates and
  capability detection, never by the browser.

## Expected result

For each device you can state: online or not, what it produces and delivers,
whether it is on target, and if not, which limit is responsible.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| Output stays below Target | A limit or ramp is active | [Control pipeline](control.md) |
| Device online but Output `0 W` | The allocation gave it nothing, or it is disabled | Check the distribution and the enabled state |
| Values are dashes, battery gone | Offline | See above |
| Values look right but the hardware disagrees | Possibly a second controller | Nothing else may write `outputLimit` |
| Firmware fields all standby | Device not in an energy path | See [observed firmware behavior](../../observed-firmware-no-energy-path.md) |

## Recovery or next steps

- Why this value → [Control pipeline](control.md)
- Change limits or the enabled state → [Runtime settings](runtime-settings.md)
- Change transport or identity →
  [Device management](../admin/device-management.md)
- Evidence for a report → [Diagnostics](diagnostics.md)

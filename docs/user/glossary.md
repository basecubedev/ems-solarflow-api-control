# Glossary

The words the app and these pages use, in plain language and in alphabetical
order. Each entry says what a word means; the link after it leads to the page
that explains it in full.

New to EMS SolarFlow? [Your first day](first-day.md) is where to start.

## AC charging

The EMS charges a battery with AC power from the house: from your own solar
surplus, on by default, or from the grid when you set an inverter's
[AC role](#ac-role) to charging. More: [AC charging](../ac-charging.md),
[AC charging draws from the grid](safety.md#ac-charging-draws-from-the-grid).

## AC role

Whether an inverter delivers power to the house (**Output (EMS regulates)**,
normal operation) or takes power in to charge its battery
(**AC charging (input)**). More:
[Runtime settings](dashboard/runtime-settings.md#3--the-cards).

## Admin Console

The app at `http://<host>:8090` that sets the EMS up and keeps it maintained:
device search, settings, updates, backups and diagnostics. It does not
regulate anything itself. More: [Admin Console](admin-console.md).

## Appliance and Appliance Manager

The appliance is a Raspberry Pi image that runs the EMS and nothing else. Its
Appliance Manager, at `http://<host>:8088`, looks after the Raspberry Pi:
operating-system updates, network, SSH and backup access. More:
[Appliance](appliance/index.md).

## Assistant

The Admin Console page that says what is still to do on your installation and
leads to the page for each task. More: [The assistant](admin/assistant.md).

## Backup and restore

A backup is a copy of your settings and data that the Admin Console makes;
restoring puts it back, after a preview of what would change. More:
[Backup and restore](admin/backup-restore.md).

## Battery full-charge assist

Makes sure each battery reaches its full charge, as the firmware reports it,
at least once in a set interval: every 28 days by default. More:
[Battery full-charge assist](../battery-full-charge-assist.md).

## Control on and off

**EMS enabled** lets the EMS regulate. Switched off, the EMS keeps reading and
showing and sets no new values: it only ends what it started, a charge or an
export it allowed, and the inverters keep their last output limit.
**Device enabled** does the same for one inverter. Switching control off
does not reset your hardware to a safe state by itself. More:
[Runtime settings](dashboard/runtime-settings.md#safe-defaults-and-safety).

## Dashboard

The pages that show what the EMS measures and does: Overview, Devices, Energy,
Control and more. Reading them needs no sign-in. More:
[EMS Dashboard](dashboard/index.md).

## Deadband

A change smaller than this threshold does not lead to a write, so the EMS does
not chase every few watts and spares the hardware. More:
[Deadbands, ramps and limits](dashboard/control.md#deadbands-ramps-and-limits).

## Diagnostics

Checks that look at the EMS, its devices and its settings and name what is
wrong, with the way to fix it. In the Admin Console under **Diagnostics**, on
the command line `emsctl.py diagnose`. More:
[Diagnostics and recovery](admin/diagnostics-recovery.md).

## Dry run

The EMS calculates and shows everything, but sends nothing to your inverters.
Use it to watch a new setup before it acts. More:
[When EMS starts writing](safety.md#when-ems-starts-writing).

## EMS

Energy management system: the program that reads your grid meter and your
Zendure devices every few seconds and sets how much power each inverter
delivers. It is the only part that controls your hardware. More:
[How it fits together](how-it-fits-together.md).

## Grid meter

The device that measures the power at your connection to the grid, such as a
Shelly with current clamps or a reader on your electricity meter. The EMS only
reads it. More: [Supported grid meters](supported-setups.md#supported-grid-meters).

## Grid target

The meter reading the EMS aims for: 0 W by default, so the house neither draws
from the grid nor feeds into it. More:
[Runtime settings](dashboard/runtime-settings.md#3--the-cards).

## Import and export

Import is power the house draws from the grid, export is power it feeds into
the grid. The EMS counts import as positive and export as negative watts, and
it expects your grid meter to do the same. More:
[Before the first live run](safety.md#before-the-first-live-run).

## InfluxDB

An optional database that keeps the long energy history the **Analytics**
page shows. Control and every other page work without it. More:
[Energy and analytics](dashboard/energy.md).

## Inverter

The device that turns the DC power of a battery or solar panels into AC power
for the house. A Zendure SolarFlow is an inverter and a battery in one.

## Local API (ZenSDK)

Newer Zendure SolarFlow models answer on your home network directly. It is the
fastest connection, needs no cloud, and is the recommended one. More:
[Local API](connection-types.md#local-api-zensdk).

## Local MQTT

A device sends its readings to an MQTT broker in your own network, and the EMS
reads them there. More: [Local MQTT](connection-types.md#local-mqtt).

## Max total power

The most power all inverters together may deliver to the house. More:
[Runtime settings](dashboard/runtime-settings.md#3--the-cards).

## Min output limit

The lowest output the EMS sets on an inverter, because some hardware behaves
poorly at very small values. More:
[Deadbands, ramps and limits](dashboard/control.md#deadbands-ramps-and-limits).

## minSoc

The battery reserve: the state of charge a Zendure device stops discharging
at. [Winter mode](#winter-mode) raises it in the cold months. More:
[Winter mode](../winter-mode.md).

## MQTT

A message protocol that many smart-home devices use to publish their readings.
The EMS can read meters and devices over it, and brings its own broker and a
mapping for devices whose format it does not know. More:
[MQTT broker and mapping](admin/mqtt-mapping.md).

## Night idle

At night, with the batteries at their reserve, the EMS parks the inverters at
the minimum output instead of regulating. More:
[When the EMS deliberately does not write](dashboard/control.md#when-the-ems-deliberately-does-not-write).

## Operating settings and installation settings

Two files with two jobs. `config/config.json` holds the installation: devices,
connections, grid meter, write gates and power limits; a change takes effect at
the next EMS start, a power limit the Admin Console saves at once.
`data/runtime-state.json` holds the operation: the values you change live on
the dashboard, which take effect in the next cycle. More:
[Runtime state vs config.json](dashboard/runtime-settings.md#runtime-state-vs-configjson).

## Output limit

The power an inverter is told to deliver (`outputLimit`): the value the EMS
writes, adjusted every few seconds. More: [Control pipeline](dashboard/control.md).

## PV

Photovoltaics: your solar panels and the power they produce.

## PV-first

When the EMS shares the house's demand between several inverters, it prefers
the ones that have solar power of their own, so the sun is used before a
battery. More: [Control pipeline](dashboard/control.md#03--distribution).

## Ramp

A limit on how fast a value may change from one cycle to the next, so the
output moves in steps rather than jumps. More:
[Deadbands, ramps and limits](dashboard/control.md#deadbands-ramps-and-limits).

## Safe mode

While a template placeholder is left in the settings, such as an example
address or `YOUR_SN`, the EMS calculates but writes nothing. The Admin
Console's **Status** page says *EMS writes nothing yet* and names the field.
More: [When EMS starts writing](safety.md#when-ems-starts-writing).

## Savings

An estimate: the energy your inverters delivered at their output times your
electricity price, which you enter in the Admin Console. More:
[Energy savings](energy-savings.md).

## Schedule

Switch points that change operating settings at set times, once or
repeatedly, such as a lower output limit every evening. More:
[Schedules](dashboard/runtime-settings.md#schedules).

## Self-sufficiency

The share of the house's use that came from your own energy, solar or battery,
rather than from the grid. More:
[Overview](dashboard/overview.md#2--the-four-status-tiles).

## SoC

State of charge: how full a battery is, in percent.

## socSet

The charge limit: the state of charge a Zendure battery charges to at most. The
[battery full-charge assist](#battery-full-charge-assist) raises it to 100 %
when a full charge is due.

## Support bundle

A file with the diagnosis, the settings with secrets removed, and the recent
state, to attach to a question or an issue. More:
[Support bundles](admin/diagnostics-recovery.md#support-bundles).

## Support status

How sure the project is that a device works: **Validated** (confirmed on real
hardware), **Family-supported** (same protocol as a validated device),
**Reverse-engineered** (built from public information, not yet confirmed) or
**Telemetry only** (shown, never controlled). More:
[Device support status](supported-setups.md#device-support-status).

## Surplus export

A device with a full battery, or none, may pass all its solar power through
(the Zendure app's export switch) while another device can charge from it, so
the power is stored instead of lost. More:
[Features that write on their own](safety.md#features-that-write-on-their-own).

## System Build

A version of the software: an Admin Console and an EMS made to fit together,
checked as a pair before they are installed. A **Stable** build is a tested
release and the normal choice; the **Rolling** build (`latest`) carries the
newest code before it is released, a **Release candidate** a release still
being tested, and a **Development** build unfinished changes for testing.
More:
[Guided setup](admin/guided-setup.md#01--choose-and-verify-the-system-build).

## Winter mode

Raises the battery reserve ([minSoc](#minsoc)) step by step in the winter
months, October to March by default. More: [Winter mode](../winter-mode.md).

## Write gate

Safety switches that have to be open for the EMS to write: one for each kind
of connection, and one for the battery and device settings. All of them are
open by default; closing one makes what it guards read-only. More:
[Safety](safety.md).

## Zendure HEMS

Zendure's own controller in the Zendure app, like Smart Matching and energy
plans. It sets the same values the EMS sets, so it must be off while the EMS
runs. More: [Before the first live run](safety.md#before-the-first-live-run).

## Zendure MQTT (cloud)

The connection through Zendure's cloud, with your Zendure API key. It reaches
any Zendure device, but over the internet and with more delay. More:
[Zendure MQTT](connection-types.md#zendure-mqtt-cloud).

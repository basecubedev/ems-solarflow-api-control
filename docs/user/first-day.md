# Your first day with EMS SolarFlow

New to EMS SolarFlow? Start here. This page leads you from an empty machine to
an EMS you can leave alone, in the order the work happens. Every step links to
its full guide with screenshots; you do not need any other page to begin.

Words you do not know yet are explained in the [glossary](glossary.md).

Want to look around first? The [demo](https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/) is the EMS dashboard with sample
data, in your browser: click through every page, nothing is saved. Only the
dashboard is in it, not the Admin Console with the guided setup.

## What you need

- **A Zendure inverter with a battery** that EMS can control, such as a
  SolarFlow 800 Pro 2, 800 Plus or 2400 Pro. Check yours in
  [Supported setups](supported-setups.md).
- **A grid meter EMS can read**, such as a Shelly Pro with current clamps or a
  reader on your electricity meter. Which fits in which country:
  [grid meters by country](supported-setups.md#grid-meters-by-country).
- **A machine that is always on**: a 64-bit Linux machine you already run
  with Docker, a Proxmox VE server, or a Raspberry Pi for the appliance image. 512 MB of RAM are
  enough, 1 GB with the optional energy history. Which Raspberry Pi fits which
  way: [Hardware requirements](hardware-requirements.md#which-raspberry-pi).
- **One home network** for all of them, and internet access once, to download
  the software.
- **No other controller** that sets your inverter's power. Zendure's own
  HEMS, Smart Matching and energy plans, or a smart-home automation, would
  fight the EMS. Switch them off before the first start
  ([why](safety.md#before-the-first-live-run)).

## 1 — Install

Pick the path that matches your machine.

| Your machine | What you do | Guide |
| --- | --- | --- |
| A Raspberry Pi that does nothing else | Write the appliance image to a card, plug in Ethernet, power on, open `http://ems-solarflow.local:8088`, create the password and install EMS Admin | [Flashing the card](appliance/install.md), then [First start](appliance/first-start.md) |
| A machine you already run with Docker | Run the install script, open `http://<host>:8090` and create the password | [Admin Console](admin-console.md), then [First start and sign-in](admin/first-start.md) |
| A Proxmox VE 9 server | Run one command in the host's shell, open the address it names on port 8090 and create the password | [Proxmox VE container](proxmox.md), then [First start and sign-in](admin/first-start.md) |

The appliance image is **partly confirmed on physical hardware**: one
Raspberry Pi 3B+ has booted it and updated itself, but nothing is proven yet
about EMS on a board or about the other models
([what that means](appliance/index.md#what-not-confirmed-means)).

Either way you end up in the same app at `http://<host>:8090`. One password
protects everything: the dashboard, the Admin Console and, on the Raspberry Pi,
the Appliance Manager.

## 2 — Set it up in the browser

On a new machine the app opens on its welcome screen. It shows two equal ways
side by side, each with its advantages and drawbacks:

- **Set up automatically** searches your network, shows the batteries and the
  grid meter it found, and after **Save and start** sets everything up with the
  recommended settings. See [Automatic setup](admin/automatic-setup.md).
- **Set up step by step** is the guided setup, five steps:

| Step | What happens | What you do |
| --- | --- | --- |
| 01 Version | You choose the software version | Choose a **Stable** one, the normal choice, and press **Verify the System Build** |
| 02 Devices | The setup searches your network | Wait until your inverters and the grid meter are listed |
| 03 Settings | The setup builds your settings from what it found | Check the names, and set the power limits under **Control and safety** to your installation: they start from an example installation's |
| 04 Prepare | The settings and the installation files are written | Nothing: it starts on its own; then **Next** |
| 05 Start | The EMS starts | Press **Start EMS** |

Every step is explained in [Guided setup](admin/guided-setup.md).

**Want to watch before the EMS acts?** In step 03, open **Control and safety**
and switch on **Dry run**. The EMS then calculates and shows everything, but
sends nothing to your inverters. Once you trust what you see, switch it off
again under **Settings & devices** → **Safety**; check 3 below needs it off.

## 3 — Check that it works

Press **Open the dashboard** at the end of the setup and spend ten minutes with
it.

1. **The Overview's first tile** says *All normal* and *EMS regulating*, with
   every device online. Anything else names the problem
   ([Overview](dashboard/overview.md#2--the-four-status-tiles)).
2. **The grid meter points the right way.** Switch on a kettle: the grid power
   must go *up* (import is positive). If it goes down, the meter's direction is
   reversed; see [Troubleshooting](troubleshooting.md).
3. **The EMS answers.** With **Dry run** off and the battery charged, the
   inverter's output rises within a few seconds of the kettle, up to its limit,
   and the grid power falls back towards 0 W, where the EMS aims by default.
4. **Each inverter is ready.** The **Devices** page shows each one online, and
   says why when one may not be controlled
   ([Device cards](dashboard/devices.md#connection-and-control-readiness)).
5. **The reasons make sense.** The **Control** page says in plain words what
   the EMS is doing now and why each inverter got its value
   ([Control pipeline](dashboard/control.md#what-the-ems-is-doing-now)).

The Admin Console's **Status** page says whether the installation is in order.
*EMS writes nothing yet* means it still runs in safe mode, and the page names
the reason.

## 4 — Before you leave it alone

- **Make a first backup.** The assistant shows it as the next step
  ([Backup and restore](admin/backup-restore.md)).
- **Know how to stop it.** Switch **EMS enabled** off on the dashboard's
  **Control** page. Your inverters keep their last output limit.
- **Know what acts on its own.** Winter mode, the battery full-charge assist
  and the export of PV a device cannot store change settings without you
  ([Features that write on their own](safety.md#features-that-write-on-their-own)),
  and AC charging charges a battery from your surplus
  ([AC charging draws from the grid](safety.md#ac-charging-draws-from-the-grid)).
  All of them are on by default; switch off any you do not want.
- **Read [Safety](safety.md) once.** It is short.

## When something is off

1. Read the Admin Console's **Status** page: each finding comes with the way to
   fix it.
2. Run the checks under **Diagnostics**
   ([Diagnostics and recovery](admin/diagnostics-recovery.md)).
3. Look up the symptom in [Troubleshooting](troubleshooting.md) or the
   [FAQ](faq.md).
4. Ask in the [community chat](community-chat.md), or open a
   [GitHub issue](https://github.com/basecubedev/ems-solarflow-api-control/issues).

## What to read next

- [How it fits together](how-it-fits-together.md): what the EMS, the Admin
  Console and the Appliance Manager each do.
- [EMS Dashboard guides](dashboard/index.md): every page of the dashboard.
- [Maintenance](admin/maintenance.md): change settings, add devices, update.
- [Glossary](glossary.md): the words the app and these pages use.

Setting the EMS up by hand, with `config.json` and the command line? Follow the
[first-run checklist](../first-run-checklist.md) instead of steps 2 and 3.

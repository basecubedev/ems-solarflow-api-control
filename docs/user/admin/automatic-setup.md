# Automatic setup — install EMS with one click

## Purpose

Install EMS on a host with nothing installed in one go: the console takes the
newest stable release, searches your network, builds the settings with their
recommended values, shows you what it found, and after one **Save and start**
writes the settings, downloads EMS and starts it.

It is the [Guided setup](guided-setup.md) run through by itself. The steps,
the checks and the safety rules are the same; you only do not see its pages.

## When to use this workflow

- A first installation with Zendure batteries on the local API and a grid
  meter the search finds on its own.
- You are happy with the recommended settings for now. Every one of them can
  be changed afterwards in [Settings & devices](maintenance.md#3--change-settings).

Use the [Guided setup](guided-setup.md) instead for MQTT or the Zendure cloud,
a device the search cannot reach, a grid meter that needs a password or a
pairing, or anything you want to set before EMS starts.

## Prerequisites

- The Admin Console running and signed in — see [First start](first-start.md).
- Nothing installed yet on this host.
- Docker available to the Admin container.
- Your batteries switched on, on the same network as the host, with their local
  API switched on.
- A grid meter on the same network. See [Supported setups](../supported-setups.md).
- Internet access once, to download the images.

## Step-by-step instructions

### 1 — Open the welcome screen

![Welcome screen on a host with nothing installed, without the side menu: the EMS SolarFlow mark, Welcome to EMS SolarFlow with a short explanation, and side by side the two ways Automatic and Step by step, each with its advantages, its drawbacks and its button, Restore a backup below them, and Need help? with the community chat and the links to the guides, the Discussions and a new issue](../../assets/screenshots/admin/admin-welcome.png)

**Where:** on a host with nothing installed the console opens on the welcome
screen, **Get started** in the title. The [assistant](assistant.md)'s
**Set up a new system** leads here too.

**What you see:** *Welcome to EMS SolarFlow* and what EMS does in two
sentences. Like an installer, the screen has no side menu; the top bar keeps
**Help**, **Appearance** and **Sign out**. Below, the two ways stand side by
side as equals, each with its advantages and drawbacks:

| | **Automatic** | **Step by step** |
| --- | --- | --- |
| What it does | Searches your network and sets EMS up with the recommended settings; you see what it found before anything is saved | The [Guided setup](guided-setup.md), five steps with every setting in your hand |
| Advantages | One click, no pages to go through; finds your Zendure batteries and your grid meter on its own; the recommended settings can be changed at any time later | Every connection: local API, MQTT and the Zendure cloud; adds by hand what the search does not find; you choose the release and every limit before EMS starts |
| Drawbacks | Only devices the search finds on its own; no Zendure cloud or MQTT login, no special setup | Takes longer, five pages to read and confirm; more decisions, some of them need background knowledge |
| Button | **Set up automatically** | **Set up step by step** |

Below them, **Restore a backup** opens Backups with **Bring a backup back**
ready, for a system you move here, and **Need help?** gathers the ways to ask:
the community chat with its code for a phone, this guide, the Discussions, a
new issue, the documentation and the glossary. The same section stands below a
stopped setup.

**What you select:** **Set up automatically**.

### 2 — Wait while it searches

**What you see:** *Setting up EMS SolarFlow…* and three lines that tick off
one after the other:

| Line | What happens |
| --- | --- |
| **Choose the newest release** | The newest stable release is downloaded and checked, as in the Guided setup's step 01. When the Admin Console itself has to follow that release, it is updated first; the page reloads from the new console and carries on |
| **Search the network** | The search of step 02, on every network the host is in |
| **Prepare the settings** | The settings of step 03, built from what was found and checked by the server |

**What it changes:** no settings are saved yet; only an Admin Console that had
to follow the release has been updated. The setup workflow on the server holds
the draft, exactly as the Guided setup does.

**If you change your mind:** **Set up step by step instead** opens the Guided
setup where the search stands, with everything found so far.

### 3 — Check what it found

![Found on your network: a smart meter as the grid meter and two SolarFlow 800 marked Inverter with battery, each with its address, the release below them, and Save and start, Search again and Change step by step](../../assets/screenshots/admin/admin-automatic-setup-found.png)

**What you see:** *Found on your network*, one line per device — the grid meter
first, then each Zendure device — with its name and address, and its model
where the name does not already say it. On the right each line says what the
device is: *Grid meter*, *Inverter with battery* for a model with solar inputs
(such as the SolarFlow 800 Pro 2 or the Hyper 2000), *AC-coupled battery* for
one without (such as the SolarFlow 2400 AC), or *Inverter* when the hardware
catalogue does not say which kind the model is (such as the SolarFlow 4000 Mix
AC+). A device found over MQTT is named the same way, by the model the search
settled on, and *Inverter* while its model is still open.
Below the list stand the release and the
power limits EMS will keep to: *max 800 W · per device 800 W* with the
recommended values.

**What you check:** that every battery of yours is listed and that the grid
meter is the one at your home's grid connection.

**When it asks something:**

| It says | What to do |
| --- | --- |
| *The search found more than one grid meter* | Choose yours in the list above it; the settings are checked again |
| *No battery was found* | Check that the battery is on, on the same network and its local API is switched on, then **Search again** |
| *No grid meter was found* | **Search again**, or **Change step by step** to add it by hand |
| *The settings need a look* | **Change step by step** opens the settings with what needs a change |

**What you select:** **Save and start**. **Change step by step** opens the
Guided setup's settings instead, with this list in them.

### 4 — Save and start

**What you see:** *Saving and starting…* with **Save the settings**,
**Download the EMS** and **Start the EMS**. The download runs once and can take
a few minutes; how far it is shows beside the line.

**What it changes:** `config/config.json` is written, the containers are
prepared and EMS starts — the Guided setup's steps 04 and 05. **Set up step by
step instead** stays offered: it opens the Guided setup at the step that is
running.

**Expected result:** *EMS is running*, with **Open the dashboard** and **To the
assistant**. A notice says *EMS is installed and running*.

## What happens in the background

- The one-click setup uses the Guided setup's own workflow on the server, with
  the same checks, the same refusals and the same transition. Nothing is
  saved before **Save and start**.
- It takes the release the Guided setup suggests first: the newest stable one.
- Its settings are the recommended values: devices active, control switched
  on, the write gates of the Zendure connections at their defaults, and the
  power limits of the template. EMS regulates as soon as it runs.
- The browser keeps a mark while it runs. After a reload, a sign-in or an Admin
  Console update the welcome screen carries on where it stood; every other page
  shows **Continue the setup**, which leads back here.
- When it hands over, the Guided setup opens at the step that needs you, and
  that step holds everything found and checked so far.

## Expected result

- `config/config.json` written with the devices from the list and the
  recommended settings.
- The EMS container running and the dashboard's pages answering in the app.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| *The automatic setup stopped* | A step needs an answer the one-click setup does not give on its own | **Continue step by step** opens the Guided setup at that step; **Try again** repeats it |
| *The Admin console could not be updated to the newest release* | The console could not replace itself | **Continue step by step**; step 01 shows why and offers the update again |
| *The EMS could not be prepared* | Docker is not reachable, or an installation or workspace is in the way | **Continue step by step**; step 04 says what and asks before it replaces anything |
| *The EMS did not start* | A container is in the way or the workspace cannot be written | **Continue step by step**; step 05 offers the fix |
| A battery is missing from the list | The search could not reach it | **Search again**; else **Change step by step** and add it by hand |

## Recovery or next steps

**After a successful setup:**

1. [Check that it works](../first-day.md#3--check-that-it-works).
2. Read [Safety](../safety.md), and set the power limits to your installation
   in [Settings & devices](maintenance.md#3--change-settings).
3. Make a first backup — the [assistant](assistant.md) shows it as the next
   step.

**To start over:** the Guided setup's **Start setup over**, below every step,
removes the draft and the progress; the installed system stays as it is. See
[Guided setup](guided-setup.md#recovery-or-next-steps).

# Overview page

## Purpose

The **Overview** is the console's home page: the page it opens on, and the
first entry of the side menu. Until the EMS runs on this Raspberry Pi, it
welcomes you with the **next steps** from a freshly flashed card to a running
EMS, each with its state and the button for it. Once the EMS runs, it says
what the Raspberry Pi is doing and whether anything needs you, and carries the
actions you need most often. It is also where this guide explains how every
change on the appliance works: a plan you read and confirm, and a banner that
follows it to the end.

The page only reads and links. It never installs, restarts, changes or deletes
anything by itself.

## When to use this workflow

- You opened the console: at its bare address it always opens here.
- You want to know what is still to do on a fresh or half-finished appliance.
- You want to know whether the appliance is healthy.
- The pill in the top bar or a dot in the menu says something needs attention.
- You want to restart or repair EMS Admin, install security updates, or restart
  or shut down the Raspberry Pi.

## Prerequisites

- You are signed in — see [First start](first-start.md). An address that names
  a page, such as `…:8088/#/updates`, opens that page instead; an old bookmark
  of the assistant page, `…:8088/#/assistant`, opens the Overview.

## Step-by-step instructions

### 1 — Before the EMS runs: read the welcome

![The Overview on a freshly flashed appliance: the welcome says the appliance is ready for the EMS and carries the Set up EMS button; the next steps with Install EMS Admin highlighted and Choose a version, Set up the EMS later, the network done, security updates and backup access still to do; then the tiles for the Raspberry Pi, the updates and the network, and the quick actions for updates and power](../../assets/screenshots/appliance/appliance-overview-fresh.png)

**What you see:** while the EMS does not run, *Welcome to EMS SolarFlow* at the
top, and one sentence that says what the appliance is right now:

| The appliance | The welcome says |
| --- | --- |
| Docker does not run, or is not installed | *Docker does not run on this appliance, so nothing can be installed or started.* |
| Nothing is installed yet | *This appliance is ready for the EMS. Install EMS Admin first; it then sets up the EMS.* |
| EMS Admin is there but not ready: stopped, starting, failing its health check, missing or being replaced | *EMS Admin is not ready yet. The steps below say why and what to do.* |
| EMS Admin runs and is healthy, and there is no EMS container yet | *EMS Admin runs. Set up the EMS in it; its assistant leads the way.* |
| The EMS container exists but does not run | *The EMS is set up but does not run. EMS Admin shows why.* |

The rows are checked in this order: Docker first, because without it nothing
else can be told; a running EMS wins over anything EMS Admin reports, because
the EMS keeps running when EMS Admin does not, and then the page shows the
verdict of step 3 instead. While the status cannot be read, the page shows
that verdict as well: *This appliance could not be read.*

Under the sentence, as under the verdict, what needs your attention — see
[step 4](#4--act-on-what-needs-your-attention) — leaving out what a next step
below already says with its button while that step is not done: EMS Admin not
installed or not healthy, Docker not running, the EMS not running, security
updates waiting. The menu's dots still count them.

On a fresh card the **EMS** and **EMS Admin** tiles and the **EMS Admin
recovery** quick actions are left out: there is nothing to show or restart yet.
A fresh card is not a broken one either: an EMS Admin that was never installed
is the next step, not a fault. While nothing else needs your attention, the
pill in the top bar says **Ready to set up** and the **Raspberry Pi** tile
**Healthy**; the menu's dot beside EMS Admin is the quiet one, white or blue as
the colour scheme has it. An EMS Admin that was installed and has gone again is
still a **Problem**.

**Set up EMS.** On a fresh card, while Docker runs, the welcome carries one
button, **Set up EMS** — *Installs the latest stable EMS Admin and then opens
it, to find your devices and start the EMS. You read the plan first.* It plans
the install of the latest stable EMS Admin: you read the plan and press
**Install**, and the banner follows the install. Once it has succeeded and EMS
Admin has an address, the console acknowledges the install and opens EMS Admin
in this tab, where its welcome screen sets up the EMS — see
[First start](first-start.md#4--set-up-ems-with-one-click). While it installs,
the welcome says *EMS Admin is being installed. It opens here by itself once it
is ready.* An install that does not succeed opens nothing: the banner says
what happened, and the button is offered again. For another version, **Choose
a version** on the **Install EMS Admin** step opens the EMS Admin page.

Only the tab that pressed the button goes on to EMS Admin, and only for that
install; a reload while it runs leaves the tab on the Overview.

**What it changes:** nothing, until you confirm the plan of **Set up EMS**.

### 2 — Before the EMS runs: work through the next steps

**What you see:** the **Next steps** card with five rows, in the order a fresh
appliance takes them:

1. **Connect to your network**
2. **Install EMS Admin**
3. **Set up the EMS**
4. **Install security updates**
5. **Set up backup access** — optional

The card's subtitle counts the done rows: *2 of 5 done*, or *Everything is set
up.* once all five are done, the optional one included. While a row cannot be
told yet, no count is shown at all, so a count never claims more than the
appliance has said. The card is there until the EMS runs.

Each row has a state on its right:

| State | Meaning |
| --- | --- |
| **Done** | The fact the step checks is true on this appliance |
| **To do** | It is not, and the row carries the button that does it |
| **Later** | It waits for an earlier step: the EMS is set up in EMS Admin, so it waits until EMS Admin runs and is healthy |
| **Unknown** | The fact could not be read just now, is still loading, or is changing: EMS Admin starting or being replaced. Never shown as done |

**The next step** is the first row that is **To do**, leaving out the optional
backup access. Only once nothing else is to do does **Set up backup access**
become the next step. The next step is highlighted with a coloured frame, and
its button is the primary one. Rows further down that are also **To do** keep
their buttons, in the quieter style.

**What you select:** the button of the highlighted step.

**What it changes:** nothing yet. Every button opens the page where the work is
done; nothing happens until you read and confirm a plan there.

**Expected result:** after you finish the work and come back, the row reads
**Done** and the next row is highlighted.

**How each step decides.** Each step looks at one fact the console already
reads for this page and the **SSH & backup access** page, and nothing else.

**Connect to your network** is **Done** when the appliance reports full
connectivity, and then says over which connection: *Online over HomeNet.* When
it reports limited connectivity, a login page or none, the row is **To do** —
*The appliance is not fully online. Check its WLAN on the Network page.* — and
**Open the network** opens [Network](network.md). Until the appliance has
reported its connectivity, the row is **Unknown**: *This could not be read
just now.*

**Install EMS Admin** goes by what Docker and the EMS Admin deployment report,
Docker first:

| The appliance reports | The row says | State and button |
| --- | --- | --- |
| Docker is stopped or not installed | *Docker does not run, so EMS Admin cannot run either. Diagnostics says more.* | **To do**, **Open Diagnostics** |
| No EMS Admin deployment and no container: a fresh card | *Nothing is installed yet. EMS Admin sets up the EMS and keeps it up to date.* | **To do**, **Choose a version**, which opens the EMS Admin page; **Set up EMS** in the welcome installs the latest stable one |
| A deployment, but the container is gone | *The EMS Admin container is gone. Repair it on the EMS Admin page.* | **To do**, **Restart or repair** |
| The container exists but does not run | *EMS Admin is installed but does not run. Start or repair it.* | **To do**, **Restart or repair** |
| It runs, and its health check has not answered yet | *EMS Admin is starting; its health check has not answered yet.* | **Unknown**, no button: wait |
| It runs, and its health check fails | *EMS Admin runs, but its health check fails. Restart or repair it.* | **To do**, **Restart or repair** |
| The EMS Admin console is replacing itself, during its own update | *EMS Admin is being replaced right now.* | **Unknown**, no button: wait |
| It runs and is healthy (or has no health check) | *EMS Admin runs and is healthy.* | **Done** |

**Restart or repair** opens the [EMS Admin page](recovery.md#ems-admin-or-the-ems-is-not-running),
where restarting and repairing are plans you confirm.

**Set up the EMS** goes by the EMS container, by the name the appliance's
deployment gives it:

| The appliance reports | The row says | State and button |
| --- | --- | --- |
| The EMS container runs | *The EMS runs.* | **Done** — whatever EMS Admin reports |
| EMS Admin is not done yet, including while it starts | *Comes after an earlier step.* | **Later** |
| EMS Admin is healthy, and no EMS container exists | *EMS Admin sets up the EMS: its assistant finds your devices and starts it.* | **To do**, **Open EMS Admin** |
| EMS Admin is healthy, and the EMS container exists but does not run | *The EMS container is there but does not run. Look at it in EMS Admin.* | **To do**, **Open EMS Admin** |
| The EMS Admin state or Docker's containers could not be read | *This could not be read just now.* | **Unknown** |

**Open EMS Admin** opens the EMS Admin console in a new tab, at this
appliance's address and the EMS Admin port. Its own
[assistant](../admin/assistant.md) then leads through the guided setup:
choosing the version, finding your devices and starting the EMS. The button is
there only while EMS Admin is installed and its port could be read from the
appliance's settings.

**Install security updates** goes by the operating-system update check:

| The appliance reports | The row says | State |
| --- | --- | --- |
| Security updates are waiting | *2 security updates are waiting.* | **To do**, **Open Updates** |
| The update check failed, or the package manager needs recovery | *The update check failed; the Updates page says why.* | **To do**, **Open Updates** |
| None are waiting | *No security updates are waiting.* | **Done** |
| The check has not answered yet | *This could not be read just now.* | **Unknown** |

A package index that is merely old does not count as a failed check. **Open
Updates** opens [Updates](updates.md#the-operating-system), where the install
is a plan you confirm.

**Set up backup access** is optional. It is **Done** when the read-only backup
account `ems-backup` has at least one public key — *Backups can be copied off
with your key.* — and **To do** otherwise: *Optional: add your public key to
copy backups off this appliance.* **Add a key** opens
[SSH & backup access](backup.md). If the backup account could not be read, the
row is **Unknown**.

**The menu shows when something is left.** An amber dot beside **Overview**
means EMS Admin or the EMS is not installed or not running; a quieter dot,
white or blue as the colour scheme has it, means security updates are waiting,
or the network has no gateway to the outside or asks for a sign-in. A network
with a gateway that does not reach the internet, and backup access, which is
optional, stay steps on the page and never mark the menu.

### 3 — Once the EMS runs: read the verdict

![The Overview with the EMS running: the verdict that the appliance needs a little attention with the security updates waiting and Open Updates, the tiles for the Raspberry Pi, the EMS, EMS Admin, updates and the network, and the quick actions for EMS Admin, updates and power](../../assets/screenshots/appliance/appliance-overview.png)

**What you see:** once the EMS runs, one sentence at the top that is the
appliance's own judgement, the same one the pill in the top bar shortens:

| The verdict | The pill |
| --- | --- |
| *This appliance is healthy.* | **Healthy** |
| *This appliance is running and needs a little attention.* | **Attention** |
| *Something on this appliance is not working.* | **Problem** |
| *This appliance could not be read.* | **Not readable** |
| *This appliance could not be classified.* | **Unclear** |
| *Reading the appliance…* | **Reading** |

On a fresh card with nothing else to report, the welcome stands here instead
and the pill says **Ready to set up** — see [step 1](#1--before-the-ems-runs-read-the-welcome).

Under it, how many things need your attention — or *Nothing needs your
attention.* — and when the page last read the appliance: *read at 15:30:00*.
The console reads it again every few seconds by itself; the refresh button in
the top bar asks at once and reads the lists the pages hold, too.

**What it changes:** nothing.

### 4 — Act on what needs your attention

**What you see:** below the verdict or the welcome, everything that needs you,
worst first:
errors, then warnings, then notes. Each entry says what it is, what was
observed and what to do about it, and carries a button to the page that can act
on it — **Open Updates**, **Go to the EMS Admin page** (the EMS Admin page of
this console, not the EMS Admin console itself), **Open Diagnostics**, **Open
Settings**. An appliance with nothing to
report shows nothing here.

The menu carries the same information: a page with something waiting gets a
dot, coloured by the worst entry, and a screen reader hears *needs attention*
beside the page's name. On a phone the dot also sits on **More** when the page
is under it.

If the appliance could not be read at all, that is itself the only entry —
*The appliance status could not be read* — and it says that nothing on the page
came from the appliance. The tiles below then show dashes, and you are told why
before you read them.

Messages the appliance words itself and this console has no translation for
are shown as the appliance wrote them, in English.

### 5 — Read the tiles

**What you see:** up to six tiles, in this order. A state is never a colour
alone: every pill also carries a word.

| Tile | Reading it |
| --- | --- |
| **Raspberry Pi** | The board model; the operating system, how long it has been running, its temperature and the free storage, with a bar for the storage in use. The pill is the appliance's overall level: **Healthy**, **Needs attention** or **Not working**. Above 80 °C the board throttles; check its ventilation |
| **EMS** | *The controller that runs the battery*: whether it runs; Expert adds its container's name. Before the EMS is set up: *No EMS container exists yet. The EMS is set up in the EMS Admin console's guided setup.* A stopped EMS says that nothing controls the battery |
| **EMS Admin** | *The console that sets up and runs EMS*: the installed version, and **Healthy**, **Not answering** or **Missing**. Expert adds the container state and the image digest |
| **Updates** | *Raspberry Pi OS packages*: how many security and other updates wait, and whether a restart is required. Expert adds how old the package index is |
| **Docker** | *The container engine EMS and EMS Admin run in*: **Running**, **Stopped** or **Not installed**. Basic shows it only while Docker does not run; Expert always, with the engine version |
| **Network** | The hostname; the local name, the active connection and the addresses. Expert calls the local name by its protocol, *Local name (mDNS)* |

Two things are deliberately elsewhere, because they belong to a page that can
act on them: the Appliance Manager's own version and the pending packages are
on [Updates](updates.md), and the backup export is on
[SSH & backup access](backup.md).

### 6 — Use a quick action

**What you see:** **Quick actions** — *Every action shows its plan first and
waits for your confirmation* — in three groups; two while nothing is installed. They are alternatives, not
steps; use the one that applies.

| Group | Buttons | What they do |
| --- | --- | --- |
| **EMS Admin recovery** | **Restart**, **Repair**, **Go to the EMS Admin page** | Restart the EMS Admin container — the first thing to try when EMS Admin does not answer but the box is fine; inspect the deployment and preview what a repair would fix; open the EMS Admin page |
| **Updates** | **Open Updates**, **Install security updates** | Open the Updates page; plan the waiting security updates. With none waiting the second button is greyed out, and the reason says so |
| **Power** | **Restart Raspberry Pi**, **Shut down** | The whole box. EMS control stops while it is down |

Always use **Shut down** before pulling power. A card that loses power
mid-write is the most common way an appliance breaks.

## Changing something

Every action that changes the appliance — here, on any other page, and behind
the next steps' buttons — works the same way.

1. **Press the button** for what you want, for example **Restart Raspberry Pi**.
2. **Read the plan.** The appliance works out what it would do and the page
   shows it in a dialog: *Nothing has changed yet. Read the plan, then confirm
   it to start.* — what will happen, to what, and what is kept as it is. A plan
   the appliance refuses says *This plan cannot run: the appliance refuses it
   for the reasons below. Nothing has changed.*, lists the reasons and cannot
   be confirmed.
3. **Confirm or drop it.** The confirm button names the act — **Confirm**,
   **Install**, **Apply**, **Restart**, **Shut down**, **Roll back** — and is
   red for an act worth a second thought: one that can cut the page off, go
   back to an older version or open a root login. **Cancel**, the close button
   or Esc drops the plan, and nothing is left behind.
4. **Follow it.** The operation shows at the top of every page: what it is, the
   stage it reached, its last steps with their times, and its state —
   **Running**, **Verifying**, then **Completed**, **Incomplete**, **Failed**,
   **Rolled back**, **Manual action required** or **Cancelled**. It survives a reload or a closed browser,
   because it runs on the appliance, not in the page. An operation that has
   started cannot be interrupted, and the banner says so.
5. **Acknowledge it.** Once it ended, the banner stays until you press
   **Acknowledge**, so a result is never missed. A support archive is
   downloaded from there.

A plan is not a promise that it will succeed; it is a statement of what will be
attempted. The appliance runs one operation at a time: while one runs or waits
for confirmation, another plan is refused with *Another operation is running or
waiting for confirmation*, and the banner can cancel one that waits.

A restart or shutdown of the Raspberry Pi turns the page into *Waiting for the
appliance*, which looks for the appliance by itself (**Check now** asks at
once). After a restart you sign in again. When another Appliance Manager
version starts answering — after an update, or after going back to the kept
package — the page loads itself again from that version, so it never runs
against a Manager it was not made for.

## Basic and Expert

The **Basic** / **Expert** switch in the top bar changes how much is shown; on
a phone it is on **Settings** under **Detail level**. Expert adds the image
digests, container names and IDs, plan fingerprints and image references, the
Docker tile while Docker runs, the age of the package index, every log source,
all operating-system updates with **Plan all updates**, the exact release tag,
and the package-manager repairs, which Basic shows too as soon as the package
manager needs one. It does not unlock anything a Basic reader
needs: the same actions are there in both. The choice is kept in this browser
only.

## What happens in the background

- The page reads the appliance's status every two seconds while you are signed
  in and the appliance answers, and the backup-account listing the **SSH &
  backup access** page reads for the next steps. Nothing on the page is decided in the browser:
  the verdict, the findings and every state are the appliance's.
- A plan is made by the appliance's privileged agent and sealed with a token;
  only the plan shown can be confirmed.

## Expected result

You know what is still to do on this appliance and have the button for it, or,
once the EMS runs, whether the appliance is healthy, what needs you and which
page fixes it; every change you make goes through a plan you read first.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| *The appliance did not answer in time* after pressing a button | The plan took longer than the browser waited | Wait: the plan opens by itself once the appliance has made it |
| *The appliance is holding a plan this page did not ask for* | A plan from another tab or browser waits for confirmation | Cancel it in the banner, then plan again |
| Every tile shows dashes | The status could not be read | Read the entry at the top; open **Diagnostics** and create a support archive |
| A dot stays beside **Overview** in the menu | A next step is still to do; backup access and a network whose gateway does not reach the internet never mark it | The highlighted step is the one left. On a LAN without any gateway the network step and the dot stay; that is expected |
| **Install EMS Admin** stays **Unknown** | EMS Admin is starting, is replacing itself, or its state could not be read | Wait a minute; if it stays, look at the [EMS Admin page](recovery.md#ems-admin-or-the-ems-is-not-running) and **Diagnostics** |
| **Set up the EMS** stays **Later** | EMS Admin is not healthy yet | Do the **Install EMS Admin** row first |
| **Set up the EMS** has no button | The EMS Admin port could not be read from the appliance's settings | Press the refresh button in the top bar; the button comes back once the settings are read |
| **Set up backup access** stays **To do** after adding a key | The key was added to another account, such as the shell account | Add it for `ems-backup` on [SSH & backup access](backup.md) |
| *Your session ended* | The session timed out or the password was changed | Sign in again |
| *The Appliance Manager was installed and restarted* | An install or a step back of the Manager restarted its web service, which forgets every session | Sign in again |

## While the appliance is down

The EMS is what tells your battery and inverter what to do, and they keep the
last instruction until they get a new one. Whenever the appliance restarts —
a reboot, a shutdown, an operating-system update that needs one — that
instruction stays in force and nothing replaces it with a safe default.

Nothing is damaged by this; the hardware simply carries on doing what it was
last told. It is worth knowing before you start an update at a moment when the
setpoint matters.

## Recovery or next steps

- Install EMS Admin with one click → [First start](first-start.md#4--set-up-ems-with-one-click)
- Set up the EMS → the EMS Admin console's [assistant](../admin/assistant.md)
  and [guided setup](../admin/guided-setup.md)
- Updates in detail → [Updates](updates.md)
- WLAN, hostname, time zone → [Network](network.md)
- When something stops working → [When it stops working](recovery.md)

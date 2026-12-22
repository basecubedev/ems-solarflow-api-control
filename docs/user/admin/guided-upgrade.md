# Guided Upgrade — update an installed system

## Purpose

Move an installed EMS to a newer version safely: check the paired Admin + EMS
build, back up first, bring the settings file up to date, bring the Admin
Console to the same build, install the new EMS, and check that it runs.

## When to use this workflow

- A new release is out and you want it.
- You need a fix that landed in a later build.

**Not** for going back to an older minor or major version. Guided Upgrade moves
**forward**, or back by a patch inside the release line you are running, and
never proposes going back by itself. Further back belongs to
[Backup and restore](backup-restore.md).

## Prerequisites

- An installed, running EMS.
- Disk space for a backup and one more image.
- Internet access, unless the new image is already on disk.
- A few minutes without interrupting the host.

## Step-by-step instructions

### 1 — Open Updates

![Updates page: Versions and updates with EMS & Admin console v0.8.15 → v0.8.16 and Update to v0.8.16, Analytics database InfluxDB 2.7.11 up to date, How an upgrade runs and the proven pair, then the available versions with the channel filter, v0.8.16 recommended and the rolling build](../../assets/screenshots/admin/admin-updates.png)

**Where:** **Updates** in the menu; a dot on it says an update waits — a
release the last look at the versions proposed, or a newer InfluxDB the
running release ships. The **Update** tile of the [assistant](assistant.md)
and **Updates** on the Status page's **Versions** card lead here too.

**What you see,** from the top:

- **Versions and updates** — one line for each part, in the order to update
  them, each with its one button:
  - **EMS & Admin console** — the version that runs and, when a newer stable
    release is recommended, **Update to …**. With nothing to install it says
    **Up to date** and why.
  - **Analytics database** — the bundled InfluxDB version and, when the
    running release ships a newer one, **Upgrade to …** with *The update may
    take a very long time. Do not restart the system while it runs.* It is
    its own step, not part of the Guided Upgrade; see
    [step 7](#7--update-the-bundled-influxdb).

  **How an upgrade runs** opens the five things an update does. Below the
  lines: whether the Admin Console and EMS are one build — **Proven pair**,
  **Recorded pair**, **Not verified**, **Not a pair** or **Change in
  progress**. Once an update has run, *Last update: v0.8.16* names it.
- **The update** you chose, once you chose one: its own card, right below
  *Versions and updates*. Steps 2 to 6 happen in it.
- **Available versions** — *Recommended: v0.8.16*, then the versions grouped
  **Stable releases**, **Rolling build**, **Release candidates** and
  **Development builds**, each with its channel and a state such as **Newer**
  or **Already installed**. **Show all … versions** adds the ones that cannot
  be installed now, with the reason. The buttons above the list show **All**
  or a single channel, such as **Stable** or **Rolling**, each with how many
  versions it lists; the browser remembers the choice. Under **All** the
  development builds sit closed, with their number, until you open them.

**Which version is recommended:** the newest stable release that is neither the
one you run nor behind it, and only a stable release. On a stable release with
nothing newer to install, nothing is recommended and the page says so. On the
rolling `latest` the page says that only stable releases are suggested: the
next stable release newer than your build is (a build that names no release is
offered the newest stable release), and a newer `latest` you choose in the list
yourself. On a release candidate or a development build it asks
you to choose. Only a fresh setup without any stable release starts from
`latest`.

**Which rolling build:** `latest` is always called latest, so the page names
each build of it as the menu does, by its build number, short commit and when
it was built, for example *build 388 · 4aa9d7a · 12 Dec, 12:16*. The row
under **Rolling build** names the newest one the release catalogue knows, and on `latest` the line at the
top names the one you run. When the two are the same build, the newest is
**Already installed** and not offered again, and the top line says you run the
newest rolling build; it is listed under **Show all … versions**. That takes
the release catalogue as read just now: while the console can reach it only
from its copy of the last day, or not at all, the row stays selectable and says
nothing about being installed.

**What it changes:** nothing. Reading the page never downloads anything.

### 2 — Choose a version

![Update to v0.8.16 being checked: the card Update to v0.8.16 under Versions and updates, with the coloured bar Checking v0.8.16, a turning symbol, Running for 0:47 and a line along its foot](../../assets/screenshots/admin/admin-upgrade-verifying.png)

**What you select:** **Update to v0.8.16** on the **EMS & Admin console**
line, or **Choose** on any version in the list.

**What it changes:** nothing that runs on the device. The version is checked
at once: the Admin Console and EMS images are downloaded if needed and
verified as a pair, and the MQTT migration review is read with them.

**What you see while it works:** the card *Update to v0.8.16* opens right
below *Versions and updates*, and the page moves to it when it is out of view. A
coloured bar says *Checking v0.8.16*, with a turning symbol, a
line moving along its foot and *Running for 0:47* counting up; with motion
switched off under **Appearance**, the symbol and the line stand still. A
download takes a few minutes on a slow line or a Raspberry Pi; the bar stays
until the check is done. The chosen version in the list says **Checking**.

![v0.8.16 is ready to install: the green box with Runs now v0.8.15 → After the update v0.8.16, the three options side by side, the closed What happens, and the green Update to v0.8.16 beside Choose another version](../../assets/screenshots/admin/admin-guided-upgrade-plan.png)

**Expected result:** the card's mark turns green — *Checked. Nothing has
changed yet* — and the card opens with a green box: *v0.8.16 is ready to
install. The images are on the device and were checked as a pair.* Its last
line reads **Runs now** v0.8.15 → **After the update** v0.8.16. Below it are
the **Options** and the closed **What happens**, then **Update to v0.8.16**.
**What happens** opens to the steps, in order:

1. The new version is checked once more.
2. A backup is made and verified.
3. The MQTT setup is migrated — only when it has to be.
4. The Admin Console is updated and restarts; this page reconnects by itself —
   only when the build needs it.
5. EMS stops briefly and starts again as the new version. Control pauses for
   that time.
6. The checks confirm that everything runs.

**If it differs:**

- *The version could not be checked.* → **Check again**, or **Choose another
  version**. The registry may have limited the downloads; nothing changed.
- *An unfinished guided setup holds the console.* → **Discard the setup**
  removes that setup (the installed system is not changed by it), then the
  check runs again. A setup that has not finished tidying up is released under
  **System** — **Open System**.
- *The MQTT setup of 1 device is migrated to the new format.* — and, where it
  applies, which devices lose their output control. Read it before you start;
  see [MQTT](mqtt.md#zendure-mqtt-migration-during-an-upgrade).

### 3 — Check the options

| Option | Default | What it does |
| --- | --- | --- |
| **Back up first (recommended)** | On | Settings and local databases, so you can go back |
| **Bring the settings file up to date** | On | Checks it against the new version, adds new settings with their defaults and refreshes the comments |
| **Run the checks afterwards** | On | Confirms that EMS reads its devices and runs as it should |

Installing the new EMS is not an option: it is what the update is.

While the bundled InfluxDB is on, a line above the options says that a newer
InfluxDB the new version ships follows afterwards as its own step.

**Leave *Back up first* on.** It is what lets you go back. It runs under the
Admin Console that runs *now*, before any part of the update changes it.
Switched off, the page warns: *No backup is made first. Without one, there is
no way back if something goes wrong.*

### 4 — Start the update and follow it

![The update to v0.8.16 running: Check the new version, Back up and prepare and Update the Admin console done, Install EMS v0.8.16 running, Check that everything runs pending, running for 2:12](../../assets/screenshots/admin/admin-upgrade-running.png)

**What you select:** the green **Update to v0.8.16** at the foot of the card,
and confirm once in *Update to v0.8.16 now?*. There is no second,
Admin-specific confirmation.

**What it changes:** everything the card listed, in order.

**Expected result:** a bar at the top of the card says *The update is running*
and where: *Step 4 of 5 · Install EMS v0.8.16*, with *Running for 2:12*
counting up and a line along its foot that fills as the steps go by. Below
it, the page follows the update in five steps: **Check the new version**,
**Back up and prepare**, **Update the Admin console**, **Install EMS
v0.8.16**, **Check that everything runs**. Finished steps are ticked green;
the running step is highlighted, turns its symbol and says what it does. You
can leave the page; *You can leave this page; the update keeps running on the
device. Keep the device switched on.*

**If it differs:** a long step (an image download, the checks) keeps its
spinner rather than freezing. *Lost contact with the Admin console; the update
keeps running on the device. Trying again…* means only the page lost contact.

> Immediately before any change, the version is checked once more. If the
> image behind it moved since you chose it — a mutable `latest` re-pushed to a
> new digest — the update is refused before any backup, migration or
> installation, and the page asks you to check it again.

### 5 — Wait through the Admin Console's restart

![Update the Admin console is the running step, and the notice The Admin console does not answer. Reconnecting… at the top of the page](../../assets/screenshots/admin/admin-admin-update-reconnect.png)

**What you see:** when the build needs a new Admin Console, **Update the Admin
console** runs — *The Admin console restarts with the new version. This page
reconnects by itself.* — and while the old console is gone, *The Admin console
does not answer. Reconnecting…*.

**What it changes:** the Admin container is recreated on the new image.

**Expected result:** the page reloads from the new console and you stay signed
in: the console keeps its sessions across the restart. Only the first update
from a console that did not keep them yet asks you to sign in again with the
same password; the sign-in says why. The page then opens **Updates** and
follows the update on. The backup and the
first checks are **not** repeated.

**If it differs:** on a Raspberry Pi the restart can take several minutes;
after two the page says *This takes longer than usual…* and offers **Reload
page**. The update goes on either way. If the console does not return:

```bash
docker compose -f docker-compose.admin.yml logs
docker compose -f docker-compose.admin.yml up -d
```

### 6 — Confirm completion

![Update complete: EMS and the Admin console now run v0.8.16, before v0.8.15, finished 15:30, took 2:12, the backup made first, Next step: InfluxDB 2.9.1 with Update InfluxDB, then Open the dashboard and Done](../../assets/screenshots/admin/admin-upgrade-completed.png)

**What you see:** **Update complete** — *EMS and the Admin console now run
v0.8.16.* — with **Before**, **Now**, **Finished**, **Took** and **Backup made
first**.

When the new release ships a newer InfluxDB, **Next step: InfluxDB …** says
so, with *The update may take a very long time. Do not restart the system
while it runs.* and **Update InfluxDB**, which asks *Upgrade InfluxDB to …?*
as the **Analytics database** line does.

**What you select:** **Open the dashboard** to see live values again,
**Update InfluxDB** for the next step, or **Done**.

**Expected result:** EMS runs the new build and the pair is recorded as known
good. **Versions and updates** names the new version without a reload, and *Last
update: v0.8.16* stays on the page afterwards; the InfluxDB step waits on the
**Analytics database** line until you take it.

**Verify for yourself:** the Status page shows the new version, and the
[EMS Dashboard](../dashboard/index.md) shows live telemetry again.

### 7 — Update the bundled InfluxDB

**Where:** the **Analytics database** line under **Versions and updates**, or
**Update InfluxDB** at the end of step 6. It is offered while the bundled
analytics database is on and the running release ships a newer InfluxDB than
the one that runs; the menu's **Updates** carries a dot meanwhile.

**What you select:** **Upgrade to …**, then **Upgrade to …** again in *Upgrade
InfluxDB to …?*.

**What it changes,** in this order:

1. checks that InfluxDB runs and lists its buckets and tasks with the EMS
   token, and downloads the new image;
2. makes a full InfluxDB backup and checks it — it stays under **Backups**.
   If any of this fails, nothing is changed;
3. names the new version in `docker-compose.yml` and starts InfluxDB on it.
   The new version converts its data. **The update may take a very long time.
   Do not restart the system while it runs.** When the start takes long, the
   progress says *InfluxDB is still starting* and waits on; only an InfluxDB
   that does not keep running stops it. If it never answers, **Stop waiting**
   ends the run as not completed and leaves InfluxDB as it is; **Check again**
   finishes it later once InfluxDB answers on the new version with every
   bucket and task it held (the same ones, not ones made anew), and **Roll
   back to …** is offered as well. Analytics pauses meanwhile, and EMS keeps
   controlling;
4. checks that InfluxDB runs the new version and still has every bucket and
   task.

**Not enough memory:** the new version loads all stored history again when it
starts. When the device lacks the free memory for that, the line names the
new version but offers no **Upgrade to …**; it says how much memory the
upgrade needs and how much (memory and swap) is free. Switch on swap, shorten
the retention under **Settings** (**Analytics / InfluxDB**), or move to a
device with more memory first. On a device with 1 GB of memory, such as a
Raspberry Pi 3, keep the default retention: longer periods make InfluxDB need
more memory at every start, not only for the upgrade.

**What you see:** the **InfluxDB version** card below the list with each step,
then *InfluxDB is upgraded.* and the run. The line says **Up to date**, and the
dot on **Updates** goes out. A run that did not finish leaves the line on
**Look at it** and a warning dot on **Updates** until **Check again** confirms
the upgrade or **Roll back to …** undoes it. **Roll back to …** sits in the
card's closed **Way back to the previous version**, so that it is not pressed
by accident; open it to reach the button.

**The way back:** the older version cannot open the converted data, so it is
**Roll back to …**: InfluxDB stops, its data directory is set aside as
`data/influxdb-<version>-set-aside-<time>` (not deleted), the previous version
starts empty, and the backup is restored into it. Readings recorded after the
backup remain only in the set-aside directory, and those of the minutes the
way back takes are lost. It is offered as long as `docker-compose.yml` still
names the upgraded version and the backup is still there; nothing rolls back
by itself. Before it changes anything, the way back checks the backup, the
directories and the free space; when a later step fails, InfluxDB is put back
as it was before it. An upgrade or a way back does not run beside **Restart
EMS now**, **Repair analytics**, a restore, a Guided Upgrade or an Admin
update.

## Automatic update

Instead of starting each update yourself, you can let the Admin console do it
on a schedule: switch on **Automatic update** among the **System features**
under **Settings & devices → Features**. The line **Automatic update** on the
Updates page says whether it is on and leads there; once on, it names the next
run, for example *Next run: Tue 22 Dec, 02:37 · stable releases*, and how the
last run ended.

- **Off by default.** Switched on, it runs on Tuesday, at a minute between
  00:00 and 05:00 drawn once for your installation; choose the days (weekly on
  a day, daily, weekdays, weekend) and the window yourself.
- **What it installs:** what this page would offer you, through the same
  steps, a backup first. With **Stable releases** only a fix release of the
  line you run, unless you allow every newer one; with **Rolling (latest)** a
  newer build of latest.
- **When it stops:** an update that needs your decision (an MQTT migration to
  review, an unfinished setup) is left for you on this page and tried again
  next time. A run that fails pauses the automatic update: look at the update
  here, then press **Resume**.
- **InfluxDB** is upgraded too only when you switch on **Include InfluxDB**.
  The Appliance Manager never updates itself this way.

The settings are described in
[Configuration](../../technical/configuration.md#automatic-update).

## Cleanup

Every update leaves the images it downloaded on the device. So that a small
card or disk does not fill up, **Cleanup** among the **System features** under
**Settings & devices → Features** removes the oldest ones after each update.
It is on by default and keeps:

- **EMS and Admin builds to keep**: 5 by default, the running build and the
  way back among them;
- **InfluxDB versions to keep**: 2 by default, the running one and the way
  back of an InfluxDB upgrade.

0 keeps everything of its kind. It never removes an image another program on
the device uses. It also keeps a number of each kind of backup; see
[Old backups are removed by themselves](../admin-backup-restore.md#old-backups-are-removed-by-themselves).

Before an update downloads anything, the cleanup runs first, and then the
update needs **Free space an update needs** free on the device, 1 GB by
default. With less, choosing a version stops at once with *Only 0.4 GB are
free on the device and an update needs 1 GB*: remove old backups on the
**Backups** page or free space otherwise, then choose the version again. See
[Cleanup](../../technical/configuration.md#cleanup).

## What happens in the background

- **Admin and EMS are one build.** You make one version decision. Updating the
  Admin Console is a step of the update, not a separate choice — a matching
  Admin Console is kept as it is, a stale container-setup tag is corrected, a
  mismatched one is replaced.
- **The tag names the build; the digest is what runs.** After the check the
  release tag is only a label. The EMS image is pulled and written into
  `docker-compose.yml` by its exact verified digest (`…@sha256:…`), so a later
  registry change to that tag cannot alter your installed EMS or what a
  restart runs.
- **Ports an older installer opened move to this host only.** Where
  `docker-compose.yml` still publishes the EMS's own port 8080 or InfluxDB's
  8086 on every address, the update rewrites that line to this host's
  loopback, keeps a `.bak`, and says so once, with the `.env` line that opens
  the port again (`EMS_DASHBOARD_PUBLISH=8080`, `EMS_INFLUX_PUBLISH=8086`). The
  app stays at port 8090.
- **A running EMS container is the authoritative baseline.** If its image
  identity cannot be read, the installed release is shown as **unknown** with a
  warning rather than guessed from the container setup.
- **A merely prepared release is never shown as installed**, so downloading a
  newer build does not make a real update look like a downgrade.
- **The backup and the first checks run under the current Admin Console**,
  before it is replaced. The new one is never assumed first.
- **The update runs on the server.** Closing the page, a lost network or a
  sleeping laptop does not stop it; the page finds it again when you come back.

## Expected result

- EMS running the new build, by digest.
- A verified backup from before the change.
- The settings file brought up to date and checked against the new version.
- `data/`, volumes, backups and history unchanged.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| A version you expect is not in the list | The buttons above the list show a single channel, or the version cannot be installed now | Choose **All**; then **Show all … versions** |
| *The update did not start* | The server refused it before any work; *It stopped before anything was changed. EMS runs as before.* | Read the reason, fix it, choose the version again |
| The update is refused right at the start | The image moved since the check | Choose the version again; it is checked anew |
| *Only … GB are free on the device and an update needs … GB* | The disk is nearly full, even after the cleanup | Delete old backups on **Backups**, or lower the numbers under **Cleanup**, then choose the version again |
| *The GitHub Container Registry limits downloads just now* | The registry throttled you | Nothing changed; wait and **Try again** |
| The sign-in appears in the middle of the update | The Admin Console was replaced | Same password; the page follows the update on |
| A device would lose control | The MQTT migration review says so | Decide before you start — see [MQTT](mqtt.md) |
| An unfinished setup holds the console | An unfinished guided setup exists | **Discard the setup** first; an update never deploys over a setup |
| *The update did not finish* | A step failed | See below |

## Recovery or next steps

A stopped update does not throw the workflow away. The card says *The update
did not finish*, *Stopped at:* the step, whether anything may have changed
already, and offers the ways out the console can take at that moment:

- **Try again** — continues the update from the step where it stopped. Steps
  already done are not repeated.
- **Go back to the version that runs** — sets the Admin Console back to the
  last version that was verified with this EMS; the page reconnects by itself.
- **Cancel the update** — gives the update up. What it already changed stays;
  your running system, live settings and last known-good build stay as they
  are, and a backup brings back the state from before.
- **Choose a version** and **Backups** are always there.

When **Go back to the version that runs** finds the Admin Console already on
that version, nothing restarts; **System alignment** on the **Updates** page
then shows what is left: **Continue** checks that version's files, and after
that **Release the console** leads to **System**, where the recovery card frees
the console with one confirmation — see
[Diagnostics and recovery](diagnostics-recovery.md#unfinished-setup-or-update).

**Retry or recover:** try again when the cause was passing (network, rate
limit). Use the recovery card on **System** when the state itself is
inconsistent — for example the Admin Console was replaced but the update did
not finish.

**Rolling back:** if the new version misbehaves, restore the backup the update
made. A restore does **not** silently install an older EMS image — see
[Backup and restore](backup-restore.md#no-hidden-ems-downgrade).

**Full behavioural reference:** [Admin Maintenance](../admin-maintenance.md).

# EMS SolarFlow Admin Console

> **Video:** [Install Without Pi](https://www.youtube.com/watch?v=rx4xNv-EDIE)

The Admin Console (product name **EMS SolarFlow Admin**) is the local browser UI
for setup and maintenance. It runs next to EMS, not inside the control loop. EMS
still owns the control logic; the Admin Console is UI and orchestration only.

The Admin Console is a Docker path: Docker has to be installed on the host
before the installer is run — see [Before you start](#before-you-start). Run it
only on a trusted local machine.

## Use it for

- first setup
- device discovery
- settings and devices
- diagnostics
- updates
- backups
- restore

## Where to start

On a host with nothing installed the console opens on its welcome screen,
which sets EMS up with one click or leads to the step-by-step setup; see
[Automatic setup](admin/automatic-setup.md). Its **assistant** says what
kind of installation the host has, lists what is still to do — install EMS,
add your devices, make a first backup — with the button for the next step, and
links to the page for anything else you came to do. See
[The assistant](admin/assistant.md).

- **Set up a new system** — for a fresh install or a deliberate reinstall: the
  guided setup. See the [Guided setup](admin/guided-setup.md) and the
  [setup reference](admin-setup.md).
- **An existing system** — updates, settings and devices, services,
  diagnostics, backups and restore each have a page of their own. See
  [Maintenance](admin/maintenance.md) and the
  [maintenance reference](admin-maintenance.md).

The console works in English, German, Dutch or French, and on a phone; see the
[step-by-step guides](admin/index.md). Its previous design, **Classic**, has
been removed.

Changing actions show what they will do and ask for confirmation. Saving
settings, the guided upgrade and a restore back up what they replace first.

When the Admin Console updates itself during a guided upgrade, the page loses
contact for a moment, reconnects by itself and follows the update on.
Updating the Admin Console is a step of the upgrade — see
[Admin alignment (automatic)](admin-maintenance.md#admin-alignment-automatic).

## What the Admin Console looks like

Every screenshot on this page shows the current console, with demo data only
(fake devices, addresses, serials and versions). The step-by-step guides in
[docs/user/admin/](admin/index.md) walk through each page in detail.

### The side menu, the top bar and Status

![The Overview with the side menu on the left — Overview, Assistant, Updates, Settings and devices, Services, Backups, and under System Diagnostics and System — the top bar with All good, Sign out and the Appearance button, and the verdict Everything is in order with the four tiles, Control and safety and Versions](../assets/screenshots/admin/admin-overview.png)

The side menu lists the EMS dashboard's pages and the console's own in two
groups:

```text
Dashboard: Overview · Devices · Consumers · Energy · Analytics · Control · Schedule · Logs
Admin: Status · Assistant · Updates · Settings & devices · Services · Backups · Diagnostics · System
```

The dashboard's pages are readable without a sign-in, as the dashboard always
was; the **Admin** pages need it. Its foot holds **Hide menu text**. The top
bar names the page and shows the EMS's live state and, signed in, in one word
how the installation is — **All good**, **A note**, **Needs a look**, **Needs
attention**, **Not installed**, **Checking…** or **Unknown state** — a pill
that leads to **Status**, beside **Sign out**, [**Help**](#help) and the
**Appearance** button. When EMS itself reports a fault or a warning worse than
that, such as *Grid meter offline*, the pill names it as the Overview does and
leads there instead.

The **Status** page answers whether everything is in order: one verdict, what
needs your attention, ranked and with the way out of each, tiles for EMS, the
analytics database, control and the last backup, **Control & safety** — what
your saved settings allow EMS to do — and **Versions**. See
[Maintenance](admin/maintenance.md#1--read-the-status-page).

### The assistant

![The assistant on an installed system: Welcome to EMS SolarFlow, Next steps with Install EMS and Add your devices done, Make a first backup highlighted as the next step with Create backup, Watch your system set apart below them with Open the dashboard, and What would you like to do? with six tasks](../assets/screenshots/admin/admin-assistant.png)

The **Assistant** shows what kind of installation the host has, the next
steps — **Install EMS**, **Add your devices**, **Make a first backup** — each
**Done**, **To do**, **Later** or **Unknown**, the next one highlighted with
its button, then where they lead, **Watch your system**, and six tiles to the
pages for what you came to do. Opened at its bare address, the console starts
on the dashboard's Overview; while nothing is installed it starts on the
Assistant instead, and the menu leaves out the dashboard's pages until EMS has
settings the console can use. See [The assistant](admin/assistant.md).

### The guided setup

![Guided setup step 01 System Build: the five steps in the stepper, v0.8.16 verified with the six checks passed, and the Progress card](../assets/screenshots/admin/admin-guided-setup-start.png)

The **Guided setup** installs EMS in five steps — **System Build**,
**Devices**, **Settings**, **Prepare**, **Start EMS** — and installs nothing
until the last ones. It has no place in the menu: the assistant's **Set up a
new system**, the Status page of an empty host and the System page open it. See
[Guided setup](admin/guided-setup.md).

### Updates

![Updates: Versions and updates with EMS & Admin console v0.8.15 → v0.8.16 and Update to v0.8.16, the analytics database's InfluxDB up to date, the proven pair, and the available versions filtered by channel and grouped Stable releases and Rolling build](../assets/screenshots/admin/admin-updates.png)

**Updates** lists at the top what can be updated, in order: EMS and the Admin
Console with the recommended version, then the bundled InfluxDB, with an
upgrade when the running release ships a newer one; a dot on **Updates** in
the menu says one waits. Choosing a version checks it at once in a card right below, one
confirmation starts it, and the page follows it to **Update complete**. See
[Guided Upgrade](admin/guided-upgrade.md).

A page left open across an update would still run the version it was opened
with, while each page it opens after comes from the new one. The console's
pages come from the Admin console itself, so only an update of the console
makes them out of date, and a page then loads again within a minute, whatever
is being edited. Unsaved settings survive that, except the passwords in them;
a field being typed in, an open dialog, a schedule rule being written, a
restore being prepared or a password typed in the guided setup do not. If the
page notices the new version while such an edit is open, it shows **New
version** in the top bar for those seconds; a click loads it again at once.

### Settings & devices

![Settings and devices on the Features tab: the tabs Features, Add-ons, Safety, Expert, Devices and Customized, Search settings, and the Control features first, Winter mode opened](../assets/screenshots/admin/admin-settings-features.png)

**Settings & devices** has six tabs — **Features**, **Add-ons**, **Safety**,
**Expert**, **Devices** and **Customized** — and **Search settings** across all
of them. **Customized** lists every setting that differs from this release's
defaults, connections aside, with its saved value, any value the Dashboard
runs instead, and the default, and **Show** leads to the field. There is no
Basic/Expert switch as on the dashboard: everyday settings are on
**Features** and **Safety**, the system basics, logging, storage and control
tuning on **Expert**, and each feature folds its rarer fields away under
**Advanced settings** and **Expert settings**; a section without everyday
fields shows the first of those levels directly.
**Features** comes in two groups: **Control features** change what the EMS
writes to the devices (Winter mode, Battery care, Battery full-charge assist,
AC charging), **System features** show, record or connect (Zendure MQTT
telemetry, Energy savings, Dashboard, Frost recorder, Analytics, Forecast,
Automatic update). A bar at the foot of the page counts your
unsaved changes; **Check changes** shows what would change, **Save and apply**
writes it after a backup. The **Devices** tab holds the grid meter, the broker,
every device and **Search my network**. The **Forecast** feature starts with a
search that finds the installation's place by town or postcode; switched on
without a place, it opens on that search and its head says **Place missing**
([Forecast](dashboard/forecast.md#switch-it-on)). It runs only with
**Analytics**: while Analytics is off its switch is held off (**Needs
Analytics**), and while it is on, Analytics' switch is held on (**In use by
Forecast**); each section names why and links to the other. See
[Maintenance](admin/maintenance.md#3--change-settings) and
[Device management](admin/device-management.md).

### Services

![Services: EMS and the analytics database running, Restart and keep in step with the saved settings newer than the running EMS, and Restart EMS now, Repair analytics and Run the checks](../assets/screenshots/admin/admin-services.png)

**Services** shows EMS and the analytics database as they run, what a restart
changes, **Restart EMS now** and **Repair analytics**. See
[Maintenance](admin/maintenance.md#2--restart-ems-or-repair-analytics).

### Backups

![Backups: the backup count and folder, Create a backup with Everything recommended, Keep a copy elsewhere with Bring a backup back, and the list of backups with Details, download, Restore and delete](../assets/screenshots/admin/admin-backups.png)

**Backups** creates a backup, shows what is in one, downloads it, brings one
back and restores it after a preview. See
[Backup and restore](admin/backup-restore.md).

### Diagnostics

![Diagnostics after Run the checks: All checks passed, the EMS diagnosis with its metrics and sections, and the settings file, analytics database and runtime state checks](../assets/screenshots/admin/admin-diagnostics.png)

**Diagnostics** runs the read-only checks of the installed EMS, the EMS
diagnosis included. See
[Diagnostics and recovery](admin/diagnostics-recovery.md).

### System

![System: Files on this machine with the settings file, data folder and container setup found, Device telemetry with two brokers and two online devices, and the Guided setup card](../assets/screenshots/admin/admin-system.png)

**System** shows the installation's files, the device telemetry over MQTT, an
older MQTT setup that waits for migration, a guided workflow that can no longer
finish, and the way into the guided setup. See
[MQTT](admin/mqtt.md) and
[Diagnostics and recovery](admin/diagnostics-recovery.md#unfinished-setup-or-update).

### Help

**Help** at the right of the top bar opens *Need help?* on every page: the
community chat with its QR code, **How this page works** (the open page's
chapter of the user guide), **Ask a question** (Discussions on GitHub),
**Report a problem** (a new issue on GitHub), **Read the documentation**,
**Look up a word** (the [glossary](glossary.md)) and **Support bundle**, which
opens **Diagnostics**: its **Support bundle** button downloads the bundle a
report needs. The sign-in page shows the same help at the foot of its card,
without the page's chapter and the support bundle.

A card that explains how the EMS works, such as each step of the guided setup,
carries a book at the right of its head, and an opened feature under
**Settings & devices** begins with *Read about this in the guide*: both open
the user guide's chapter on it in a new tab.

### Language, colour scheme and density

![The same Overview twice, side by side: on the left in Graphite, on the right in Midnight](../assets/screenshots/admin/admin-appearance-themes.png)

The **Appearance** button at the right end of the top bar holds the colour
scheme (**Graphite** or **Midnight**, above), the language (**EN**, **DE**,
**NL**, **FR**), the density (**Normal** or **Compact**), the side menu and
motion. The language can also be chosen on the sign-in card. The choices are
stored in your browser, so they follow neither your sign-in nor the host:
another browser starts at the defaults again. The EMS Dashboard offers the same
choices and keeps its own. See
[Appearance, language and phone](admin/appearance.md).

### On a phone

![The Status page on a phone: the verdict, the four tiles in two columns, and the bar at the bottom with Overview, Devices, Energy, Status and More](../assets/screenshots/admin/admin-overview-phone.png)

On a narrow screen the side menu gives way to a bar at the bottom with four
pages — Overview, Devices, Energy and Status until you choose others — and
**More** for the rest, the language, the colour scheme and signing out; while
nothing is installed, the console's own pages instead. See
[Appearance, language and phone](admin/appearance.md#on-a-phone).

The side menu ends with the version that runs, and so does **More** on a phone:
a release by its version, `v0.10.9`; a `latest` build, which is always called
latest, by its build number and short commit, `latest · build 812 · 9168b7a`,
so you can tell which latest you have; a feature build by its short commit,
`dev · 9168b7a`. The line is the Admin console's own
build; Admin console and EMS are updated as one pair, so outside an update it
names the EMS as well. During a Guided Upgrade the console is replaced first;
when the two differ, **Updates** shows the console's version beside the EMS's.

The app can sit on a phone's or a tablet's home screen like an app of its
own, with the EMS SolarFlow mark and without the browser's address bar: open
`http://<host>:8090`, then **Add to Home Screen** in the browser's share or
menu button. On an iPhone or iPad this works over plain HTTP; Android's
Chrome offers it as an app of its own only over HTTPS with a certificate the
phone trusts (see [Optional HTTPS](#optional-https)) and otherwise adds a
shortcut.

### Demo videos

Two short demos (no audio, demo data only) step through the two main
workflows on the console's own screens, a few seconds each. Each demo ships in
two formats — MP4/H.264 (best for forums and mobile browsers) preferred, with
WebM as a fallback. If your Markdown viewer does not play a video inline, use
a download link under it; the screenshot under each video shows one of its
screens.

#### Fresh install — Guided Setup with hardware discovery

Pick a release → discover devices → review the generated settings and features
→ start EMS and open the dashboard.

<video controls muted playsinline width="880">
  <source src="../assets/videos/admin/admin-guided-setup-demo.mp4" type="video/mp4">
  <source src="../assets/videos/admin/admin-guided-setup-demo.webm" type="video/webm">
  Your browser does not support embedded videos.
</video>

[Download MP4](../assets/videos/admin/admin-guided-setup-demo.mp4) ·
[Download WebM](../assets/videos/admin/admin-guided-setup-demo.webm)

![Guided setup step 02 Devices: the search order, the search progress and the devices found](../assets/screenshots/admin/admin-discovery-preview.png)

#### Software update — Guided Upgrade with live validation

Choose a version → start the update → each step is ticked off (backup,
settings, Admin Console, EMS install, checks) until the update completes.

<video controls muted playsinline width="880">
  <source src="../assets/videos/admin/admin-guided-upgrade-demo.mp4" type="video/mp4">
  <source src="../assets/videos/admin/admin-guided-upgrade-demo.webm" type="video/webm">
  Your browser does not support embedded videos.
</video>

[Download MP4](../assets/videos/admin/admin-guided-upgrade-demo.mp4) ·
[Download WebM](../assets/videos/admin/admin-guided-upgrade-demo.webm)

![Guided upgrade: the chosen version checked, the options and the closed What happens, before the update starts](../assets/screenshots/admin/admin-guided-upgrade-plan.png)

Individual per-screen images live in
[docs/assets/screenshots/admin/](../assets/screenshots/admin/); to refresh them
for a new release, see the
[capture guide](../assets/screenshots/admin/README.md). How the videos are made:
[docs/assets/videos/admin/README.md](../assets/videos/admin/README.md).

## It does not replace EMS

- EMS still runs the control loop and remains the source of truth.
- EMS owns config semantics and backup/restore behavior — every backup is a
  normal EMS backup archive.
- Docker is the runtime. The Admin Console orchestrates EMS containers; it does
  not replace them.

## Files

| Path | Purpose |
| --- | --- |
| `config/config.json` | EMS config |
| `data/` | EMS runtime data (state, history, optional analytics) |
| `data/backups/` | EMS backup archives |
| `data/admin/` | Admin Console state, temporary files and logs |

## Start

### Before you start

The Admin Console runs as a container and orchestrates more of them, so Docker
has to be there first — the installer brings none of its own. You need **Docker
Engine with the Compose v2 plugin, v2.24.0 or newer**, and a daemon your user
can reach; on Windows, Docker Desktop with Linux containers. The installer
checks this before it writes anything and stops with the reason if something is
missing, so an install never gets half-way on a host without Docker.

```bash
docker compose version    # expect v2.24.0 or newer
docker info               # must succeed as the user who will install
```

Full host requirements: [hardware-requirements.md](hardware-requirements.md#software).

### Install

On a Proxmox VE 9 server, one command does all of this in a new container,
Docker included: [Proxmox VE container](proxmox.md).

Install and start the Admin Console in a local EMS folder:

```bash
mkdir -p ems-solarflow-api-control
cd ems-solarflow-api-control
curl -fsSLO https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/admin/install-admin-console.sh
sh install-admin-console.sh
```

It installs the newest release, the image tag `stable`, which moves on to
each new release, so the same command always installs the newest one.
`--tag latest` installs the rolling build of `main` instead, and
`--tag v0.11.12` one particular release. When the assistant installs the EMS,
it brings the Admin Console to the same release; from then on
[Updates](admin/guided-upgrade.md) moves both together.

### Check that it worked

Open:

```text
http://127.0.0.1:8090
```

From another machine — the usual case when EMS runs on a headless Pi — use the
host's address instead: `http://<host-ip>:8090`. The sign-in card appearing —
on a first start *Protect your Admin console*, which creates the password — is
the confirmation that the install succeeded; once signed in, the console opens
on its [assistant](admin/assistant.md). If the card does not appear:

```bash
docker compose -f docker-compose.admin.yml ps      # is the container up?
docker compose -f docker-compose.admin.yml logs -f # why it is not
```

An Admin Console installed this way comes back by itself after a reboot or a
Docker restart (`restart: unless-stopped`). If you stopped it yourself, it
stays stopped until you start it again. A `docker-compose.admin.yml` written by
an older installer says `restart: "no"` instead, and the installer keeps an
existing file. Change that one line to `restart: unless-stopped`, then run
`docker compose -f docker-compose.admin.yml up -d`. The Raspberry Pi appliance
makes this change itself (see
[Admin recovery](../appliance/admin-recovery.md#restart-start-stop)).

## Sign-in

The Admin Console uses the same password as the EMS Dashboard.

On the first start, if no password exists yet, the first browser user creates
it: *Protect your Admin console*. The password is stored in
`config/dashboard-auth.json` and is shared with EMS.

After that, sign in with the EMS Dashboard password. See
[First start and sign-in](admin/first-start.md). Below the password, set
apart by an *or*, **View the dashboard** opens the dashboard's Overview without
one, read-only; **Schedule**, **Logs** and every change still ask for it.

### Networking

The default uses **host networking**. EMS SolarFlow is a local LAN system, so
host networking lets discovery see the LAN more like a local host process, which
is the most reliable mode. The UI is then also reachable from another device on
your LAN at `http://<host-ip>:8090`.

Bridge networking is available with `--bridge`:

```bash
sh install-admin-console.sh --bridge
```

In bridge mode the container is isolated from the host network, Docker port
publishing controls how the UI is reached (`127.0.0.1:8090` by default), and
automatic LAN discovery can be less reliable — enter your LAN CIDR manually if a
scan sees only Docker networks.

Contributors who build from source use `deploy/admin/start-admin-setup.sh`.
See the [Developer Setup guide](../developer/developer-setup.md).

## Optional HTTPS

The Admin Console uses HTTP on port `8090` by default.

You can optionally enable a second HTTPS listener on port `8091` with `--https`:

```bash
sh install-admin-console.sh --https
```

HTTP stays available, so you are not locked out if your browser does not trust
the generated certificate. HTTPS is an additional URL
(`https://<host>:8091`), never a redirect.

If the Admin Console generates a self-signed certificate, your browser will show
a certificate warning. This is expected for local installations. Use HTTPS only
if you understand this warning or provide your own trusted certificate.

Do not expose the Admin Console HTTP or HTTPS ports to the internet.

## Safety

The Admin Console is designed for a trusted local EMS host or trusted LAN. The
Zendure local APIs are not encrypted. Do not expose the Admin Console — or the
EMS ports — to the internet. A deployment-capable Admin container controls the
host Docker engine, which is effectively root-equivalent.

Full technical reference: [admin-discovery.md](../technical/admin-discovery.md).

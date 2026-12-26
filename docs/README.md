# EMS SolarFlow Documentation

This is the documentation map. The root [README.md](../README.md) is the short
router that points you at one of three setup paths; this page lists everything.
Also online: <https://basecubedev.github.io/ems-solarflow-api-control/>

Questions or experiences to share? Talk with other users in the
[community chat on Matrix](user/community-chat.md).

Documentation is split by audience:

- **[docs/user/](user/index.md)** — setup, everyday operation and help. New here? Start with
  [Your first day](user/first-day.md).
- **[docs/technical/](technical/)** — architecture, internals and reference.
- **[docs/developer/](developer/)** — source checkout, tests, CI and design notes.

Normal users should start with **User documentation**.
Use **Technical reference** only when you need deeper behavior or implementation
details.
Use **Developer documentation** only for source checkout, tests, local builds and
contributing.

## Operating models

The Admin Console and the appliance image are the two user setup paths; both
converge on the same standard `config/config.json` layout. Docker Bootstrap,
the shell installer without the console, is discontinued since v0.11.0; an
installation made with it keeps running and moves to the Admin Console. The
appliance is **partly confirmed on physical hardware**: one Pi 3B+ has run the
image since 2026-08-29, without EMS on it -- see
[what that means](user/appliance/index.md#what-not-confirmed-means). Developer Setup is a
source-checkout path for development and contributing, not a normal user setup.

| Path | Audience | Start here |
| --- | --- | --- |
| Admin Console | Most users | [Admin Console](user/admin-console.md) |
| Proxmox VE container | A Proxmox VE 9 server: one command creates a container with Docker and the Admin Console | [Proxmox VE container](user/proxmox.md) |
| Appliance image | A Raspberry Pi dedicated to EMS — Pi 3, 3B+, 4 or 5 | [Appliance guides](user/appliance/index.md) |
| Developer Setup | Developers and contributors only | [Developer Setup](developer/developer-setup.md) |
| Docker Bootstrap (discontinued) | Installations made with it before v0.11.0 | [Move to the Admin Console](user/docker-bootstrap.md#move-to-the-admin-console) |

## User documentation

Setup, everyday operation and help. Normal users only need this section.
[user/first-day.md](user/first-day.md) is where a new user starts;
[user/index.md](user/index.md) lists every guide.

### Step-by-step guides

Screenshot-led walkthroughs. Each states what you see, what to select, what it
changes, and what to do when the result differs.

| Area | Document | Use |
|---|---|---|
| Admin Console | [user/admin/index.md](user/admin/index.md) | The assistant (where to start), first start, Guided Setup, Guided Upgrade, Maintenance, devices, MQTT, backups, recovery, appearance. |
| EMS Dashboard | [user/dashboard/index.md](user/dashboard/index.md) | Overview, device cards, energy, consumers, control pipeline, runtime settings and schedules, diagnostics, appearance. |

### Setup paths

The two paths named under [Operating models](#operating-models), in detail.
The Admin Console installs onto a machine you already run; the appliance image
is a whole system. Both converge on the same standard `config/config.json`
layout.

| Model | Document | Use |
|---|---|---|
| Admin Console | [user/admin-console.md](user/admin-console.md) | Recommended browser-guided setup, discovery, maintenance, updates and backups. |
| Proxmox VE container | [user/proxmox.md](user/proxmox.md) | One command on a Proxmox VE host: a container with Docker and the Admin Console. |
| Docker Bootstrap (discontinued) | [user/docker-bootstrap.md](user/docker-bootstrap.md) | Discontinued since v0.11.0: how an existing installation moves to the Admin Console. |
| Appliance image | [user/appliance/index.md](user/appliance/index.md) | A flashed Raspberry Pi that runs EMS and nothing else, and updates itself. |

### Admin Console guides

| Topic | Document | Use |
|---|---|---|
| Where to start | [user/admin/assistant.md](user/admin/assistant.md) | The Admin assistant: what is still to do on an installation, and the way to each task. |
| Admin setup | [user/admin-setup.md](user/admin-setup.md) | The guided setup: System Build, discovery, settings, deployment and start. |
| Admin maintenance | [user/admin-maintenance.md](user/admin-maintenance.md) | An existing system: updates, overview, settings and devices, services, recovery. |
| Backup and restore | [user/admin-backup-restore.md](user/admin-backup-restore.md) | Preview-first backup and restore from the Admin Console. |

### Everyday use and help

| Topic | Document | Use |
|---|---|---|
| Demo | [https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/](https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/) | The EMS dashboard with sample data in the browser; not the Admin Console. Built by `scripts/build_dashboard_demo.py`. |
| Your first day | [user/first-day.md](user/first-day.md) | Where a new user starts: what you need, install, setup, and how to tell it works. |
| How it fits together | [user/how-it-fits-together.md](user/how-it-fits-together.md) | The EMS, the Admin Console and the Appliance Manager: who does what, and where control happens. |
| Videos | [user/videos.md](user/videos.md) | Videos on YouTube and their guides. |
| Quickstart | [quickstart.md](quickstart.md) | Admin Console install, then the shell commands from config to dashboard. |
| First-run checklist | [first-run-checklist.md](first-run-checklist.md) | Safe validation sequence after the first config edit by hand. |
| Common commands | [common-commands.md](common-commands.md) | Daily Docker-first command sheet with native equivalents. |
| Config layout | [user/config-layout.md](user/config-layout.md) | Standard `config/config.json` layout and legacy migration. |
| Hardware requirements | [user/hardware-requirements.md](user/hardware-requirements.md) | RAM, storage and which Raspberry Pi models fit which install shape. |
| Supported setups | [user/supported-setups.md](user/supported-setups.md) | Whether your grid meter and devices fit EMS. |
| Connection types | [user/connection-types.md](user/connection-types.md) | Local API, Local MQTT and Zendure cloud MQTT — which hardware fits which. |
| External devices | [user/external-devices.md](user/external-devices.md) | Show an inverter or battery EMS cannot control: what to publish over MQTT, with examples. |
| Tibber Pulse IR | [user/tibber-pulse.md](user/tibber-pulse.md) | Read a Tibber Pulse IR bridge as an experimental grid meter: limits and setup. |
| Glossary | [user/glossary.md](user/glossary.md) | The words the app and the docs use, in plain language. |
| FAQ | [user/faq.md](user/faq.md) | Short answers for Admin, Docker, the appliance, config, dashboard, backups and updates. |
| Community chat | [user/community-chat.md](user/community-chat.md) | The project's chat room on Matrix: what Matrix is and how to join. |
| Troubleshooting | [user/troubleshooting.md](user/troubleshooting.md) | Short, Admin-first guide for common problems. |
| Safety | [user/safety.md](user/safety.md) | Simple pre-live checklist for hardware writes. |

### Install and features

| Topic | Document | Use |
|---|---|---|
| Install Docker | [install-docker.md](install-docker.md) | Docker Engine and Compose plugin install help. |
| Docker reference | [docker.md](docker.md) | Compose reference, published ports and persisted data. |
| Native Python / advanced | [native-python.md](native-python.md) | Manual venv setup with local config and dry-run checks. |
| Standalone dashboard | [dashboard.md](dashboard.md) | The live dashboard's pages, configuration, write mode, API and history sources. |
| Winter mode | [winter-mode.md](winter-mode.md) | Optional winter minSoc ramp and reconciliation. |
| Battery full-charge assist | [battery-full-charge-assist.md](battery-full-charge-assist.md) | Optional EMS-managed full-charge assist. |
| AC charging | [ac-charging.md](ac-charging.md) | Charging from grid surplus. On by default. |
| Quality and maintenance | [quality-and-maintenance.md](quality-and-maintenance.md) | How the project is tested, packaged and maintained. |

## Raspberry Pi Appliance Manager

**Technical reference.** For flashing a card and everyday use, see the
[appliance user guides](user/appliance/index.md).

Host management and recovery for a Raspberry Pi appliance. It runs as systemd
services outside Docker and stays reachable when the EMS Admin container, the
Docker daemon or EMS itself are unavailable. It never edits EMS configuration.

| Topic | Document | Use |
|---|---|---|
| Architecture | [appliance/architecture.md](appliance/architecture.md) | Product boundaries, the two host services and the operation model. |
| Installation | [appliance/installation.md](appliance/installation.md) | Supported Raspberry Pi models, the `.deb`, the layout and first-run setup. |
| Admin recovery | [appliance/admin-recovery.md](appliance/admin-recovery.md) | Install, reinstall, repair and roll back the EMS Admin container. |
| Console recovery | [appliance/console-recovery.md](appliance/console-recovery.md) | The rescue account and its documented password, and the order of attempts when the appliance will not come up. |
| OS updates | [appliance/os-updates.md](appliance/os-updates.md) | Security updates, full updates, package-manager recovery, and the Appliance Manager's own signed-package update and its deadline. |
| Hardware gate | [appliance/hardware-validation.md](appliance/hardware-validation.md) | The physical Raspberry Pi cases the image is not claimed without, and the authority on what is still NOT RUN. |
| SSH and backup access | [appliance/ssh-backup-access.md](appliance/ssh-backup-access.md) | SSH keys and the read-only, chroot-confined `ems-backup` account. SFTP only — rsync and scp are refused. |
| Network recovery | [appliance/network-recovery.md](appliance/network-recovery.md) | WLAN with automatic revert, hostname changes and lockout recovery. |
| Security model | [appliance/security-model.md](appliance/security-model.md) | The privilege boundary, the operation allowlist and secret handling. |
| Manager releases | [appliance/manager-releases.md](appliance/manager-releases.md) | Cutting, signing and publishing the package that *is* the appliance web interface, and what the index carries so an operator can go back. |
| Troubleshooting | [appliance/troubleshooting.md](appliance/troubleshooting.md) | Symptom-driven recovery and the error codes you may see. |
| Decision records | [appliance/adr/](appliance/adr/) | Why the appliance is shaped the way it is. |

## Technical reference

Architecture, internals and reference. You do not need this for a normal setup.

| Topic | Document | Use |
|---|---|---|
| Architecture | [technical/architecture.md](technical/architecture.md) | Project structure and runtime component boundaries. |
| Admin architecture | [technical/admin-architecture.md](technical/admin-architecture.md) | Admin Console = UI/orchestration, standard Docker layout, EMS/Core as source of truth. |
| Admin discovery | [technical/admin-discovery.md](technical/admin-discovery.md) | Full Admin Console internals: wizard, release/build identity, discovery, Docker setup, security. |
| System-build pairing | [technical/system-build-pairing.md](technical/system-build-pairing.md) | Admin and EMS as one paired system build: pair identity, alignment, embedded resources, known-good. |
| Admin workflow state | [technical/admin-workflow-state.md](technical/admin-workflow-state.md) | Persisted workflow-state inventory, config write paths, transition matrix and abandonment invariants. |
| Configuration | [technical/configuration.md](technical/configuration.md) | Static `config.json` keys, safety flags, devices, grid meters and winter settings. |
| Configuration examples | [configuration-examples.md](configuration-examples.md) | Copy/paste starting points for one or two devices, dry-run and live writes. |
| Control logic | [technical/control-logic.md](technical/control-logic.md) | Target calculation, filtering, allocation and write suppression. |
| Control flow | [technical/control-flow.md](technical/control-flow.md) | Visual map of where config values affect one control cycle. |
| Runtime state | [technical/runtime-state.md](technical/runtime-state.md) | Mutable operator state and fields changed by the CLI or the dashboard. |
| Storage | [technical/storage.md](technical/storage.md) | Where the EMS writes: one path per write target, RAM for the live files, SD card and USB wear. |
| Safety model | [technical/safety-model.md](technical/safety-model.md) | Write gates, runtime write types and the Zendure fields EMS writes. |
| Troubleshooting reference | [technical/troubleshooting-reference.md](technical/troubleshooting-reference.md) | Command-level diagnostics, log events and deeper failure analysis. |
| Backup/restore internals | [technical/backup-restore.md](technical/backup-restore.md) | CLI backup, dry-run restore checks, encrypted backups and full restore. |
| Analytics / InfluxDB | [technical/influxdb.md](technical/influxdb.md) | Optional long-range analytics with bundled or external InfluxDB. |
| Forecast internals | [technical/forecast.md](technical/forecast.md) | How the PV, load and battery forecast learns, what it fetches, stores and publishes. |
| Dashboard performance | [technical/dashboard-performance.md](technical/dashboard-performance.md) | Live-path render gating, SSE recovery, static caching, and the measured cost of the flow animation. |
| E3/DC Modbus interface | [technical/e3dc-modbus-interface.md](technical/e3dc-modbus-interface.md) | Measured read-only Modbus/TCP interface of an E3/DC system, and how the EMS reads it as grid meter and read-only device. |
| CLI reference | [cli.md](cli.md) | Full `emsctl.py` reference for runtime-state, diagnostics, config and backups. |
| Observed firmware behavior | [observed-firmware-no-energy-path.md](observed-firmware-no-energy-path.md) | Observed Zendure behavior when no energy path is available. |

## Developer documentation

For contributors and maintainers. Git clone and build-from-source belong here.

| Topic | Document | Use |
|---|---|---|
| Agent rules | [developer/agent-rules.md](developer/agent-rules.md) | Canonical project-wide rules for coding agents and maintainers. |
| Code intelligence | [developer/code-intelligence.md](developer/code-intelligence.md) | GitNexus and Serena for coding agents: which tool answers which question, and the rules that follow. |
| Review coverage | [developer/review-coverage.md](developer/review-coverage.md) | What whole-system reviews covered, what they fixed and what is still open. Read it before starting a review. |
| Settings stores | [developer/settings-operation-store.md](developer/settings-operation-store.md) | Installation in `config.json`, operation in `runtime-state.json`: one value per setting, the owner's decisions and the phases. |
| Developer setup | [developer/developer-setup.md](developer/developer-setup.md) | Source checkout, venv, local config and dry-run validation. |
| Development notes | [developer/development.md](developer/development.md) | Module layout and developer workflow. |
| Developer notes | [developer/developer.md](developer/developer.md) | Additional development and maintenance context. |
| Testing | [developer/testing.md](developer/testing.md) | Compile checks, self-test, simulation and the pytest suite. |
| MQTT write-latency probe | [developer/mqtt-write-latency-probe.md](developer/mqtt-write-latency-probe.md) | On-hardware tool measuring how fast an MQTT `outputLimit` write reaches the inverter. |
| E3/DC Modbus probe | [developer/e3dc-modbus-probe.md](developer/e3dc-modbus-probe.md) | Read-only tool establishing which local Modbus/TCP values an E3/DC system exposes, and how often it refreshes them. |
| CI / release | [developer/ci-release.md](developer/ci-release.md) | Continuous integration, image publishing and release archives. |
| Documentation website | [developer/docs-site.md](developer/docs-site.md) | Building, previewing and publishing this documentation as a website. |
| Logo and chat icons | [developer/brand-assets.md](developer/brand-assets.md) | The logo in every size and the chat rooms' icons, all drawn from the one mark, and how to draw them again. |
| Third-party licenses | [../THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md) | Full inventory of runtime, development, vendored, optional and container dependencies. |
| Design notes | [developer/design-notes/](developer/design-notes/) | Development tools and deeper design notes. |

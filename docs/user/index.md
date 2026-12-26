# User documentation

Everything a normal user needs: install, operate, diagnose. You do not need the
[technical reference](../technical/) or the
[developer docs](../developer/) for any of this.

## Start here

| Your situation | Go to |
| --- | --- |
| **New to EMS SolarFlow** | [Your first day](first-day.md): what you need, install, setup, and how to tell it works |
| **Want to look before you install** | The [demo](https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/): the EMS dashboard with sample data, nothing is saved; the Admin Console is not part of it |
| **Not sure where to start** | The Admin Console's [assistant](admin/assistant.md): what is still to do, and the way to each task |
| **New installation** | [Supported setups](supported-setups.md) → [Admin Console](admin-console.md) → [Guided setup](admin/guided-setup.md) |
| **Existing installation** | [Maintenance](admin/maintenance.md) and the [EMS Dashboard guides](dashboard/index.md) |
| **Upgrade to a newer version** | [Guided Upgrade](admin/guided-upgrade.md) |
| **Something is wrong** | [Troubleshooting](troubleshooting.md) → [Diagnostics and recovery](admin/diagnostics-recovery.md) |
| **Report device compatibility** | [Supported setups](supported-setups.md#help-improve-compatibility) — positive reports are welcome too |
| **Show an inverter or battery EMS cannot control** | [External devices over MQTT](external-devices.md) |
| **Use a Tibber Pulse IR as grid meter** | [Tibber Pulse IR (experimental)](tibber-pulse.md) |

## Step-by-step guides

Screenshot-led walkthroughs. Each one states what you see, what to select, what
it changes, and what to do when the result differs.

### Admin Console — [all guides](admin/index.md)

| Guide | Use |
| --- | --- |
| [The assistant](admin/assistant.md) | Where to start: what is still to do, and the way to each task |
| [First start and sign-in](admin/first-start.md) | Password setup, sign-in, where the console opens, reconnect, sign-out |
| [Guided setup](admin/guided-setup.md) | Install a new system, step 01 to 05 |
| [Guided Upgrade](admin/guided-upgrade.md) | Update an installed system safely |
| [Maintenance](admin/maintenance.md) | Inspect, change and repair an existing system |
| [Device management](admin/device-management.md) | Add, edit, disable, remove; switch connections |
| [MQTT connections](admin/mqtt.md) | Local MQTT, Zendure Cloud MQTT, brokers, write gates |
| [MQTT broker and mapping](admin/mqtt-mapping.md) | Built-in broker, accounts, live topics, mapping unknown devices |
| [Backup and restore](admin/backup-restore.md) | Snapshots, previews, rollback |
| [Diagnostics and recovery](admin/diagnostics-recovery.md) | Evidence, support bundles, stuck workflows |
| [Appearance, language and phone](admin/appearance.md) | Colour scheme, language, density, the bar on a phone |

### Appliance — [all guides](appliance/index.md)

| Guide | Use |
| --- | --- |
| [Flashing the card](appliance/install.md) | Download the image for your board, check it, write the card |
| [First start](appliance/first-start.md) | Find the box, create the password, install EMS Admin |
| [The assistant](appliance/assistant.md) | Where to start: what is still to do on the Raspberry Pi, and the way to each task |
| [Overview page](appliance/overview.md) | The verdict, the tiles, the quick actions; how a plan and its confirmation work |
| [Updates](appliance/updates.md) | Raspberry Pi OS, EMS Admin and the Appliance Manager itself |
| [Network](appliance/network.md) | WLAN with automatic fallback, hostname, time zone |
| [SSH & backup access](appliance/backup.md) | Copy backups off, SSH keys, the rescue account |
| [When it stops working](appliance/recovery.md) | No page, no EMS, a failed update, a lost password |
| [Appearance, language and phone](appliance/appearance.md) | Colour scheme, language, density, the bar on a phone |

### EMS Dashboard — [all guides](dashboard/index.md)

| Guide | Use |
| --- | --- |
| [Overview and navigation](dashboard/overview.md) | Status tiles, energy flow, active rules, today, the menu and the phone bar |
| [Device cards](dashboard/devices.md) | Per-inverter state, offline and write-blocked reasons |
| [Energy and analytics](dashboard/energy.md) | Delivered energy, history, long-range analytics |
| [Consumers](dashboard/consumers.md) | Where the house's power goes: each measured consumer's power, energy, cost and share |
| [Control pipeline](dashboard/control.md) | Why EMS wrote that value |
| [Runtime settings and schedules](dashboard/runtime-settings.md) | Change live values safely, now or at set times |
| [Diagnostics and maintenance](dashboard/diagnostics.md) | Diagnose, logs, browser backups |
| [Appearance and language](dashboard/appearance.md) | Colour scheme, language, density, side menu |

## Setup paths

Two user paths, both converging on the same standard `config/config.json`.

| Path | Audience | Start |
| --- | --- | --- |
| Admin Console | Most users | [admin-console.md](admin-console.md) |
| Proxmox VE container | A Proxmox VE 9 server; one command prepares the Admin Console in a container | [proxmox.md](proxmox.md) |
| Appliance image | A Raspberry Pi dedicated to EMS — Pi 3, 3B+, 4 or 5 | [appliance/index.md](appliance/index.md) |

The appliance is a prepared image rather than an install onto an existing
system. It is **partly confirmed on physical hardware**: one Pi 3B+ has run the
image since 2026-08-29, without EMS on it — see
[what that means](appliance/index.md#what-not-confirmed-means).

Developer Setup is a source-checkout path for contributing, not a normal user
setup: [developer-setup.md](../developer/developer-setup.md).

Docker Bootstrap, the shell installer without the console, is discontinued
since v0.11.0. An installation made with it keeps running; to manage it from
the browser, [move it to the Admin Console](docker-bootstrap.md#move-to-the-admin-console).

## Reference and help

| Topic | Document |
| --- | --- |
| What the project is | [Project overview](project-overview.md) |
| How EMS, Admin and Appliance Manager fit together | [How it fits together](how-it-fits-together.md) |
| Whether your devices fit | [Supported setups](supported-setups.md) |
| RAM, storage and which Raspberry Pi | [Hardware requirements](hardware-requirements.md) |
| Local API vs Local MQTT vs cloud | [Connection types](connection-types.md) |
| Before enabling hardware writes | [Safety](safety.md) |
| Standard config layout | [Config layout](config-layout.md) |
| What a word means | [Glossary](glossary.md) |
| What the savings are and how to set your price | [Energy savings](energy-savings.md) |
| Short answers | [FAQ](faq.md) |
| Talk with other users | [Community chat on Matrix](community-chat.md) |
| Common problems | [Troubleshooting](troubleshooting.md) |
| First validation after install | [Check that it works](first-day.md#3--check-that-it-works); with a config edited by hand, the [first-run checklist](../first-run-checklist.md) |
| Daily commands | [Common commands](../common-commands.md) |

Full behavioural references for the Admin Console:
[Set up a new system](admin-setup.md) ·
[Maintenance](admin-maintenance.md) ·
[Backup / restore](admin-backup-restore.md).

The complete map of all three audiences is in [docs/README.md](../README.md).

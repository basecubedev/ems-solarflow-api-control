# ems-solarflow-api-control

[![Repo PR gate](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/simulated-regression-tests.yml/badge.svg)](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/simulated-regression-tests.yml)
[![Repo browser e2e](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/playwright-e2e.yml/badge.svg)](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/playwright-e2e.yml)
[![CodeQL](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/github-code-scanning/codeql/badge.svg)](https://github.com/basecubedev/ems-solarflow-api-control/actions/workflows/github-code-scanning/codeql)
[![Dependabot](https://img.shields.io/badge/Dependabot-enabled-brightgreen?logo=dependabot)](.github/dependabot.yml)
![automated tests](https://img.shields.io/badge/automated%20tests-22500%2B-blue)
[![Test-Driven Development](https://img.shields.io/badge/Test--Driven%20Development-contract--first-blue)](docs/developer/testing.md#development-approach)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.14-blue)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue)](LICENSE)
[![Interface: English · Deutsch · Nederlands · Français](https://img.shields.io/badge/interface-English%20%C2%B7%20Deutsch%20%C2%B7%20Nederlands%20%C2%B7%20Fran%C3%A7ais-8b5cf6)](docs/user/dashboard/appearance.md) [![Chat on Matrix](https://img.shields.io/badge/chat-on%20Matrix-0dbd8b?logo=matrix)](https://matrix.to/#/#ems-solarflow-api-control:matrix.org)

Local-first EMS control for Zendure SolarFlow systems.
It reads local grid meter and Zendure telemetry, controls inverter output,
and provides a local dashboard — including where the house's power goes, for
every consumer a plug or meter measures over MQTT, and a [PV and battery forecast](docs/user/dashboard/forecast.md).

The dashboard, the Admin Console and the Appliance Manager speak
**English, Deutsch, Nederlands and Français** — pick yours under Appearance at
the top right, or below the sign-in form.

> [!NOTE]
> **An independent community project.** EMS SolarFlow is not developed, endorsed or supported by Zendure, and it is not a Zendure product. Zendure, SolarFlow and the other product names mentioned here are trademarks of their respective owners; this project uses them only to say which hardware it works with. For help with this software, open a [GitHub issue](https://github.com/basecubedev/ems-solarflow-api-control/issues), not a ticket with Zendure support.

> [!TIP]
> **New to EMS SolarFlow?** Start with [Your first day](docs/user/first-day.md): what you need, how to install, and how to tell it works. Click through the dashboard first in the [demo](https://basecubedev.github.io/ems-solarflow-api-control/dashboard-demo/), with sample data; the Admin Console is not part of it. Read the docs online at <https://basecubedev.github.io/ems-solarflow-api-control/>, or watch the [videos](docs/user/videos.md) on [YouTube](https://www.youtube.com/channel/UCk7i1JfCVML8hqlvzenCJBg).

> EMS controls real power hardware.
> Read the [safety guide](docs/user/safety.md) before enabling live writes.

[![The EMS dashboard's Overview page: status tiles, the live energy flow, storage, active rules, today's energy and the power chart](docs/assets/preview-aggregated.jpg)](docs/dashboard.md)

## Hardware requirements

A Zendure inverter with a battery, a grid meter EMS can read and a machine
that is always on, all in one home network ([what you need](docs/user/first-day.md#what-you-need)).
The machine EMS runs *on* — 64-bit `arm64` or `amd64`:

| RAM | Recommended configuration |
|-----|---------------------------|
| 512 MB | EMS without InfluxDB |
| 1 GB | EMS with InfluxDB |
| >1 GB | Additional headroom |

InfluxDB stores energy history and is optional — control does not need it. [Pi matrix](docs/user/hardware-requirements.md).

## Get started

### On a dedicated Raspberry Pi

The **appliance image** turns the board into a box that runs EMS and nothing
else: flash one card, plug in Ethernet, power on. No shell to learn and no
operating system to maintain by hand. New to the Raspberry Pi? **[Watch the whole setup in four minutes →](https://www.youtube.com/watch?v=1gVK7pp9y0Q)** · [Deutsch](https://www.youtube.com/watch?v=5TGAYqA6CVc)

Built for the **Raspberry Pi 3, 3B+, 4 and 5**, one image file per board, on a
16 GB card or larger. A failed operating-system update is recovered at the
machine or by writing the card again and restoring a backup, so keep one.

The image is **partly confirmed on physical hardware**: one Pi 3B+ has booted it
and updated itself, but nothing is proven yet about EMS on a board or about the
other models. [What that means for you](docs/user/appliance/index.md#what-not-confirmed-means).

**[Download the newest image →](https://github.com/basecubedev/ems-solarflow-api-control/releases/tag/appliance-image-latest)**
— one file per board, always the current build. Not under *Packages*: that
holds the container images the appliance fetches by itself.

[Flashing the card](docs/user/appliance/install.md) · [First start](docs/user/appliance/first-start.md) · [The assistant](docs/user/appliance/assistant.md) · [All appliance guides](docs/user/appliance/index.md)

### On a machine you already run

> [!TIP]
> **New here? Start with the Admin Console — the recommended path for most
> users.** Browser-guided setup, hardware discovery, updates, backups and
> maintenance, with no shell or config-file editing. It finds your devices and
> sets up the connection for you.

**Docker is required first.** The script installs no runtime of its own: it
writes a compose file and starts a container, so the machine needs Docker
Engine with the Compose v2 plugin (2.24.0 or newer) and a daemon your user can
reach. Without it the script stops and names what is missing.
[What the host needs](docs/user/hardware-requirements.md#software)

Install and start it in a local EMS folder:

```bash
mkdir -p ems-solarflow-api-control
cd ems-solarflow-api-control
curl -fsSLO https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/admin/install-admin-console.sh
sh install-admin-console.sh
```

Then open `http://127.0.0.1:8090` — or `http://<host-ip>:8090` from another
machine, which is the usual case on a headless Pi — and create the
shared EMS/Admin password in the browser. That address is the whole app from
then on: the dashboard and the console in one menu. **That sign-in page is how you know
the install worked**; if it does not appear,
`docker compose -f docker-compose.admin.yml ps` says whether the container
came up. Host networking is the default (best for local discovery); add
`--bridge --bind 0.0.0.0` only if you need Docker bridge networking.

The console then opens on its assistant, which says what is still to do —
on a fresh host, **Set up a new system** starts the guided setup — and leads
to the page for it.

![Admin Console assistant on a fresh host: Install EMS is the next step, with Set up a new system and Restore a backup](docs/assets/screenshots/admin/admin-assistant-fresh.png)

Full guide, with screenshots and demo videos of a fresh install and a guided
update:
[docs/user/admin-console.md](docs/user/admin-console.md#what-the-admin-console-looks-like)

### On a Proxmox VE server

On an up-to-date Proxmox VE 9 or newer, one command in the host's shell creates a
container with Docker and the Admin Console and names the address to open; the
assistant then installs the EMS. **Not yet tried on a real Proxmox VE host.** [Proxmox VE container guide](docs/user/proxmox.md)

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/proxmox/ems-solarflow-lxc.sh)"
```

### Other ways to install

[Developer Setup](docs/developer/developer-setup.md) is for developing or building from source.
[Docker Bootstrap](docs/user/docker-bootstrap.md), the shell installer, is discontinued since v0.11.0;
an installation made with it keeps running, and the Admin Console takes it over in the same folder.

## Supported hardware at a glance

Each device has one status — **Validated** (on the maintainer's hardware or by a user's report), **Family-supported**
or **Reverse-engineered** — explained with the full list in the [supported setups](docs/user/supported-setups.md).

<table><thead><tr><th align="left">Device</th><th align="left">Connection</th><th align="left">Status</th></tr>
<tr><td colspan="3"><strong>Inverters and batteries the EMS controls</strong></td></tr></thead>
<tbody><tr><td>Zendure SolarFlow 800 Pro 2, 800 Plus, SolarFlow 2400 Pro</td><td>Local API or Zendure cloud MQTT</td><td>Validated</td></tr></tbody>
<tbody><tr><td>Zendure SolarFlow 800, 800 Pro, 1600 AC+, 2400 AC, 2400 AC+, 3000 Mix AC+, 4000 Mix AC+</td><td>Local API or Zendure cloud MQTT</td><td>Family-supported</td></tr></tbody>
<tbody><tr><td>Zendure Hub 1200/2000, Hyper 2000, AIO 2400</td><td>Local broker or Zendure cloud MQTT</td><td>Reverse-engineered</td></tr>
<tr><td colspan="3"><strong>Grid meters, only read</strong> (<a href="docs/user/supported-setups.md#grid-meters-by-country">which fits in which country</a>)</td></tr></tbody>
<tbody><tr><td>Shelly Pro (current clamps)</td><td>HTTP</td><td>Validated</td></tr></tbody>
<tbody><tr><td>Shelly Plus / Gen2 / Gen3, Shelly 3EM Gen1, Zendure Smart Meter 3CT (current clamps)</td><td>HTTP</td><td>Family-supported (3EM Gen1, 3CT: Reverse-engineered)</td></tr></tbody>
<tbody><tr><td>Readers on the electricity meter's P1 or infrared port: HomeWizard P1 Meter, powerfox poweropti, everHome EcoTracker, Zendure Smart Meter D0, Tasmota readers (Hichi, bitShake, …), DSMR P1 bridges, Tibber Pulse IR (experimental, <a href="docs/user/tibber-pulse.md">better pick another</a>)</td><td>HTTP or TCP</td><td>Reverse-engineered</td></tr></tbody>
<tbody><tr><td>Meters read over Modbus, through the inverter or their own interface: SunSpec (Fronius, Kostal, SolarEdge), Huawei, Sungrow, E3/DC, Victron GX, Carlo Gavazzi EM24, smart-me, IAMMETER, Circutor Wibeee</td><td>Modbus TCP</td><td>Reverse-engineered (E3/DC S10 M4: Validated; other S10: Family-supported)</td></tr></tbody>
<tbody><tr><td>Meters that publish over MQTT: Linky through a ZLinky_TIC, Swiss CH-SMR readers, ESPHome readers, Zendure D0, any meter that publishes its power</td><td>MQTT</td><td>Reverse-engineered</td></tr>
<tr><td colspan="3"><strong>Devices the EMS shows but never controls</strong></td></tr></tbody>
<tbody><tr><td>Zendure Ace 1500, SuperBase V, and any other Zendure device reached with an API key</td><td>Local broker or Zendure cloud MQTT</td><td>Telemetry only</td></tr></tbody>
<tbody><tr><td>E3/DC storage system (S10 family): its PV, battery and grid</td><td>Modbus TCP</td><td>Validated (S10 M4; other S10: Family-supported)</td></tr></tbody><tbody><tr><td>PV inverters that serve SunSpec, such as SolarEdge, Fronius, KOSTAL and SMA, and Huawei SUN2000, Sungrow and Victron GX over their own register maps: their output and each PV input</td><td>Modbus TCP</td><td>Reverse-engineered</td></tr></tbody><tbody><tr><td>Inverters an OpenDTU or AhoyDTU reads, and the APsystems EZ1: their output and each PV input, over the device's own web API</td><td>HTTP</td><td>Reverse-engineered</td></tr></tbody>
<tbody><tr><td>Inverters and batteries of other makers, as FHEM, ioBroker, Node-RED or a script publishes them (<a href="docs/user/external-devices.md">guide</a>)</td><td>Local MQTT</td><td>Reverse-engineered</td></tr></tbody>
<tbody><tr><td>Devices that publish in a format of their own, such as OpenDTU or AhoyDTU, through the <a href="docs/user/admin/mqtt-mapping.md">MQTT mapping</a> and its optional built-in broker, and household consumers behind a Shelly or Tasmota plug (<a href="docs/user/dashboard/consumers.md">guide</a>)</td><td>Local MQTT</td><td>Reverse-engineered (OpenDTU: Validated)</td></tr></tbody></table>

**MQTT control is an implemented EMS transport** with the Local API's control
loop and safety gates: Validated on the 800 Pro 2 over ZenSDK cloud MQTT,
Family-supported on the other ZenSDK models, Reverse-engineered on the older
devices' legacy JSON. Most devices wait for a hardware confirmation:
[reports](https://github.com/basecubedev/ems-solarflow-api-control/issues/new?template=device_compatibility_report.yml) (working *or* broken) are welcome.

### Connection types

The Admin Console picks the right one during discovery — you don't choose
upfront. EMS reaches your devices over any one of:

- **[Local API (ZenSDK)](docs/user/connection-types.md#local-api-zensdk)** — newer SolarFlow / ZenSDK models on your LAN. Fastest, fully local.
- **[Local MQTT](docs/user/connection-types.md#local-mqtt)** — devices re-pointed to your own broker. Low latency, no cloud.
- **[Zendure MQTT (cloud)](docs/user/connection-types.md#zendure-mqtt-cloud)** — any Zendure device via your Zendure API key. Higher latency over the internet.

## Documentation

- New here: [Your first day](docs/user/first-day.md) · [Glossary](docs/user/glossary.md)
- Step-by-step guides: [Admin Console](docs/user/admin/index.md) · [EMS Dashboard](docs/user/dashboard/index.md)
- [How it fits together](docs/user/how-it-fits-together.md) · [Hardware requirements](docs/user/hardware-requirements.md) · [Raspberry Pi compatibility](docs/user/hardware-requirements.md#raspberry-pi-compatibility)
- [Appliance installation](docs/appliance/installation.md) · [Administration](docs/user/admin-console.md) · [Troubleshooting](docs/user/troubleshooting.md)
- [User documentation](docs/user/) · [Technical reference](docs/technical/) · [Developer documentation](docs/developer/) · [Full documentation map](docs/README.md)

## Getting help

[Community chat on Matrix](docs/user/community-chat.md) · [FAQ](docs/user/faq.md) · [Troubleshooting](docs/user/troubleshooting.md) · [GitHub issues](https://github.com/basecubedev/ems-solarflow-api-control/issues)

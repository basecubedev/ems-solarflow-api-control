# EMS SolarFlow in a Proxmox VE container

## Purpose

On a [Proxmox VE](https://www.proxmox.com/en/proxmox-virtual-environment) server,
one command creates a container (LXC) that runs EMS SolarFlow: it brings Docker
and the Admin Console, and ends with the address to open. From there the
[Admin Console](admin-console.md) and its assistant install the EMS as on any
other machine.

## When to use this workflow

- You run Proxmox VE 9 or newer at home and want EMS SolarFlow beside your other
  containers and virtual machines, always on.
- On a machine without Proxmox VE, use the
  [Admin Console](admin-console.md) install instead, or the
  [appliance image](appliance/index.md) for a Raspberry Pi of its own.

## Prerequisites

- **Proxmox VE 9 or newer** with **`lxc-pve` 6.0.5-2 or newer**, and the
  host's shell as `root` (in the web interface: the node, then **Shell**).
  Since runc's security fix of November 2025
  ([CVE-2025-52881](https://forum.proxmox.com/threads/cve-2025-52881-breaks-docker-lxc-containers.175827/)),
  Docker no longer starts its containers in an unprivileged container on an
  older `lxc-pve`; reports name Proxmox VE 9.1 as fixed, and no fixed one is
  known for Proxmox VE 8. `apt update && apt full-upgrade` on the host brings
  a 9.0 up to date. The script checks both first and stops with the reason
  before it creates anything. On Proxmox VE 8, install the
  [Admin Console](admin-console.md) in a virtual machine instead, or upgrade
  the host to 9.
- **A network bridge on your home network**, normally `vmbr0`, so the container
  reaches your inverters and the grid meter like any device in the house.
- **Internet access** for the host and the container: the Debian template,
  Docker and the EMS images are downloaded.
- About **2 GB of memory and 16 GB of disk** to spare; less works, see the
  options below and the [hardware requirements](hardware-requirements.md#software).

## Steps

### 1 — Run the command

In the host's shell:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/proxmox/ems-solarflow-lxc.sh)"
```

The script first checks that it runs as `root` on Proxmox VE 9 or newer with
`lxc-pve` 6.0.5-2 or newer, then shows what it will create and asks **Create
it? [y/N]**:

- the next free container ID and the host name `ems-solarflow`;
- the newest Debian standard template the host offers, downloaded once if
  the host does not have it yet;
- 2 cores, 2048 MB of memory, 512 MB of swap and a 16 GB disk on `local-lvm`
  (else the first storage that takes containers);
- the network on `vmbr0` with an address from DHCP;
- an **unprivileged** container with **nesting** and **keyctl**, which Docker
  needs inside a container, started at boot and in the host's time zone.

It changes nothing on the host but the new container and the template.

### 2 — Wait for it

After **y** it creates and starts the container, installs Docker Engine with
Compose from Docker's own Debian repository (the steps
[Install Docker](../install-docker.md#debian) gives by hand), creates the user
`ems` in the `docker` group and installs the Admin Console of the newest
release as that user in `/opt/ems-solarflow-api-control`: the console runs as
a normal user, never as root. That takes a few minutes, most of it downloads.

### 3 — Open the Admin Console

It ends with a line like:

```text
Open http://192.168.1.77:8090 and create the password; the assistant then installs the EMS.
```

Open that address from any device in the house. **Protect your Admin
console** creates the password; then follow
[First start and sign-in](admin/first-start.md) and the
[guided setup](admin/guided-setup.md).

## Options

Add them after the command, as in
`bash -c "$(curl -fsSL …/ems-solarflow-lxc.sh)" -- --ip 192.168.1.50/24 --gateway 192.168.1.1`,
or download the script and run `bash ems-solarflow-lxc.sh --help`:

| Option | Default | Meaning |
| --- | --- | --- |
| `--ctid <id>` | next free | Container ID, 100 or more, used by no container and no virtual machine |
| `--hostname <name>` | `ems-solarflow` | Host name |
| `--storage <name>` | `local-lvm`, else the first for containers | Storage for the disk |
| `--template-storage <name>` | `local`, else the first for templates | Storage for the Debian template |
| `--bridge <name>` | `vmbr0` | Network bridge |
| `--ip <address/prefix>` with `--gateway <address>` | DHCP | A fixed address |
| `--cores <n>` | 2 | CPU cores |
| `--memory <MB>` | 2048 | Memory, 512 or more |
| `--disk <GB>` | 16 | Disk size, 4 or more |
| `--ref <branch or tag>` | `main` | Where the Admin Console installer comes from |
| `--yes` | | Create it without asking |
| `--dry-run` | | Show what it would create, and create nothing |

## Expected result

- A running container `ems-solarflow` in the Proxmox VE web interface, with
  the tag `ems-solarflow`, started at boot.
- The Admin Console at `http://<container-ip>:8090`, its sign-in card on the
  first visit.
- Updates come from the Admin Console's **Updates** page as everywhere else;
  the container's Debian packages are yours to update (`pct enter <id>`, then
  `apt update && apt full-upgrade`). The installation belongs to the user
  `ems`: for `docker compose` commands there, `su - ems` and
  `cd /opt/ems-solarflow-api-control` first.

## Warnings and common problems

- **Not yet tried on a Proxmox VE host.** The script uses Proxmox VE's own
  container commands and is tested against stand-ins for them; its Docker
  steps and its Admin Console step, with the real installer, are tried in
  Debian 12 and 13. It has not run on a real Proxmox VE server yet.
  A report of how it went, in an issue or in the community chat, helps.
- **Give the container a fixed address** in your router, or create it with
  `--ip`: the inverters and your bookmarks find the EMS by its address.
- **Docker in a container needs nesting.** Turning off **Nesting** or **keyctl**
  under the container's **Options → Features** stops Docker and with it the
  EMS.

## Recovery or next steps

- **A step failed:** the script names the container and leaves it in place for
  a look (`pct enter <id>`), and says how to remove it:
  `pct stop <id> && pct destroy <id>`. Run the command again afterwards.
- **No network in the container:** check the bridge (`--bridge`) and, with
  `--ip`, the address and the gateway.
- Next: [First start and sign-in](admin/first-start.md),
  [Your first day](first-day.md).

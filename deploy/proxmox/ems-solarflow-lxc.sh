#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Creates a Proxmox VE container (LXC) that runs EMS SolarFlow, from one command
# in the shell of the Proxmox VE host, as root:
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/proxmox/ems-solarflow-lxc.sh)"
#
# The container is an unprivileged Debian container with nesting and keyctl,
# which Docker needs inside it, on the host's bridge, started at boot and in the
# host's time zone. Inside it the script installs Docker Engine with Compose
# from Docker's own Debian repository, as docs/install-docker.md does by hand,
# creates the user ems in the docker group, and runs
# deploy/admin/install-admin-console.sh as that user, as the installer asks.
# It ends with the address to open: the Admin Console's first start creates
# the password, and its assistant installs the EMS.
#
# It shows what it will create and asks before it creates anything (--yes
# skips the question, --dry-run only shows it). It changes nothing on the host
# but the new container and, when the host has none, the Debian template it
# downloads. A step that fails after the container exists leaves it in place
# for a look and says how to remove it.

set -euo pipefail

REPOSITORY="https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control"
INSTALL_DIR="/opt/ems-solarflow-api-control"
MIN_PVE_MAJOR=9
MIN_LXC_PVE="6.0.5-2"
SERVICE_USER="ems"

CTID=""
CT_HOSTNAME="ems-solarflow"
STORAGE=""
TEMPLATE_STORAGE=""
BRIDGE="vmbr0"
IP="dhcp"
GATEWAY=""
CORES=2
MEMORY=2048
SWAP=512
DISK=16
REF="main"
YES=0
DRY_RUN=0

log() { printf '%s\n' "$*"; }
err() { printf 'error: %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
EMS SolarFlow in a Proxmox VE container (LXC)

Run it on the Proxmox VE host (9 or newer) as root. It creates an unprivileged
Debian container, installs Docker and the Admin Console in it and names the
address to open.

Usage:
  bash ems-solarflow-lxc.sh [options]

Options:
  --ctid <id>              Container ID (default: the next free one).
  --hostname <name>        Host name of the container (default: ems-solarflow).
  --storage <name>         Storage for its disk (default: local-lvm, else the first one for containers).
  --template-storage <name> Storage for the Debian template (default: local, else the first one for templates).
  --bridge <name>          Network bridge (default: vmbr0).
  --ip <address/prefix>    A fixed address, for example 192.168.1.50/24 (default: DHCP).
  --gateway <address>      The gateway that goes with --ip.
  --cores <n>              CPU cores (default: 2).
  --memory <MB>            Memory (default: 2048).
  --disk <GB>              Disk size (default: 16).
  --ref <ref>              Branch or tag the Admin Console installer comes from (default: main).
  --yes                    Create it without asking.
  --dry-run                Show what it would create, and create nothing.
  --help                   Show this help.

Examples:
  bash ems-solarflow-lxc.sh
  bash ems-solarflow-lxc.sh --ip 192.168.1.50/24 --gateway 192.168.1.1 --yes
EOF
}

value() {
    [ $# -ge 2 ] && [ -n "$2" ] && [[ "$2" != --* ]] || { err "$1 needs a value"; exit 2; }
    printf '%s' "$2"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --ctid) CTID=$(value "$@"); shift ;;
        --hostname) CT_HOSTNAME=$(value "$@"); shift ;;
        --storage) STORAGE=$(value "$@"); shift ;;
        --template-storage) TEMPLATE_STORAGE=$(value "$@"); shift ;;
        --bridge) BRIDGE=$(value "$@"); shift ;;
        --ip) IP=$(value "$@"); shift ;;
        --gateway) GATEWAY=$(value "$@"); shift ;;
        --cores) CORES=$(value "$@"); shift ;;
        --memory) MEMORY=$(value "$@"); shift ;;
        --disk) DISK=$(value "$@"); shift ;;
        --ref) REF=$(value "$@"); shift ;;
        --yes) YES=1 ;;
        --dry-run) DRY_RUN=1 ;;
        --help|-h) usage; exit 0 ;;
        *) err "unknown option: $1"; usage >&2; exit 2 ;;
    esac
    shift
done

DOCKER_INSTALL=$(cat <<'SCRIPT'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $VERSION_CODENAME
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
SCRIPT
)

ADMIN_INSTALL=$(cat <<'SCRIPT'
set -euo pipefail
user=$1
dir=$2
installer=$3
id -u "$user" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$user"
usermod -aG docker "$user"
install -d -o "$user" -g "$user" "$dir"
cd "$dir"
runuser -u "$user" -- curl -fsSLO "$installer"
runuser -u "$user" -- sh install-admin-console.sh
SCRIPT
)

whole() { [[ "$1" =~ ^[1-9][0-9]*$ ]]; }

check_values() {
    [ -z "$CTID" ] || { whole "$CTID" && [ "$CTID" -ge 100 ]; } || { err "--ctid must be a number of 100 or more"; exit 2; }
    [[ "$CT_HOSTNAME" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] || { err "--hostname must be letters, digits and hyphens"; exit 2; }
    whole "$CORES" || { err "--cores must be a whole number of 1 or more"; exit 2; }
    { whole "$MEMORY" && [ "$MEMORY" -ge 512 ]; } || { err "--memory must be 512 MB or more"; exit 2; }
    { whole "$DISK" && [ "$DISK" -ge 4 ]; } || { err "--disk must be 4 GB or more"; exit 2; }
    [[ "$BRIDGE" =~ ^[A-Za-z0-9_.-]+$ ]] || { err "--bridge is not a bridge name"; exit 2; }
    [[ "$REF" =~ ^[A-Za-z0-9._/-]+$ ]] && [[ "$REF" != *..* ]] || { err "--ref is not a branch or tag name"; exit 2; }
    if [ "$IP" = "dhcp" ]; then
        [ -z "$GATEWAY" ] || { err "--gateway goes with a fixed --ip"; exit 2; }
    else
        [[ "$IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]] || { err "--ip must be an address with its prefix, for example 192.168.1.50/24"; exit 2; }
        [[ "$GATEWAY" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { err "--ip needs --gateway with the gateway's address"; exit 2; }
    fi
}

check_host() {
    [ "$(id -u)" -eq 0 ] || { err "run it as root on the Proxmox VE host"; exit 1; }
    local tool
    for tool in pveversion pct qm pveam pvesm pvesh dpkg-query dpkg; do
        command -v "$tool" >/dev/null 2>&1 || { err "this is not a Proxmox VE host: $tool is missing"; exit 1; }
    done
    local version major
    version=$(pveversion | sed -n 's|^pve-manager/\([0-9][0-9.]*\).*|\1|p')
    major=${version%%.*}
    whole "${major:-0}" && [ "$major" -ge "$MIN_PVE_MAJOR" ] || { err "Proxmox VE $MIN_PVE_MAJOR or newer is needed (found ${version:-an unknown version})"; exit 1; }
    local lxc
    lxc=$(dpkg-query -W -f='${Version}' lxc-pve 2>/dev/null || true)
    if [ -z "$lxc" ] || ! dpkg --compare-versions "$lxc" ge "$MIN_LXC_PVE"; then
        err "Docker in an unprivileged container needs lxc-pve $MIN_LXC_PVE or newer since runc's security fix of November 2025 (found ${lxc:-none});"
        err "update the host first (apt update && apt full-upgrade); Proxmox VE 9.1 ships it"
        exit 1
    fi
}

active_storages() {
    pvesm status -content "$1" 2>/dev/null | awk 'NR > 1 && $3 == "active" { print $1 }'
}

pick_storage() {
    local content=$1 wanted=$2 preferred=$3 list
    list=$(active_storages "$content")
    if [ -n "$wanted" ]; then
        grep -qxF "$wanted" <<<"$list" || { err "storage $wanted is not active for $content"; exit 1; }
        printf '%s' "$wanted"
    elif grep -qxF "$preferred" <<<"$list"; then
        printf '%s' "$preferred"
    else
        printf '%s\n' "$list" | head -n 1
    fi
}

newest_template() {
    pveam available --section system 2>/dev/null \
        | awk '$2 ~ /^debian-[0-9]+-standard_/ { print $2 }' \
        | sort -V | tail -n 1
}

check_values
check_host

if [ -z "$CTID" ]; then
    CTID=$(pvesh get /cluster/nextid)
    whole "$CTID" || { err "Proxmox VE named no free container ID; choose one with --ctid"; exit 1; }
fi
if pct status "$CTID" >/dev/null 2>&1; then
    err "container $CTID exists already; choose another with --ctid"
    exit 1
fi
if qm status "$CTID" >/dev/null 2>&1; then
    err "virtual machine $CTID has that ID; choose another with --ctid"
    exit 1
fi

STORAGE=$(pick_storage rootdir "$STORAGE" local-lvm)
[ -n "$STORAGE" ] || { err "no active storage takes containers"; exit 1; }
TEMPLATE_STORAGE=$(pick_storage vztmpl "$TEMPLATE_STORAGE" local)
[ -n "$TEMPLATE_STORAGE" ] || { err "no active storage takes container templates"; exit 1; }

pveam update >/dev/null 2>&1 || log "The template list could not be refreshed; using the one the host has."
TEMPLATE=$(newest_template)
[ -n "$TEMPLATE" ] || { err "the host offers no Debian standard template (pveam available --section system)"; exit 1; }

if [ "$IP" = "dhcp" ]; then
    NET="name=eth0,bridge=$BRIDGE,ip=dhcp"
else
    NET="name=eth0,bridge=$BRIDGE,ip=$IP,gw=$GATEWAY"
fi

log "EMS SolarFlow will get a Proxmox VE container:"
log "  ID $CTID, host name $CT_HOSTNAME"
log "  $TEMPLATE from $TEMPLATE_STORAGE"
log "  $CORES cores, $MEMORY MB memory, $SWAP MB swap, $DISK GB on $STORAGE"
log "  network $NET"
log "  unprivileged, nesting and keyctl for Docker, started at boot, host time zone"
log "  inside: Docker Engine with Compose, then the Admin Console from $REF as the user $SERVICE_USER"

if [ "$DRY_RUN" -eq 1 ]; then
    log "Dry run: nothing was created."
    exit 0
fi
if [ "$YES" -ne 1 ]; then
    [ -t 0 ] || { err "no terminal to ask on; add --yes to create it"; exit 1; }
    answer=""
    read -r -p "Create it? [y/N] " answer || true
    case "$answer" in
        y|Y|yes|Yes) ;;
        *) log "Nothing was created."; exit 0 ;;
    esac
fi

TEMPLATES=$(pveam list "$TEMPLATE_STORAGE" 2>/dev/null || true)
if ! grep -qF "vztmpl/$TEMPLATE" <<<"$TEMPLATES"; then
    log "Downloading $TEMPLATE ..."
    pveam download "$TEMPLATE_STORAGE" "$TEMPLATE"
fi

log "Creating container $CTID ..."
pct create "$CTID" "$TEMPLATE_STORAGE:vztmpl/$TEMPLATE" \
    --hostname "$CT_HOSTNAME" \
    --cores "$CORES" --memory "$MEMORY" --swap "$SWAP" \
    --rootfs "$STORAGE:$DISK" \
    --net0 "$NET" \
    --unprivileged 1 --features nesting=1,keyctl=1 \
    --onboot 1 --timezone host \
    --tags ems-solarflow \
    --description "EMS SolarFlow: Docker and the Admin Console (http://<address>:8090)"

left_in_place() {
    err "a step failed; container $CTID stays for a look: pct enter $CTID"
    err "remove it with: pct stop $CTID && pct destroy $CTID"
}
trap left_in_place ERR

pct start "$CTID"

log "Waiting for the container's network ..."
online=0
for _ in $(seq 1 30); do
    if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then
        online=1
        break
    fi
    sleep 2
done
if [ "$online" -ne 1 ]; then
    err "the container reaches no name server; check bridge $BRIDGE and the address"
    left_in_place
    exit 1
fi

log "Installing Docker in the container ..."
pct exec "$CTID" -- bash -c "$DOCKER_INSTALL"

log "Installing the Admin Console in the container as the user $SERVICE_USER ..."
pct exec "$CTID" -- bash -c "$ADMIN_INSTALL" bash "$SERVICE_USER" "$INSTALL_DIR" "$REPOSITORY/$REF/deploy/admin/install-admin-console.sh"

trap - ERR
ADDRESS=$(pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{ print $1 }' || true)
log ""
log "EMS SolarFlow's container $CTID is ready."
log "Open http://${ADDRESS:-<the container address>}:8090 and create the password; the assistant then installs the EMS."
log "Give the container a fixed address in your router (or use --ip), so the address stays."

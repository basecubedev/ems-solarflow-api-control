# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract tests for the Proxmox VE container script (deploy/proxmox/ems-solarflow-lxc.sh).

No Proxmox VE host is at hand, so ``pct``, ``pveam``, ``pvesm``, ``pvesh``,
``pveversion`` and ``id`` are fakes on PATH that answer as a host would and
write down every call; the tests hold the script to what it creates, what it
asks for first and what it refuses.
"""

import os
import re
import shlex
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

pytestmark = [pytest.mark.setup, pytest.mark.contract]

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "proxmox" / "ems-solarflow-lxc.sh"
DEBIAN_12 = "debian-12-standard_12.7-1_amd64.tar.zst"
DEBIAN_13 = "debian-13-standard_13.1-2_amd64.tar.zst"

FAKES = {
    "id": """
if [ "$1" = "-u" ]; then printf '%s\\n' "${FAKE_UID:-0}"; else exec /usr/bin/id "$@"; fi
""",
    "pveversion": """
log pveversion "$@"
printf 'pve-manager/%s/f0e1d2c3 (running kernel: 6.14.11-4-pve)\\n' "${FAKE_PVE:-9.1.2}"
""",
    "pvesh": """
log pvesh "$@"
printf '%s\\n' "${FAKE_NEXTID:-105}"
""",
    "pvesm": """
log pvesm "$@"
printf 'Name Type Status Total Used Available %%\\n'
case "$3" in
    rootdir) for name in ${FAKE_ROOTDIR-local-lvm local-zfs}; do printf '%s lvmthin active 100 1 99 1%%\\n' "$name"; done ;;
    vztmpl) for name in ${FAKE_VZTMPL-local}; do printf '%s dir active 100 1 99 1%%\\n' "$name"; done ;;
esac
printf 'offline-store dir inactive 0 0 0 0%%\\n'
""",
    "pveam": """
log pveam "$@"
case "$1" in
    update) exit "${FAKE_UPDATE_EXIT:-0}" ;;
    available) for name in ${FAKE_TEMPLATES-debian-12-standard_12.7-1_amd64.tar.zst ubuntu-24.04-standard_24.04-2_amd64.tar.zst}; do printf 'system          %s\\n' "$name"; done ;;
    list) printf 'NAME SIZE\\n'; for name in ${FAKE_PRESENT-}; do printf '%s:vztmpl/%s 120MB\\n' "$2" "$name"; done ;;
    download) exit 0 ;;
esac
""",
    "pct": """
log pct "$@"
case "$1" in
    status) for id in ${FAKE_EXISTING-}; do [ "$2" = "$id" ] && { printf 'status: running\\n'; exit 0; }; done; printf 'Configuration file does not exist\\n' >&2; exit 2 ;;
    create|start) exit 0 ;;
    exec)
        shift 3
        case "$1" in
            getent) exit "${FAKE_DNS_EXIT:-0}" ;;
            bash)
                if [ -e "$FAKE_DIR/docker-install.sh" ]; then
                    printf '%s' "$3" > "$FAKE_DIR/admin-install.sh"
                    shift 4
                    printf '%s\n' "$@" > "$FAKE_DIR/admin-install.args"
                    exit "${FAKE_ADMIN_EXIT:-0}"
                fi
                printf '%s' "$3" > "$FAKE_DIR/docker-install.sh"
                exit "${FAKE_DOCKER_EXIT:-0}" ;;
            hostname) printf '192.168.1.77 fd00::77\\n'; exit 0 ;;
        esac ;;
esac
""",
    "qm": """
log qm "$@"
case "$1" in
    status) for id in ${FAKE_VMS-}; do [ "$2" = "$id" ] && { printf 'status: stopped\\n'; exit 0; }; done; exit 2 ;;
esac
""",
    "dpkg-query": """
log dpkg-query "$@"
[ -n "${FAKE_LXC-6.0.5-3}" ] || exit 1
printf '%s' "${FAKE_LXC-6.0.5-3}"
""",
    "dpkg": """
[ "$1" = "--compare-versions" ] && [ "$3" = "ge" ] || exit 2
[ "$(printf '%s\\n%s\\n' "$2" "$4" | sort -V | head -n 1)" = "$4" ]
""",
    "sleep": "exit 0\n",
}


@pytest.fixture
def host(tmp_path):
    """A fake Proxmox VE host: the fakes on PATH, the record of their calls, and a way to run the script."""

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    preamble = '#!/bin/bash\nlog() { printf "%q " "$@" >> "$FAKE_LOG"; printf "\\n" >> "$FAKE_LOG"; }\n'
    for name, body in FAKES.items():
        path = bin_dir / name
        path.write_text(preamble + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    class Host:
        dir = tmp_path

        def run(self, *args, **env):
            environment = {
                "PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
                "FAKE_LOG": str(log),
                "FAKE_DIR": str(tmp_path),
                "HOME": str(tmp_path),
                **{key: str(value) for key, value in env.items()},
            }
            return subprocess.run(
                [shutil.which("bash"), str(SCRIPT), *args],
                capture_output=True, text=True, env=environment, stdin=subprocess.DEVNULL, timeout=60,
            )

        def calls(self, tool=None):
            if not log.exists():
                return []
            lines = [shlex.split(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            return [line for line in lines if tool is None or line[0] == tool]

        def created(self):
            return [line for line in self.calls("pct") if line[1] == "create"]

    return Host()


def options(line):
    """``pct create``'s options as a mapping, from its argument list."""

    values = {}
    rest = line[4:]
    for index in range(0, len(rest), 2):
        values[rest[index]] = rest[index + 1]
    return values


def test_the_script_is_bash_and_executable():
    assert SCRIPT.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n")
    assert os.access(SCRIPT, os.X_OK)


def test_the_script_passes_shellcheck():
    shellcheck = shutil.which("shellcheck")
    if shellcheck is None:
        pytest.skip("shellcheck is not installed here")
    result = subprocess.run([shellcheck, str(SCRIPT)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout


def test_help_names_every_option_the_parser_takes(host):
    result = host.run("--help")
    assert result.returncode == 0
    text = SCRIPT.read_text(encoding="utf-8")
    parsed = set(re.findall(r"^\s+(--[a-z-]+)\)", text, flags=re.M))
    for option in parsed:
        assert option in result.stdout, option
    assert {"--ctid", "--storage", "--ip", "--gateway", "--ref", "--yes", "--dry-run"} <= parsed
    assert host.calls() == []


def test_a_full_run_creates_an_unprivileged_nested_container_installs_docker_and_the_admin_console(host):
    result = host.run("--yes")
    assert result.returncode == 0, result.stderr
    assert ["pveam", "download", "local", DEBIAN_12] in host.calls("pveam")
    [create] = host.created()
    assert create[:4] == ["pct", "create", "105", f"local:vztmpl/{DEBIAN_12}"]
    assert options(create) == {
        "--hostname": "ems-solarflow",
        "--cores": "2", "--memory": "2048", "--swap": "512",
        "--rootfs": "local-lvm:16",
        "--net0": "name=eth0,bridge=vmbr0,ip=dhcp",
        "--unprivileged": "1", "--features": "nesting=1,keyctl=1",
        "--onboot": "1", "--timezone": "host",
        "--tags": "ems-solarflow",
        "--description": "EMS SolarFlow: Docker and the Admin Console (http://<address>:8090)",
    }
    pct = [line[1] for line in host.calls("pct")]
    assert pct.index("create") < pct.index("start") < pct.index("exec")
    docker = (host.dir / "docker-install.sh").read_text(encoding="utf-8")
    assert "https://download.docker.com/linux/debian" in docker
    assert "Signed-By: /etc/apt/keyrings/docker.asc" in docker
    assert "docker-compose-plugin" in docker and docker.startswith("set -euo pipefail\n")
    admin = (host.dir / "admin-install.sh").read_text(encoding="utf-8")
    assert (host.dir / "admin-install.args").read_text(encoding="utf-8").split() == [
        "ems", "/opt/ems-solarflow-api-control",
        "https://raw.githubusercontent.com/basecubedev/ems-solarflow-api-control/main/deploy/admin/install-admin-console.sh",
    ]
    assert 'usermod -aG docker "$user"' in admin
    assert 'runuser -u "$user" -- sh install-admin-console.sh' in admin
    assert "Open http://192.168.1.77:8090 and create the password" in result.stdout


def test_the_docker_steps_are_the_ones_the_debian_guide_gives_by_hand():
    guide = (ROOT / "docs" / "install-docker.md").read_text(encoding="utf-8")
    script = SCRIPT.read_text(encoding="utf-8")
    debian = guide.split("## Debian", 1)[1].split("## Ubuntu", 1)[0]
    for line in ("Types: deb", "URIs: https://download.docker.com/linux/debian", "Components: stable", "Signed-By: /etc/apt/keyrings/docker.asc"):
        assert line in debian and line in script, line
    packages = "docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin"
    assert packages in debian and packages in script


def test_the_newest_debian_template_is_taken_and_one_the_host_has_is_not_downloaded_again(host):
    result = host.run("--yes", FAKE_TEMPLATES=f"{DEBIAN_12} {DEBIAN_13} ubuntu-24.04-standard_24.04-2_amd64.tar.zst", FAKE_PRESENT=DEBIAN_13)
    assert result.returncode == 0, result.stderr
    assert not [line for line in host.calls("pveam") if line[1] == "download"]
    assert host.created()[0][3] == f"local:vztmpl/{DEBIAN_13}"


def test_a_dry_run_shows_the_plan_and_creates_nothing(host):
    result = host.run("--dry-run")
    assert result.returncode == 0, result.stderr
    assert "ID 105, host name ems-solarflow" in result.stdout
    assert "network name=eth0,bridge=vmbr0,ip=dhcp" in result.stdout
    assert "Dry run: nothing was created." in result.stdout
    assert host.created() == []
    assert not [line for line in host.calls("pveam") if line[1] == "download"]


def test_without_yes_and_without_a_terminal_it_asks_for_yes_and_creates_nothing(host):
    result = host.run()
    assert result.returncode == 1
    assert "add --yes" in result.stderr
    assert host.created() == []


def test_a_fixed_address_goes_with_its_gateway(host):
    refused = host.run("--ip", "192.168.1.50/24", "--yes")
    assert refused.returncode == 2 and "--gateway" in refused.stderr
    assert host.calls() == []
    result = host.run("--ip", "192.168.1.50/24", "--gateway", "192.168.1.1", "--bridge", "vmbr1", "--yes")
    assert result.returncode == 0, result.stderr
    assert options(host.created()[0])["--net0"] == "name=eth0,bridge=vmbr1,ip=192.168.1.50/24,gw=192.168.1.1"


def test_the_options_shape_the_container_and_the_installer_ref(host):
    result = host.run("--ctid", "240", "--hostname", "ems2", "--storage", "local-zfs", "--cores", "4", "--memory", "4096", "--disk", "16", "--ref", "v0.11.12", "--yes")
    assert result.returncode == 0, result.stderr
    [create] = host.created()
    assert create[2] == "240"
    given = options(create)
    assert (given["--hostname"], given["--cores"], given["--memory"], given["--rootfs"]) == ("ems2", "4", "4096", "local-zfs:16")
    assert not host.calls("pvesh")
    assert (host.dir / "admin-install.args").read_text(encoding="utf-8").split()[2].endswith("/v0.11.12/deploy/admin/install-admin-console.sh")


def test_without_local_lvm_the_first_active_container_storage_is_taken(host):
    result = host.run("--yes", FAKE_ROOTDIR="tank-ct other")
    assert result.returncode == 0, result.stderr
    assert options(host.created()[0])["--rootfs"] == "tank-ct:16"


@pytest.mark.parametrize(
    ("args", "env", "words"),
    [
        (("--storage", "offline-store"), {}, "storage offline-store is not active"),
        ((), {"FAKE_ROOTDIR": ""}, "no active storage takes containers"),
        ((), {"FAKE_VZTMPL": ""}, "no active storage takes container templates"),
        ((), {"FAKE_TEMPLATES": "ubuntu-24.04-standard_24.04-2_amd64.tar.zst"}, "no Debian standard template"),
        (("--ctid", "105"), {"FAKE_EXISTING": "105"}, "container 105 exists already"),
        ((), {"FAKE_EXISTING": "105"}, "container 105 exists already"),
        (("--ctid", "300"), {"FAKE_VMS": "300"}, "virtual machine 300 has that ID"),
    ],
)
def test_what_it_cannot_create_is_refused_before_anything_is_created(host, args, env, words):
    result = host.run(*args, "--yes", **env)
    assert result.returncode == 1
    assert words in result.stderr
    assert host.created() == []


@pytest.mark.parametrize(
    ("env", "words"),
    [
        ({"FAKE_UID": "1000"}, "run it as root"),
        ({"FAKE_PVE": "8.4.1"}, "Proxmox VE 9 or newer is needed (found 8.4.1)"),
        ({"FAKE_PVE": "7.4-17"}, "Proxmox VE 9 or newer is needed (found 7.4)"),
        ({"FAKE_LXC": "6.0.5-1"}, "needs lxc-pve 6.0.5-2 or newer since runc's security fix of November 2025 (found 6.0.5-1)"),
        ({"FAKE_LXC": ""}, "needs lxc-pve 6.0.5-2 or newer since runc's security fix of November 2025 (found none)"),
    ],
)
def test_a_host_it_does_not_run_on_is_refused(host, env, words):
    result = host.run("--yes", **env)
    assert result.returncode == 1
    assert words in result.stderr
    assert host.created() == []


def test_a_machine_without_the_proxmox_tools_is_no_proxmox_host(host):
    (host.dir / "bin" / "pct").unlink()
    result = host.run("--yes")
    assert result.returncode == 1
    assert "this is not a Proxmox VE host: pct is missing" in result.stderr


@pytest.mark.parametrize(
    ("args", "words"),
    [
        (("--ctid", "99"), "--ctid must be a number of 100 or more"),
        (("--ctid", "abc"), "--ctid must be a number"),
        (("--hostname", "ems_solar"), "--hostname must be letters, digits and hyphens"),
        (("--cores", "0"), "--cores must be a whole number"),
        (("--memory", "256"), "--memory must be 512 MB or more"),
        (("--disk", "2"), "--disk must be 4 GB or more"),
        (("--ip", "192.168.1.50"), "--ip must be an address with its prefix"),
        (("--gateway", "192.168.1.1"), "--gateway goes with a fixed --ip"),
        (("--ref", "main; rm -rf /"), "--ref is not a branch or tag name"),
        (("--ref", "../../other/repo/main"), "--ref is not a branch or tag name"),
        (("--bridge", "vmbr0,ip=1"), "--bridge is not a bridge name"),
        (("--ctid",), "--ctid needs a value"),
        (("--colour", "red"), "unknown option: --colour"),
    ],
)
def test_a_value_it_cannot_use_is_refused_before_it_asks_the_host(host, args, words):
    result = host.run(*args, "--yes")
    assert result.returncode == 2
    assert words in result.stderr
    assert host.calls() == []


def test_lxc_pve_6_0_5_2_and_newer_are_taken(host):
    for version in ("6.0.5-2", "6.0.5-3", "6.0.6-1"):
        assert host.run("--dry-run", FAKE_LXC=version).returncode == 0, version


def test_a_failing_admin_console_install_also_says_how_to_look_and_how_to_remove_it(host):
    result = host.run("--yes", FAKE_ADMIN_EXIT=1)
    assert result.returncode != 0
    assert "container 105 stays for a look: pct enter 105" in result.stderr
    assert "Open http://" not in result.stdout


def test_a_step_that_fails_after_the_container_exists_says_how_to_look_and_how_to_remove_it(host):
    result = host.run("--yes", FAKE_DOCKER_EXIT=100)
    assert result.returncode != 0
    assert "container 105 stays for a look: pct enter 105" in result.stderr
    assert "pct stop 105 && pct destroy 105" in result.stderr
    assert not (host.dir / "admin-install.sh").exists()


def test_a_container_that_reaches_no_name_server_stops_before_installing(host):
    result = host.run("--yes", FAKE_DNS_EXIT=2)
    assert result.returncode == 1
    assert "reaches no name server" in result.stderr
    assert "pct destroy 105" in result.stderr
    assert not (host.dir / "docker-install.sh").exists()
    assert len([line for line in host.calls("pct") if line[1] == "exec" and line[4] == "getent"]) == 30

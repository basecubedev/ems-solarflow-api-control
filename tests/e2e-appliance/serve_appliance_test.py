# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deterministic Appliance Manager server for browser tests.

Runs the real web service and the real agent handlers against the scripted
``FakeHost`` from the Python test suite, so the browser drives production code
without touching Docker, apt, systemd or NetworkManager.

Started by ``tests/e2e-appliance/run-appliance.sh``; never part of the package.
"""

import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from appliance.admin_bootstrap import INSTALLER_NAME  # noqa: E402
from appliance.agent import AgentHandlers  # noqa: E402
from appliance.agent_client import InProcessAgentClient  # noqa: E402
from appliance.auth import AuthStore, ConfirmedPassword, hash_password  # noqa: E402
from appliance.web import ApplianceWebApp, ApplianceWebServer  # noqa: E402
from appliance.config import AllowedImages  # noqa: E402
from appliance.hostprobe import APT_DAILY_UPDATE_STAMP  # noqa: E402
from tests.helpers.appliance import (  # noqa: E402
    ADMIN_CONTAINER,
    EMS_CONTAINER,
    INSTALLED_VERSION,
    APT_SIMULATION,
    ADMIN_REPOSITORY,
    appliance_config,
    FrozenClock,
    build_test_services,
    IMAGE_SOURCE,
    SSHD_BACKUP_MATCH,
    StaticCatalogue,
    seed_backup_account,
)

EMS_IMAGE = "ghcr.io/basecubedev/ems-solarflow-api-control:v1.0.0"

OS_RELEASE = """NAME="Raspberry Pi OS"
VERSION="12 (bookworm)"
VERSION_ID="12"
VERSION_CODENAME=bookworm
ID=debian
"""


class _OfflineAgent:
    """An agent socket that is simply not there."""

    def call(self, operation, **kwargs):
        from appliance.agent_client import AgentUnavailableError

        raise AgentUnavailableError("the appliance agent is not reachable")

    def available(self):
        return False


def seed_rescue_account(root, *, changed=False, absent=False):
    """The account state the console reports, as the host's own files say it."""

    from appliance import rescue_account

    etc = root / "etc"
    etc.mkdir(parents=True, exist_ok=True)
    if absent:
        etc.joinpath("passwd").write_text("root:x:0:0:root:/root:/bin/bash\n", encoding="utf-8")
        etc.joinpath("shadow").write_text("root:*:20000:0:99999:7:::\n", encoding="utf-8")
        return
    field = "$6$other$changed" if changed else rescue_account.default_hash()
    etc.joinpath("passwd").write_text(
        "root:x:0:0:root:/root:/bin/bash\n"
        f"{rescue_account.ACCOUNT}:x:1001:1001::/home/{rescue_account.ACCOUNT}:/bin/bash\n",
        encoding="utf-8",
    )
    etc.joinpath("shadow").write_text(
        "root:*:20000:0:99999:7:::\n"
        f"{rescue_account.ACCOUNT}:{field}:20000:0:99999:7:::\n",
        encoding="utf-8",
    )


def seed_manager_state(services, *, kept=False, verdict="", armed=False, deadline_expired=False):
    """What the Appliance Manager card reports, written the way the host does."""

    from appliance import manager_retention, manager_verify

    packages = Path(services.paths.packages_dir)
    packages.mkdir(parents=True, exist_ok=True)
    for name in (manager_verify.VERDICT_NAME, manager_verify.DEADLINE_NAME):
        packages.joinpath(name).unlink(missing_ok=True)
    packages.joinpath(manager_retention.RECORD_NAME).unlink(missing_ok=True)
    packages.joinpath(manager_retention.CURRENT_NAME).unlink(missing_ok=True)
    packages.joinpath(manager_retention.PREVIOUS_NAME).unlink(missing_ok=True)

    if kept:
        staged = packages / ".seed.deb"
        staged.write_bytes(b"the package that was running")
        manager_retention.retain(
            services.paths,
            staged,
            sha256="sha256:" + "a" * 64,
            version="0.0.9",
            build_id="20260801000000",
            rotate=False,
        )
        # Rotate once so there is something to go back to, as an install does.
        # The running one is the version dpkg reports, or the console corrects
        # the record to what dpkg holds and keeps nothing.
        newer = packages / ".seed-newer.deb"
        newer.write_bytes(b"the package that is running")
        manager_retention.retain(
            services.paths,
            newer,
            sha256="sha256:" + "b" * 64,
            version=INSTALLED_VERSION,
            build_id="20260826010000",
        )
        staged.unlink(missing_ok=True)
        newer.unlink(missing_ok=True)
    if verdict:
        manager_verify.verdict_path(services.paths).write_text(
            json.dumps(
                {"verdict": verdict, "detail": "the deadline expired", "decided_at": "2026-08-26"}
            ),
            encoding="utf-8",
        )
    if armed:
        manager_verify.deadline_path(services.paths).write_text(
            json.dumps(
                {
                    "schema_version": manager_verify.DEADLINE_SCHEMA_VERSION,
                    "expected_version": "0.3.0",
                    "build_id": "20260901000000",
                    "previous_path": str(packages / manager_retention.PREVIOUS_NAME),
                    "armed_at": 1787000000,
                    # In the past when the window is meant to have closed: the
                    # console judges "in flight" by the appliance's own clock,
                    # so the fixture has to move the deadline, not the clock.
                    "deadline_epoch": 1787000900 if deadline_expired else 4000000000,
                    "window_seconds": 900,
                }
            ),
            encoding="utf-8",
        )


def age_index(root, now, seconds=3600):
    """Make the package index read ``seconds`` old, as if never stamped by a refresh."""

    (root / APT_DAILY_UPDATE_STAMP).unlink(missing_ok=True)
    os.utime(root / "var" / "lib" / "apt" / "lists", (now - seconds, now - seconds))


def seed_host_files(root, *, now=None):
    (root / "etc").mkdir(parents=True, exist_ok=True)
    (root / "etc" / "os-release").write_text(OS_RELEASE, encoding="utf-8")
    (root / "proc" / "device-tree").mkdir(parents=True, exist_ok=True)
    (root / "proc" / "device-tree" / "model").write_text("Raspberry Pi 5 Model B Rev 1.0\x00")
    (root / "proc" / "uptime").write_text("1036800.00 900000.00\n", encoding="utf-8")
    (root / "proc" / "meminfo").write_text(
        "MemTotal:        8054304 kB\nMemAvailable:    6000000 kB\n"
        "SwapTotal:       6083580 kB\nSwapFree:        6071292 kB\n", encoding="utf-8"
    )
    (root / "proc" / "swaps").write_text(
        "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
        "/dev/zram0                              partition\t4027148\t\t12288\t\t100\n"
        "/var/lib/ems-appliance-swap/swapfile    file\t\t2097148\t\t0\t\t10\n",
        encoding="utf-8",
    )
    (root / "proc" / "sys" / "vm").mkdir(parents=True, exist_ok=True)
    (root / "proc" / "sys" / "vm" / "swappiness").write_text("100\n", encoding="utf-8")
    thermal = root / "sys" / "class" / "thermal" / "thermal_zone0"
    thermal.mkdir(parents=True, exist_ok=True)
    (thermal / "temp").write_text("51234\n", encoding="utf-8")
    (root / "var" / "lib" / "dpkg").mkdir(parents=True, exist_ok=True)
    (root / "var" / "lib" / "dpkg" / "lock-frontend").write_text("", encoding="utf-8")
    (root / "var" / "lib" / "apt" / "lists").mkdir(parents=True, exist_ok=True)
    if now is not None:
        # Stamped against the fixture's own clock, which starts ahead of real
        # time. A directory created "now" by the wall clock reads as months old
        # to the services, and how old drifts with the calendar -- so the fixture
        # would have grown a stale-index warning on its own, on a date nobody
        # chose.
        age_index(root, now)
    (root / "var" / "run").mkdir(parents=True, exist_ok=True)
    return root


MANAGER_INDEX_URL = "https://example.invalid/manager-packages.json"


class StaticManagerIndex:
    """An index offering a newer and an older release, a candidate and a dev build."""

    def read(self, url, *, label, max_bytes):
        if url != MANAGER_INDEX_URL:
            from appliance.release_fetch import FetchError

            raise FetchError("release_download_failed", f"{label} is unreachable")
        entries = [
            ("ems-appliance-manager-0.2.0-arm64", "0.2.0"),
            ("ems-appliance-manager-0.1.0-arm64", "0.1.0"),
            ("ems-appliance-manager-0.3.0-rc1-arm64", "0.3.0~rc1"),
            ("ems-appliance-manager-0.0.0-dev.abc1234-arm64", "0.0.0~dev.abc1234"),
        ]
        base = "https://example.invalid/"
        return json.dumps(
            {
                "format_version": 1,
                "releases": [
                    {
                        "release_id": release_id,
                        "manifest_url": f"{base}{release_id}.manifest.json",
                        "signature_url": f"{base}{release_id}.manifest.json.asc",
                        "archive_url": f"{base}{release_id}.deb",
                        "release_version": release_version,
                        "created_at": "2026-09-01T00:00:00Z",
                    }
                    for release_id, release_version in entries
                ],
            }
        ).encode()


def main():
    os.environ["EMS_APPLIANCE_TEST_MODE"] = "1"
    port = int(os.environ.get("EMS_APPLIANCE_E2E_PORT", "8124"))
    root = Path(tempfile.mkdtemp(prefix="ems-appliance-e2e-"))
    clock = FrozenClock()
    seed_host_files(root, now=clock.now)

    # Prereleases are enabled here so the install list has both groups to show.
    # The catalogue and the host configuration state it together: a fake that
    # offers a candidate the agent would refuse is a fake that proves nothing.
    services = build_test_services(
        root,
        clock=clock,
        config=appliance_config(
            images=AllowedImages(
                repositories=(ADMIN_REPOSITORY,),
                expected_source=IMAGE_SOURCE,
                allow_prerelease=True,
            )
        ),
        catalogue=StaticCatalogue(
            ["v1.2.0-rc1", "v1.1.0", "v1.0.0"], allow_prerelease=True
        ),
    )
    host = services.host
    host.write_deployment(tag="v1.0.0")
    host.publish_image("v1.0.0")
    host.publish_image("v1.1.0")
    host.publish_image("v1.2.0-rc1")
    host.pull_local(f"{ADMIN_REPOSITORY}:v1.0.0")
    host.run_container(ADMIN_CONTAINER, f"{ADMIN_REPOSITORY}:v1.0.0")
    host.run_container("ems-solarflow", "ghcr.io/basecubedev/ems-solarflow-api-control:v1.0.0")

    backup_home = root / "home" / "ems-backup"
    backup_home.mkdir(parents=True, exist_ok=True)
    seed_backup_account(services, home=backup_home)
    (root / "etc" / "ssh").mkdir(parents=True, exist_ok=True)
    (root / "etc" / "ssh" / "ssh_host_ed25519_key.pub").write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEhzVK7WbLB5GNzCNZnmdLB2C0pYW1Zj0xNKxcXNEEmF root@ems\n",
        encoding="utf-8",
    )

    live = {"app": None, "agent": None, "auth": None}
    hostname = host.hostname
    unconfigured_fetcher = services.manager.fetcher

    def stand_in_installer(command, **kwargs):
        if "--tag" not in command[:-1]:
            return subprocess.CompletedProcess(command, 2, "", "the stand-in installer needs --tag")
        host.write_deployment(tag=command[command.index("--tag") + 1])
        return subprocess.CompletedProcess(command, 0, "", "")

    def seed_appliance_state(options=None):
        """Restore the scripted host so browser tests do not depend on order."""

        options = options or {}
        # Agent state is privileged; the harness owns it here, the web service
        # never does.
        for entry in services.paths.operations_dir.glob("*.json"):
            entry.unlink()
        for entry in services.known_good.directory.glob("*.json"):
            entry.unlink()
        services.known_good.record(
            admin_image=f"{ADMIN_REPOSITORY}:v0.9.0",
            admin_digest="sha256:" + "9" * 64,
            admin_version="v0.9.0",
        )
        services.known_good.record(
            admin_image=f"{ADMIN_REPOSITORY}:v1.0.0",
            admin_digest=host.registry[f"{ADMIN_REPOSITORY}:v1.0.0"]["_digest"],
            admin_version="v1.0.0",
        )
        host.write_deployment(tag="v1.0.0")
        host.run_container(ADMIN_CONTAINER, f"{ADMIN_REPOSITORY}:v1.0.0")
        host.containers.pop(EMS_CONTAINER, None)
        host.hostname, host.mdns_published = hostname, None
        host.apt_simulation = APT_SIMULATION
        if options.get("up_to_date"):
            host.apt_simulation = "Reading package lists...\nBuilding dependency tree...\n"
        if options.get("manual_updates"):
            host.apt_simulation = APT_SIMULATION + (
                "Inst linux-image-rpi-v8 [1:6.12.1-1+rpt1] "
                "(1:6.12.2-1+rpt1 Raspberry Pi Foundation:stable [arm64])\n"
                "Inst containerd.io [1.7.26-1] (1.7.27-1 Docker CE:trixie [arm64])\n"
            )
        age_index(root, clock.now, 86400 * int(options.get("index_days_old") or 0) or 3600)
        # Re-publish every scripted image so a previous test that broke one
        # cannot leak into the next.
        host.publish_image("v1.0.0")
        host.publish_image("v1.1.0")
        host.pull_local(f"{ADMIN_REPOSITORY}:v1.0.0")
        host.tools.add("docker")
        host.docker_running = True
        host.write_export_mounts(read_only=True)
        # authorized_keys survives on the scripted host, so without this the
        # second browser project deploying the same key gets
        # duplicate_public_key and an empty plan dialog.
        for account in services.config.ssh_key_accounts:
            try:
                services.ssh.keystore(account).revoke_all()
                for aside in services.ssh.set_aside_stores(account):
                    aside.path.unlink(missing_ok=True)
            except Exception:
                continue
        if options.get("authorized_keys"):
            # Written as an operator who edited the file by hand would: the
            # console's own path refuses a duplicate, a hand edit does not.
            store = services.ssh.keystore(services.config.backup_user)
            store.ssh_dir.mkdir(parents=True, exist_ok=True)
            store.path.write_text("".join(f"{line}\n" for line in options["authorized_keys"]), encoding="utf-8")
            os.chmod(store.path, 0o600)
        if options.get("set_aside_keys"):
            # What a failed export's OnFailure unit leaves: the key file moved
            # out of sshd's reach, to come back with the next activation.
            from appliance.backup_confinement import DISABLED_SUFFIX

            store = services.ssh.keystore(services.config.backup_user)
            store.ssh_dir.mkdir(parents=True, exist_ok=True)
            aside = store.ssh_dir / (store.path.name + DISABLED_SUFFIX)
            aside.write_text("".join(f"{line}\n" for line in options["set_aside_keys"]), encoding="utf-8")
            os.chmod(aside, 0o600)
        host.units["ssh.service"] = {"active": "inactive", "enabled": "disabled"}
        host.units.pop("ssh.socket", None)
        host.absent_units.add("ssh.socket")
        if options.get("ssh_socket"):
            # Trixie's shape: the socket holds port 22 and starts sshd per connection.
            host.absent_units.discard("ssh.socket")
            host.units["ssh.socket"] = {"active": "active", "enabled": "enabled"}
        host.sshd_backup_match = SSHD_BACKUP_MATCH.format(export_root=services.paths.export_root)
        host.ss_exit_code, host.ss_stderr, host.listening_ports = 0, "", ""
        services.paths.export_status_file.unlink(missing_ok=True)
        from appliance.backup_confinement import REVOKED_NAME

        (services.paths.agent_state_dir / REVOKED_NAME).unlink(missing_ok=True)
        services.paths.confirmed_password_file.unlink(missing_ok=True)
        if options.get("confirmed_password"):
            ConfirmedPassword(services.paths.confirmed_password_file).store(
                hash_password(options["confirmed_password"], 1000)
            )
        if options.get("shared_password"):
            AuthStore(services.paths.auth_file, iterations=1000).reset(options["shared_password"])
        if live["app"] is not None:
            live["app"].agent = live["agent"]
            live["app"].audit.agent = live["agent"]
            live["app"].audit.unrecorded_events = 0
            live["app"].audit.recorded_events = 0
            live["app"].audit.last_error = ""

        if options.get("break_compose"):
            (services.paths.install_root / "docker-compose.admin.yml").unlink()
        if options.get("ems_running"):
            host.run_container(EMS_CONTAINER, EMS_IMAGE)
        # The packaged installer runs only on an appliance. A card that may be
        # installed gets a stand-in that writes the deployment the installer
        # would, so the browser can follow an install to its end.
        installer_dir = root / "libexec"
        if options.get("bootstrap_installs"):
            installer_dir.mkdir(exist_ok=True)
            (installer_dir / INSTALLER_NAME).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            os.environ["EMS_APPLIANCE_LIBDIR"] = str(installer_dir)
            services.admin.bootstrap._run = stand_in_installer
        else:
            os.environ.pop("EMS_APPLIANCE_LIBDIR", None)
            services.admin.bootstrap._run = subprocess.run
        if options.get("never_installed"):
            # A freshly flashed appliance: an empty deployment root and no
            # container that any compose file would describe.
            (services.paths.install_root / "docker-compose.admin.yml").unlink()
            (services.paths.install_root / ".env.admin").unlink(missing_ok=True)
            host.containers.pop(ADMIN_CONTAINER, None)
            for entry in services.known_good.directory.glob("*.json"):
                entry.unlink()
        # The catalogue and the agent's validation context read the same policy,
        # so a browser test of a refusing host has to move both -- a list that
        # offers what the agent would reject proves nothing about either.
        prereleases = not options.get("refuse_prereleases")
        object.__setattr__(
            services.config,
            "images",
            dataclasses.replace(services.config.images, allow_prerelease=prereleases),
        )
        services.admin.catalogue.allow_prerelease = prereleases
        if options.get("break_digest"):
            host.registry[f"{ADMIN_REPOSITORY}:v1.1.0"]["RepoDigests"] = []
        if live["app"] is not None:
            live["app"].auth = live["auth"]
            if options.get("auth_agent_offline"):
                # The password store is reached through the agent on a real
                # host; an agent that does not answer leaves its state unknown.
                from appliance.web import AgentAuth

                live["app"].auth = AgentAuth(_OfflineAgent())
        if options.get("agent_offline") and live["app"] is not None:
            # Authentication must keep working while the audit trail cannot be
            # written; the UI has to say so instead of implying it was.
            live["app"].audit.agent = _OfflineAgent()
        if options.get("admin_unreachable"):
            host.publish_image("v1.0.0", healthy=False)
            host.pull_local(f"{ADMIN_REPOSITORY}:v1.0.0")
            host.run_container(ADMIN_CONTAINER, f"{ADMIN_REPOSITORY}:v1.0.0", health="none")
        if options.get("deployment_drift"):
            # An operation refused before the first destructive byte. The
            # browser has to say that nothing was written, because an operator
            # reading "incomplete" would otherwise go looking for an outage.
            from appliance.operations import STATE_FAILED_RECOVERABLE

            operation = services.operations.create("manager.update", {"kind": "update"})
            services.operations.await_confirmation(operation.operation_id, {"plan": True})
            record = services.operations.get(operation.operation_id, include_token=True)
            services.operations.confirm(operation.operation_id, record.confirmation_token)
            services.operations.finish(
                operation.operation_id,
                STATE_FAILED_RECOVERABLE,
                stage="preflight_failed",
                result={"replan_required": True},
                error={
                    "code": "deployment_authority_drift",
                    "message": "the EMS deployment changed after this update was confirmed",
                },
            )
        if options.get("operation_running"):
            operation = services.operations.create(
                "updates.install",
                {"scope": "security", "packages": ["openssl", "linux-image-arm64"]},
            )
            services.operations.await_confirmation(operation.operation_id, {"plan": True})
            record = services.operations.get(operation.operation_id, include_token=True)
            services.operations.confirm(operation.operation_id, record.confirmation_token)
            services.operations.advance(operation.operation_id, "preflight")
            services.operations.advance(operation.operation_id, "installing")
        if options.get("rollback_image_missing"):
            previous = services.known_good.previous()
            host.images.pop(previous["admin_reference"], None)
            host.registry.pop(previous["admin_reference"], None)
        if options.get("export_read_write"):
            host.write_export_mounts(read_only=False)
        if options.get("forwarding_allowed"):
            # The chroot is in force but the daemon still permits forwarding:
            # confinement that is partly enforced is not confinement.
            host.sshd_backup_match = host.sshd_backup_match.replace(
                "allowtcpforwarding no", "allowtcpforwarding yes"
            )
        if options.get("export_source_rejected"):
            services.paths.export_status_file.parent.mkdir(parents=True, exist_ok=True)
            services.paths.export_status_file.write_text(
                json.dumps(
                    {
                        "status": "failed",
                        "detail": "config is a symlink; an export source must be a real "
                        "directory in /opt/ems-solarflow",
                        "paths": [],
                    }
                ),
                encoding="utf-8",
            )
        if options.get("port_check_broken"):
            host.ss_exit_code = 1
            host.ss_stderr = "Cannot open netlink socket: Address family not supported"
        if options.get("docker_missing"):
            host.tools.discard("docker")
            host.docker_running = False

        seed_rescue_account(
            root,
            changed=bool(options.get("rescue_password_changed")),
            absent=bool(options.get("rescue_account_absent")),
        )
        # The package index is never reached over the network here: the browser
        # has to see a list to group, and the signed download behind an entry is
        # the backend suites' business.
        indexed = bool(options.get("manager_index"))
        object.__setattr__(
            services.config, "manager_index_url", MANAGER_INDEX_URL if indexed else ""
        )
        services.manager.fetcher = StaticManagerIndex() if indexed else unconfigured_fetcher
        host.manager_dpkg = tuple(options.get("manager_dpkg") or ("installed", INSTALLED_VERSION))
        seed_manager_state(
            services,
            kept=bool(options.get("manager_package_kept")),
            verdict=str(options.get("manager_verdict") or ""),
            armed=bool(options.get("manager_deadline_armed"))
            or bool(options.get("manager_deadline_expired")),
            deadline_expired=bool(options.get("manager_deadline_expired")),
        )

    seed_appliance_state({})

    agent = InProcessAgentClient(AgentHandlers(services, executor=lambda target: target()))
    app = ApplianceWebApp(paths=services.paths, config=services.config, agent=agent)
    app.auth = AuthStore(
        services.paths.auth_file,
        iterations=1000,
        confirmed=ConfirmedPassword(services.paths.confirmed_password_file),
    )
    app.test_reset_hook = seed_appliance_state
    live["app"], live["agent"], live["auth"] = app, agent, app.auth

    server = ApplianceWebServer(app, ("127.0.0.1", port))
    print(f"appliance test server on http://127.0.0.1:{port} (state {root})", flush=True)
    try:
        server.serve_forever(poll_interval=0.05)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

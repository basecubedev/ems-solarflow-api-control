# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only status aggregation and bounded log access.

Each section is collected independently: a probe that fails degrades to an
``unavailable`` section with an error code instead of taking the whole overview
down with it.
"""

import os
import stat
import sys
import time
import traceback

from appliance import manager_verify, media_sizing, rescue_account, validation
from appliance.config import effective_timezone
from appliance.docker_backend import (
    CONTAINER_RUNNING,
    DAEMON_RUNNING,
    DAEMON_UNRESPONSIVE,
    DockerError,
)
from appliance.packages import UPDATE_CHECK_FAILED
from appliance.redaction import bounded_redacted_log, redact_text
from appliance.ssh_policy import REFUSAL_ACCEPTED, REFUSAL_UNKNOWN
from appliance.systemd import (
    UNIT_APPLIANCE_AGENT,
    UNIT_APPLIANCE_WEB,
    UNIT_ADMIN_RESTART_POLICY,
    UNIT_SWAPFILE,
    UNIT_ZRAM,
    UNIT_BACKUP_ACCESS_DISABLE,
    UNIT_CONFIG_SEED,
    UNIT_DOCKER,
    UNIT_EXPORT,
    UNIT_GROW_ROOT,
    UNIT_MANAGER_INSTALL,
    UNIT_MANAGER_VERIFY,
    UNIT_SSHD_KEYS,
)

SECTION_OK = "ok"
SECTION_UNAVAILABLE = "unavailable"

HEALTH_HEALTHY = "healthy"
HEALTH_ATTENTION = "attention"
HEALTH_DEGRADED = "degraded"

FINDING_ERROR = "error"
FINDING_WARNING = "warning"
FINDING_INFO = "info"

# Where a finding is acted on, in the manager's own view ids. An unreadable
# section routes to Diagnostics rather than to its own page: the probe that
# failed is the same one that page would have to render.
VIEW_DIAGNOSTICS = "diagnostics"
VIEW_OVERVIEW = "overview"
VIEW_ADMIN = "admin"
VIEW_UPDATES = "updates"
VIEW_ACCESS = "access"
VIEW_NETWORK = "network"

# An update check here is deliberately read-only: it never runs apt-get update,
# which is what keeps a status poll from changing the machine it reports on.
# The cost is that "0 security updates" is only ever as old as the last refresh,
# and a live appliance was found reporting exactly that against an index nobody
# had touched for twenty-three days. A week is generous for a security index
# that moves daily.
STALE_INDEX_SECONDS = 7 * 24 * 60 * 60

SECTION_LABELS = {
    "system": "Raspberry Pi",
    "docker": "Docker",
    "admin": "EMS Admin",
    "updates": "Updates",
    "network": "Network",
    "ssh": "SSH and backup access",
    "operations": "Operations",
}


def finding(code, severity, section, title, message, next_step, *, facts=None):
    record = {
        "code": code,
        "severity": severity,
        "section": section,
        "title": title,
        "message": message,
        "next_step": next_step,
    }
    if facts:
        record["facts"] = facts
    return record


def _missing_admin_next_step(admin):
    if admin.get("bootstrap_required"):
        return "Open Admin and install it; that is where an EMS is set up."
    return "Open Admin and repair it; choosing a version on Updates also recreates it."


def _fresh_card(admin):
    """A card no Admin was ever proven on: an empty deployment root and no
    known-good history. A deployment the agent cannot read looks empty, but
    the history kept in the agent state remembers that an Admin ran here."""

    known_good = admin.get("known_good") or {}
    return bool(admin.get("bootstrap_required")) and not any(
        known_good.get(key) for key in ("current", "previous", "problem")
    )


def _container_unknown(name, view):
    return finding(
        "container_state_unknown",
        FINDING_WARNING,
        view,
        "A container's state could not be read",
        f"Docker answered, but asking it about {name} failed, so whether it runs is unknown.",
        "Reload in a minute. If it stays like this, collect a support archive in "
        "Diagnostics; nothing here is reported as missing on this alone.",
        facts={"name": name},
    )


def _docker_known_down(admin):
    daemon = (admin.get("docker") or {}).get("state")
    return bool(daemon) and daemon != DAEMON_RUNNING


# How long after its deadline an install with no verdict is reported as never
# judged: the two ticks a healthy look gets, five revert attempts a tick apart
# and the dpkg runs between them all fit inside it.
MANAGER_DEADLINE_SLACK_SECONDS = 900


def health_level(findings):
    """The level is the worst finding, not a second opinion about the same host."""

    severities = {item["severity"] for item in findings}
    if FINDING_ERROR in severities:
        return HEALTH_DEGRADED
    if FINDING_WARNING in severities:
        return HEALTH_ATTENTION
    return HEALTH_HEALTHY


DPKG_LOG = "var/log/dpkg.log"

# One entry per unit this package ships whose journal is the only account
# of what it did. Routing is a table rather than another elif so a source
# that is declared and not routed fails instead of serving the dpkg log.
UNIT_LOG_SOURCES = {
    validation.LOG_SOURCE_MANAGER_INSTALL: UNIT_MANAGER_INSTALL,
    validation.LOG_SOURCE_MANAGER_VERIFY: UNIT_MANAGER_VERIFY,
    validation.LOG_SOURCE_EXPORT: UNIT_EXPORT,
    validation.LOG_SOURCE_CONFIG_SEED: UNIT_CONFIG_SEED,
    validation.LOG_SOURCE_GROW_ROOT: UNIT_GROW_ROOT,
    validation.LOG_SOURCE_SSHD_KEYS: UNIT_SSHD_KEYS,
    validation.LOG_SOURCE_BACKUP_ACCESS: UNIT_BACKUP_ACCESS_DISABLE,
    validation.LOG_SOURCE_ADMIN_RESTART_POLICY: UNIT_ADMIN_RESTART_POLICY,
    validation.LOG_SOURCE_ZRAM: UNIT_ZRAM,
    validation.LOG_SOURCE_SWAP_FILE: UNIT_SWAPFILE,
}


def section(name, collector):
    """Run one collector and never let it fail the whole overview."""

    try:
        payload = collector()
    except Exception as exc:
        # The agent's journal is where the finding's next step sends an
        # operator, so the reason and its traceback go there, redacted.
        print(
            f"status section {name} failed: " + redact_text(traceback.format_exc()),
            file=sys.stderr,
            flush=True,
        )
        return {
            "section": name,
            "status": SECTION_UNAVAILABLE,
            "error": exc.__class__.__name__,
            "detail": redact_text(str(exc))[:200],
        }
    payload = dict(payload) if isinstance(payload, dict) else {"value": payload}
    payload.update({"section": name, "status": SECTION_OK})
    return payload


class StatusService:
    def __init__(
        self,
        *,
        paths,
        config,
        probe,
        docker,
        systemd,
        admin,
        packages,
        network,
        ssh,
        backup,
        operations,
        block=None,
        time_fn=None,
        installed_version=None,
    ):
        self.paths = paths
        self.block = block
        self.config = config
        self.probe = probe
        # Resolved once by the composition root rather than looked up here, the
        # way ManagerUpdateService already takes it: dpkg is the authority on
        # which Manager is installed, and a service that asks it directly cannot
        # be told anything else by a test.
        self.installed_version = installed_version or ""
        self.docker = docker
        self.systemd = systemd
        self.admin = admin
        self.packages = packages
        self.network = network
        self.ssh = ssh
        self.backup = backup
        self.operations = operations
        self._time = time_fn or time.time

    # --- sections --------------------------------------------------------

    def system(self):
        return {
            "appliance_version": self.installed_version,
            "hardware": self.probe.hardware(),
            "operating_system": self.probe.operating_system(),
            "uptime": self.probe.uptime(),
            "time": self.probe.system_time(),
            "temperature": self.probe.temperature(),
            "power": self.probe.power(),
            "memory": self.probe.memory(),
            "storage": {
                "root": self.probe.filesystem("/"),
                "ems_data": self.probe.filesystem(str(self.paths.ems_data_dir)),
            },
            "medium": self._medium(),
            "hostname": self.probe.hostname(),
            "timezone": effective_timezone(self.paths, self.config),
            "services": self.systemd.unit_states(
                (UNIT_APPLIANCE_WEB, UNIT_APPLIANCE_AGENT, UNIT_DOCKER)
            ),
            # Reported, never demanded: the console says whether the rescue
            # account still carries the shipped password so an operator can see
            # the answer without going to look for it.
            "rescue": self._rescue(),
        }

    def _medium(self):
        """The card the root lives on; an unread one is carried as unread."""

        if self.block is None:
            return {"appliance_image": False}
        try:
            return self.block.root_medium(state_dir=self.paths.state_dir)
        except Exception as exc:
            return {
                "appliance_image": True,
                "available": False,
                "error": getattr(exc, "code", exc.__class__.__name__),
            }

    def _rescue(self):
        """The rescue account, and whether sshd actually refuses it a password.

        The Match block the package writes is a promise; only the running
        daemon knows whether it read it, so it is asked. A question that
        cannot be answered is carried as unknown, never as a refusal: the
        password behind it is public knowledge and the account reaches root.
        """

        rescue = rescue_account.state(getattr(self.probe, "root", "/")).to_dict()
        try:
            rescue["ssh"] = self.ssh.rescue_password_refusal()
        except Exception as exc:
            rescue["ssh"] = {
                "state": REFUSAL_UNKNOWN,
                "user": rescue_account.ACCOUNT,
                "restrictions": {},
                "violations": [],
                "error": str(exc)[:200],
            }
        return rescue

    def docker_state(self):
        daemon = self.docker.daemon_state()
        containers = []
        if daemon["state"] == DAEMON_RUNNING:
            for name in self.config.managed_containers:
                try:
                    containers.append(self.docker.inspect_container(name, strict=True).to_dict())
                except DockerError as exc:
                    containers.append(
                        {"name": name, "exists": None, "state": "unknown", "error": exc.code}
                    )
        # The list is the configured set; which of them is the EMS is said
        # here too, so the console never picks it by a name pattern.
        return {
            "daemon": daemon,
            "containers": containers,
            "ems_container": self.config.ems_container,
        }

    def admin_state(self):
        return self.admin.detect()

    def updates(self):
        """What apt has for this host.

        The operating system is patched in place, so there is one update path
        and one answer: what the package manager sees.
        """

        return self.packages.check().to_dict()

    def network_state(self):
        return self.network.status()

    def ssh_state(self):
        return self.ssh.status()

    def backup_state(self):
        return self.backup.status()

    def operations_state(self):
        active = self.operations.active()
        return {
            "active": active.summary() if active else None,
            "recent": [item.summary() for item in self.operations.list(limit=10)],
            "unacknowledged": [item.summary() for item in self.operations.unacknowledged()],
        }

    # --- aggregate -------------------------------------------------------

    def overview(self):
        sections = {
            "system": section("system", self.system),
            "docker": section("docker", self.docker_state),
            "admin": section("admin", self.admin_state),
            "updates": section("updates", self.updates),
            "network": section("network", self.network_state),
            "ssh": section("ssh", self.ssh_state),
            "operations": section("operations", self.operations_state),
        }
        sections["health"] = self._health(sections)
        sections["appliance_version"] = self.installed_version
        sections["collected_at"] = self._time()
        return sections

    def _manager_findings(self):
        """How the last Appliance Manager install ended, when it did not stand.

        Only a tile on the Updates page said so: the overview, its verdict and
        the menu marks called an appliance whose install had been put back --
        or could not be -- healthy. Each finding stays until the next install
        arms a new deadline, because the state it names stays as long.
        """

        verdict = manager_verify.read_verdict(self.paths)
        if verdict.verdict == manager_verify.VERDICT_REVERTED:
            return [
                finding(
                    "manager_install_reverted",
                    FINDING_WARNING,
                    VIEW_UPDATES,
                    "The last Appliance Manager install was put back",
                    "It did not come up healthy in time, so the package that ran before it "
                    "is installed again.",
                    "Open Updates: Last install says what happened, and the install log "
                    "names the step that failed.",
                )
            ]
        if verdict.verdict == manager_verify.VERDICT_REVERT_FAILED and not self._manager_configured():
            return [
                finding(
                    "manager_revert_failed",
                    FINDING_ERROR,
                    VIEW_UPDATES,
                    "Going back to the earlier Appliance Manager failed",
                    "The last install did not come up healthy and the kept package could not "
                    "be put back either, so the package manager may be left half-configured.",
                    "While this page answers, install a version from Updates. At the console, "
                    "sudo dpkg --configure -a finishes a half-configured package.",
                )
            ]
        if verdict.verdict == manager_verify.VERDICT_UNAVAILABLE:
            return [
                finding(
                    "manager_revert_unavailable",
                    FINDING_ERROR,
                    VIEW_UPDATES,
                    "The last Appliance Manager install could not be undone",
                    "It did not come up healthy, and there was no earlier package to put back "
                    "or its deadline could not be read.",
                    "Open Updates and install a version from the list.",
                )
            ]
        deadline = manager_verify.read(self.paths)
        if (
            deadline.armed
            and not verdict.settled
            and deadline.deadline_epoch
            and self._time() > int(deadline.deadline_epoch) + MANAGER_DEADLINE_SLACK_SECONDS
        ):
            return [
                finding(
                    "manager_install_unjudged",
                    FINDING_WARNING,
                    VIEW_UPDATES,
                    "An Appliance Manager install was never judged",
                    "Its deadline ran out without a verdict, so the install stands untested.",
                    "Open Updates and check Last install; installing a version again arms "
                    "a new deadline.",
                )
            ]
        return []

    def _manager_configured(self):
        """Whether dpkg calls the Manager package installed, configure and all.

        A failed revert leaves it half-configured, and the finding says so. An
        operator who then ran `dpkg --configure -a`, which the finding itself
        suggests, has fixed it, while the verdict stays until the next install.
        """

        runner = getattr(self.probe, "runner", None)
        if runner is None or not runner.available("dpkg-query"):
            return False
        result = runner.run(
            "dpkg-query", ["-W", "-f=${db:Status-Status}", "--", "ems-appliance-manager"], timeout=15
        )
        return result.ok and result.stdout.strip() == manager_verify.DPKG_STATE_INSTALLED

    def _health(self, sections):
        findings = list(self._manager_findings())
        if getattr(self.operations, "unrecorded", None) or getattr(self.operations, "unfinished", None):
            findings.append(
                finding(
                    "operations_unrecorded",
                    FINDING_ERROR,
                    VIEW_DIAGNOSTICS,
                    "An operation could not be closed",
                    "There was no room on the card to record that an operation had ended, "
                    "so it still holds the appliance and nothing new can start.",
                    "Free space on the card; the next operation you plan closes it first.",
                )
            )
        if getattr(self.operations, "unreadable", None):
            findings.append(
                finding(
                    "operations_unreadable",
                    FINDING_WARNING,
                    VIEW_DIAGNOSTICS,
                    "An operation record could not be read",
                    "When the agent started, the record of an operation could not be read, "
                    "so it was moved aside and that operation is no longer listed. It may "
                    "have been running when the appliance lost power.",
                    "Check that the Admin and the appliance are in the state you expect.",
                )
            )

        for name, payload in sections.items():
            if isinstance(payload, dict) and payload.get("status") == SECTION_UNAVAILABLE:
                label = SECTION_LABELS.get(name, name)
                findings.append(
                    finding(
                        f"{name}_unavailable",
                        FINDING_WARNING,
                        VIEW_DIAGNOSTICS,
                        f"{label} status could not be read",
                        "The probe that reads it failed, so this part of the overview is missing.",
                        "Open Diagnostics and read the appliance log for the probe that failed.",
                    )
                )

        docker = sections.get("docker", {})
        if docker.get("status") == SECTION_OK:
            daemon = docker.get("daemon", {})
            if daemon.get("state") == DAEMON_UNRESPONSIVE:
                findings.append(
                    finding(
                        "docker_unresponsive",
                        FINDING_WARNING,
                        VIEW_DIAGNOSTICS,
                        "Docker does not answer in time",
                        "The container engine was asked and did not answer within 15 seconds; "
                        "that is a busy or stuck engine, not a stopped one.",
                        "Reload in a minute. If it stays like this, collect a support archive "
                        "in Diagnostics before restarting anything.",
                    )
                )
            elif daemon.get("state") != DAEMON_RUNNING:
                findings.append(
                    finding(
                        "docker_not_running",
                        FINDING_ERROR,
                        VIEW_DIAGNOSTICS,
                        "Docker is not running",
                        f"The container engine reports {daemon.get('state') or 'no state'}.",
                        "Nothing containerised runs without it. Collect a support archive in "
                        "Diagnostics; a restart from the Overview is the usual repair.",
                    )
                )

        if docker.get("status") == SECTION_OK:
            # The container the whole appliance exists to run. Nothing in the
            # health summary looked at this list, so an exited EMS left the
            # headline at "This appliance is healthy" with a small "exited" on
            # one tile as the only sign. A container that is not there at all
            # is a different state, and Admin already reports that one.
            for container in docker.get("containers", []) or []:
                if container.get("name") != self.config.ems_container:
                    continue
                if container.get("exists") is None:
                    findings.append(_container_unknown(container.get("name"), VIEW_OVERVIEW))
                    continue
                if not container.get("exists") or container.get("state") == CONTAINER_RUNNING:
                    continue
                findings.append(
                    finding(
                        "ems_not_running",
                        FINDING_ERROR,
                        VIEW_OVERVIEW,
                        "The EMS is not running",
                        f"The {container.get('name')} container reports "
                        f"{container.get('state') or 'no state'}, so nothing is controlling "
                        "the battery.",
                        "Open Admin and start it, and read its container log if it will "
                        "not stay up.",
                    )
                )

        admin = sections.get("admin", {})
        # A stopped daemon hides every container; docker_not_running says so, and
        # "no Admin installed" would be false.
        if admin.get("status") == SECTION_OK and not _docker_known_down(admin):
            if admin.get("container_state_unknown"):
                findings.append(
                    _container_unknown(self.config.admin_container, VIEW_ADMIN)
                )
            elif not admin.get("installed"):
                findings.append(
                    finding(
                        "admin_not_installed",
                        FINDING_INFO if _fresh_card(admin) else FINDING_ERROR,
                        VIEW_ADMIN,
                        "No EMS Admin is installed",
                        "No Admin container exists here, so nothing on this appliance runs the EMS.",
                        _missing_admin_next_step(admin),
                    )
                )
            elif not admin.get("healthy"):
                findings.append(
                    finding(
                        "admin_unhealthy",
                        FINDING_ERROR,
                        VIEW_ADMIN,
                        "EMS Admin is not answering",
                        "The container is there, but its health check is failing.",
                        "Open Admin and restart it. Repair reinstalls the container if a "
                        "restart does not bring it back.",
                    )
                )
            problem = (admin.get("known_good") or {}).get("problem")
            if problem:
                findings.append(
                    finding(
                        "known_good_history_unreadable",
                        FINDING_WARNING,
                        VIEW_ADMIN,
                        "The known-good Admin history cannot be read",
                        f"{problem}, so there is no verified version to roll back to.",
                        "Installing a version on Updates starts a new history and keeps the "
                        "unreadable file beside it.",
                        facts={"problem": problem},
                    )
                )

        network = sections.get("network", {})
        published = str(network.get("mdns") or "")
        expected = str(network.get("mdns_expected") or "")
        if network.get("status") == SECTION_OK and expected and published != expected:
            findings.append(
                finding(
                    "mdns_name_taken",
                    FINDING_WARNING,
                    VIEW_NETWORK,
                    "Another device uses this appliance's name",
                    f"The network knows this appliance as {published}, because {expected} "
                    "was already taken, possibly by another appliance.",
                    f"Open it as {published}, or give one of the devices another name "
                    "under Network.",
                    facts={"published": published, "expected": expected},
                )
            )

        updates = sections.get("updates", {})
        if updates.get("status") == SECTION_OK:
            if updates.get("security_count"):
                count = updates["security_count"]
                plural = (
                    "package has a security update"
                    if count == 1
                    else "packages have security updates"
                )
                findings.append(
                    finding(
                        "security_updates_pending",
                        FINDING_WARNING,
                        VIEW_UPDATES,
                        "Security updates are waiting",
                        f"{count} {plural} available.",
                        "Open Updates and install them.",
                    )
                )
            if updates.get("manual_count"):
                names = ", ".join(item["name"] for item in updates.get("manual_updates") or ())
                findings.append(
                    finding(
                        "manual_updates_pending",
                        FINDING_WARNING,
                        VIEW_UPDATES,
                        "Important updates need installing by hand",
                        f"Kernel, firmware or container-runtime updates are waiting: {names}. "
                        "Automatic security updates cover only the Debian security archive "
                        "and never install these.",
                        "Open Updates and install all updates.",
                        facts={"packages": names},
                    )
                )
            if updates.get("reboot_required"):
                findings.append(
                    finding(
                        "reboot_required",
                        FINDING_WARNING,
                        VIEW_OVERVIEW,
                        "A restart is needed to finish the updates",
                        "Some of the installed packages only take effect after a restart.",
                        "Restart the Raspberry Pi from the power actions on this page.",
                    )
                )
            age = updates.get("index_age_seconds")
            if isinstance(age, (int, float)) and age >= STALE_INDEX_SECONDS:
                days = int(age // 86400)
                findings.append(
                    finding(
                        "package_index_stale",
                        FINDING_WARNING,
                        VIEW_UPDATES,
                        "The package index is out of date",
                        f"Nothing has refreshed it for {days} days, so the counts above "
                        "describe what was available then.",
                        "Open Updates and refresh the package index before trusting "
                        "an empty list.",
                    )
                )
            # A check apt could not finish is reported as that. It counts against
            # the package manager only for unmet dependencies, which the
            # package-manager finding below then asks to repair.
            if updates.get("error") == UPDATE_CHECK_FAILED:
                findings.append(
                    finding(
                        "update_check_failed",
                        FINDING_WARNING,
                        VIEW_UPDATES,
                        "The update check did not finish",
                        "apt could not work out what is available, so the counts on this page "
                        "are not an answer. The check asks no mirror: a dependency apt cannot "
                        "meet, a broken sources entry or a damaged package list is the usual cause.",
                        "Open Updates: planning names apt's own reason. Refresh the package "
                        "indexes; when apt names unmet dependencies, run Repair dependencies.",
                    )
                )
            if not (updates.get("package_manager") or {}).get("healthy", True):
                findings.append(
                    finding(
                        "package_manager_unhealthy",
                        FINDING_ERROR,
                        VIEW_UPDATES,
                        "The package manager needs recovery",
                        "dpkg or apt is in a state that refuses further installs.",
                        "No update can install until it is repaired. Open Updates and "
                        "run the repair.",
                    )
                )

        system = sections.get("system", {})
        if system.get("status") == SECTION_OK:
            storage = system.get("storage") or {}
            # Everything grows on one root here: the OS, the Docker stores,
            # the journal, the EMS data and the operator's backups. Both
            # entries are judged, because the deployment root may be a separate
            # filesystem an operator mounted there.
            for name, label, code, title in (
                (
                    "root",
                    "the root filesystem",
                    "storage_low",
                    "The root filesystem is nearly full",
                ),
                (
                    "ems_data",
                    "the EMS deployment",
                    "persistent_storage_low",
                    "The EMS deployment is nearly full",
                ),
            ):
                entry = storage.get(name) or {}
                if entry.get("available") and (entry.get("used_percent") or 0) >= 90:
                    findings.append(
                        finding(
                            code,
                            FINDING_ERROR,
                            VIEW_DIAGNOSTICS,
                            title,
                            f"More than 90% of {label} is in use.",
                            "Writes fail once it is full, including backups and updates. "
                            "Open Diagnostics to collect a support archive before freeing space.",
                        )
                    )
            # Judged only where this project grows the root: a .deb
            # installation's storage is its owner's, and an unread medium is
            # unknown rather than short.
            medium = system.get("medium") or {}
            if medium.get("appliance_image") and medium.get("available"):
                if medium.get("fills_medium") is False:
                    findings.append(
                        finding(
                            "root_not_grown",
                            FINDING_WARNING,
                            VIEW_DIAGNOSTICS,
                            "The root does not fill the card",
                            f"The root is {medium.get('root_mb')} MB of a "
                            f"{medium.get('medium_mb')} MB medium; "
                            f"{medium.get('unused_mb')} MB are unused. The first-boot "
                            "growth did not finish.",
                            "Open Diagnostics and read the Card resize log: it names the "
                            "step that failed. The next boot tries again.",
                        )
                    )
                if medium.get("medium_supported") is False:
                    findings.append(
                        finding(
                            "medium_below_minimum",
                            FINDING_WARNING,
                            VIEW_DIAGNOSTICS,
                            f"The card is smaller than {media_sizing.SUPPORTED_MEDIA_LABEL}",
                            f"The medium holds {medium.get('medium_mb')} MB; "
                            f"{media_sizing.UNSUPPORTED_MEDIA_REASON}.",
                            "Move to a card of at least "
                            f"{media_sizing.SUPPORTED_MEDIA_LABEL}: take a backup, flash the "
                            "new card and restore it.",
                        )
                    )
            # Only the alarming answer is a finding. Refused is what ships;
            # unknown and absent are carried by the card, because neither is
            # something an operator can act on from the overview.
            refusal = (system.get("rescue") or {}).get("ssh") or {}
            if refusal.get("state") == REFUSAL_ACCEPTED:
                findings.append(
                    finding(
                        "rescue_password_accepted_over_ssh",
                        FINDING_ERROR,
                        VIEW_ACCESS,
                        "The rescue password is a network login",
                        f"sshd would take {rescue_account.ACCOUNT}'s password from the "
                        "network, and that password is published with this project.",
                        f"Change it at the console with 'sudo passwd {rescue_account.ACCOUNT}', "
                        "then check that /etc/ssh/sshd_config still includes "
                        "/etc/ssh/sshd_config.d/*.conf and reload sshd.",
                    )
                )

        last = None
        operations = sections.get("operations", {})
        if operations.get("status") == SECTION_OK:
            recent = operations.get("recent") or []
            succeeded = [item for item in recent if item.get("state") == "succeeded"]
            last = succeeded[0] if succeeded else None

        return {
            "level": health_level(findings),
            "warnings": findings,
            "last_successful_operation": last,
        }

    # --- logs ------------------------------------------------------------

    def read_log(self, source, lines=validation.DEFAULT_LOG_LINES):
        source = validation.validate_log_source(source)
        lines = validation.validate_line_count(lines)

        # An empty log and a log nobody could read are two statements, and
        # the console and the support archive used to get "" for both. The
        # readers that swallow their failure name it instead; the ones that
        # raise are turned into an error response by the agent as before.
        unreadable = ""
        if source == validation.LOG_SOURCE_APPLIANCE_WEB:
            raw, unreadable = self._unit_or_file(UNIT_APPLIANCE_WEB, self.paths.appliance_log, lines)
        elif source == validation.LOG_SOURCE_APPLIANCE_AGENT:
            raw, unreadable = self._unit_or_file(UNIT_APPLIANCE_AGENT, None, lines)
        elif source == validation.LOG_SOURCE_OPERATIONS:
            raw, unreadable = self._tail_file(self.paths.operations_log, lines)
        elif source == validation.LOG_SOURCE_AUDIT:
            raw, unreadable = self._tail_file(self.paths.audit_log, lines)
        elif source == validation.LOG_SOURCE_ADMIN_CONTAINER:
            raw = self.docker.container_logs(self.config.admin_container, lines)
        elif source == validation.LOG_SOURCE_EMS_CONTAINER:
            raw = self.docker.container_logs(self.config.ems_container, lines)
        elif source == validation.LOG_SOURCE_DOCKER_DAEMON:
            raw = self.systemd.journal(UNIT_DOCKER, lines)
        elif source == validation.LOG_SOURCE_BOOT:
            raw = self.systemd.boot_warnings(lines)
        elif source in UNIT_LOG_SOURCES:
            raw, unreadable = self._unit_or_file(UNIT_LOG_SOURCES[source], None, lines)
        elif source == validation.LOG_SOURCE_PACKAGES:
            raw, unreadable = self._tail_file(self.probe.root / DPKG_LOG, lines)
        else:
            raise validation.ValidationError("log_source_unrouted", f"{source} has no reader")

        bounded = bounded_redacted_log(raw, max_lines=lines)
        bounded["source"] = source
        bounded["unreadable"] = unreadable
        return bounded

    def _unit_or_file(self, unit, fallback, lines):
        """The unit's journal, or the file it also writes, and why not.

        A journal that answered is the answer, empty or not. Only when it
        could not be asked does the file decide, and only when that gave
        nothing either is the journal's failure reported -- the same
        exception-class shorthand section() and the support archive use.
        """

        try:
            text, failure = self.systemd.journal(unit, lines), ""
        except Exception as exc:
            text, failure = "", exc.__class__.__name__
        if text.strip() or fallback is None:
            return text, failure
        fallback_text, _fallback_failure = self._tail_file(fallback, lines)
        if fallback_text:
            return fallback_text, ""
        return "", failure

    def _tail_file(self, path, lines):
        """The file's last lines, read without following a link; or why not.

        The web service owns the directory its log sits in and this runs as
        root on its behalf, so a link or a pipe planted there is refused.
        """

        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
        try:
            with os.fdopen(os.open(str(path), flags), "rb") as handle:
                mode = os.fstat(handle.fileno()).st_mode
                if stat.S_ISDIR(mode):
                    raise IsADirectoryError(f"{path} is a directory")
                if not stat.S_ISREG(mode):
                    raise OSError(f"{path} is not a regular file")
                content = handle.read().decode("utf-8", errors="replace")
        except OSError as exc:
            return "", exc.__class__.__name__
        return "\n".join(content.splitlines()[-int(lines) :]), ""

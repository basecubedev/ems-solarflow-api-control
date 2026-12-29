# Raspberry Pi Appliance Manager — Architecture

The Appliance Manager is host management and recovery for an EMS SolarFlow
appliance. It runs **directly on Raspberry Pi OS as systemd services**, outside
Docker, so it stays reachable when the EMS Admin container is stopped, an Admin
update fails, the Admin image will not start, the Compose deployment is
incomplete, or EMS itself is down.

It is a separate product surface from the EMS Admin Console. It never edits EMS
configuration, never touches device discovery and never defines a second EMS
backup format.

## Who owns what

| Layer | Owns |
|---|---|
| **Appliance Manager** | Raspberry Pi OS status, OS package updates, its own replacement as a signed package, host reboot/shutdown, network and WLAN state, hostname and mDNS, Docker service state, EMS Admin container installation/restart/version/reinstall/rollback, Admin image and container diagnostics, SSH service and public keys, storage and temperature, host logs, appliance-level recovery |
| **EMS Admin Console** | EMS configuration, device discovery, grid-meter and inverter configuration, control parameters, EMS runtime state, EMS diagnostics, EMS backup/restore semantics, Guided Setup, Guided Upgrade, application-level maintenance |
| **EMS** | Energy-management logic, runtime control, device communication, configuration validation, EMS backup/restore logic, runtime safety and reconciliation |

Explicit non-goals: no arbitrary shell execution, no browser terminal, no
general Linux package manager, no free-form systemd editing, no manual editing
of arbitrary host files, no EMS configuration editing, no inverter or
grid-meter configuration, no duplicated EMS backup format, no unrestricted
Docker container management, no unrestricted Docker image execution, **no
repartitioning of a running installation** and no EEPROM firmware-slot writes.

### Three ways back, and they are not the same thing

```text
Admin image rollback   Docker container   the previously running image digest
EMS backup / restore   application data   EMS configuration, state and history
Manager package revert this console       the .deb that was running before it
```

None of them recovers the operating system: a failed OS upgrade is recovered by
writing the card again and restoring an EMS backup, which is why the backup is
the part that matters. The third is the weakest of the three -- a deadline in
software rather than a selector in firmware -- and it is the one that guards the
console an operator would fix the box from. See
[adr/manager-self-update.md](adr/manager-self-update.md).

## Two host services

```text
Browser
  │
  ▼
ems-appliance-web.service          unprivileged (user ems-appliance-web)
  · authentication, sessions, CSRF, rate limiting
  · rendering and the JSON API
  · no root, no Docker socket, no host command
  │
  │  local Unix socket /run/ems-appliance-manager/agent.sock  (0750 dir, 0660 socket)
  ▼
ems-appliance-agent.service        privileged (root)
  · fixed operation allowlist, typed fields
  · re-validates every request
  · owns the durable operation store
  │
  ├── systemd            (allowlisted units only)
  ├── Docker Engine      (typed argv, never a shell string)
  ├── apt / dpkg         (packages parsed by the appliance itself)
  ├── NetworkManager     (nmcli, passphrase on stdin)
  ├── OpenSSH            (authorized_keys, atomic writes)
  └── local filesystem   (canonical paths only)
```

The socket is never a network listener. The agent checks the peer's credentials
(`SO_PEERCRED`) and serves only `root` and the web service account.

A request names an operation and typed fields:

```json
{ "operation": "admin.plan_install", "channel": "exact", "tag": "v0.8.0", "reinstall": false }
```

It can never carry a command, a path, an image reference or a repository:

```json
{ "command": "docker pull ..." }
```

is refused as `invalid_request` before any handler runs.

## Module map (`appliance/`)

| Module | Responsibility |
|---|---|
| `paths.py` | The canonical appliance layout, the web/agent state split and path-boundary validation |
| `migration.py` | Idempotent migration from the previous shared state layout |
| `config.py` | `/etc` host configuration and the image allowlist |
| `config_seed.py` | Creates the operator-owned configuration files that are missing, once |
| `persistent_state.py` | What formats the state this appliance keeps is written in |
| `manager_retention.py` | The package that was running, kept so a revert has a target |
| `manager_releases.py` | What a published manager package claims, and what may be believed |
| `manager_install.py` | Hands a verified package to a unit that survives installing it |
| `manager_verify.py` | The deadline that reverts a manager install nobody confirmed |
| `rescue_account.py` | Whether the console rescue account still carries the shipped password |
| `manager_update.py` | Fetching, planning and applying a manager package on an operator's button |
| `release_index.py` | Assembling and retaining a release index, for every artefact class |
| `validation.py` | Every typed input validator and its stable error code |
| `redaction.py` | Secret redaction and log bounding |
| `protocol.py` | The fixed agent operation allowlist and the typed fields each request may carry |
| `operations.py` | The durable operation model and the single-mutation lock |
| `commands.py` | The only place a host process is started (tool allowlist, no shell) |
| `docker_backend.py`, `systemd.py`, `hostprobe.py` | Typed host access |
| `admin_deployment.py`, `known_good.py`, `releases.py` | Admin deployment files, known-good history, release channels |
| `registry_tags.py` | The versions the image registry publishes, which is what may be installed |
| `admin_lifecycle.py` | Transactional Admin install, rollback and repair |
| `packages.py` | OS update state, installation and package-manager recovery |
| `network.py` | Network overview, WLAN with automatic revert, hostname |
| `ssh_service.py`, `sshkeys.py`, `backup_access.py` | SSH service, public keys, read-only backup access |
| `shell_access.py` | Whether the root-capable `ems-shell` SSH account is enabled; a key alone is never a login |
| `status.py`, `support_archive.py` | Fault-isolated status collection, bounded logs, support archive |
| `agent.py`, `agent_client.py`, `services.py` | The privileged agent, its client and the service graph |
| `auth.py`, `web.py`, `web_audit.py`, `static/` | Authentication, audit reporting to the agent, and the unprivileged web interface |
| `install_check.py` | Post-install verification: is this installation actually usable |
| `artifact_trust.py` | Whether an artifact is one this appliance may install: signature, digest and state-schema authority |
| `release_fetch.py` | The HTTPS transport that brings a signed artifact onto the device |
| `block_probe.py` | The partition mounted at `/`, and whether this host was flashed from an appliance image |
| `admin_bootstrap.py`, `admin_transition.py` | The first Admin deployment, and standing back while Admin replaces itself |
| `cli.py` | The `ems-appliance` host CLI |
| `image_shape.py`, `image_inspect.py` | The declared image layout and the mount-free image inspector |
| `partition_geometry.py`, `image_filesystems.py`, `media_sizing.py` | Real partition geometry, filesystem identity and what the medium has to hold |
| `host_config.py` | One host-path contract for everything that reads it |
| `ssh_policy.py`, `backup_confinement.py`, `backup_ownership.py`, `export_state.py` | The generated sshd policy, what the chroot actually is, and who owns the account a purge may remove |
| `timezone_config.py` | The zone the EMS runs its local-hour control windows in |
| `operation_schema.py` | The schema and authority of a persisted operation record: what confirmation and execution check before an operation may run |
| `release_trust.py`, `release_attestation.py`, `release_inputs.py` | What a signed release vouches for, and the readiness invariants that bound it |
| `build_authority.py`, `source_bundle.py`, `project_source.py` | Which build an artefact came from, and the source tree it can be rebuilt from |
| `rpi_image_gen.py`, `runtime_gates.py` | The pinned upstream generator and the runtime evidence a release is bound to |
| `image_shape.py` | What the appliance image is, and every fact that follows from it |
| `audit.py` | The append-only record of what was done to this appliance |
| `health.py` | Whether a deployed container is answering, and how long to wait for it |
| `version.py` | The appliance version, its supported architectures and board models |

Every module under `appliance/` appears here; `tests/test_appliance_docs.py`
proves it, so a new one cannot arrive unmentioned.

## Where each boundary is enforced

| Boundary | Enforced by |
|---|---|
| The web process holds no privilege | separate accounts, systemd sandbox, the agent allowlist |
| The web process cannot read privileged state | `root:root 0700` agent tree plus `InaccessiblePaths=` on the web unit |
| The audit log has one writer | the `audit.record_web_event` agent operation; the web service never opens the file |
| The backup account cannot leave its exports | `ChrootDirectory` plus read-only bind mounts, built by `ems-appliance-export.service` |
| An Admin action did what it claims | the shared verification in `admin_lifecycle.verify_admin` |
| A rollback costs no downtime unless it must | preflight before the stop, in `_execute_rollback` |
| "Installed" means usable | `install_check.verify_installation`, run last by the postinst |

## What the appliance says is wrong

`status.py` produces one list of findings and one health level, and the level is
the worst finding rather than a second opinion written beside it. Each finding
carries everything the interface needs to present it, so no consumer has to
judge a code by its spelling:

| Field | Meaning |
|---|---|
| `code` | Stable identifier. A log line and a test anchor, never shown to an operator |
| `severity` | `error`, `warning` or `info`. The only severity judgement in the project |
| `section` | The manager view that can act on it, in the interface's own view ids |
| `title` | One short sentence a person reads first |
| `message` | What was observed |
| `next_step` | What to do about it, naming the page that does it |

`health.level` follows from the severities: any `error` is `degraded`, any
`warning` is `attention`, only `info` or nothing is `healthy`. Adding a finding
therefore cannot raise the level and forget to say so, or say so and forget to
raise it. A freshly flashed card's missing EMS Admin (`admin_not_installed`
while `bootstrap_required` and the known-good history is empty) is `info`:
every new card starts that way, so it is the next step rather than a fault. An
Admin that had a deployment and lost its container is still an `error`, and so
is one the known-good history remembers when its deployment reads as empty,
as an unreadable compose file does.

The field is still called `warnings` in the payload, because it is a published
shape the host CLI also reads.

## Operation model

Every mutating action is a durable operation record, not a request or a thread:

```text
planned → awaiting_confirmation → running → verifying → succeeded
                                        ↘ failed_recoverable
                                        ↘ manual_action_required
                                        ↘ rolling_back → rolled_back
                                        ↘ failed_terminal
                              ↘ cancelled
```

`manual_action_required` exists so a repair that performed no automatic action
cannot be reported as a success.

- Only one conflicting host mutation runs at a time; read-only status calls stay
  available throughout.
- A browser reload restores the current progress from the record.
- An agent restart turns an interrupted `running` operation into a visible
  `failed_recoverable`, and expires an unconfirmed plan, so the lock is never
  stuck. Only an operation interrupted before its first change stays
  retryable — still at `running`, in preflight, pulling, inspecting or verifying
  a target image, refreshing the index, or with only a reboot or shutdown
  requested (`operations.UNTOUCHED_STAGES`);
  the time zone and the support archive change things at `running` but are
  idempotent, so a retry repeats them harmlessly. One interrupted after it
  began to change the host, or while it verified or
  rolled back, ends `manual_action_required` with
  `operation_interrupted_after_change`: a retry ran it from the top over a
  half-made change.
- A `failed_recoverable` operation has stopped acting on the host, so it does
  not hold the lock: the operator can plan again without cancelling it first.
  It stays retryable in place, and a retry is refused while another operation
  holds the lock.
- Confirmation and cancellation require the operation ID; execution
  additionally requires the confirmation token issued with that plan.
- Settled results — terminal ones and recoverable failures — stay visible until
  they are acknowledged.
- A settled operation changed this appliance, so the console drops every view it
  had fetched once and held: the release catalogue, the manager package index,
  the backup account and the settings. Each is read again by the next render,
  a read still in flight from before is discarded rather than stored, and the
  host state is read from the settle itself rather than waiting for its own
  cadence, so the version card and the index cannot disagree. Without this, the
  index went on reporting the version an install had just replaced — offering
  the release now running as the newer one — and only reloading the page in the
  browser corrected it.
- One more record in that list, or one that finished later than the last seen, is
  what the console reads as a change. The list is not only growing: a recoverable
  failure leaves it while it is retried and returns when the retry settles.

Every mutation follows: **plan → preview → confirmation → execution →
verification → result**.

A control whose request the appliance has not answered yet -- a plan, Confirm,
Acknowledge, Cancel, sign-in, sign-out and the password forms -- is disabled,
marked `aria-busy` and says what it waits for ("Planning…", "Starting…"), so a
second press sends nothing. The two-second poll that rebuilds the view draws it
the same way until the answer arrives, and Cancel and Escape wait while a
confirmation is on its way.

## Network endpoints

```text
http://ems-solarflow.local:8088   Raspberry Pi Appliance Manager
http://ems-solarflow.local:8090   EMS Admin Console
```

The recovery UI deliberately does not depend on a reverse-proxy container. A
reverse proxy is not supported in front of the Manager; see
[security-model.md](security-model.md#authentication-and-sessions).

The image's `/etc/docker/daemon.json` confines Docker's own networks to
`172.16.0.0/12` in /24 pieces. Docker's default pools reach into `192.168.x`
after fifteen networks, and a bridge there swallows LAN devices behind the
router, the inverters the EMS controls among them. The file belongs to the
image, not to the package: an appliance flashed before this keeps its own until
it is re-flashed or the file is edited.

## Related documents

- [installation.md](installation.md) — install, layout and first-run setup
- [admin-recovery.md](admin-recovery.md) — Admin install, rollback and repair
- [console-recovery.md](console-recovery.md) — the rescue account, and getting back in when the appliance will not come up
- [os-updates.md](os-updates.md) — OS updates and package recovery
- [hardware-validation.md](hardware-validation.md) — the physical gate, and what remains NOT RUN
- [ssh-backup-access.md](ssh-backup-access.md) — SSH keys and file backup access
- [network-recovery.md](network-recovery.md) — WLAN, hostname and lockout recovery
- [security-model.md](security-model.md) — the privilege boundary in detail
- [troubleshooting.md](troubleshooting.md) — symptom-driven recovery

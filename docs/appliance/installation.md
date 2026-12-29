# Raspberry Pi Appliance Manager — Installation

## Timezone

The appliance image sets the host to UTC and leaves it there, and the container
timezone below is the one that matters. `timedatectl` would work on this root,
but nothing in the appliance offers it: a host zone nothing depends on is one
less thing to get wrong.

What the EMS actually needs is the zone its containers run in, because that is
what decides when an hour-based control window opens — a winter midday charge
window set to hour 12 fires at 12:00 local only if the container agrees what
local means. Set it in the appliance UI under **Network → Change the
timezone**, or in `appliance.conf`:

```ini
timezone = Europe/Berlin
```

The value chosen in the UI is written to `/etc/ems-appliance-manager/timezone`,
which is a shared path, and it outranks the packaged default. The appliance
hands it to the Admin Console when it installs it, and the Admin Console passes
it to the EMS containers it creates, so hour-based control windows (the winter
adjustment hour, the full-charge assist `force_time`) open in that zone. **Set it
before the Admin Console is installed.** A change afterwards is saved but does
not reach the running containers: they keep the zone the Admin Console was
installed with.

## Supported platforms

| Item | Supported |
|---|---|
| Hardware | Raspberry Pi 3, 3B+, 4 and 5 — **reverse-engineered**: derived, built and inspected offline. One **Pi 3B+** has been running the image since 2026-08-29; no Pi 4 or Pi 5 has booted it (see [the hardware gate](hardware-validation.md)) |
| Operating system | Raspberry Pi OS 64-bit (Trixie). The appliance image is built from Trixie; the manager package also installs on Bookworm |
| Architecture | `arm64` only |
| Package | `ems-appliance-manager_<version>_arm64.deb` |

Other boards and 32-bit systems are out of scope for this release.

The **Raspberry Pi 3 and 3B+** are built for, and one 3B+ has been running the
image since 2026-08-29 — without EMS, Admin or InfluxDB on it, so whether 1 GB
of RAM carries those is still unmeasured. That board boots from SD and nothing
else: upstream's `rpi3` device
layer accepts no USB or NVMe storage type, so no such artefact exists. See
[../user/hardware-requirements.md](../user/hardware-requirements.md) for what a
Pi 3 can and cannot be used for.

## Two installation shapes

```text
Package installation
  the .deb on an existing Raspberry Pi OS system
  → classic package updates
  → a major OS generation change requires re-imaging

Appliance image
  ems-solarflow-appliance-<version>-<rpi3|rpi4|rpi5>-arm64.img.xz, flashed
  → one writable root, patched by apt
  → the Manager updates as a .deb
  → nothing falls back by itself: recovery is reflash plus backup restore

```

### How each shape gets its updates

| | `.deb` on your own OS | Appliance image |
|---|---|---|
| Operating system | `apt` | `apt` |
| Appliance Manager | **Updates → Appliance Manager package**, or a `.deb` by hand | the same |
| Admin and EMS containers | the Admin console | the Admin console |

The Manager is not in any APT repository, so `apt` does not offer it an upgrade.
**Updates → Appliance Manager package** does: it fetches a signed package over
HTTPS, verifies it against the keyring the appliance already ships, and installs
it — see [os-updates.md](os-updates.md#updating-the-appliance-manager-itself).
Installing a `.deb` by hand still works and is what a development bench does.

`sudo ems-appliance rollback-manager` reinstalls the package the appliance was
running before the last update. That is a real procedure rather than a promise:
the package that was running is copied to
`/var/lib/ems-appliance-manager/agent/packages/previous.deb` **before** the new
one is unpacked, so there is a file to go back to. When there is none — a first
install, or a manager that was never installed through this path — the command
refuses and says so, instead of reporting a success that did nothing.

The image carries the Manager inside it, and the package path above is written
without a shape check: nothing in `manager_update.py`, `manager_install.py` or
`install-manager.sh` asks what it is running on. It is the normal way the
Manager moves version, and the package is in no APT repository.

**An installation is never converted in place.** A `.deb` installation on your
own Raspberry Pi OS does not become a flashed appliance, and the other way
round. Moving means flashing the image and restoring an EMS backup onto it. The
appliance does not resize, move or repartition a running installation's storage,
and no such action is reachable from the browser or the agent. Both shapes stay
fully supported. See
[adr/single-image-appliance.md](adr/single-image-appliance.md).

## Install

```bash
sudo apt install ./ems-appliance-manager_0.1.0_arm64.deb
```

Verify the checksum first:

```bash
sha256sum -c ems-appliance-manager_0.1.0_arm64.deb.sha256
```

Release artefacts are the package, its SHA-256 checksum, a detached signature,
release notes, the supported OS versions and the upgrade instructions.

The package installs:

```text
/usr/lib/ems-appliance-manager/appliance/   Python package and static UI assets
/usr/bin/ems-appliance                      host CLI
/usr/lib/systemd/system/ems-appliance-agent.service
/usr/lib/systemd/system/ems-appliance-web.service
/usr/lib/systemd/system/ems-appliance-export.service
/usr/lib/systemd/system/ems-appliance-export.path
/usr/lib/systemd/system/ems-appliance-backup-access-disable.service
/usr/lib/systemd/system/ems-appliance-config-seed.service
/usr/lib/systemd/system/ems-appliance-grow-root.service
/usr/lib/systemd/system/ems-appliance-zram.service
/usr/lib/systemd/system/ems-appliance-swapfile.service
/usr/lib/systemd/system/ems-appliance-manager-install.service
/usr/lib/systemd/system/ems-appliance-manager-verify.service
/usr/lib/systemd/system/ems-appliance-manager-verify.timer
/usr/lib/systemd/system/apt-daily.service.d/ems-appliance-manager.conf
/usr/lib/ems-appliance-manager/setup-export-root.sh
/usr/lib/ems-appliance-manager/backup-account.sh
/usr/lib/ems-appliance-manager/rescue-account.sh
/usr/lib/ems-appliance-manager/install-admin-console.sh
/usr/lib/ems-appliance-manager/grow-root.sh
/usr/lib/ems-appliance-manager/swap-setup.sh
/usr/lib/ems-appliance-manager/install-manager.sh
/usr/lib/ems-appliance-manager/verify-manager.sh
/usr/lib/tmpfiles.d/ems-appliance-manager.conf
/etc/logrotate.d/ems-appliance-manager
/etc/ems-appliance-manager/release-keyring.gpg
/usr/share/ems-appliance-manager/apt-daily.conf
/usr/share/ems-appliance-manager/appliance.conf        (template)
/usr/share/ems-appliance-manager/allowed-images.conf   (template)
/usr/share/ems-appliance-manager/rescue-password.hash
```

The last three are **not** under `/etc` on purpose: a packaged copy at
`/etc/ems-appliance-manager/appliance.conf` would put an operator's edit and a
package file at the same path, and `dpkg` is entitled to the second.
`ems-appliance-config-seed.service` creates what is missing from these
templates, once.

`appliance.conf` is read literally: a `%` is just a percent sign, and a comment
may follow a value after `#` or `;` (`automatic_security_updates = yes  # on`).
A port must lie between 1 and 65535 and every timeout must be at least 1, except
`wifi_confirm_timeout_seconds`, where 0 trusts a WLAN join alone; a
value outside its range, like a security-relevant one the package does not
support, stops both services with an error naming the key, so a typo cannot
quietly change what the appliance does. The keyring is the exception in the other direction: it is a
trust anchor rather than a setting, so it *is* shipped under `/etc` and a local
edit must not survive an upgrade that rotates the key.

`verify-manager.sh` is the copy the package ships. The one that actually runs is
a snapshot of it taken out of the **outgoing** package before an install, so the
code judging an update is never code the update brought with it — see
[os-updates.md](os-updates.md#what-happens-when-it-fails).

Three further files are **generated** from `appliance.conf`, not shipped, so
they always agree with the configured host paths:

```text
/etc/ems-appliance-manager/host-paths.env
/etc/systemd/system/ems-appliance-export.path.d/host-paths.conf
/etc/ssh/sshd_config.d/ems-appliance-backup.conf
```

A fourth is generated from the account rather than from the configuration, when
the installation creates the backup account:

```text
/usr/lib/ems-appliance-manager/backup-account-origin
```

It describes the account that was created, and it is what lets a flashed image
establish ownership of an account the build chroot created — see
[the security model](security-model.md#the-account-the-image-carries). On a
system you installed the package on yourself it is written and never read.
Purge removes it.

and creates the service accounts `ems-appliance-web` (unprivileged, `nologin`),
`ems-backup` (read-only file export) and `ems-deploy` (owner of the hosted
deployment and the uid its containers run as), plus the shared `ems-appliance`
group that guards the agent socket.

Installation never moves, rewrites or restructures an existing EMS installation
under `/opt/ems-solarflow`. `ems-deploy` only takes ownership of a deployment
root nothing was ever installed in — which is what a freshly flashed appliance
has. A root that already holds files keeps the owner it has, and the appliance
runs the containers as that owner.

## Moving the host paths

`install_root` and `export_root` in `appliance.conf` may be changed. After
either changes, run

```bash
sudo ems-appliance host-config --apply
```

which regenerates all three derived artefacts as **one transaction**: it
validates the new configuration, writes the environment file, the path-unit
drop-in and the sshd Match policy, then reloads systemd, re-arms the watcher
and checks that sshd still accepts its configuration. If any step fails, the
previous set of generated files is restored, so a new environment file can
never end up next to an old chroot directory.

Both roots must be absolute paths to real directories, must not be reached
through a symbolic link, and must not overlap in either direction. A separate
data partition is a **mount** at the configured path, not a symlink.

`backup_user` is not configurable: this package creates, confines and removes
exactly one account, and a different value is refused when the configuration is
loaded.

`ems-appliance host-config` (without `--apply`) shows what is configured and
whether every generated artefact still matches — including the chroot directory
sshd -T reports from its configuration and the path the running watcher follows. Any
mismatch is drift, and `verify-install` fails on it.

## What "installed" means

On a live host the package refuses to report success over a broken appliance.
Package configuration **fails** when:

```text
a required directory could not be created
the state migration lost data (a refused or failed move)
the agent service did not start
the web service did not start
the web account cannot reach the agent socket
agent state does not belong to root alone
the read-only SFTP export root could not be configured
the export path watcher did not start
the generated host configuration disagrees with appliance.conf
a backup account exists that this package did not create
```

The last step of the postinst is the same check you can run yourself:

```bash
sudo ems-appliance verify-install
sudo ems-appliance verify-install --json
```

A **migration conflict** is different: both copies are preserved, the old one is
kept beside the new one as `<name>.migrated-conflict`, and the install succeeds
with a warning. It needs your decision, not a failed package.

Optional host features never fail the package. Docker, NetworkManager, OpenSSH
and `acl` are each reported as `unavailable` with the capability that is missing:

```text
unavailable  docker: docker is not installed; Admin container management is unavailable
```

### Installing into an image-build root

When the package is installed into a chroot while a Raspberry Pi image is
assembled, there is no running systemd. Starting services there is impossible,
so it is **deferred, not failed**: the layout is created, ownership is applied,
the units are enabled for the first boot, and the postinst prints

```text
ems-appliance: no running systemd: the services are enabled and start on first boot.
```

Verification in that context uses `ems-appliance verify-install --offline`,
which reports the unit, socket and connectivity checks as `deferred` and still
fails on a missing directory or wrong ownership.

## Build the package from source

```bash
packaging/appliance/build-deb.sh --output dist
```

The script stages the package, builds it with `dpkg-deb --root-owner-group`,
writes `<package>.sha256` and prints the signing command. Sign the artefact
before publishing:

```bash
gpg --armor --detach-sign dist/ems-appliance-manager_0.1.0_arm64.deb
```

### Smoke-test a built package in a clean guest

Two drivers run the *same* guest check
(`scripts/appliance-guest-smoke.sh`), so the two architectures are held to one
standard:

```bash
scripts/appliance-smoke-amd64.sh     # Debian 13 systemd guest, amd64
scripts/appliance-smoke-arm64.sh     # booted Debian 13 aarch64 VM under QEMU
```

Each one builds the package for its architecture, verifies the checksum,
installs it into a throw-away guest and then checks: `verify-install`, both
units active, socket ownership, that `ems-appliance-web` can use the socket and
can neither list nor read agent state or the audit log, the packaged HTTP flow
(first password, login, status, audit health, logout), that no password reached
the audit log, the chroot-safe export root, and a reinstall.

Both remove their guest and build directory on exit and change nothing on the
developer host.

Exit status is deliberately three-valued, so a run that could not happen is
never mistaken for a pass:

| Status | Meaning |
|---|---|
| `0` | `RESULT: PASS` — every check passed in the guest |
| `1` | `RESULT: FAIL` — the guest ran and a check failed |
| `2` | the command line is wrong; nothing was attempted |
| `3` | `RESULT: NOT RUN` — the host lacks Docker or QEMU; nothing was tested |

An option that takes a value refuses the end of the arguments, an empty value
and a following option, so `--image --keep` is a usage error rather than a run
against a path called `--keep`. A value that legitimately starts with a dash
uses the explicit form:

```bash
scripts/appliance-smoke-arm64.sh --image=/path/to/image.qcow2
```

The ARM64 driver needs a real aarch64 VM:

```bash
sudo apt install qemu-system-arm qemu-efi-aarch64 cloud-image-utils xorriso \
                 curl gpgv debian-archive-keyring
```

It boots `debian-13-genericcloud-arm64.qcow2` with EFI firmware and hands the
package and the guest scripts in on a second ISO. Under full emulation on an
x86 host this takes a long time; on an aarch64 host with `/dev/kvm` it uses KVM
automatically.

The guest's record does not travel on the boot console. `agetty` claims that
console and calls `vhangup()` on it, which revokes every descriptor already
open there, so a tier that logged to it lost the rest of its output and died on
its next write — a real failure that took two runs to become readable. The
record goes to a virtio-serial port nothing else writes to, delivered once on a
fresh open after the tier has finished, and is preserved as `evidence.log`
beside `console.log`. The console keeps the boot log plus an
`APPLIANCE_EVIDENCE stage=...` heartbeat, so a guest that never finishes still
names the stage it stopped in. `result.txt` records which channel the record
came from; reading it from the shared console is a labelled fallback, never a
silent one.

For a release validation the run has to be reproducible, so the driver refuses
to guess:

```bash
scripts/appliance-smoke-arm64.sh --image ~/images/debian-13-arm64.qcow2
```

| Input | Rule |
|---|---|
| Base image | `--image` is preferred; a downloaded image is verified against `SHA512SUMS` from the same directory |
| Checksum manifest | verified against `SHA512SUMS.sign` with `gpgv` and a Debian keyring whenever both are present |
| Unverifiable image | `RESULT: NOT RUN` unless `--allow-unverified-image` is passed explicitly |
| UEFI variable store | taken from the firmware package's own `AAVMF_VARS.fd`; `AAVMF_CODE.fd` without its template reports `NOT RUN` rather than booting against a blank store |
| Guest architecture | the guest proves `dpkg --print-architecture` is `arm64` before the package is installed, and a `PASS` without `aarch64` on the console is rejected |

Working files are removed on exit unless `--keep` is given.

`--output DIR` preserves the evidence a result has to be reproducible from.
Each run gets its own `DIR/run-<run id>/` directory, so a console log from an
earlier run can never be read as this one's:

```text
result.txt              the verdict, machine-readable — written last
inputs.txt              firmware, base image and package with their checksums
run.txt                 run id, start and end time, driver revision, checksums
environment.txt         the host as the run found it, tool by tool
missing-requirements.txt  what the run needed and did not find
console.log             the guest serial console, in full          (once qemu ran)
qemu-command.txt        the exact emulator invocation              (once qemu ran)
qemu-status.txt         how the emulator ended                     (once qemu ran)
```

The first five are owed by **every** terminal result, including `NOT RUN` and a
usage error, and they are written before the first check that can end the run —
an evidence directory an operator was pointed at is never left empty. The last
three are owed only once the emulator actually started, because a run that
stopped before it has no console log to preserve. `DIR/latest.txt` names the
most recent run directory and is replaced atomically.

The only terminal outcome that owes no evidence is one where the `--output` path
itself is the fault, since there is nowhere to write it.

`result.txt` separates what the run proved from what it is allowed to be
consumed as:

```text
result:             PASS | FAIL | NOT RUN | USAGE ERROR
exit_code:          0 | 1 | 3 | 2
reason_code:        a stable code, e.g. required_tool_missing, firmware_unavailable
verified:           true | false
qemu_started:       true | false
evidence_complete:  true, and only written once every required file is there
verification:       verified | unverified
release_gate:       pass | no
timeout:       none | expired | killed
```

A functional pass on an unverified base image exits zero and says
`release_gate: no`; only a verified pass may be consumed as a release gate. If
requested evidence cannot be written or copied, the run ends with `RESULT:
EVIDENCE INCOMPLETE` and a non-zero status — it never claims to have preserved
something it did not.

### Verify a built package without a Raspberry Pi

The maintainer scripts can be exercised on any Debian Bookworm system by
building the same package for the local architecture:

```bash
packaging/appliance/build-deb.sh --output dist --arch amd64
dpkg -i dist/ems-appliance-manager_0.1.0_amd64.deb
getent passwd ems-appliance-web ems-backup
stat -c '%n %a %U:%G' /var/lib/ems-appliance-manager
ems-appliance --version
dpkg --purge ems-appliance-manager
```

This checks the package layout, the service accounts, the directory modes and
that purge removes only appliance state. Purge keeps the host settings seeded
under `/etc/ems-appliance-manager` (`appliance.conf`, `allowed-images.conf`,
`timezone`), so a reinstall finds them; remove the directory by hand for a clean
start. Removing or purging also retires an armed Manager install deadline, which
used to outlive the package and judge a stale install after a reinstall. It is not a substitute for the appliance
tests on a real board — a Pi 3, 4 or 5, whichever image it runs; only the
hardware covers first boot, reboot persistence and the update paths.

## Appliance layout

```text
/opt/ems-solarflow/            existing EMS installation, never restructured
  docker-compose.yml
  docker-compose.admin.yml     Admin service (deployment-owned, see below)
  .env.admin                   Admin image and tag (deployment-owned)
  config/config.json
  config/dashboard-auth.json   the one shared password (0600, deployment-owned)
  data/
  backups/
  admin/
    environment
    bootstrap-state.json

/etc/ems-appliance-manager/
  appliance.conf               host configuration, root-writable only
  allowed-images.conf          the image allowlist
  release-keyring.gpg          the trust anchor for every signed artefact
  timezone                     the zone carried into the containers

/var/lib/ems-appliance-manager/      root:ems-appliance 0750
  web/                               ems-appliance-web
    sessions/
    ui-preferences/
    state.json
  agent/                             root
    operations/                      durable operation records
    known-good/                      verified Admin history with digests
    compose-backup/
    package-state/
    recovery/
    ssh-keys/
    support/                         generated support archives
    packages/                        the retained Appliance Manager packages,
                                     the armed reverter and the install deadline
    confirmed-password.json          the password the Manager last confirmed (0600)

/var/log/ems-appliance-manager/      root:ems-appliance 0750
  web/appliance.log                  ems-appliance-web
  agent/operations.log               root
  audit/audit.log                    root
```

All paths are defined once in `appliance/paths.py` and validated against their
canonical base. The browser can never submit a filesystem path.

Everything under `/opt/ems-solarflow` belongs to the deployment -- to the
identity the containers run as, which is the owner of the root itself. That
includes the two files the appliance rewrites when it installs an Admin version:
it writes them, but it does not take them. The Admin console runs as that owner
and updates itself from inside, so a file the agent kept as `root` with its own
socket group would lock the Admin out of its own compose file. The shared
password already follows that rule; see
[security-model.md](security-model.md).

### Moving the EMS installation or the export root

`appliance.conf` is the single authority for both movable roots:

```ini
[appliance]
install_root = /opt/ems-solarflow
export_root = /srv/ems-appliance-export
```

Both must be absolute paths to real directories. A separate data partition is
supported as a mount, not as a symlink, and a path containing spaces, quotes or
backslashes is refused rather than quoted differently by each consumer.

After changing either value, regenerate the derived files:

```bash
sudo ems-appliance host-config --apply
sudo systemctl daemon-reload
sudo systemctl restart ems-appliance-agent.service ems-appliance-web.service
sudo systemctl start ems-appliance-export.service
```

`host-config --apply` writes two root-owned generated files:

| File | Read by |
|---|---|
| `/etc/ems-appliance-manager/host-paths.env` | the agent, web and export units (`EnvironmentFile=`), `setup-export-root.sh`, the purge script |
| `/etc/systemd/system/ems-appliance-export.path.d/host-paths.conf` | the export watcher, which cannot expand variables itself |

Every unit that reads either file is ordered after
`ems-appliance-config-seed.service`, which rewrites them at boot when
`appliance.conf` drifted, so a boot after a change never binds the old roots.

`ems-appliance host-config` without `--apply` prints what is configured and
whether the generated files still agree; `verify-install` fails on drift.

The web service cannot read agent state at all: the agent tree is `root:root`
`0700` and the web unit adds `InaccessiblePaths=` over it. The shared
`ems-appliance` group grants one thing — reaching the agent socket — and it is
not a read grant on anything. Privileged state is reached through the agent API
alone.

### Upgrading from the previous shared layout

An installation created before the split is migrated automatically by the
postinst, and can be re-run at any time:

```bash
sudo ems-appliance migrate-state
```

The migration copies and verifies before it removes anything, refuses a
symlinked source instead of following it, and keeps both copies with a
recoverable finding when the old and the new location disagree. Running it
again changes nothing.

## Swap

A Raspberry Pi 3 has 1 GB of memory for Docker, the Admin console, EMS and
InfluxDB. Without swap, a peak -- InfluxDB starting with years of history, or
its upgrade -- makes the kernel drop program code it then reads back from the
card, and in the end kill a process. On a medium written from an appliance
image the Manager therefore switches on two kinds of swap at every boot,
before Docker starts:

- **Compressed swap in memory** (`ems-appliance-zram.service`): a zram device
  of half the memory, zstd-compressed, at priority 100. Pages swapped there
  stay in memory, compressed, and come back in microseconds; nothing is
  written to the card. `vm.swappiness` is set to 100: swapping a page to zram
  counts the same as dropping a cached file page, which comes back from the
  card slowly.
- **A swap file behind it** (`ems-appliance-swapfile.service`):
  `/var/lib/ems-appliance-swap/swapfile`, 2 GB, or 1 GB or 512 MB on a card
  that would otherwise keep less than 2 GB free, at priority 10, so it is
  written only once zram is full. It is made once, after the root has grown on
  a freshly imaged card, and switched on again at each boot. On ext4 the
  kernel writes a swap file block by block, as fast as a partition, and unlike
  a partition it is sized for the card and leaves with the package.

Both are skipped on a `.deb` installation onto somebody else's Raspberry Pi
OS (no `/etc/ems-appliance-os-build`), and no file is added while a swap the
owner set up is on. Removing the package leaves the swap on until the next
boot, because switching it off would have to fit its pages back into the
memory EMS and InfluxDB are using; purging it deletes the file, or names it
for a purge after the reboot while it is still in use. A Manager downgraded
to a version without these units leaves the file in place unused; a later
Manager with them uses it again, and only such a Manager's purge deletes it.

In a VM shaped like a Pi 3B+ (903 MB of memory, four cores each held to about
a sixteenth of a laptop core, SD-card speed), an InfluxDB upgrade with five
years of history at the default retention took 2 to 3 minutes and its way back
4 to 5, used up to 317 MB of zram and nothing of the file, and every EMS
control cycle came within 6.6 s. At swappiness 100 both ran about a tenth
faster than at 5, three runs each, with the same cycle times. No board has run
it yet; see [the hardware gate](hardware-validation.md).

The Manager's **Diagnostics** page shows each swap area on the memory card,
in the order the kernel fills them, with what it holds of its size, or that no
swap is on; in Expert mode it also shows the swappiness.

## First start

The first boot requires a wired Ethernet connection. The image ships no WLAN
profile and there is no way to preconfigure one on the card; WLAN is configured
afterwards from the Network page.

Open the appliance:

```text
http://ems-solarflow.local:8088
```

The name is published by `avahi-daemon`, which the image installs. When it does
not resolve — some networks and some Windows configurations block mDNS — use the
address instead. Look the appliance up in your router's list of connected
devices (usually under *DHCP*, *Clients* or *Network*; the entry is named
`ems-solarflow`), then open `http://<address>:8088`.

The first start, step by step in [First start](../user/appliance/first-start.md):

1. **Create a password** — *Create the appliance password*, then **Create
   password**. There is no default one. The same password opens the Appliance
   Manager, the Admin console and the dashboard, and changing it from any of
   them changes it for all three.
2. **Check the hostname and the network state** on the **Network** page.
3. **Set the time zone** under **Network → Change the time zone**, before EMS
   Admin is installed (see above).
4. **Set up EMS** on the [Overview](../user/appliance/overview.md), where the
   console opens: it installs the latest stable EMS Admin after you confirm
   its plan, then opens EMS Admin in the same tab to set up the EMS. Another
   version is installed from the **EMS Admin** page.

Before authentication the interface exposes nothing but the login page and
whether a password exists yet.

Password rules: any non-empty password, hashed with PBKDF2-SHA256
(600 000 iterations). There is no minimum length: the same password opens the
Admin console and the dashboard, which have never imposed one, and how strong it
is, is the operator's decision about their own device. Sessions use a
`HttpOnly`, `SameSite=Strict` cookie, an
idle timeout, an absolute maximum lifetime, CSRF validation on every mutation
and login rate limiting.

## Reset the password locally

Password recovery never depends on the EMS Admin. At a keyboard and monitor as
the shipped rescue account `ems-rescue`, or over SSH as an already authorised
host user:

```bash
sudo ems-appliance password-reset
```

The reset rotates a generation marker, so **every existing browser session is
signed out immediately**. Run as root it also makes the new password the one
SSH, shell access and key changes accept; see
[security-model.md](security-model.md#what-a-rewritten-file-cannot-open).
There is no unauthenticated network reset endpoint.

## Host CLI

```bash
sudo ems-appliance status              # host, Docker, Admin and update summary
sudo ems-appliance status --json
sudo ems-appliance repair              # inspect the Admin deployment
sudo ems-appliance repair --apply      # execute the listed repair actions
sudo ems-appliance operations          # recent appliance operations
sudo ems-appliance password-reset
sudo ems-appliance rollback-manager    # reinstall the previous Appliance package
sudo ems-appliance allowlist           # print the agent operation allowlist
sudo ems-appliance host-config         # the configured host roots and their drift
sudo ems-appliance host-config --apply # regenerate the derived host-path files
sudo ems-appliance backup-access       # what the SFTP confinement is right now
```

The web interface is never the only recovery path.

## Service control

```bash
systemctl status ems-appliance-agent.service
systemctl status ems-appliance-web.service
journalctl -u ems-appliance-agent -n 200
```

## Appliance Manager self-update

The Appliance Manager updates through its signed package, separately from Admin
updates. Its current version is shown at the foot of the side menu, at the end
of **More** on a phone, and under **Installed** on the **Updates** page's
**Appliance Manager package** card.

`sudo ems-appliance rollback-manager` reinstalls the package that was running
before the current one, from
`/var/lib/ems-appliance-manager/agent/packages/previous.deb`.

**It has something to reinstall only when the manager installed the update
itself.** dpkg keeps no copy of the archive it unpacked and hands its
maintainer scripts no path to it, so an update applied with `apt` or
`dpkg --install` by hand leaves nothing behind to go back to, and the command
says so rather than pretending otherwise. A freshly flashed appliance is in the
same position until its first managed update: its manager arrived inside the
image rather than through an install.

## Image integration

For a prebuilt appliance image: include the package, enable both units, create
the directory layout through the shipped tmpfiles rules and verify on first
boot that `http://ems-solarflow.local:8088` serves the first-run password page.
Publish the image checksum next to the package checksum.
